"""Pengaturan agent: read and save an organization's agent settings, and run a test chat.

Settings live in `workspaces.settings["agent"]`, so the shared bot reads them per message and a
change applies to the next message, without a restart. Missing keys fall back to the defaults,
which reproduce the bot's original wording.

The test chat is stateless: the dashboard sends the whole chat each time and it is replayed
through the same engine the bot uses, with the settings being tried. Nothing is stored: no
conversation, no report, no worker.
"""

import datetime as dt
import uuid
from dataclasses import replace
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings as app_settings
from app.core.errors import AppError
from app.core.time import now_utc
from app.modules.agent.schemas import (
    AgentPreviewOut,
    AgentSettings,
    AgentSettingsOut,
    AgentTestIn,
    AgentTestOut,
    ChatButtonOut,
    ChatInput,
    ChatReplyOut,
    ChatTurnOut,
    FormTestIn,
    FormTestOut,
    TestAnswerOut,
)
from app.modules.ai import answers, openai_client
from app.modules.ai import calls as ai_calls
from app.modules.audit import service as audit
from app.modules.conversations.engine import copy, machine
from app.modules.conversations.engine.types import (
    AgentVoice,
    ClaimCode,
    ConversationState,
    EngineContext,
    Inbound,
    Location,
    Media,
    NeedsHelp,
    Outbound,
    SelectTopic,
    Step,
    SubmitReport,
    Topic,
)
from app.modules.forms import service as forms
from app.modules.forms.models import Form
from app.modules.forms.schemas import FormDefinition
from app.modules.reference_data import service as reference_data
from app.modules.workspaces import repository as workspaces_repo
from app.modules.workspaces.service import ActiveMember

SETTINGS_KEY = "agent"
# Who the preview and the test chat talk to.
SAMPLE_SALUTATION = "Kak Budi"
SAMPLE_TOPIC = "Survei Kondisi Tanaman"
TEST_REPORT_CODE = "UJI-0001"
# Audit action of a finished wizard test chat; the setup checklist reads it (roadmap 4.5).
TEST_RUN_ACTION = "form.test_run"


class FormNotTestable(AppError):
    status_code = 409
    code = "form_not_testable"
    message = "Struktur data ini belum punya versi terbit. Terbitkan dulu, lalu uji."


# --- Settings -----------------------------------------------------------------------------------


async def get_settings(db: AsyncSession, workspace_id: uuid.UUID) -> AgentSettings:
    """The organization's settings, defaults for anything never saved (or saved by an older
    version and no longer valid)."""
    stored = (await workspaces_repo.get_settings(db, workspace_id)).get(SETTINGS_KEY) or {}
    known = {k: v for k, v in stored.items() if k in AgentSettings.model_fields}
    try:
        return AgentSettings.model_validate(known)
    except ValueError:
        return AgentSettings()


def voice_of(agent: AgentSettings) -> AgentVoice:
    return AgentVoice(name=agent.name, style=agent.style, greeting=agent.greeting)


async def get_settings_out(db: AsyncSession, workspace_id: uuid.UUID) -> AgentSettingsOut:
    stored = (await workspaces_repo.get_settings(db, workspace_id)).get(SETTINGS_KEY) or {}
    current = await get_settings(db, workspace_id)
    updated = stored.get("updated_at")
    return AgentSettingsOut(
        **current.model_dump(),
        updated_at=dt.datetime.fromisoformat(updated) if isinstance(updated, str) else None,
        ai_available=app_settings.llm_provider == "openai"
        and openai_client.get_client() is not None,
        voice_available=app_settings.stt_provider == "openai"
        and openai_client.get_stt_client() is not None,
    )


async def update_settings(
    db: AsyncSession, member: ActiveMember, data: AgentSettings
) -> AgentSettingsOut:
    """Save the settings (admin; the router checks the role). Applies to the next message."""
    workspace_id = member.workspace_id
    before = await get_settings(db, workspace_id)
    changed = sorted(k for k, v in data.model_dump().items() if getattr(before, k) != v)
    if changed:
        prefs = await workspaces_repo.get_settings(db, workspace_id)
        prefs[SETTINGS_KEY] = {
            **data.model_dump(),
            "updated_at": now_utc().isoformat(),
            "updated_by": str(member.member.user_id),
        }
        await workspaces_repo.update_workspace(db, member.workspace, {"settings": prefs})
        await audit.record(
            db,
            workspace_id=workspace_id,
            actor_user_id=member.member.user_id,
            action="agent.settings_updated",
            target=f"workspace:{workspace_id}",
            details={"fields": changed},
        )
        await db.commit()
        await db.refresh(member.workspace)
    return await get_settings_out(db, workspace_id)


def preview(data: AgentSettings, topic: str | None = None) -> AgentPreviewOut:
    """The three lines the settings change, as a worker would read them. `topic` is the report's
    title as the bot shows it (the form wizard passes the structure being edited)."""
    voice = voice_of(data)
    topic = topic or SAMPLE_TOPIC
    first = "1/5 Di mana lahan yang dikunjungi hari ini?"
    return AgentPreviewOut(
        after_join=copy.after_keep(voice.name, voice.style, voice.greeting),
        report_start=copy.greet(SAMPLE_SALUTATION, topic, first, voice.style),
        report_opening=copy.greet(SAMPLE_SALUTATION, topic, "", voice.style).rstrip(),
        report_saved=copy.report_saved("LP-2611-0148", SAMPLE_SALUTATION, voice.style),
    )


# --- Test chat ----------------------------------------------------------------------------------


async def run_test(db: AsyncSession, workspace_id: uuid.UUID, data: AgentTestIn) -> AgentTestOut:
    """Replay the admin's test chat through the bot's engine with the settings being tried."""
    form = await forms.get_form(db, workspace_id, data.form_id)
    if form.current_version_id is None:
        raise FormNotTestable()
    version = await forms.get_version_definition(db, workspace_id, form.current_version_id)
    turns, state, _ = await _replay(
        db, workspace_id, form, version.definition, data.settings, data.messages
    )
    return AgentTestOut(form_name=form.name, turns=turns, status=_status(state))


async def run_form_test(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    actor_id: uuid.UUID,
    form_id: uuid.UUID,
    data: FormTestIn,
) -> FormTestOut:
    """The wizard's Uji step (roadmap 3.12): the same engine as the bot, on the structure's draft
    (or its published version when there is no draft), with the workspace's saved agent settings.
    Nothing is stored or sent; a test that ends in a saved report is noted in the audit log, which
    ticks "Uji coba chat" on the setup checklist."""
    form = await forms.get_form(db, workspace_id, form_id)
    definition, version_id = await forms.get_testable_definition(db, workspace_id, form)
    settings = await get_settings(db, workspace_id)
    turns, state, submitted_at = await _replay(
        db, workspace_id, form, definition, settings, data.messages
    )
    # Noted once per finished test: when the last message is the one that saved the report.
    if submitted_at is not None and submitted_at == len(data.messages) - 1:
        await audit.record(
            db,
            workspace_id=workspace_id,
            actor_user_id=actor_id,
            action=TEST_RUN_ACTION,
            target=f"form:{form.id}",
            details={"version_id": str(version_id), "messages": len(data.messages)},
        )
        await db.commit()
    return FormTestOut(
        form_name=form.name,
        turns=turns,
        status=_status(state),
        answers=_answers(definition, state),
    )


def _inbound(sent: ChatInput) -> Inbound:
    location = Location(sent.location.lat, sent.location.lng) if sent.location else None
    if sent.photo:
        media = Media(kind="photo", ref="test://photo")
    elif sent.voice:
        media = Media(kind="voice", ref="test://voice")
    else:
        media = None
    return Inbound(
        text=sent.text,
        button=sent.button,
        location=location,
        media=media,
        spoken=bool(sent.voice),
    )


async def _replay(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    form: Form,
    definition: FormDefinition,
    agent: AgentSettings,
    messages: list[ChatInput],
) -> tuple[list[ChatTurnOut], ConversationState, int | None]:
    """Turns, the final state, and the index of the message that saved the report (if any).
    The models it calls are paid for like the chat's: saved in the AI call log as "test"."""
    with ai_calls.scope(db, workspace_id, "test") as made:
        replayed = await _turns(db, workspace_id, form, definition, agent, messages)
    if made.made:
        await db.commit()
    return replayed


async def _turns(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    form: Form,
    definition: FormDefinition,
    agent: AgentSettings,
    messages: list[ChatInput],
) -> tuple[list[ChatTurnOut], ConversationState, int | None]:
    tz = ZoneInfo(await workspaces_repo.get_timezone(db, workspace_id) or "Asia/Jakarta")
    voice_mode = (form.settings or {}).get("input_mode") == "voice"
    ctx = EngineContext(
        salutation=SAMPLE_SALUTATION,
        today=dt.datetime.now(tz).date(),
        topics=[Topic(str(form.id), form.name)],
        definition=definition,
        topic_label=form.name,
        units=await reference_data.unit_aliases(db, workspace_id),
        voice_mode=voice_mode,
        multi_answers=agent.multi_answers,
        agent=voice_of(agent),
    )
    reader = answers.get_answer_reader() if agent.read_free_answers else None
    sentence = answers.get_sentence_reader() if agent.read_free_answers else None

    greeting = copy.after_keep(agent.name, agent.style, agent.greeting, voice_mode)
    turns = [ChatTurnOut(message=None, replies=[_reply(Outbound(greeting))], events=[])]
    state = ConversationState(status="idle", topic_id=str(form.id))
    submitted_at = None
    for index, sent in enumerate(messages):
        inbound = _inbound(sent)
        step = machine.handle(state, inbound, ctx)
        events: list[str] = []
        used = None
        many: dict[str, str] | None = None
        if step.unread_many and sent.text:
            if sent.ai_values is not None:
                many = dict(sent.ai_values)
            elif sentence is not None:
                many = await sentence.read_sentence(
                    definition, step.unread_many, sent.text, today=ctx.today, asked=state.step
                )
            if many:
                inbound = replace(inbound, ai_values=many)
                step = machine.handle(state, inbound, ctx)
                events.append(
                    f"Pesan dibaca AI untuk {len(many)} isian sekaligus, lalu dikonfirmasi."
                )
        if step.unread is not None and sent.text and definition.field(step.unread):
            if sent.ai_text:
                used = sent.ai_text
            elif reader is not None:
                field = definition.field(step.unread)
                assert field is not None
                used = await reader.read(field, sent.text, today=ctx.today)
            if used:
                step = machine.handle(state, replace(inbound, ai_text=used), ctx)
                events.append(f"Jawaban tidak baku dibaca AI sebagai “{used}”, lalu dikonfirmasi.")
            elif agent.read_free_answers and reader is None:
                events.append(
                    "AI pembaca jawaban belum aktif di server, jadi agent bertanya ulang."
                )
        if any(isinstance(e, SubmitReport) for e in step.effects):
            submitted_at = index
        replies, more_events, state = _apply(step, ctx)
        turns.append(
            ChatTurnOut(
                message=index,
                replies=[_reply(r) for r in replies],
                events=events + more_events,
                ai_text=used,
                ai_values=many,
            )
        )
    return turns, state, submitted_at


def _status(state: ConversationState):  # noqa: ANN202
    return state.status if state.status in _STATUSES else "other"


def _answers(definition: FormDefinition, state: ConversationState) -> list[TestAnswerOut]:
    """What the engine has kept so far, in the structure's order, as the admin reads it."""
    return [
        TestAnswerOut(key=f.key, label=f.label, value=machine.display(f, state.answers[f.key]))
        for f in definition.fields
        if state.answers.get(f.key) not in (None, "", [])
    ]


_STATUSES = ("idle", "asking", "confirming_summary", "submitted", "needs_help")


def _apply(step: Step, ctx: EngineContext) -> tuple[list[Outbound], list[str], ConversationState]:
    """The engine's effects, simulated: nothing is joined, stored or handed over."""
    replies = list(step.replies)
    events: list[str] = []
    state = step.state
    for effect in step.effects:
        if isinstance(effect, SubmitReport):
            replies.append(machine.report_saved(TEST_REPORT_CODE, ctx))
            events.append("Mode uji: laporan tidak disimpan.")
        elif isinstance(effect, SelectTopic):
            begun = machine.start(state, ctx)
            replies.extend(begun.replies)
            state = begun.state
        elif isinstance(effect, NeedsHelp):
            events.append("Percakapan akan diteruskan ke petugas (mode uji: tidak diteruskan).")
        elif isinstance(effect, ClaimCode):
            replies.append(Outbound("Mode uji tidak memproses kode gabung."))
    return replies, events, state


def _reply(reply: Outbound) -> ChatReplyOut:
    return ChatReplyOut(
        text=reply.text,
        buttons=[ChatButtonOut(label=b.label, value=b.value) for b in reply.buttons],
    )
