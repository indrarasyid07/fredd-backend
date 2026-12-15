"""Joining by code on the shared bot (roadmap 3.6, join-codes.md).

A code always adds its topic and makes it the chat's active one; nothing the chat already has is
dropped. The chat's first topic, and the first topic of each organization, ask "Ya, betul /
Bukan" with the data consent sentence; those buttons name their topic, so they work whenever they
are tapped. The code (or QR) of a topic the chat already has switches back to it like `topik`,
keeping its unfinished report. Wrong codes are rate limited per chat identity: after five in an
hour the bot stays silent for that chat.
"""

import json
import re
import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis import redis
from app.core.time import now_utc
from app.modules.agent import service as agent_settings
from app.modules.audit import service as audit
from app.modules.conversations import repository
from app.modules.conversations.engine import copy
from app.modules.conversations.engine.machine import extract_join_code
from app.modules.conversations.engine.parsers import normalize
from app.modules.conversations.engine.types import Button, ConversationState, Outbound
from app.modules.conversations.models import Conversation, Message
from app.modules.events import service as events
from app.modules.extension_workers import repository as workers_repository
from app.modules.extension_workers import service as workers
from app.modules.extension_workers.models import ExtensionWorker, FormAssignment
from app.modules.extension_workers.service import TelegramIdentity
from app.modules.forms import service as forms
from app.modules.join_codes import service as join_codes
from app.modules.join_codes.constants import CLAIMABLE_FORM_STATUSES
from app.modules.join_codes.service import Claimable
from app.modules.workspaces import service as workspaces

MAX_WRONG_CODES = 5
WRONG_CODES_WINDOW = 3600
PENDING_CHOICE_SECONDS = 86400
# After "berhenti", "mulai" brings the chat's topics back without a code for this long.
COMEBACK_SECONDS = 30 * 86400
_COMEBACK_WORDS = {"mulai", "/mulai", "/start", "start", "lapor", "laporan baru", "lanjut"}

KEEP, CHANGE = "join:keep", "join:change"
SWITCH, ADD, CANCEL = "join:switch", "join:add", "join:cancel"
# Session `info` key: the form id of a topic this chat already has whose code was just sent. The
# report flow switches to it (as `topik` does) instead of joining again, which would wipe its
# unfinished report and take another use of the code.
BACK_TO_TOPIC = "joining.back_to_topic"


@dataclass(frozen=True)
class Chat:
    channel_id: uuid.UUID
    chat_id: str

    @property
    def key(self) -> str:
        return f"{self.channel_id}:{self.chat_id}"


def identity(message: Message) -> TelegramIdentity:
    p = message.payload
    return TelegramIdentity(
        user_id=str(p.get("user_id") or message.chat_id),
        username=p.get("username"),
        name=p.get("name"),
    )


def _looks_like_code(text: str) -> bool:
    """Inside a topic, eight bare letters may be an answer; a code needs its usual shape."""
    t = normalize(text)
    return bool(re.search(r"[\s-]", t)) or t.startswith(("/start", "gabung", "kode"))


async def _wrong_codes(chat: Chat) -> int:
    return int(await redis.get(f"join-wrong:{chat.key}") or 0)


async def _count_wrong_code(chat: Chat) -> int:
    key = f"join-wrong:{chat.key}"
    count = int(await redis.incr(key))
    if count == 1:
        await redis.expire(key, WRONG_CODES_WINDOW)
    return count


async def is_silenced(chat: Chat) -> bool:
    return await _wrong_codes(chat) >= MAX_WRONG_CODES


# --- Entry point --------------------------------------------------------------------------------


async def route(db: AsyncSession, chat: Chat, message: Message) -> list[Outbound] | None:
    """Replies when the message is about joining; None when it is not (the report flow's)."""
    if message.kind == "button" and (message.body or "").startswith("join:"):
        return await _button(db, chat, message, message.body or "")
    text = message.body if message.kind == "text" else None
    code = extract_join_code(text)
    current = await workers.active_assignment(db, chat.channel_id, chat.chat_id)
    if code and text and (current is None or _looks_like_code(text)):
        if await is_silenced(chat):
            return []
        return await claim(db, chat, message, code, current)
    if current is not None:
        return None
    # A chat with no topic: never creates anything in any organization.
    if await is_silenced(chat):
        return []
    if message.payload.get("edited"):
        return [Outbound(copy.EDITED)]
    if normalize(text or "") in _COMEBACK_WORDS and await _come_back(db, chat):
        return None  # the topics are back: the report flow answers "mulai"
    pending = await workers.pending_worker(db, identity(message).user_id)
    if pending is not None:
        return [
            Outbound(copy.waiting_approval(await workspaces.get_name(db, pending.workspace_id)))
        ]
    return [Outbound(copy.JOIN_FIRST)]


async def remember_opt_out(
    chat: Chat, assignment_ids: list[uuid.UUID], active_id: uuid.UUID | None
) -> None:
    """ "berhenti" ended these topics: keep them for `COMEBACK_SECONDS`, so that the worker who
    changes their mind only types "mulai" instead of asking the admin for the code again."""
    if not assignment_ids:
        return
    record = {"ids": [str(i) for i in assignment_ids], "active": str(active_id or "")}
    await redis.set(f"opted-out:{chat.key}", json.dumps(record), ex=COMEBACK_SECONDS)


async def _come_back(db: AsyncSession, chat: Chat) -> bool:
    """The worker opted out of this chat and now wants to report again: the topics they left
    themselves come back, unless the admin blocked them since or the topic is no longer open.
    True when at least one did (the previously active one is active again, if it came back)."""
    raw = await redis.getdel(f"opted-out:{chat.key}")
    if raw is None:
        return False
    record = json.loads(raw)
    back: list[FormAssignment] = []
    for assignment_id in record.get("ids", []):
        assignment = await workers_repository.get_assignment_by_id(db, uuid.UUID(assignment_id))
        if assignment is None or assignment.status != "left":
            continue
        worker = await db.get(ExtensionWorker, assignment.extension_worker_id)
        if worker is None or worker.status not in ("left", "active", "unreachable"):
            continue  # blocked or waiting for approval: only the admin decides
        form = await forms.get_form(db, assignment.workspace_id, assignment.form_id)
        if form.status not in CLAIMABLE_FORM_STATUSES:
            continue
        assignment.status, assignment.left_at = "active", None
        worker.status = "active"
        await audit.record(
            db,
            workspace_id=assignment.workspace_id,
            actor_user_id=None,
            action="extension_worker.came_back",
            target=str(worker.id),
            details={"form_id": str(assignment.form_id)},
        )
        back.append(assignment)
    if not back:
        return False
    active = next((a for a in back if str(a.id) == record.get("active")), back[0])
    await workers.set_active(db, chat.channel_id, chat.chat_id, active.id)
    await db.flush()
    return True


async def claim(
    db: AsyncSession,
    chat: Chat,
    message: Message,
    code: str,
    current: FormAssignment | None,
) -> list[Outbound] | None:
    """Replies to a join code; None when it is for another topic this chat already has (the
    report flow switches to it, see BACK_TO_TOPIC). A code always adds its topic: nothing the
    chat already has is dropped (leaving a topic is the `topik` menu's job)."""
    found = await join_codes.find_claimable(db, code)
    if found == "unknown":
        count = await _count_wrong_code(chat)
        return [Outbound(copy.CODE_UNKNOWN)] if count <= MAX_WRONG_CODES else []
    if found == "closed":
        return [Outbound(copy.CODE_CLOSED)]
    if found == "not_open":
        return [Outbound(copy.topic_not_open("Topik ini"))]
    assert isinstance(found, Claimable)

    who = identity(message)
    existing = await workers.get_worker(db, found.join_code.workspace_id, who)
    if existing is not None and existing.status == "blocked":
        return [Outbound(copy.CODE_CLOSED)]  # never tell a blocked person why

    if current is not None:
        if current.form_id == found.form_id:
            if existing is not None and existing.confirmed_at is None:
                text = copy.confirm_topic_first(found.organization, found.form_name)
                return [Outbound(text, buttons=confirm_buttons(current.id))]
            return [Outbound(copy.already_joined(found.form_name))]
        topics = await repository.list_chat_topics(db, who.user_id)
        if any(assignment.form_id == found.form_id for assignment, _, _ in topics):
            db.info[BACK_TO_TOPIC] = str(found.form_id)
            return None  # the report flow switches back to it
    return await _add(db, chat, found, who, first=current is None)


async def _add(
    db: AsyncSession, chat: Chat, found: Claimable, who: TelegramIdentity, *, first: bool
) -> list[Outbound]:
    """Join the code's topic and make it the chat's active one. The worker taps once per
    organization (data consent, UU PDP) and on the chat's very first topic (a wrong code is
    undone right there); another topic of an organization they already agreed to needs no tap."""
    joined = await _join(db, chat, found, who, confirm=first)
    if joined is None:
        return [Outbound(copy.CODE_CLOSED)]
    if joined.pending_approval:
        return [Outbound(copy.waiting_approval(found.organization))]
    if first or joined.worker.confirmed_at is None:
        text = copy.joined(
            copy.address(who.name) or None,
            found.organization,
            found.form_name,
            settings.privacy_policy_url,
        )
        return [Outbound(text, buttons=confirm_buttons(joined.assignment.id))]
    return [Outbound(copy.topic_added(found.form_name))]


async def _join(
    db: AsyncSession, chat: Chat, found: Claimable, who: TelegramIdentity, *, confirm: bool
) -> workers.Joined | None:
    now = now_utc()
    if not await join_codes.take_use(db, found.join_code.id, now):
        return None  # filled up or closed a moment ago
    joined = await workers.join(
        db,
        workspace_id=found.join_code.workspace_id,
        form_id=found.form_id,
        join_code_id=found.join_code.id,
        manual_approval=found.join_code.approval_mode == "manual",
        identity=who,
        now=now,
    )
    conversation = await repository.get_conversation(db, joined.worker.id, found.form_id)
    if conversation is None:
        conversation = Conversation(
            workspace_id=found.join_code.workspace_id,
            extension_worker_id=joined.worker.id,
            form_id=found.form_id,
            channel_id=chat.channel_id,
            chat_id=chat.chat_id,
        )
        db.add(conversation)
    status = "joining" if confirm else "idle"
    conversation.channel_id, conversation.chat_id = chat.channel_id, chat.chat_id
    conversation.status = status
    conversation.state = ConversationState(status=status, topic_id=str(found.form_id)).to_json()
    conversation.last_inbound_at = now
    if not joined.pending_approval:
        await workers.set_active(db, chat.channel_id, chat.chat_id, joined.assignment.id)
    await db.flush()
    return joined


# --- Buttons ------------------------------------------------------------------------------------


def confirm_buttons(assignment_id: uuid.UUID) -> tuple[Button, Button]:
    """Ya, betul / Bukan for one topic. The button names its topic, so it means the same
    thing whenever it is tapped, whatever the chat did in between."""
    return (
        Button(copy.KEEP, f"{KEEP}:{assignment_id}"),
        Button(copy.NOT_MINE, f"{CHANGE}:{assignment_id}"),
    )


async def _button(db: AsyncSession, chat: Chat, message: Message, value: str) -> list[Outbound]:
    action, _, ref = value.partition(":")[2].partition(":")
    if action in ("keep", "change"):
        return await _confirm(db, chat, message, action == "keep", _uuid(ref))
    # Pindah / Tambah / Batal: buttons from before a code always added its topic.
    choice = await redis.getdel(f"join-choice:{chat.key}")
    if value == CANCEL:
        return [Outbound(copy.CANCELLED)]
    if choice is None:
        return [Outbound(copy.CHOICE_EXPIRED)]
    found = await join_codes.find_claimable(db, json.loads(choice)["code"])
    if not isinstance(found, Claimable):
        return [Outbound(copy.CODE_CLOSED)]
    current = await workers.active_assignment(db, chat.channel_id, chat.chat_id)
    replies = await _add(db, chat, found, identity(message), first=False)
    if value == SWITCH and current is not None and current.form_id != found.form_id:
        await workers.leave(db, current, now_utc())
    return replies


def _uuid(text: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(text)
    except ValueError:
        return None


async def _confirm(
    db: AsyncSession, chat: Chat, message: Message, keep: bool, assignment_id: uuid.UUID | None
) -> list[Outbound]:
    """Ya, betul / Bukan on the topic the button names (the chat's active topic for
    buttons sent before they named one). Works for as long as the topic waits for its answer."""
    assignment = (
        await workers_repository.get_assignment_by_id(db, assignment_id)
        if assignment_id is not None
        else await workers.active_assignment(db, chat.channel_id, chat.chat_id)
    )
    if assignment is None or assignment.status != "active":
        return [Outbound(copy.CHOICE_EXPIRED)]
    worker = await workers.get_by_id(db, assignment.extension_worker_id)
    if worker is None or worker.telegram_user_id != identity(message).user_id:
        return [Outbound(copy.CHOICE_EXPIRED)]
    conversation = await repository.get_conversation(db, worker.id, assignment.form_id)
    joining = conversation is not None and conversation.status == "joining"
    if worker.confirmed_at is not None and not joining:
        if not keep:
            return [Outbound(copy.CHOICE_EXPIRED)]  # an old button never drops a topic
        form = await forms.get_form(db, assignment.workspace_id, assignment.form_id)
        await workers.set_active(db, chat.channel_id, chat.chat_id, assignment.id)
        return [Outbound(copy.already_joined(form.name))]
    if conversation is not None and joining:
        conversation.status = "idle"
        conversation.state = ConversationState(
            status="idle", topic_id=str(assignment.form_id)
        ).to_json()
    if keep:
        _mark_confirmed(db, worker, assignment)
        await workers.set_active(db, chat.channel_id, chat.chat_id, assignment.id)
        form = await forms.get_form(db, assignment.workspace_id, assignment.form_id)
        voice = (form.settings or {}).get("input_mode") == "voice"
        agent = await agent_settings.get_settings(db, assignment.workspace_id)
        return [Outbound(copy.after_keep(agent.name, agent.style, agent.greeting, voice))]
    return await leave_topic(db, chat, assignment, copy.AFTER_CHANGE)


def _mark_confirmed(db: AsyncSession, worker: ExtensionWorker, assignment: FormAssignment) -> None:
    if worker.confirmed_at is not None:
        return
    worker.confirmed_at = now_utc()
    events.emit(db, assignment.workspace_id, "worker.joined", {
        "worker_id": worker.id, "form_id": assignment.form_id,
    })  # fmt: skip


async def leave_topic(
    db: AsyncSession, chat: Chat, assignment: FormAssignment, last_one: str
) -> list[Outbound]:
    """Drop one topic. The chat carries on with its most recent other topic; `last_one` is the
    reply when none is left."""
    conversation = await repository.get_conversation(
        db, assignment.extension_worker_id, assignment.form_id
    )
    if conversation is not None:
        conversation.status = "idle"
        conversation.state = ConversationState(topic_id=str(assignment.form_id)).to_json()
        conversation.next_reminder_at = None
    await workers.leave(db, assignment, now_utc())
    worker = await workers.get_by_id(db, assignment.extension_worker_id)
    user_id = worker.telegram_user_id if worker is not None else None
    others = await repository.list_chat_topics(db, user_id or chat.chat_id)
    if not others:
        await workers.set_active(db, chat.channel_id, chat.chat_id, None)
        return [Outbound(last_one)]
    current = await workers.active_assignment(db, chat.channel_id, chat.chat_id)
    if current is None:
        current, _, form = others[-1]
        await workers.set_active(db, chat.channel_id, chat.chat_id, current.id)
    else:
        _, _, form = next(t for t in others if t[0].id == current.id)
    return [Outbound(copy.topic_left(form))]
