"""The report flow on a real chat (roadmap 3.7): load the conversation of the chat's active
topic, run the pure engine (`engine/machine.py`), save its state, and carry out its effects
(another topic, the report itself, a call for help).

The official commands from roadmap 3.0 that touch more than one conversation or need a
confirmation live here, before the engine: `berhenti`, `batal`, `topik`, `mulai ulang`,
`bantuan`, and `mulai` while a draft is open (conversation-engine.md "Kata perintah resmi").

Everything runs inside `process_chat`'s transaction: the report, `status = submitted` and the
reply rows commit together.
"""

import datetime as dt
import logging
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.storage import get_storage
from app.core.time import now_utc
from app.modules.activity import service as activity
from app.modules.agent import pause as agent_pause
from app.modules.agent import rules as agent_rules
from app.modules.agent import service as agent_settings
from app.modules.agent.rules_schemas import EscalationRule
from app.modules.agent.schemas import AgentSettings
from app.modules.ai import answers, vision
from app.modules.ai import calls as ai_calls
from app.modules.audit import service as audit
from app.modules.channels.models import Channel
from app.modules.conversations import escalation, joining, media, reminders, repository
from app.modules.conversations.engine import copy, machine
from app.modules.conversations.engine.parsers import normalize
from app.modules.conversations.engine.types import (
    AskedAgain,
    Button,
    ClaimCode,
    ConversationState,
    EngineContext,
    Inbound,
    Location,
    Media,
    NeedsHelp,
    Outbound,
    ReadTogether,
    SelectTopic,
    Step,
    SubmitReport,
    Topic,
)
from app.modules.conversations.models import Conversation, Message
from app.modules.extension_workers import service as workers
from app.modules.extension_workers.models import ExtensionWorker, FormAssignment
from app.modules.forms import repository as forms_repository
from app.modules.forms import service as forms
from app.modules.forms.errors import FormVersionNotFound
from app.modules.forms.models import Form
from app.modules.forms.schemas import FormDefinition
from app.modules.reference_data import service as reference_data
from app.modules.reports import service as reports

logger = logging.getLogger(__name__)

# Buttons of the confirmations handled here (the engine never sees them).
STOP_YES, STOP_NO = "stop:yes", "stop:no"
CANCEL_YES, CANCEL_NO = "cancel:yes", "cancel:no"
RESTART_YES, RESTART_NO = "restart:yes", "restart:no"
RESUME = "resume"
TOPIC_PREFIX = "topic:"
# "Lepas topik ini" from the `topik` menu, then its confirmation; both name the assignment.
LEAVE_PREFIX, LEAVE_YES_PREFIX = "leave:", "leave-yes:"
# Session `info` key: (workspace id, report id) of reports created in this transaction.
NEW_REPORTS = "conversations.new_reports"
# `db.info` key: how to show "typing…" in this chat (set by the service per run).
TYPING = "conversations.typing"
# The AI call log id (ai.calls) of a voice note's transcription, in the message payload.
AI_CALL = "ai_call"
# In a value waiting for the worker's "Ya" (pending, batch, ai_suggested): the AI calls that gave
# it, so what the worker does with it is recorded on them (`_ai_outcomes`).
_CALLS = "calls"

_STOP = {"berhenti", "/berhenti"}
# Not an opt-out: someone typing "stop" mostly means this report. "berhenti" is the opt-out.
_STOP_REPORT = {"stop", "/stop", "keluar", "/keluar"}
_CANCEL = {"batal", "/batal", "batalkan"}
_TOPIC = {"topik", "/topik", "ganti topik"}
_RESTART = {"mulai ulang", "/ulang", "ulang dari awal"}
_HELP_LIST = {
    "bantuan", "/bantuan", "help", "/help", "menu", "/menu", "perintah", "/perintah",
    "daftar perintah",
}  # fmt: skip
# Outside a report, a sentence about the menu ("menu ada apa saja ya") also gets the list.
# Mid-report it stays an answer: "menu" may be what a question asks for.
_MENU_QUESTION = re.compile(r"^(menu|perintah)\b|\b(menu|perintah)(nya)? (apa|ada apa)\b")
_START = {"mulai", "/mulai", "/start", "start", "lapor", "laporan baru"}
_PROGRESS = {"rekap", "/rekap", "progres", "progress", "laporan saya", "rekap laporan"}
_DRAFT = ("asking", "confirming_summary")


@dataclass
class _Run:
    """One message's work on one chat: the active topic's worker and conversation."""

    db: AsyncSession
    chat: joining.Chat
    worker: ExtensionWorker
    assignment: FormAssignment
    conversation: Conversation
    topics: list[repository.TopicRow]
    message: Message
    definition: FormDefinition | None = None
    # The structure is in voice mode (Voice Lab): one message fills many fields.
    voice_mode: bool = False
    # The organization's Pengaturan agent (loaded with the context).
    agent: AgentSettings = field(default_factory=AgentSettings)


async def handle(db: AsyncSession, chat: joining.Chat, message: Message) -> list[Outbound]:
    """Replies for a message from a chat that has an active topic (joining handled the rest)."""
    back_to = db.info.pop(joining.BACK_TO_TOPIC, None)
    run = await _load(db, chat, message)
    if run is None:
        return []
    paused = await agent_pause.paused_since(db, run.conversation.workspace_id)
    if paused is not None:
        return _paused_reply(run, paused)
    conversation = run.conversation
    before = _waiting(ConversationState.from_json(conversation.state))
    with ai_calls.scope(db, conversation.workspace_id, "chat", conversation_id=conversation.id):
        replies = await _handle(run, message, back_to)
    # What the worker did with the models' values that were waiting for "Ya", whichever way the
    # message went (an answer, "batal", "ulang", stopping the topic).
    after = ConversationState.from_json(conversation.state)
    await ai_calls.decide(db, _ai_outcomes(before, after))
    # The worker wrote: an open draft gets a fresh reminder, anything else none (roadmap 7.1).
    await reminders.schedule(db, run.conversation, message.channel_sent_at or now_utc())
    return replies


def _paused_reply(run: _Run, paused_at: str) -> list[Outbound]:
    """Jeda agent (6.6): the message is kept; one notice per worker per pause, then quiet. An
    admin answering a taken-over chat is not interrupted."""
    conversation = run.conversation
    if conversation.status == "taken_over" or conversation.state.get("pause_notified") == paused_at:
        return []
    conversation.state = {**conversation.state, "pause_notified": paused_at}
    return [Outbound(copy.AGENT_PAUSED)]


async def _handle(run: _Run, message: Message, back_to: str | None) -> list[Outbound]:
    if back_to is not None:
        # The code or QR of a topic this chat already has: go back to it, draft and all.
        return await _switch(run, back_to, note=True)
    if run.conversation.status == "taken_over":
        return []  # an admin is answering
    if run.worker.confirmed_at is None and not _is_topic_command(message):
        # Reports need a confirmed binding (join-codes.md): ask again. `topik` still works, so
        # a worker with other topics is never held here.
        return [_confirm_first(run)]
    refused = message.payload.get("media_refused")
    if refused is not None:
        return [Outbound(copy.MEDIA_TOO_LARGE if refused == "too_large" else copy.MEDIA_WRONG_TYPE)]
    if message.kind == "photo" and message.payload.get("blurry"):
        blurry = await _blurry_photo(run, message)
        if blurry is not None:
            return blurry
    inbound = to_inbound(message)
    if inbound is None:
        return [Outbound(copy.UNSUPPORTED)]
    command = await _command(run, inbound)
    if command is not None:
        return command
    matched = await _keyword_rule(run, inbound)
    if matched is not None and matched.action == "handover":
        return [Outbound(copy.HELP_SENT)]
    return await _engine(run, inbound)


async def _blurry_photo(run: _Run, message: Message) -> list[Outbound] | None:
    """A blurry photo (roadmap 5.1) is asked again once. The next one is kept whatever it looks
    like, with its score for the reviewer, so a worker who cannot do better is never stuck.
    Photos of an album are never asked again one by one. "Foto buram berulang" (roadmap 6.7)
    counts blurry photos in a row. Returns the replies when the photo is not used."""
    earlier = await repository.recent_inbound(run.db, run.conversation.id, message.id, limit=10)
    in_a_row = 1
    for previous in earlier:
        if not previous.payload.get("blurry"):
            break
        in_a_row += 1
    if run.conversation.status not in ("needs_help", "taken_over"):
        rules = await agent_rules.get_rules(run.db, run.conversation.workspace_id)
        rule = agent_rules.blurry_photo_rule(rules, in_a_row)
        if rule is not None and rule.action == "handover":
            await escalation.hand_over(run.db, run.conversation, rule, field=run.conversation.step)
            message.payload = {**message.payload, "media_refused": media.BLURRY}
            return [Outbound(copy.HELP_SENT)]
        if rule is not None:
            await escalation.alert(run.db, run.conversation, rule, trigger="blurry_photo")
    asked_before = bool(earlier) and earlier[0].payload.get("media_refused") == media.BLURRY
    if asked_before or message.payload.get("media_group_id"):
        return None
    message.payload = {**message.payload, "media_refused": media.BLURRY}
    return [Outbound(copy.PHOTO_BLURRY)]


async def _keyword_rule(run: _Run, inbound: Inbound) -> EscalationRule | None:
    """Aturan ambil alih with a keyword (roadmap 6.7): hand the chat to an admin, or only alert
    them. Not while an admin is already asked or answering."""
    if run.conversation.status in ("needs_help", "taken_over"):
        return None
    rule = agent_rules.keyword_rule(
        await agent_rules.get_rules(run.db, run.conversation.workspace_id), inbound.text
    )
    if rule is None:
        return None
    if rule.action == "handover":
        step = run.conversation.step
        field = None
        if step and await _definition_for(run) and run.definition is not None:
            found = run.definition.field(step)
            field = found.label if found else None
        await escalation.hand_over(run.db, run.conversation, rule, field=step, field_label=field)
    else:
        await escalation.alert(run.db, run.conversation, rule, trigger="keyword")
    return rule


async def _definition_for(run: _Run) -> bool:
    """Load the structure the open draft follows, for the field's label."""
    if run.definition is None and run.conversation.form_version_id is not None:
        try:
            version = await forms.get_version_definition(
                run.db, run.conversation.workspace_id, run.conversation.form_version_id
            )
        except FormVersionNotFound:
            return False
        run.definition = version.definition
    return run.definition is not None


async def _load(db: AsyncSession, chat: joining.Chat, message: Message) -> _Run | None:
    assignment = await workers.active_assignment(db, chat.channel_id, chat.chat_id)
    if assignment is None:
        return None
    worker = await workers.get_by_id(db, assignment.extension_worker_id)
    if worker is None or worker.status != "active":
        return None
    conversation = await repository.get_conversation(db, worker.id, assignment.form_id)
    if conversation is None:
        conversation = Conversation(
            workspace_id=assignment.workspace_id,
            extension_worker_id=worker.id,
            form_id=assignment.form_id,
            channel_id=chat.channel_id,
            chat_id=chat.chat_id,
            state=ConversationState(topic_id=str(assignment.form_id)).to_json(),
        )
        db.add(conversation)
        await db.flush()
    identity = worker.telegram_user_id or chat.chat_id
    topics = await repository.list_chat_topics(db, identity)
    return _Run(db, chat, worker, assignment, conversation, topics, message)


def to_inbound(message: Message) -> Inbound | None:
    """A stored message as the engine reads it; None for kinds it cannot use."""
    p = message.payload
    if message.kind == "text":
        return Inbound(text=message.body or "")
    if message.kind == "button":
        return Inbound(button=message.body or "")
    if message.kind == "location":
        try:
            lat, lng = float(p["lat"]), float(p["lng"])
        except KeyError, TypeError, ValueError:
            return None
        accuracy = p.get("accuracy_m")
        return Inbound(location=Location(lat, lng, float(accuracy) if accuracy else None))
    if message.kind == "voice" and p.get("transcript") is not None:
        # The stored copy, or the Telegram file while the storage is down (as for photos).
        ref = message.media_key or (f"telegram:{p['file_id']}" if p.get("file_id") else None)
        if p.get("transcribed_as") == "answer" and ref:
            # A spoken answer (roadmap 12.7): the words answer a typed question, the file
            # answers a voice question; the engine confirms what it heard before saving.
            return Inbound(
                text=str(p["transcript"]),
                spoken=True,
                audio=message.media_key,
                media=Media("voice", ref),
            )
        # A voice note of a voice-mode topic, transcribed (Voice Lab, roadmap 12.3).
        return Inbound(text=str(p["transcript"]), spoken=True, audio=message.media_key)
    if message.kind in ("photo", "video", "voice", "document") and (
        p.get("file_id") or message.media_key
    ):
        # The stored copy (roadmap 3.8); the Telegram file reference when it could not be made.
        # A camera-page photo has only the stored copy.
        ref = message.media_key or f"telegram:{p['file_id']}"
        group = p.get("media_group_id")
        status = p.get("voice_status")
        return Inbound(
            media=Media(message.kind, ref, str(group) if group else None),  # type: ignore[arg-type]
            caption=message.body or None,
            voice_status=str(status) if status else None,
        )
    return None


# --- Commands ----------------------------------------------------------------------------------


async def _command(run: _Run, inbound: Inbound) -> list[Outbound] | None:
    text = normalize(inbound.text or "")
    button = inbound.button or ""
    state = ConversationState.from_json(run.conversation.state)
    has_draft = state.status in _DRAFT and bool(state.answers)

    if text in _STOP:
        return [_confirm(copy.STOP_CONFIRM, copy.YES_STOP, STOP_YES, STOP_NO)]
    if button == STOP_YES:
        await _stop(run)
        return [Outbound(copy.STOPPED)]
    if button == STOP_NO:
        return [Outbound(copy.STOP_CANCELLED)]
    if button in (CANCEL_NO, RESTART_NO):
        # Carry on where they were: repeat the open question, if any.
        if state.status in _DRAFT:
            return [Outbound(copy.KEEP_GOING), *await _engine(run, Inbound(text="lanjut"))]
        return [Outbound(copy.KEEP_GOING)]

    if text in _STOP_REPORT and state.status not in _DRAFT:
        return [Outbound(copy.STOP_HINT)]
    if text in _CANCEL or text in _STOP_REPORT:
        if state.status not in _DRAFT:
            return [Outbound(copy.NO_DRAFT)]
        return [_confirm(copy.CANCEL_CONFIRM, copy.YES_CANCEL, CANCEL_YES, CANCEL_NO)]
    if button == CANCEL_YES:
        _save(run.conversation, ConversationState(topic_id=state.topic_id))
        return [Outbound(copy.DRAFT_CANCELLED)]

    if text in _RESTART and has_draft:
        return [_confirm(copy.RESTART_CONFIRM, copy.YES_RESTART, RESTART_YES, RESTART_NO)]
    if button == RESTART_YES or (text in _RESTART and not has_draft):
        fresh = ConversationState(topic_id=str(run.assignment.form_id))
        return await _engine(run, Inbound(text="mulai"), state=fresh)
    if text in _START and has_draft:
        buttons = (Button(copy.RESUME, RESUME), Button(copy.RESTART, RESTART_YES))
        return [Outbound(copy.DRAFT_EXISTS, buttons)]
    if button == RESUME:
        return await _engine(run, Inbound(text="lanjut"))

    if text in _HELP_LIST or (state.status not in _DRAFT and _MENU_QUESTION.search(text)):
        return [Outbound(copy.HELP_TEXT, (Button(copy.HELP, "help"),))]
    if text in _PROGRESS:
        return [Outbound(await _progress(run, state))]
    if text in _TOPIC:
        if len(run.topics) < 2:
            return [Outbound(copy.only_topic(_label(run, run.assignment)[1]))]
        leave = Button(copy.LEAVE_TOPIC, f"{LEAVE_PREFIX}{run.assignment.id}")
        return [Outbound(copy.CHOOSE_TOPIC, (*_topic_buttons(run), leave))]
    if button.startswith(TOPIC_PREFIX):
        return await _switch(run, button.removeprefix(TOPIC_PREFIX))
    if button.startswith((LEAVE_PREFIX, LEAVE_YES_PREFIX)):
        return await _leave(run, button)
    return None


async def _leave(run: _Run, button: str) -> list[Outbound]:
    """ "Lepas topik ini" (the `topik` menu): drop one topic after a confirmation. The buttons
    name the topic, so an old one still drops that topic, or nothing once it is gone."""
    confirmed = button.startswith(LEAVE_YES_PREFIX)
    ref = button.removeprefix(LEAVE_YES_PREFIX if confirmed else LEAVE_PREFIX)
    found = next(((a, o, f) for a, o, f in run.topics if str(a.id) == ref), None)
    if found is None:
        return [Outbound(copy.CHOICE_EXPIRED)]
    assignment, _, form = found
    if not confirmed:
        yes = f"{LEAVE_YES_PREFIX}{assignment.id}"
        return [_confirm(copy.leave_confirm(form), copy.YES_LEAVE, yes, STOP_NO)]
    return await joining.leave_topic(run.db, run.chat, assignment, copy.TOPIC_RELEASED)


async def _progress(run: _Run, state: ConversationState) -> str:
    """ "rekap": the worker's own reports this week on this organization, and the open draft."""
    workspace_id = run.conversation.workspace_id
    tz = ZoneInfo(await repository.get_timezone_name(run.db, workspace_id))
    counts = await reports.worker_progress(
        run.db, workspace_id, run.worker.id, dt.datetime.now(tz).date(), tz
    )
    open_topic = _label(run, run.assignment)[1] if state.status in _DRAFT else None
    return copy.progress(counts.week, counts.today, counts.waiting, open_topic)


def _is_topic_command(message: Message) -> bool:
    if message.kind == "button":
        return (message.body or "").startswith((TOPIC_PREFIX, LEAVE_PREFIX, LEAVE_YES_PREFIX))
    return message.kind == "text" and normalize(message.body or "") in _TOPIC


def _confirm_first(run: _Run) -> Outbound:
    text = copy.confirm_topic_first(*_label(run, run.assignment))
    return Outbound(text, joining.confirm_buttons(run.assignment.id))


def _confirm(text: str, yes: str, yes_value: str, no_value: str) -> Outbound:
    return Outbound(text, (Button(yes, yes_value), Button(copy.CANCEL, no_value)))


def _label(run: _Run, assignment: FormAssignment) -> tuple[str, str]:
    for a, organization, form in run.topics:
        if a.id == assignment.id:
            return organization, form
    return "", ""


def _titles(topics: list[repository.TopicRow]) -> dict[uuid.UUID, str]:
    """How each topic is named on buttons and in the report's opening: the topic's name, plus
    its organization only when the chat has topics from more than one."""
    several = len({org for _, org, _ in topics}) > 1
    return {a.id: copy.topic_title(org, form) if several else form for a, org, form in topics}


def _topic_buttons(run: _Run) -> tuple[Button, ...]:
    titles = _titles(run.topics)
    return tuple(Button(titles[a.id], f"{TOPIC_PREFIX}{a.form_id}") for a, _, _ in run.topics)


async def _stop(run: _Run) -> None:
    """Opt-out (B-XXX "berhenti"): every topic of this chat ends, drafts and reminders go."""
    now = now_utc()
    await joining.remember_opt_out(run.chat, [a.id for a, _, _ in run.topics], run.assignment.id)
    for assignment, _, _ in run.topics:
        conversation = await repository.get_conversation(
            run.db, assignment.extension_worker_id, assignment.form_id
        )
        if conversation is not None:
            _save(conversation, ConversationState(topic_id=str(assignment.form_id)))
            conversation.next_reminder_at = None
        await workers.leave(run.db, assignment, now)
        await audit.record(
            run.db,
            workspace_id=assignment.workspace_id,
            actor_user_id=None,
            action="extension_worker.opted_out",
            target=str(assignment.extension_worker_id),
            details={"form_id": str(assignment.form_id)},
        )
    await workers.set_active(run.db, run.chat.channel_id, run.chat.chat_id, None)


async def _switch(run: _Run, form_id: str, *, note: bool = False) -> list[Outbound]:
    """Move the chat to another of its topics; that topic's draft (if any) carries on. `note`
    first says where the chat went (when a join code, not a topic button, asked for it)."""
    found = next(((a, o, f) for a, o, f in run.topics if str(a.form_id) == form_id), None)
    if found is None:
        return [Outbound(copy.TOPIC_UNKNOWN, _topic_buttons(run))]
    target = found[0]
    state = ConversationState.from_json(run.conversation.state)
    if state.status == "choosing_form":
        kept = ConversationState(topic_id=state.topic_id)
        if target.id == run.assignment.id:  # the same topic: what was held starts its report
            kept.held_media, kept.media_group = state.held_media, state.media_group
            kept.held_text = state.held_text
        _save(run.conversation, kept)
    notes = [Outbound(copy.back_to_topic(found[2]))] if note else []
    if target.id != run.assignment.id:
        await workers.set_active(run.db, run.chat.channel_id, run.chat.chat_id, target.id)
        switched = await _load(run.db, run.chat, run.message)
        if switched is None:
            return []
        if state.held_media or state.held_text:
            notes += _carry_held(state, run.assignment, switched)
        run = switched
    if run.worker.confirmed_at is None:
        return [*notes, _confirm_first(run)]  # its organization's consent first
    return [*notes, *await _engine(run, Inbound(text="mulai"))]


def _carry_held(state: ConversationState, source: FormAssignment, target: _Run) -> list[Outbound]:
    """Photos and the message sent before choosing a topic move to the chosen topic's new
    report. Photos were stored under the organization of the topic active when they arrived, so
    they (and their caption) only move within that organization; for another one the worker is
    asked to send them again. A typed message moves anywhere: the worker wrote it for the topic
    they then chose."""
    if state.held_media and source.workspace_id != target.assignment.workspace_id:
        return [Outbound(copy.PHOTO_RESEND)]
    held = ConversationState.from_json(target.conversation.state)
    if held.status in _DRAFT:
        return []  # that topic's open draft carries on; nothing is forced into it
    held.held_media, held.media_group = state.held_media, state.media_group
    held.held_text = state.held_text
    _save(target.conversation, held)
    return []


# --- Engine ------------------------------------------------------------------------------------


async def _engine(
    run: _Run, inbound: Inbound, *, state: ConversationState | None = None
) -> list[Outbound]:
    current = state or ConversationState.from_json(run.conversation.state)
    if current.topic_id is None:
        current.topic_id = str(run.assignment.form_id)
    closed = await _prepare_definition(run, current)
    if closed is not None:
        return [closed]
    ctx = await _context(run)
    waiting = _waiting(current)
    # Values from a model call, to tag once the step is final: (call id, field keys).
    given: list[tuple[str, set[str]]] = []
    step = machine.handle(current, inbound, ctx)
    if step.unread_many and inbound.text and run.agent.read_free_answers:
        # "Jawab sekaligus": one reading of the whole message for every field it may answer, in
        # place of reading the open question alone. When it finds nothing, the checks below
        # still run on the rules' step.
        await _show_typing(run.db)
        mark = ai_calls.last_call()
        values = await _ai_sentence(ctx, step.unread_many, inbound.text, current.step)
        if values:
            _given(given, mark, values)
            inbound = replace(inbound, ai_values=values)
            step = machine.handle(current, inbound, ctx)
    if step.unread is not None and inbound.text and run.agent.read_free_answers:
        await _show_typing(run.db)
        mark = ai_calls.last_call()
        rewrite = await _ai_reading(ctx, step.unread, inbound.text)
        if rewrite is not None:
            _given(given, mark, [step.unread])
            step = machine.handle(current, replace(inbound, ai_text=rewrite), ctx)
    elif step.unread_voice and inbound.text and run.agent.read_free_answers:
        await _show_typing(run.db)
        mark = ai_calls.last_call()
        values = await _ai_sentence(ctx, step.unread_voice, inbound.text)
        if values:
            _given(given, mark, values)
            step = machine.handle(current, replace(inbound, ai_values=values), ctx)
    elif step.off_script and inbound.text and run.agent.read_free_answers:
        await _show_typing(run.db)
        reply = await _ai_explain(ctx, step.off_script, inbound.text, run.agent.name)
        if reply is not None:
            step = machine.handle(current, replace(inbound, ai_reply=reply), ctx)
    elif step.check_reply and inbound.text and run.agent.read_free_answers:
        step = await _checked(run, ctx, current, inbound, step, step.check_reply)
    elif step.read_photo and run.agent.voice_and_photos:
        await _show_typing(run.db)
        mark = ai_calls.last_call()
        photo_values = await _ai_photo(ctx, step.read_photo, step.read_keys)
        if photo_values is not None:  # {} = read, nothing found: the engine says so
            _given(given, mark, photo_values)
            step = machine.handle(current, replace(inbound, ai_values=photo_values), ctx)
    heard = run.message.payload.get(AI_CALL) if inbound.spoken else None
    _tag(step.state, given, waiting, heard=str(heard) if heard else None)
    return await _apply(run, step, ctx)


# --- What the worker did with a model's values (AI call log, ai.calls) ------------------------

_DRAFT = ("asking", "confirming_summary")


def _given(given: list[tuple[str, set[str]]], mark: object, keys: Iterable[str]) -> None:
    """The values for `keys` came from the call made since `mark` (the last call before it)."""
    call = ai_calls.last_call()
    if call is not None and call != mark:
        given.append((str(call), set(keys)))


def _entries(state: ConversationState) -> list[tuple[str, dict[str, Any]]]:
    """Every value waiting for the worker's "Ya", with its field key."""
    found: list[tuple[str, dict[str, Any]]] = []
    if state.pending and isinstance(state.pending.get("field"), str):
        found.append((state.pending["field"], state.pending))
    for entry in (state.batch or {}).get("values", []):
        if isinstance(entry, dict) and isinstance(entry.get("key"), str):
            found.append((entry["key"], entry))
    for key, entry in state.ai_suggested.items():
        if isinstance(entry, dict):
            found.append((key, entry))
    return found


@dataclass(frozen=True)
class _Waiting:
    """Before the message: the tagged values waiting for "Ya" ((call, field) → value), the
    fields with any value waiting, and the answers so far."""

    tagged: dict[tuple[str, str], Any]
    keys: frozenset[str]
    answers: dict[str, Any]


def _waiting(state: ConversationState) -> _Waiting:
    entries = _entries(state)
    tagged = {
        (str(call), key): entry.get("value")
        for key, entry in entries
        for call in entry.get(_CALLS) or []
    }
    return _Waiting(tagged, frozenset(key for key, _ in entries), dict(state.answers))


def _tag(
    state: ConversationState,
    given: list[tuple[str, set[str]]],
    before: _Waiting,
    *,
    heard: str | None,
) -> None:
    """Mark the values now waiting for "Ya" with the calls that gave them: a reading's fields,
    and every value new since the message when it was a transcribed voice note."""
    for key, entry in _entries(state):
        tags = {str(c) for c in entry.get(_CALLS) or []}
        tags.update(call for call, keys in given if key in keys)
        if heard is not None and key not in before.keys:
            tags.add(heard)
        if tags:
            entry[_CALLS] = sorted(tags)


def _ai_outcomes(
    before: _Waiting, after: ConversationState
) -> dict[uuid.UUID, dict[str, ai_calls.Outcome]]:
    """For each tagged value no longer waiting: kept (saved as given), changed (the field saved
    with another value), rejected (the field still open), or dropped (the draft was reset,
    finished or left without it)."""
    still = {(call, key) for key, e in _entries(after) for call in e.get(_CALLS) or []}
    reset = bool(before.answers) and not set(before.answers) <= set(after.answers)
    decided: dict[uuid.UUID, dict[str, ai_calls.Outcome]] = {}
    for (call, key), value in before.tagged.items():
        if (call, key) in still:
            continue
        if key in after.answers and not reset:
            outcome: ai_calls.Outcome = "kept" if after.answers[key] == value else "changed"
        elif reset or after.status not in _DRAFT:
            outcome = "dropped"
        else:
            outcome = "rejected"
        decided.setdefault(uuid.UUID(call), {})[key] = outcome
    return decided


async def _checked(
    run: _Run,
    ctx: EngineContext,
    current: ConversationState,
    inbound: Inbound,
    step: Step,
    field_key: str,
) -> Step:
    """A free-text reply read against its question by a language model: an answer stays saved
    (`step`); "bentar saya tanya dulu", a question or chatter is run again as not an answer.
    Any failure keeps the answer."""
    checker = answers.get_reply_checker()
    f = ctx.definition.field(field_key) if ctx.definition is not None else None
    if checker is None or f is None or not inbound.text:
        return step
    await _show_typing(run.db)
    brief = await _form_brief(run, ctx, current)
    kind = await checker.reply_kind(f, inbound.text, topic=ctx.topic_label, context=brief)
    if kind is None or kind == "answer":
        return step
    judged = replace(inbound, ai_kind=kind)
    redone = machine.handle(current, judged, ctx)
    if redone.off_script:
        reply = await _ai_explain(ctx, redone.off_script, inbound.text, run.agent.name)
        if reply is not None:
            redone = machine.handle(current, replace(judged, ai_reply=reply), ctx)
    return redone


# Answers worth showing a language model as context: what was said, not places or files.
_BRIEF_VALUES = (str, int, float)


async def _form_brief(run: _Run, ctx: EngineContext, state: ConversationState) -> str:
    """What the form is for, so a language model judges a reply in its light: the sector and
    commodities picked in the wizard, the form's description, every question in it, and the
    answers given so far in this report."""
    lines: list[str] = []
    form = await run.db.get(Form, run.assignment.form_id)
    wizard = form.settings if form is not None and isinstance(form.settings, dict) else {}
    code = wizard.get("sector_code")
    sector = await forms_repository.get_template_sector_by_code(run.db, code) if code else None
    if sector is not None:
        lines.append(f"Sector: {sector.name}")
    commodities = [str(c) for c in wizard.get("commodities") or []][:15]
    if commodities:
        lines.append("Commodities: " + ", ".join(commodities))
    if form is not None and form.description:
        lines.append(f"Form purpose: {' '.join(form.description.split())[:500]}")
    if ctx.definition is not None:
        fields = ctx.definition.fields
        lines.append("Questions in this form: " + "; ".join(f.label for f in fields)[:800])
        given = [
            f"{f.label}: {str(state.answers[f.key])[:60]}"
            for f in fields
            if isinstance(state.answers.get(f.key), _BRIEF_VALUES)
        ]
        if given:
            lines.append("Answers so far: " + "; ".join(given)[:800])
    return "\n".join(lines)


async def _show_typing(db: AsyncSession) -> None:
    """Show "typing…" in the chat while a language model reads the message: that takes seconds,
    and a silent bot looks stuck. The service leaves how in `db.info[TYPING]`; without it (the
    wizard's test chat, tests) nothing is shown."""
    show = db.info.get(TYPING)
    if show is not None:
        await show()


async def _ai_reading(ctx: EngineContext, field_key: str, said: str) -> str | None:
    """A language model's reading of an answer the parsers could not read (roadmap 12.7);
    None when it is off or could not read it either. The engine asks the worker to confirm."""
    reader = answers.get_answer_reader()
    f = ctx.definition.field(field_key) if ctx.definition is not None else None
    if reader is None or f is None:
        return None
    return await reader.read(f, said, today=ctx.today)


async def _ai_explain(ctx: EngineContext, field_key: str, said: str, name: str) -> str | None:
    """A language model's short answer to a question the worker asked about the open question;
    None when it is off or had no answer from the form (the engine's fixed line stays)."""
    explainer = answers.get_explainer()
    f = ctx.definition.field(field_key) if ctx.definition is not None else None
    if explainer is None or f is None:
        return None
    return await explainer.explain(f, said, topic=ctx.topic_label, agent_name=name)


async def _ai_sentence(
    ctx: EngineContext, keys: tuple[str, ...], said: str, asked: str | None = None
) -> dict[str, str]:
    """A language model's reading of one message for the fields the rules missed: a Voice Lab
    sentence (roadmap 12.7), or a chat message answering several questions (`asked` is the open
    one). Empty when it is off or read nothing. The engine has each value confirmed."""
    reader = answers.get_sentence_reader()
    if reader is None or ctx.definition is None:
        return {}
    if asked is None:
        return await reader.read_sentence(ctx.definition, keys, said, today=ctx.today)
    return await reader.read_sentence(ctx.definition, keys, said, today=ctx.today, asked=asked)


async def _ai_photo(ctx: EngineContext, ref: str, keys: tuple[str, ...]) -> dict[str, str] | None:
    """ "Baca struk dan foto": a language model reads the stored photo for the answers not given
    yet. None when it is off, the photo is not stored (only a Telegram reference) or not an
    image, or reading failed; the engine then asks as usual."""
    reader = answers.get_photo_reader()
    if reader is None or ctx.definition is None or ref.startswith("telegram:"):
        return None
    try:
        image = await get_storage().get(ref)
    except Exception:  # a missing or unreadable file: nothing to read
        logger.warning("photo %s not readable for its values", ref, exc_info=True)
        return None
    content_type = vision.image_type(image)
    if content_type is None:
        return None
    field = next(
        (f for f in ctx.definition.fields if f.read_values and f.type in ("photo", "document")),
        None,
    )
    context = f"Form: {ctx.topic_label}" + (
        f"\nPhoto question: {field.question}" if field is not None else ""
    )
    return await reader.read_photo(
        ctx.definition, keys, image, content_type, context=context, today=ctx.today
    )


async def _prepare_definition(run: _Run, state: ConversationState) -> Outbound | None:
    """The form version this conversation runs on. A draft keeps the version it started with
    even after a new one is published; a new report takes the current version."""
    conversation = run.conversation
    keep = state.status in _DRAFT and conversation.form_version_id is not None
    form = await forms.get_form(run.db, conversation.workspace_id, conversation.form_id)
    run.voice_mode = (form.settings or {}).get("input_mode") == "voice"
    if not keep:
        if form.status not in ("pilot", "active") or form.current_version_id is None:
            return Outbound(copy.topic_closed(_label(run, run.assignment)[1]))
        conversation.form_version_id = form.current_version_id
    assert conversation.form_version_id is not None
    try:
        version = await forms.get_version_definition(
            run.db, conversation.workspace_id, conversation.form_version_id
        )
    except FormVersionNotFound:
        return Outbound(copy.topic_closed(_label(run, run.assignment)[1]))
    run.definition = version.definition
    return None


async def _context(run: _Run) -> EngineContext:
    tz = ZoneInfo(await repository.get_timezone_name(run.db, run.conversation.workspace_id))
    run.agent = await agent_settings.get_settings(run.db, run.conversation.workspace_id)
    form = _label(run, run.assignment)[1]
    titles = _titles(run.topics)
    return EngineContext(
        salutation=copy.address(run.worker.name),
        today=dt.datetime.now(tz).date(),
        topics=[Topic(str(a.form_id), titles[a.id]) for a, _, _ in run.topics],
        definition=run.definition,
        topic_label=titles.get(run.assignment.id, form),
        units=await reference_data.unit_aliases(run.db, run.conversation.workspace_id),
        voice_mode=run.voice_mode,
        multi_answers=run.agent.multi_answers,
        agent=agent_settings.voice_of(run.agent),
        last_answers=await reports.last_answers(
            run.db, run.conversation.workspace_id, run.worker.id, run.assignment.form_id
        ),
    )


async def _apply(run: _Run, step: Step, ctx: EngineContext) -> list[Outbound]:
    replies = list(step.replies)
    _save(run.conversation, step.state)
    for effect in step.effects:
        if isinstance(effect, SubmitReport):
            replies.append(await _submit(run, effect, ctx))
        elif isinstance(effect, SelectTopic):
            replies.extend(await _switch(run, effect.topic_id))
        elif isinstance(effect, NeedsHelp):
            escalation.needs_help(run.db, run.conversation)
            await audit.record(
                run.db,
                workspace_id=run.conversation.workspace_id,
                actor_user_id=None,
                action="conversation.needs_help",
                target=str(run.conversation.id),
                details={"reason": effect.reason, "field": effect.field},
            )
            field = run.definition.field(effect.field) if run.definition and effect.field else None
            await _event(
                run,
                "needs_help",
                "needs_help",
                reason=effect.reason,
                field=effect.field,
                field_label=field.label if field else None,
            )
        elif isinstance(effect, AskedAgain):
            field = run.definition.field(effect.field) if run.definition else None
            await _event(
                run,
                "clarification_asked",
                "done",
                field=effect.field,
                field_label=field.label if field else None,
                attempt=effect.attempt,
            )
        elif isinstance(effect, ReadTogether):
            await _event(
                run,
                "answers_read_together",
                "done",
                fields=",".join(effect.fields),
                count=len(effect.fields),
                fixed=effect.fixed,
            )
        elif isinstance(effect, ClaimCode):
            # A bare code outside a question: joining decides (join, switch or add a topic).
            current = await workers.active_assignment(run.db, run.chat.channel_id, run.chat.chat_id)
            claimed = await joining.claim(run.db, run.chat, run.message, effect.code, current)
            back_to = run.db.info.pop(joining.BACK_TO_TOPIC, None)
            if claimed is None and back_to is not None:
                claimed = await _switch(run, back_to, note=True)  # a topic this chat already has
            replies.extend(claimed or [])
    return replies


async def _submit(run: _Run, effect: SubmitReport, ctx: EngineContext) -> Outbound:
    conversation = run.conversation
    assert run.definition is not None and conversation.form_version_id is not None
    files = [
        ref
        for value in effect.answers.values()
        if isinstance(value, list)
        for ref in value
        if isinstance(ref, str)
    ]
    report = await reports.create_report(
        run.db,
        workspace_id=conversation.workspace_id,
        form_id=conversation.form_id,
        form_version_id=conversation.form_version_id,
        definition=run.definition,
        extension_worker_id=run.worker.id,
        conversation_id=conversation.id,
        answers=effect.answers,
        needs_review=effect.needs_review,
        review_reasons=effect.review_reasons,
        voice=effect.voice,
        files=await repository.media_details(run.db, conversation.id, files),
    )
    logger.info("report %s created", report.id)
    rules = await agent_rules.get_rules(run.db, conversation.workspace_id)
    for rule in agent_rules.condition_rules(rules, report.condition):
        await escalation.alert(
            run.db, conversation, rule, trigger="condition", code=report.code,
            condition=report.condition, report_id=str(report.id),
        )  # fmt: skip
    await _event(
        run,
        "report_received",
        # The report's own state: a reused photo sends it to review too (reports.duplicates).
        "needs_review" if report.needs_review else "done",
        report_id=str(report.id),
        code=report.code,
    )
    # Jobs for the new report start once the chat's transaction commits (`process_chat`).
    run.db.info.setdefault(NEW_REPORTS, []).append((conversation.workspace_id, report.id))
    return machine.report_saved(report.code, ctx)


async def _event(run: _Run, type: str, status: str, **details: str | int | None) -> None:
    """One line in the organization's Aktivitas Agent log (roadmap 6.2)."""
    channel = await run.db.get(Channel, run.chat.channel_id)
    await activity.record(
        run.db,
        workspace_id=run.conversation.workspace_id,
        type=type,
        status=status,
        channel=channel.type if channel else None,
        extension_worker_id=run.worker.id,
        conversation_id=run.conversation.id,
        details={"form_name": _label(run, run.assignment)[1], **details},
    )


def _save(conversation: Conversation, state: ConversationState) -> None:
    conversation.state = state.to_json()
    conversation.status = state.status
    conversation.step = state.step
    conversation.failed_attempts = state.failed_attempts
