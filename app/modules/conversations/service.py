"""Inbound chat pipeline: store each update once, then process a chat's messages in order.

Webhook (request): `receive_telegram` stores the update and says which chat to process.
Worker (job): `process_chat` runs the chat's unprocessed messages oldest first and records the
replies as `pending` outbound rows in the same transaction; `deliver` sends each one and records
`sent`, `uncertain` (timeout: maybe delivered, never resent automatically) or `failed`.
"""

import functools
import logging
import uuid
from dataclasses import dataclass, field
from datetime import timedelta

from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis import redis
from app.core.time import now_utc
from app.modules.agent import service as agent_settings
from app.modules.ai import calls as ai_calls
from app.modules.ai import errors as ai_errors
from app.modules.ai import speech, speech_hints
from app.modules.channels import send_limits
from app.modules.channels import service as channels
from app.modules.channels.models import Channel
from app.modules.channels.telegram import (
    BotApi,
    BotBlocked,
    InboundUpdate,
    LeaveGroup,
    TelegramError,
    parse_update,
)
from app.modules.conversations import joining, media, reporting, repository
from app.modules.conversations.engine import copy
from app.modules.conversations.engine.types import Button, ConversationState, Outbound
from app.modules.conversations.models import Conversation, Message
from app.modules.extension_workers import service as workers
from app.modules.extension_workers.models import FormAssignment
from app.modules.extension_workers.schemas import ExtensionWorkerOut
from app.modules.forms import service as forms
from app.modules.forms.models import Form
from app.modules.reference_data import service as reference_data
from app.modules.reports import jobs as report_jobs
from app.modules.reports import photo_checks
from app.modules.workspaces import service as workspaces

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Received:
    """What the webhook should queue next."""

    process: tuple[uuid.UUID, str] | None = None  # (channel_id, chat_id) with a new message
    leave_chat: str | None = None
    # Outbound rows made at receive time (the rate-limit notice), to deliver.
    deliver: list[uuid.UUID] = field(default_factory=list)


# Waits before trying a failed send again (roadmap 7.2): three retries, then it stays failed
# and shows in "Susul yang gagal".
RETRY_BACKOFF = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=15))
RETRY_BATCH = 100
# A pending row this old was lost by its job; one older than PENDING_STALE is not sent at all.
PENDING_GRACE = timedelta(minutes=2)
PENDING_STALE = timedelta(hours=1)

# How long an album must be quiet before its photos are processed together (3.5b).
ALBUM_QUIET_SECONDS = 1.5

# Anti-spam per chat identity (roadmap 3.6): room for a 10-photo album and quick answers.
MAX_MESSAGES_PER_MINUTE = 30
RATE_WINDOW_SECONDS = 60


async def count_message(channel_id: uuid.UUID, chat_id: str) -> int:
    """This chat's messages in the current minute, this one included; 0 when Redis is down
    (an outage must not silence every chat)."""
    key = f"chat-rate:{channel_id}:{chat_id}"
    try:
        async with redis.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, RATE_WINDOW_SECONDS, nx=True)
            count, _ = await pipe.execute()
        return int(count)
    except RedisError:
        logger.warning("chat rate limit skipped: redis unavailable", exc_info=True)
        return 0


async def receive_telegram(db: AsyncSession, update: dict[str, object]) -> Received:
    parsed = parse_update(update)
    if parsed is None:
        return Received()
    if isinstance(parsed, LeaveGroup):
        return Received(leave_chat=parsed.chat_id)
    if isinstance(parsed, BotBlocked):
        # In a private chat the chat id is the user id.
        count = await repository.mark_unreachable(db, parsed.chat_id, now_utc())
        await db.commit()
        if count:
            logger.info("telegram user blocked the bot; %d extension workers unreachable", count)
        return Received()
    return await _store(db, parsed)


async def _store(db: AsyncSession, upd: InboundUpdate) -> Received:
    channel = await channels.telegram_channel(db)
    count = await count_message(channel.id, upd.chat_id)
    if count > MAX_MESSAGES_PER_MINUTE:
        # Not stored, not processed. The first message over the limit gets one notice.
        if count == MAX_MESSAGES_PER_MINUTE + 1:
            logger.info("telegram chat over %d messages/minute", MAX_MESSAGES_PER_MINUTE)
            return Received(deliver=[await _notice(db, channel.id, upd.chat_id)])
        return Received()
    is_new = await repository.insert_inbound(
        db,
        {
            "channel_id": channel.id,
            "chat_id": upd.chat_id,
            "kind": upd.kind,
            "body": upd.body,
            "payload": {"update_id": upd.update_id, **upd.payload},
            "external_id": upd.external_id,
            "channel_sent_at": upd.sent_at,
        },
    )
    await db.commit()
    return Received(process=(channel.id, upd.chat_id)) if is_new else Received()


async def _notice(db: AsyncSession, channel_id: uuid.UUID, chat_id: str) -> uuid.UUID:
    reply = Outbound(copy.RATE_LIMITED)
    workspace_id, conversation_id = await _owner(db, joining.Chat(channel_id, chat_id))
    message = Message(
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        channel_id=channel_id,
        chat_id=chat_id,
        direction="out",
        kind="text",
        body=reply.text,
        payload=_payload(reply),
        delivery_status="pending",
    )
    db.add(message)
    await db.commit()
    return message.id


# --- Processing (worker) ------------------------------------------------------------------------


async def process_chat(
    db: AsyncSession, client: BotApi, channel_id: uuid.UUID, chat_id: str
) -> list[uuid.UUID]:
    """Process every unprocessed inbound message of one chat; returns the outbound rows to send.

    The caller holds the chat lock, so messages are handled one at a time in send order.
    """
    messages = await repository.list_unprocessed(db, channel_id, chat_id)
    if not messages:
        return []
    chat = joining.Chat(channel_id, chat_id)
    # The report flow shows "typing…" through this while a language model reads a message.
    db.info[reporting.TYPING] = functools.partial(client.typing, chat_id)
    # Each reply with the chat's owner and the Telegram id of the message it answers (a
    # reaction is put on that message).
    replies: list[tuple[Outbound, Owner, object]] = []
    album: str | None = None
    for message in messages:
        if message.kind == "button" and (callback_id := message.payload.get("callback_id")):
            try:
                await client.answer_callback(str(callback_id))
            except TelegramError as exc:  # expired callbacks are harmless
                logger.info("answerCallbackQuery failed: %s", exc.status)
        answer = await joining.route(db, chat, message)
        if answer is None:
            # A chat with a topic, not about joining: the report flow (roadmap 3.7).
            if message.payload.get("edited"):
                answer = [Outbound(copy.EDITED)]
            else:
                await _store_media(db, client, chat, message)
                answer = await reporting.handle(db, chat, message)
        db.info.pop(joining.BACK_TO_TOPIC, None)  # never carried over to the next message
        # After routing, so the message that joined a topic belongs to it too.
        owner = await _owner(db, chat)
        message.workspace_id, message.conversation_id = owner
        at = message.channel_sent_at or now_utc()
        await workers.touch(db, channel_id, chat_id, at)
        if owner[1] is not None:
            # WhatsApp's 24-hour window and the dashboard's "pesan terakhir" (roadmap 6.4).
            conversation = await db.get(Conversation, owner[1])
            if conversation is not None and (
                conversation.last_inbound_at is None or conversation.last_inbound_at < at
            ):
                conversation.last_inbound_at = at
        group = message.payload.get("media_group_id")
        if group is not None and group == album:
            # The next photo of the same album: its count replaces the previous one (3.5b).
            while replies and replies[-1][0].progress:
                replies.pop()
        album = group
        for reply in answer:
            # A burst of messages from a stranger gets one answer, not one per message.
            if not replies or replies[-1][0] != reply:
                replies.append((reply, owner, message.payload.get("message_id")))
        message.processed_at = now_utc()

    outbound = [
        Message(
            workspace_id=owner[0],
            conversation_id=owner[1],
            channel_id=channel_id,
            chat_id=chat_id,
            direction="out",
            kind="text",
            body=reply.text,
            payload=_payload(reply, answers),
            delivery_status="pending",
        )  # fmt: skip
        for reply, owner, answers in replies
    ]
    db.info.pop(reporting.TYPING, None)
    db.add_all(outbound)
    await db.commit()
    await _after_reports(db, db.info.pop(reporting.NEW_REPORTS, []))
    return [m.id for m in outbound]


async def _after_reports(db: AsyncSession, created: list[tuple[uuid.UUID, uuid.UUID]]) -> None:
    """Background work on reports this chat just submitted: AI photo notes (roadmap 12.7), when
    the organization lets its agent read photos (Pengaturan agent)."""
    if not created or not photo_checks.enabled():
        return
    for workspace_id, report_id in created:
        if not (await agent_settings.get_settings(db, workspace_id)).voice_and_photos:
            continue
        try:
            await report_jobs.check_photos_job.kiq(str(workspace_id), str(report_id))
        except Exception:  # the queue being down must not fail a chat that already committed
            logger.warning("photo check not queued for report %s", report_id, exc_info=True)


Owner = tuple[uuid.UUID | None, uuid.UUID | None]


async def _store_media(
    db: AsyncSession, client: BotApi, chat: joining.Chat, message: Message
) -> None:
    """Copy a photo or file to storage under the organization of the chat's active topic, the
    one the report flow answers for (roadmap 3.8)."""
    if message.kind not in media.MEDIA_KINDS:
        return
    assignment = await workers.active_assignment(db, chat.channel_id, chat.chat_id)
    if assignment is None:
        return
    data = await media.store(client, message, assignment.workspace_id)
    problem = message.payload.get(media.MEDIA_ERROR)
    if problem and message.media_key is None:
        # The storage (or the download) failed: readable on the AI diagnostics page.
        job: ai_errors.Job = "media_storage" if data is not None else "voice_download"
        await ai_errors.record(job, RuntimeError(str(problem)))
    if message.kind != "voice":
        return
    if data is None:  # not downloaded, or refused (not an Ogg file, too large)
        if not problem:
            refused = message.payload.get("media_refused") or "not downloaded"
            await ai_errors.record("voice_download", RuntimeError(f"voice note {refused}"))
        _voice_status(message, "failed")
        return
    form = await forms.get_form(db, assignment.workspace_id, assignment.form_id)
    if (form.settings or {}).get("input_mode") == "voice":
        await client.typing(chat.chat_id)  # transcribing takes a few seconds
        await _transcribe(db, assignment, message, data, await _speech_hint(db, assignment, form))
        return
    # Any other topic: the voice note answers the open question like typed text, when the
    # server has a speech provider and the organization lets its agent take voice notes
    # (Pengaturan agent). Otherwise the bot says voice is not on for this topic.
    if not speech.transcribes_every_voice_note():
        _voice_status(message, "off")
        return
    agent = await agent_settings.get_settings(db, assignment.workspace_id)
    if not agent.voice_and_photos:
        _voice_status(message, "off")
        return
    await client.typing(chat.chat_id)
    hint = await _speech_hint(db, assignment, form)
    await _transcribe(db, assignment, message, data, hint, as_answer=True)


def _voice_status(message: Message, status: str) -> None:
    """Why the voice note has no transcript (Inbound.voice_status)."""
    message.payload = {**message.payload, "voice_status": status}


async def _speech_hint(
    db: AsyncSession, assignment: FormAssignment, form: Form
) -> speech_hints.SpeechHint:
    """The words the voice note likely holds (speech_hints): the topic's fields, the question
    being asked last, and the organization's own names. A hint that cannot be built is no
    reason to lose the note: the general one is sent instead."""
    try:
        conversation = await repository.get_conversation(
            db, assignment.extension_worker_id, assignment.form_id
        )
        state = ConversationState.from_json(conversation.state if conversation else None)
        draft = state.status in ("asking", "confirming_summary")
        version_id = (
            conversation.form_version_id
            if draft and conversation is not None and conversation.form_version_id is not None
            else form.current_version_id
        )
        definition = (
            (await forms.get_version_definition(db, form.workspace_id, version_id)).definition
            if version_id is not None
            else None
        )
        asking = state.step if state.status == "asking" else None
        return speech_hints.build(
            form.name,
            definition,
            asking=asking,
            remembered=state.remembered.get(asking) if asking else None,
            vocabulary=await reference_data.spoken_names(db, form.workspace_id),
        )
    except Exception:
        logger.warning("speech hint not built, the general one is sent", exc_info=True)
        return speech_hints.DEFAULT


async def _transcribe(
    db: AsyncSession,
    assignment: FormAssignment,
    message: Message,
    audio: bytes,
    hint: speech_hints.SpeechHint,
    *,
    as_answer: bool = False,
) -> None:
    """A voice note as text: a voice-mode topic's report sentence (Voice Lab, roadmap 12.3), or
    (`as_answer`) a spoken answer in any other topic (roadmap 12.7). A failing provider leaves
    the note untranscribed; the bot then asks to resend or type it. The call is saved in the AI
    call log (ai.calls), and its id kept on the message, so the report flow can record whether
    the worker kept what was heard."""
    content_type = str(message.payload.get("content_type") or "audio/ogg")
    duration = message.payload.get("duration")
    seconds = float(duration) if isinstance(duration, int | float) else None
    conversation = await repository.get_conversation(
        db, assignment.extension_worker_id, assignment.form_id
    )
    try:
        with ai_calls.scope(
            db,
            assignment.workspace_id,
            "chat",
            conversation_id=conversation.id if conversation is not None else None,
        ):
            stt = speech.get_speech_to_text()
            try:
                transcript = await stt.transcribe(audio, content_type, hint=hint, seconds=seconds)
            finally:
                call = ai_calls.last_call()
        if call is not None:
            message.payload = {**message.payload, reporting.AI_CALL: str(call)}
    except Exception as exc:  # any provider failure: never lose the message over it
        logger.warning("voice note not transcribed", exc_info=True)
        await ai_errors.record("speech", exc)
        _voice_status(message, "failed")
        return
    message.payload = {
        **message.payload,
        "transcript": transcript.text,
        "stt_provider": transcript.provider,
        **({"transcribed_as": "answer"} if as_answer else {}),
    }


async def _owner(db: AsyncSession, chat: joining.Chat) -> Owner:
    """The organization and conversation of the chat's active topic; (None, None) for a chat
    without one, so a stranger's messages never belong to any organization."""
    assignment = await workers.active_assignment(db, chat.channel_id, chat.chat_id)
    if assignment is None:
        return None, None
    conversation = await repository.get_conversation(
        db, assignment.extension_worker_id, assignment.form_id
    )
    return assignment.workspace_id, conversation.id if conversation is not None else None


def _payload(reply: Outbound, answers: object = None) -> dict[str, object]:
    payload: dict[str, object] = {
        "buttons": [{"label": b.label, "value": b.value} for b in reply.buttons],
        "ask_location": reply.ask_location,
        "ask_photo": reply.ask_photo,
        "purpose": reply.purpose,
    }
    if reply.reaction:
        # A reaction on the worker's message (`react_to`: its Telegram id), not a new message.
        payload["reaction"] = reply.reaction
        payload["react_to"] = answers
    return payload


def _outbound(message: Message) -> Outbound:
    buttons = tuple(Button(b["label"], b["value"]) for b in message.payload.get("buttons", []))
    return Outbound(
        message.body or "",
        buttons=buttons,
        ask_location=bool(message.payload.get("ask_location")),
        ask_photo=bool(message.payload.get("ask_photo")),
    )


async def deliver(db: AsyncSession, client: BotApi, message_id: uuid.UUID) -> None:
    """Send one pending outbound row. Never resends a row that is not `pending` (no doubles)."""
    message = await db.scalar(
        select(Message).where(Message.id == message_id).with_for_update(skip_locked=True)
    )
    if message is None or message.delivery_status != "pending":
        return
    if await _silenced(db, message):
        # An admin took the chat over after this reply was written: Fluctuz must not speak over
        # them (conversation-engine.md "Takeover").
        message.delivery_status = "failed"
        message.error = "not sent: an admin took the conversation over"
        await db.commit()
        return
    channel = await db.get(Channel, message.channel_id)
    await send_limits.wait_for_slot(
        channel.type if channel else "telegram", message.chat_id, proactive=is_proactive(message)
    )
    message.attempts += 1
    message.retry_at = None
    # In flight: should the process die during the call, the row is not `pending` (which the
    # sweep sends) but `uncertain`, never sent again because it may have arrived (3.9a).
    message.delivery_status = "uncertain"
    await db.commit()
    reaction = message.payload.get("reaction")
    try:
        if reaction:
            react_to = message.payload.get("react_to")
            if not isinstance(react_to, int):
                raise TelegramError(None, "no message to react to")
            await client.react(message.chat_id, react_to, str(reaction))
            external_id = f"reaction-{react_to}"
        else:
            external_id = await client.send(message.chat_id, _outbound(message))
    except TelegramError as exc:
        message.delivery_status = "uncertain" if exc.timed_out else "failed"
        message.error = f"{exc.status}: {exc.description}"[:300]
        if exc.status == 403:  # blocked by the user
            await repository.mark_unreachable(db, message.chat_id, now_utc())
        # A reaction is a nicety: if it did not go through, the bot simply stays quiet.
        if not reaction and _retryable(exc) and message.attempts <= len(RETRY_BACKOFF):
            message.retry_at = now_utc() + RETRY_BACKOFF[message.attempts - 1]
    else:
        message.delivery_status = "sent"
        # Telegram message ids are unique per chat, not per bot.
        message.external_id = f"message:{message.chat_id}:{external_id}"
    await db.commit()


async def album_wait(db: AsyncSession, channel_id: uuid.UUID, chat_id: str) -> float:
    """Seconds to wait before processing a chat whose album is still arriving (3.5b): Telegram
    sends each photo of an album as its own update, a moment apart."""
    age = await repository.album_age(db, channel_id, chat_id)
    return 0.0 if age is None else max(0.0, ALBUM_QUIET_SECONDS - age)


def is_proactive(message: Message) -> bool:
    """Sent on Fluctuz's own initiative (a reminder), not in answer to the worker (7.3)."""
    return bool(message.payload.get("reminder") or message.payload.get("proactive"))


def _retryable(exc: TelegramError) -> bool:
    """Only a send that surely failed and may work later: no answer at all, too many requests,
    or a Telegram server error. Never a timeout (`uncertain`: it may have arrived, 3.9a), a
    blocked bot (403) or a rejected message (other 4xx)."""
    if exc.timed_out:
        return False
    return exc.status is None or exc.status == 429 or exc.status >= 500


async def retry_due(db: AsyncSession) -> list[uuid.UUID]:
    """Cron: failed sends whose wait is over go back to `pending`; returns them to deliver."""
    messages = await repository.list_due_retries(db, now_utc(), RETRY_BATCH)
    for message in messages:
        message.delivery_status, message.retry_at = "pending", None
    await db.commit()
    return [m.id for m in messages]


async def sweep_pending(db: AsyncSession) -> list[uuid.UUID]:
    """Cron: outbound rows left `pending` (never tried: the job that wrote them died or was
    lost) are sent after PENDING_GRACE; past PENDING_STALE they are too late to make sense in
    the chat and are marked failed instead. Returns the rows to deliver."""
    now = now_utc()
    rows = await repository.list_stuck_pending(db, now - PENDING_GRACE, RETRY_BATCH)
    due: list[uuid.UUID] = []
    for message in rows:
        if message.created_at < now - PENDING_STALE:
            message.delivery_status = "failed"
            message.error = "not sent: left pending too long"
        else:
            due.append(message.id)
    if rows:
        logger.warning("outgoing sweep: %d to send, %d too old", len(due), len(rows) - len(due))
    await db.commit()
    return due


async def _silenced(db: AsyncSession, message: Message) -> bool:
    """Read the takeover state again right before sending a bot reply."""
    if message.conversation_id is None or "admin_user_id" in message.payload:
        return False
    conversation = await db.get(Conversation, message.conversation_id, populate_existing=True)
    return conversation is not None and conversation.status == "taken_over"


async def has_unprocessed(db: AsyncSession, channel_id: uuid.UUID, chat_id: str) -> bool:
    return await repository.has_unprocessed(db, channel_id, chat_id)


async def chat_history(
    db: AsyncSession, channel_id: uuid.UUID, chat_id: str, limit: int = 200
) -> list[Message]:
    return await repository.list_chat_messages(db, channel_id, chat_id, limit)


# --- Admin approval (roadmap 4.6) ---------------------------------------------------------------


async def approve_worker(
    db: AsyncSession, workspace_id: uuid.UUID, worker_id: uuid.UUID, actor_user_id: uuid.UUID
) -> tuple[ExtensionWorkerOut, list[uuid.UUID]]:
    """Approve a waiting worker and tell them in their chat, with the usual "Ya, betul / Bukan"
    for that topic. The topic opens in the chat right away unless the chat is busy with
    another one; then "Ya, betul" opens it (the buttons name the topic).
    Returns the outbound rows the caller queues for delivery."""
    worker, assignment = await workers.approve(db, workspace_id, worker_id, actor_user_id)
    conversation = (
        await repository.get_conversation(db, worker.id, assignment.form_id)
        if assignment is not None
        else None
    )
    outbound: list[Message] = []
    if assignment is not None and conversation is not None:
        organization = await workspaces.get_name(db, workspace_id)
        topic = (await forms.get_form(db, workspace_id, assignment.form_id)).name
        channel_id, chat_id = conversation.channel_id, conversation.chat_id
        if await workers.active_assignment(db, channel_id, chat_id) is None:
            await workers.set_active(db, channel_id, chat_id, assignment.id)
        conversation.status = "joining"
        conversation.state = ConversationState(
            status="joining", topic_id=str(assignment.form_id)
        ).to_json()
        reply = Outbound(
            copy.approved(
                copy.address(worker.name) or None,
                organization,
                topic,
                settings.privacy_policy_url,
            ),
            buttons=joining.confirm_buttons(assignment.id),
        )
        owner: Owner = (workspace_id, conversation.id)
        outbound.append(
            Message(
                workspace_id=owner[0],
                conversation_id=owner[1],
                channel_id=channel_id,
                chat_id=chat_id,
                direction="out",
                kind="text",
                body=reply.text,
                payload=_payload(reply),
                delivery_status="pending",
            )
        )
        db.add_all(outbound)
    await db.commit()
    return await workers.describe(db, worker), [m.id for m in outbound]
