"""The conversation state machine (conversation-engine.md). Pure: `handle(state, message, ctx)`
returns the next state, the replies and the effects; it never touches the database or a channel.

    idle ─(join code)→ joining ─→ identifying ─(several topics)→ choosing_form
                                       └────────────(one topic)→ asking(step) ⇄ confirm a guess
    asking ─(all answered)→ confirming_summary ─(Kirim)→ submitted
       └─(3 failures)→ offer Lewati / Minta bantuan → needs_help          taken_over: silent

Answers are stored as JSON: numbers as decimal strings, dates as ISO strings, choices as their
value, several choices as a list, a location as {lat, lng, accuracy_m} or {name}, media as a list
of stored references, a skipped optional field as null.
"""

import datetime as dt
import re
from collections.abc import Collection, Mapping
from dataclasses import replace
from decimal import Decimal
from typing import Any

from app.modules.ai.extraction import (
    CONFIDENT,
    LOOSE_TYPES,
    SHORT_TEXT_WORDS,
    LooseExtraction,
    answer_words,
    as_correction,
    example_without_name,
    extract,
    extract_loose,
    read_value,
)
from app.modules.conversations.engine import copy
from app.modules.conversations.engine.parsers import (
    DEFAULT_UNITS,
    Choice,
    is_question,
    is_same_as_before,
    is_thanks,
    is_wait,
    mirrored_emoji,
    normalize,
    parse_choice,
    parse_date,
    parse_greeting,
    parse_multi_choice,
    parse_number,
    parse_yes_no,
    says_thank_you,
    starts_like_a_question,
    strip_emoji,
)
from app.modules.conversations.engine.types import (
    AskedAgain,
    Button,
    ClaimCode,
    ConversationState,
    EngineContext,
    Inbound,
    NeedsHelp,
    Outbound,
    ReadTogether,
    SelectTopic,
    Step,
    SubmitReport,
)
from app.modules.forms import calc
from app.modules.forms.constants import ANSWER_MODES_BY_TYPE, SPOKEN_TYPES
from app.modules.forms.schemas import FieldDefinition, FormDefinition

MAX_FAILURES = 3
# More options than this are typed, not tapped (conversation-engine.md "Pilihan jawaban").
MAX_BUTTONS = 10

_START = {"mulai", "/mulai", "/start", "start", "lapor", "laporan baru", "halo", "hai"}
_RESUME = {"lanjut", "/lanjut", "lanjutkan"}
_RESTART = {"mulai ulang", "/ulang", "ulang dari awal"}
_HELP = {"bantuan", "/bantuan", "minta bantuan", "minta bantuan admin", "tolong", "help", "/help"}
_SKIP = {"lewati", "lewat", "skip", "/lewati"}
_DONE = {"selesai", "sudah", "cukup", "done", "/selesai"}

# A join code, optionally after "gabung"/"kode" or Telegram's "/start" (join-codes.md).
_CODE = re.compile(
    r"^(?:/start\s+|gabung\s+|kode\s+)?([a-hj-km-np-tv-z2-9]{4})[\s-]?([a-hj-km-np-tv-z2-9]{4})$"
)
_MEDIA_TYPES = ("photo", "video", "voice", "document", "signature")
_DRAFT = ("asking", "confirming_summary")
# `step` while waiting for the one sentence of a voice-mode report (Voice Lab, roadmap 12.3).
VOICE_STEP = "__voice__"
_ACCEPTS = {
    "photo": ("photo",),
    "video": ("video",),
    "voice": ("voice",),
    "document": ("photo", "document"),
    "signature": ("photo", "document"),
}


def extract_join_code(text: str | None) -> str | None:
    """ "gabung k7m2-9qxa" → "K7M29QXA"; None when the text is not a code."""
    m = _CODE.match(normalize(text or ""))
    return (m.group(1) + m.group(2)).upper() if m else None


# --- Entry points -------------------------------------------------------------------------------


def handle(state: ConversationState, message: Inbound, ctx: EngineContext) -> Step:
    s = replace(state, answers=dict(state.answers), required_by_rules=list(state.required_by_rules),
                review_reasons=list(state.review_reasons),
                held_media=list(state.held_media),
                ai_suggested=dict(state.ai_suggested))  # fmt: skip
    if s.status == "taken_over":
        return Step(s)  # the admin is answering; keep quiet
    text = normalize(message.text or "")

    code = extract_join_code(message.text)
    # Mid-report, eight bare letters may be an answer (a name); a code there needs its usual
    # form ("K7M2-9QXA") or a prefix. The service decides what claiming means (roadmap 3.6:
    # join, switch topic or add one) and keeps this state when the code is unknown.
    looks_like_code = bool(re.search(r"[\s-]", text)) or text.startswith(
        ("/start", "gabung", "kode")
    )
    if code and (s.status != "asking" or looks_like_code):
        return Step(s, effects=(ClaimCode(code),))
    if s.status == "needs_help":
        return Step(s)  # waiting for an admin
    if not ctx.topics:
        return Step(s, replies=(Outbound(copy.JOIN_FIRST),))
    if text in _HELP or message.button == "help":
        return _needs_help(s, "asked_for_help")

    unheard = message.media is not None and message.media.kind == "voice" and not message.text
    if ctx.voice_mode and unheard and s.status not in ("choosing_form", *_DRAFT):
        # A voice note the speech provider could not read: say so rather than start over.
        return Step(s, replies=(Outbound(copy.VOICE_UNREAD, purpose="clarify"),))
    if (
        ctx.voice_mode
        and ctx.definition is not None
        and s.status not in ("choosing_form", *_DRAFT)
        and _is_sentence(message)
    ):
        # Voice Lab: the first message already carries the results (roadmap 12.3).
        begun = start(s, ctx)
        voiced = _voice(begun.state, message, ctx, ctx.definition, opening=False)
        if voiced is not None:
            return voiced
        if message.ai_values is None:
            # The rules read nothing: a language model may (the service runs it again), else
            # carry on as below.
            return replace(_after_voice(s, message, ctx), unread_voice=_spoken(ctx.definition))
    return _after_voice(s, message, ctx)


def _after_voice(s: ConversationState, message: Inbound, ctx: EngineContext) -> Step:
    """`handle` past the Voice Lab sentence: albums, photos before "mulai", then by status."""
    text = normalize(message.text or "")
    if message.media is not None:
        album = _album(s, message, ctx)
        if album is not None:
            return album
        if s.status not in ("choosing_form", *_DRAFT) and message.media.kind == "photo":
            # A photo before "mulai" starts a report and answers its first photo field.
            s.held_media = [message.media.ref]
            s.held_text = _held_text(message)
            s.media_group, s.media_field = message.media.group, None
            return _begin(s, ctx, message)

    if s.status not in ("choosing_form", *_DRAFT):
        direct = _report_with_values(s, message, ctx)
        if direct is not None:
            return direct
    if s.status == "choosing_form":
        return _choose_topic(s, message, ctx)
    if s.status == "asking" and ctx.definition is not None:
        if text in _RESTART or message.button == "restart":
            return start(s, ctx)
        return _asking(s, message, ctx, ctx.definition)
    if s.status == "confirming_summary" and ctx.definition is not None:
        return _summary_step(s, message, ctx, ctx.definition)
    if s.status == "submitted" and text not in _START:
        # The report is in. A greeting is answered in kind; a thank-you or an "ok" gets one
        # reaction and no sentence. Anything typed is told how to start a new report or see the
        # menu, every time: silence reads as a broken bot. Only a button tapped again (a second
        # "Kirim sekarang") is answered once and then left quiet.
        hello = parse_greeting(message.text or "")
        if hello is not None:
            said = copy.greeting_back(
                hello, ctx.salutation, ctx.agent.style, mirrored_emoji(message.text or "")
            )
            return Step(s, replies=(Outbound(said),))
        if is_thanks(message.text or ""):
            if s.thanked:
                return Step(s)
            s.thanked = True
            return Step(s, replies=(Outbound(copy.THUMBS_UP, reaction=copy.THUMBS_UP),))
        if message.button is not None and s.saved_told:
            return Step(s)
        s.saved_told = True
        return Step(s, replies=(Outbound(copy.ALREADY_SAVED),))
    # idle, identifying, joining, or "mulai" after a report: begin a (new) report.
    return _begin(s, ctx, message)


def start(state: ConversationState, ctx: EngineContext, message: Inbound | None = None) -> Step:
    """Begin a fresh report on the active topic (after joining or picking a topic). Photos sent
    before it answer the first photo field; one that reads its photo is read (`message` brings
    the language model's values on the second run)."""
    s = ConversationState(status="asking", topic_id=state.topic_id)
    definition = ctx.definition
    if definition is None:
        s.held_media, s.media_group = list(state.held_media), state.media_group
        s.held_text = state.held_text
        return Step(s)
    s.remembered = _remembered(definition, ctx.last_answers)
    notes = _use_held_media(s, state, definition)
    if state.held_media:
        notes = (*notes, *_caption_notes(s, ctx, definition, state.held_text))
    target = _first_photo_field(definition)
    keys: tuple[str, ...] = ()
    ref = state.held_media[0] if state.held_media else None
    if ref is not None and target is not None and target.key in s.answers:
        read_notes, keys = _photo_values(s, message, ctx, definition, target)
        notes = (*notes, *read_notes)
    # A worker who opened with "pagi" is greeted with "Pagi", not "Halo".
    hello = parse_greeting(message.text or "") if message is not None else None
    step = _first_step(s, ctx, definition, notes, hello)
    held = state.held_text if not state.held_media else None
    if held and ctx.multi_answers and not ctx.voice_mode and step.state.status == "asking":
        # "Lapor langsung" with several topics: the message sent before choosing this one.
        values = _loose_values(definition, held, s.answers, Inbound(text=held), ctx)
        if len(values) >= 2:
            return _open_with_batch(step.state, ctx, definition, values, notes, hello)
    return replace(step, read_photo=ref, read_keys=keys) if keys else step


def _first_step(
    s: ConversationState,
    ctx: EngineContext,
    definition: FormDefinition,
    notes: tuple[Outbound, ...],
    hello: str | None = None,
) -> Step:
    if ctx.voice_mode and not s.answers:
        s.step = VOICE_STEP
        prompt = copy.voice_prompt(_voice_example(definition))
        greeting = copy.greet(ctx.salutation, ctx.topic_label, prompt, ctx.agent.style, hello)
        return Step(s, replies=(*notes, Outbound(greeting, purpose="collect")))
    first = _next_field(s, definition)
    if first is None:
        summary = _show_summary(s, definition, ctx)
        return Step(summary.state, replies=(*notes, *summary.replies))
    s.step = first.key
    question = _with_hint(s, ctx, definition, first, _ask(s, definition, first))
    opening = copy.greet(ctx.salutation, ctx.topic_label, question.text, ctx.agent.style, hello)
    greeting = replace(question, text=opening)
    return Step(s, replies=(*notes, greeting))


def _use_held_media(
    s: ConversationState, state: ConversationState, definition: FormDefinition
) -> tuple[Outbound, ...]:
    """Photos sent before the report started answer its first photo field (up to its `max`)."""
    if not state.held_media:
        return ()
    s.media_group = state.media_group
    target = _first_photo_field(definition)
    if target is None:
        return (Outbound(copy.NO_PHOTO_FIELD),)
    high = int(target.max) if target.max else None
    files = state.held_media[:high] if high else list(state.held_media)
    s.answers[target.key] = files
    _evaluate_rules(s, definition)
    notes = [Outbound(copy.photo_first_saved(len(files)), purpose="collect")]
    if high is not None and len(state.held_media) > high:
        notes.append(Outbound(copy.media_extra_ignored(high)))
    return tuple(notes)


def _album(s: ConversationState, message: Inbound, ctx: EngineContext) -> Step | None:
    """The rest of an album whose first photo started the report or answered a media field;
    None when the message is not part of it (or its question still collects photos)."""
    media = message.media
    if media is None or media.group is None or media.group != s.media_group:
        return None
    definition = ctx.definition
    target = definition.field(s.media_field) if definition and s.media_field else None
    if target is None:
        if media.kind != "photo":
            return Step(s)
        if s.status not in _DRAFT:
            s.held_media.append(media.ref)  # still choosing the topic
            return Step(s)
        if s.status != "asking" or definition is None:
            return Step(s)
        current = definition.field(s.step or "")
        if current is not None and current.type in _MEDIA_TYPES:
            return None
        target = _first_photo_field(definition)
        if target is None:
            return Step(s)
    elif s.status == "asking" and s.step == target.key:
        return None  # the field the album answers is still open
    elif media.kind not in _ACCEPTS[target.type]:
        return Step(s)
    files = list(s.answers.get(target.key) or [])
    high = int(target.max) if target.max else None
    if high is not None and len(files) >= high:
        return Step(s, replies=(Outbound(copy.media_extra_ignored(high)),))
    if s.status != "asking":
        return Step(s)
    s.answers[target.key] = [*files, media.ref]
    return Step(s)


def _is_sentence(message: Inbound) -> bool:
    """A voice note's transcript, or typed text that is not a command word."""
    text = normalize(message.text or "")
    return bool(text) and (message.spoken or text not in (_START | _RESUME | _HELP))


def _voice_example(definition: FormDefinition) -> str:
    """An example sentence from the first spoken fields: "Nomor sampel …, pH …, Suhu … °C"."""
    parts = []
    for f in definition.fields:
        if f.type in SPOKEN_TYPES and len(parts) < 3:
            parts.append(f"{f.label} …" + (f" {f.unit}" if f.unit else ""))
    return ", ".join(parts)


def _voice(
    s: ConversationState,
    message: Inbound,
    ctx: EngineContext,
    definition: FormDefinition,
    *,
    opening: bool,
) -> Step | None:
    """Read many fields from one sentence (roadmap 12.1/12.3). Confident values are kept;
    doubtful and missing ones are asked next, one at a time. None when nothing was recognised
    and the message was not an answer to the voice prompt (`opening`)."""
    said = message.text or ""
    if not said.strip():
        if message.media is not None and message.media.kind == "voice":
            return Step(s, replies=(Outbound(copy.VOICE_UNREAD, purpose="clarify"),))
        return Step(
            s,
            replies=(Outbound(copy.voice_nothing(_voice_example(definition)), purpose="clarify"),),
        )
    result = extract(said, definition, today=ctx.today)
    sure_values = [v for v in result.values if v.confidence >= CONFIDENT and v.value is not None]
    read = {v.field_key for v in sure_values}
    # Spoken fields the rules did not fill for sure: what a language model may read (roadmap
    # 12.7). Asked for only when it matters: a required one is missing or one was doubtful.
    unread = tuple(f.key for f in definition.fields if f.type in SPOKEN_TYPES and f.key not in read)
    worth_asking = any(
        (f := definition.field(k)) is not None and (f.required or result.value(k) is not None)
        for k in unread
    )
    ask_model = message.ai_values is None and worth_asking
    suggested = _ai_suggestions(message, definition, unread, ctx)
    if not sure_values and not suggested and all(v.value is None for v in result.values):
        if not opening:
            return None
        s.failed_attempts += 1
        nothing = Step(
            s,
            replies=(Outbound(copy.voice_nothing(_voice_example(definition)), purpose="clarify"),),
        )
        return replace(nothing, unread_voice=unread) if ask_model else nothing
    sure: list[tuple[str, str]] = []
    unsure: list[tuple[str, str]] = []
    for v in result.values:
        f = definition.field(v.field_key)
        assert f is not None
        if v.field_key in read:
            s.answers[f.key] = v.value
            sure.append((f.label, v.display))
        elif v.field_key not in suggested:
            unsure.append((f.label, v.heard))
    s.ai_suggested = dict(suggested)  # _advance pops from it; `suggested` is shown below
    s.voice = {
        "transcript": said,
        "audio": message.audio,
        "heard": {v.field_key: v.heard for v in result.values},
        "confidence": {v.field_key: round(v.confidence, 2) for v in result.values},
    }
    if suggested:
        s.voice["ai_read"] = {k: message.ai_values[k] for k in suggested if message.ai_values}
    s.step = None
    s.failed_attempts = 0
    _evaluate_rules(s, definition)
    following = _advance(s, ctx, definition)
    labels = {f.key: f.label for f in definition.fields}
    shown = [(labels[k], v["display"]) for k, v in suggested.items()]
    heard = Outbound(copy.voice_heard(sure, unsure, shown), purpose="collect")
    voiced = Step(following.state, replies=(heard, *following.replies))
    return replace(voiced, unread_voice=unread) if ask_model else voiced


def _photo_values(
    s: ConversationState,
    message: Inbound | None,
    ctx: EngineContext,
    definition: FormDefinition,
    f: FieldDefinition,
) -> tuple[tuple[Outbound, ...], tuple[str, ...]]:
    """ "Baca struk dan foto" for a field that reads its photo: on the first run, the keys of
    the answers still to give (the service reads the photo for them); on the second run, the
    language model's values become suggestions confirmed one by one. (notes, keys to read)."""
    is_photo = message is None or message.media is None or message.media.kind == "photo"
    if not f.read_values or not is_photo:
        return (), ()
    # Not long text: a note is the worker's own words, never copied off a receipt.
    keys = tuple(
        x.key
        for x in definition.fields
        if x.type in SPOKEN_TYPES
        and x.asked
        and x.type != "long_text"
        and x.key not in s.answers
        and x.key not in s.ai_suggested
    )
    if not keys:
        return (), ()
    if message is None or message.ai_values is None:
        return (), keys
    suggested = _ai_suggestions(message, definition, keys, ctx)
    if not suggested:
        return (Outbound(copy.PHOTO_VALUES_UNREAD, purpose="clarify"),), ()
    s.ai_suggested.update(suggested)
    labels = {x.key: x.label for x in definition.fields}
    shown = [(labels[k], v["display"]) for k, v in suggested.items()]
    return (Outbound(copy.photo_read(shown), purpose="collect"),), ()


def _spoken(definition: FormDefinition) -> tuple[str, ...]:
    return tuple(f.key for f in definition.fields if f.type in SPOKEN_TYPES and f.asked)


def _ai_suggestions(
    message: Inbound, definition: FormDefinition, unread: tuple[str, ...], ctx: EngineContext
) -> dict[str, Any]:
    """The language model's values for fields the rules missed, read again with the same rules
    (range, unit, options); {value, display} by key. Never kept without the worker's "Ya"."""
    out: dict[str, Any] = {}
    for key, words in (message.ai_values or {}).items():
        f = definition.field(key)
        if f is None or key not in unread:
            continue
        value = read_value(f, words, ctx.today)
        if value is not None and value.value is not None and value.doubt is None:
            out[key] = {"value": value.value, "display": value.display}
    return out


def _first_photo_field(definition: FormDefinition) -> FieldDefinition | None:
    return next((f for f in definition.fields if f.type == "photo"), None)


def report_saved(code: str, ctx: EngineContext) -> Outbound:
    """Sent by the service once the SubmitReport effect created the report."""
    return Outbound(copy.report_saved(code, ctx.salutation, ctx.agent.style), purpose="collect")


# --- Topics -------------------------------------------------------------------------------------


def _begin(s: ConversationState, ctx: EngineContext, message: Inbound | None = None) -> Step:
    if s.topic_id is None and len(ctx.topics) == 1:
        s.topic_id = ctx.topics[0].id
    if s.topic_id is None or _picks_topic(s, ctx):
        s.status = "choosing_form"
        s.topic_id = None
        if message is not None and message.media is None:
            s.held_text = _held_text(message)  # read for its answers once a topic is chosen
        buttons = tuple(Button(t.label, f"topic:{t.id}") for t in ctx.topics)
        return Step(s, replies=(Outbound(copy.CHOOSE_TOPIC, buttons, purpose="collect"),))
    if ctx.definition is None:
        s.status = "identifying"
        return Step(s, effects=(SelectTopic(s.topic_id),))
    return start(s, ctx, message)


def _choose_topic(s: ConversationState, message: Inbound, ctx: EngineContext) -> Step:
    topic_id = None
    if message.button and message.button.startswith("topic:"):
        topic_id = message.button.removeprefix("topic:")
    elif message.text:
        match = parse_choice(message.text, [Choice(t.id, t.label) for t in ctx.topics])
        topic_id = match.value if match and not match.needs_confirmation else None
    if topic_id is None or all(t.id != topic_id for t in ctx.topics):
        buttons = tuple(Button(t.label, f"topic:{t.id}") for t in ctx.topics)
        return Step(s, replies=(Outbound(copy.TOPIC_UNKNOWN, buttons, purpose="clarify"),))
    s.status = "identifying"
    s.topic_id = topic_id
    return Step(s, effects=(SelectTopic(topic_id),))


# --- Asking -------------------------------------------------------------------------------------


def _asking(
    s: ConversationState, message: Inbound, ctx: EngineContext, definition: FormDefinition
) -> Step:
    if s.step == VOICE_STEP:
        voiced = _voice(s, message, ctx, definition, opening=True)
        assert voiced is not None
        return voiced
    current = definition.field(s.step or "")
    if current is None:
        return _advance(s, ctx, definition)
    text = normalize(message.text or "")

    if s.batch is not None:
        return _resolve_batch(s, message, ctx, definition, current)
    if s.pending is not None:
        return _resolve_pending(s, message, ctx, definition, current)
    if text in _RESUME or text in _START:
        return Step(s, replies=(_question(s, definition, current),))
    if text in _SKIP or message.button == "skip":
        if _is_required(s, current):
            return Step(
                s,
                replies=(
                    Outbound(copy.REQUIRED, purpose="clarify"),
                    _question(s, definition, current),
                ),
            )
        s.answers[current.key] = None
        return _committed(s, ctx, definition)

    said = message.text or ""
    if current.key in s.remembered and (
        message.button == "same" or (said and not message.media and is_same_as_before(said))
    ):
        # The same answer as in the last report ("Sama: Pak Slamet").
        s.answers[current.key] = s.remembered[current.key]
        typed = None if message.button else copy.ack(len(s.answers), s.remembered[current.key])
        return _committed(s, ctx, definition, ack=typed)
    chatter = _small_talk(s, message, ctx, definition, current)
    if chatter is not None:
        return chatter
    together, model_keys = _many(s, message, ctx, definition, current)
    if together is not None:
        return replace(together, unread_many=model_keys)
    if current.type in LOOSE_TYPES and message.ai_text is None and message.ai_values:
        # A language model read the message for several fields and found only the open
        # question's answer: it is read as the rewrite of that one answer.
        message = replace(message, ai_text=message.ai_values.get(current.key))
    one = _one(s, message, ctx, definition, current)
    if model_keys and one.off_script is None:
        return replace(one, unread_many=model_keys)
    return one


def _one(
    s: ConversationState,
    message: Inbound,
    ctx: EngineContext,
    definition: FormDefinition,
    current: FieldDefinition,
) -> Step:
    """The message read as the answer to the open question alone."""
    said = message.text or ""
    if current.type in _MEDIA_TYPES:
        return _media(s, message, ctx, definition, current)
    if message.media is not None and message.media.kind != "voice":
        # A photo while a text question is open: carry on or start over (resume/restart are
        # handled by the service's command layer).
        buttons = (Button(copy.RESUME, "resume"), Button(copy.RESTART, "restart:yes"))
        return Step(s, replies=(Outbound(copy.DRAFT_EXISTS, buttons),))
    outcome = _read(current, message, ctx)
    if isinstance(outcome, str) and message.ai_text:
        # The parsers could not read it; try the language model's rewrite under the same rules.
        rewritten = replace(message, text=message.ai_text)
        guessed = _read(current, rewritten, ctx)
        if not isinstance(guessed, str):
            value, display, _ = guessed
            s.pending = {"field": current.key, "value": value, "display": display}
            return Step(s, replies=(_confirm_question(current, display, len(s.answers)),))
        if not _unreadable(current, rewritten, guessed):
            outcome = guessed  # understood, but out of range or the like: say that instead
    if isinstance(outcome, str) and said and message.media is None and is_question(said):
        return _off_script(s, message, definition, current)
    if isinstance(outcome, str):
        failed = _failed(s, definition, current, outcome)
        if message.ai_text is None and _unreadable(current, message, outcome):
            return replace(failed, unread=current.key)
        return failed
    value, display, needs_confirm = outcome
    if needs_confirm or _heard(message):
        # A spoken answer may be misheard: say what was understood before saving it.
        s.pending = {"field": current.key, "value": value, "display": display}
        return Step(s, replies=(_confirm_question(current, display, len(s.answers)),))
    not_an_answer = _not_an_answer(s, message, definition, current)
    if not_an_answer is not None:
        return not_an_answer
    check = _worth_checking(s, message, current)
    s.answers[current.key] = value
    committed = _committed(s, ctx, definition, ack=_ack(s, message, current, display))
    return replace(committed, check_reply=current.key) if check else committed


# Free text "reads" whatever was typed; the reply may still be no answer at all ("bentar saya
# tanya peternaknya dulu") or plainly the wrong thing ("parfum" for the kind of livestock). A
# long reply is an answer.
_CHECKED_TYPES = ("short_text", "long_text")
_CHECK_MAX_CHARS = 120


def _worth_checking(s: ConversationState, message: Inbound, current: FieldDefinition) -> bool:
    said = (message.text or "").strip()
    return (
        current.type in _CHECKED_TYPES
        and message.ai_kind is None
        and not message.button
        and message.media is None
        and not _insisted(s, message, current)
        and 0 < len(said) <= _CHECK_MAX_CHARS
    )


def _doubt_on(s: ConversationState, current: FieldDefinition) -> dict[str, Any] | None:
    return s.doubt if s.doubt is not None and s.doubt["field"] == current.key else None


def _insisted(s: ConversationState, message: Inbound, current: FieldDefinition) -> bool:
    """The worker was told the bot doubts this reply and sent the same one again."""
    doubt = _doubt_on(s, current)
    return (
        doubt is not None and doubt["named"] and doubt["said"] == _as_compared(message.text or "")
    )


def _as_compared(said: str) -> str:
    return normalize(strip_emoji(said))


def _not_an_answer(
    s: ConversationState, message: Inbound, definition: FormDefinition, current: FieldDefinition
) -> Step | None:
    """A language model read the reply against the question and found no answer in it
    (`Inbound.ai_kind`): wait, answer the worker's question, or ask again; a reply that cannot
    be this answer ("wrong") is named, and that same reply sent again is kept
    (`ConversationState.doubt`). The same wait or question twice, or chatter after any doubt, is
    named too, so the worker always learns how to insist. Not a failed attempt."""
    kind = message.ai_kind
    if kind not in ("wait", "question", "chatter", "wrong") or _insisted(s, message, current):
        return None
    before = _doubt_on(s, current)
    said = _as_compared(message.text or "")
    repeated = before is not None and before["said"] == said
    named = kind == "wrong" or repeated or (kind == "chatter" and before is not None)
    s.doubt = {"field": current.key, "said": said, "named": named}
    if named:
        doubt = copy.not_this_answer(strip_emoji(message.text or ""), current.label)
        return Step(
            s,
            replies=(Outbound(doubt, purpose="clarify"), _question(s, definition, current)),
        )
    if kind == "wait":
        return Step(s, replies=(Outbound(copy.WAIT_OK, purpose="clarify"),))
    if kind == "question":
        return _off_script(s, message, definition, current)
    return Step(
        s,
        replies=(
            Outbound(copy.NOT_AN_ANSWER, purpose="clarify"),
            _question(s, definition, current),
        ),
    )


# Questions an "ok", "siap" or "baik" may answer: there only a real thank-you is small talk.
_AGREEABLE = ("single_choice", "multi_choice", "yes_no")


def _small_talk(
    s: ConversationState,
    message: Inbound,
    ctx: EngineContext,
    definition: FormDefinition,
    current: FieldDefinition,
) -> Step | None:
    """Mid-report chatter is not a wrong answer. A greeting is greeted back, a thank-you or an
    "ok" gets a reaction, "bentar ya" is waited for, and a question gets an answer (see
    `_off_script`); none of them counts as a failed attempt. Long notes are left alone: there
    "ok" may be the answer."""
    said = message.text or ""
    if not said or message.media is not None or message.button:
        return None
    if current.type == "long_text":
        # A note may well be "ok" or a greeting; "bentar ya" never is.
        if is_wait(said):
            return Step(s, replies=(Outbound(copy.WAIT_OK, purpose="clarify"),))
        return None
    if current.type in ("single_choice", "multi_choice") and not isinstance(
        _read(current, message, ctx), str
    ):
        return None  # "baik" may be one of the options: then it is the answer
    hello = parse_greeting(said)
    if hello is not None:
        reply = Outbound(copy.greeting_mid(hello, mirrored_emoji(said)), purpose="clarify")
        return Step(s, replies=(reply, _question(s, definition, current)))
    if is_thanks(said) and (current.type not in _AGREEABLE or says_thank_you(said)):
        # The question is still right above: a reaction is enough.
        return Step(s, replies=(Outbound(copy.THUMBS_UP, reaction=copy.THUMBS_UP),))
    if is_wait(said):
        return Step(s, replies=(Outbound(copy.WAIT_OK, purpose="clarify"),))
    if current.type == "short_text" and starts_like_a_question(said):
        # A free-text answer always "reads", so a question is caught before reading it.
        return _off_script(s, message, definition, current)
    return None


def _off_script(
    s: ConversationState, message: Inbound, definition: FormDefinition, current: FieldDefinition
) -> Step:
    """The worker asked something instead of answering. With a language model's short answer
    (`Inbound.ai_reply`) that goes first; otherwise a fixed line and the service may ask the
    model (`Step.off_script`). Then the question again. Not a failed attempt."""
    question = _question(s, definition, current)
    if message.ai_reply:
        return Step(s, replies=(Outbound(message.ai_reply, purpose="clarify"), question))
    fallback = Outbound(copy.QUESTION_FALLBACK, purpose="clarify")
    return Step(s, replies=(fallback, question), off_script=current.key)


def _remembered(definition: FormDefinition, last: Mapping[str, Any]) -> dict[str, str]:
    """Short-text answers of the last report worth offering again: who and where, not values
    that are measured each time (numbers, choices, photos)."""
    remembered: dict[str, str] = {}
    for f in definition.fields:
        value = last.get(f.key)
        if f.type == "short_text" and f.asked and isinstance(value, str) and value.strip():
            remembered[f.key] = value.strip()
    return remembered


def _ack(
    s: ConversationState,
    message: Inbound,
    f: FieldDefinition | None = None,
    display: str | None = None,
) -> str | None:
    """The short "got it" for an answer that was just saved. A tapped button gets none: the
    worker saw exactly what they chose, and the next question is answer enough. Typed numbers
    and dates are parsed, so their "got it" shows how they were understood."""
    if message.button:
        return None
    shown = display if f is not None and f.type in ("number", "datetime") else None
    return copy.ack(len(s.answers), shown, mirrored_emoji(message.text or ""))


def _resolve_pending(
    s: ConversationState,
    message: Inbound,
    ctx: EngineContext,
    definition: FormDefinition,
    current: FieldDefinition,
) -> Step:
    pending = s.pending or {}
    answer = {"yes": True, "no": False}.get(message.button or "")
    if answer is None:
        answer = parse_yes_no(message.text or "")
    if answer is None:
        # A new answer instead of yes/no: read it as the answer to the question.
        if message.text and normalize(message.text) not in ("",):
            s.pending = None
            return _asking(s, message, ctx, definition)
        return Step(
            s,
            replies=(
                Outbound(copy.CONFIRM_FIRST, purpose="clarify"),
                _confirm_question(current, pending["display"], len(s.answers)),
            ),
        )
    s.pending = None
    if not answer:
        return Step(s, replies=(_question(s, definition, current),))
    s.answers[current.key] = pending["value"]
    return _committed(s, ctx, definition, ack=_ack(s, message))


def _media(
    s: ConversationState,
    message: Inbound,
    ctx: EngineContext,
    definition: FormDefinition,
    current: FieldDefinition,
) -> Step:
    files: list[str] = list(s.answers.get(current.key) or [])
    low = int(current.min or (1 if _is_required(s, current) else 0))
    high = int(current.max) if current.max else None
    text = normalize(message.text or "")
    if message.media and message.media.kind in _ACCEPTS[current.type]:
        files.append(message.media.ref)
        s.answers[current.key] = files
        s.failed_attempts = 0
        if message.media.group is not None:
            # The rest of this album stays with this field (3.5b).
            s.media_group, s.media_field = message.media.group, current.key
        told = _caption_notes(s, ctx, definition, _held_text(message))
        notes, keys = _photo_values(s, message, ctx, definition, current)
        notes = (*told, *notes)
        if high is not None and len(files) >= high:
            step = _committed(s, ctx, definition)
        else:
            more = high is None or len(files) < high
            reply = copy.media_received(current.type, len(files), more)
            done = (Button(copy.DONE, "done"),) if len(files) >= max(low, 1) else ()
            again = more and current.type == "photo"  # the camera button for the next one
            out = Outbound(reply, done, ask_photo=again, progress=True, purpose="collect")
            step = Step(s, replies=(out,))
        step = replace(step, replies=(*notes, *step.replies))
        return replace(step, read_photo=message.media.ref, read_keys=keys) if keys else step
    if text in _DONE or message.button == "done":
        if len(files) >= max(low, 1):
            return _committed(s, ctx, definition)
        return _failed(s, definition, current, copy.media_too_few(current.type, max(low, 1)))
    if message.media and message.media.kind == "voice":
        return _failed(s, definition, current, copy.NEED_MEDIA[current.type])
    return _failed(s, definition, current, copy.NEED_MEDIA[current.type])


def _read(f: FieldDefinition, message: Inbound, ctx: EngineContext) -> tuple[Any, str, bool] | str:
    """(value, how it is shown, needs confirmation) or the reason it was not accepted."""
    if _is_voice_note(message) and not _allows(f, "voice"):
        return copy.TYPE_INSTEAD  # the admin turned voice off for this question (roadmap 2.10)
    if message.media and message.media.kind == "voice" and f.type != "voice":
        if not _heard(message):
            return _voice_unheard(message)
    raw = strip_emoji(message.text or "")
    if f.type in ("short_text", "long_text"):
        cleaned = raw.strip()
        return (cleaned, cleaned, False) if cleaned else copy.EMPTY_TEXT

    if f.type == "number":
        parsed = parse_number(raw, units=ctx.units)
        if parsed is None:
            return copy.NOT_A_NUMBER
        field_unit = _unit_code(f.unit)
        if parsed.unit and field_unit and parsed.unit != field_unit:
            return copy.wrong_unit(f.unit or "")
        value = parsed.value
        if (f.min is not None and value < Decimal(str(f.min))) or (
            f.max is not None and value > Decimal(str(f.max))
        ):
            return copy.out_of_range(f.min, f.max, f.unit)
        display = copy.number(value) + (f" {f.unit}" if f.unit else "")
        # Written in words ("satu setengah"): say what was understood before saving it.
        return (str(value), display, not any(c.isdigit() for c in raw))

    if f.type == "single_choice":
        options = [Choice(o.value, o.label) for o in f.options]
        button = (message.button or "").removeprefix("opt:")
        if message.button and any(o.value == button for o in options):
            label = next(o.label for o in options if o.value == button)
            return (button, label, False)
        match = parse_choice(raw, options)
        if match is None:
            return copy.NOT_A_CHOICE
        return (match.value, match.label, match.needs_confirmation)

    if f.type == "multi_choice":
        options = [Choice(o.value, o.label) for o in f.options]
        result = parse_multi_choice(raw, options)
        if result.unknown or not result.matches:
            return copy.unknown_choices(result.unknown) if result.unknown else copy.NOT_A_CHOICE
        count = len(result.matches)
        if (f.min and count < f.min) or (f.max and count > f.max):
            return copy.choice_count(f.min, f.max)
        labels = ", ".join(m.label for m in result.matches)
        guessed = any(m.needs_confirmation for m in result.matches)
        return ([m.value for m in result.matches], labels, guessed)

    if f.type == "datetime":
        day = parse_date(raw, today=ctx.today)
        return (day.isoformat(), copy.date(day), False) if day else copy.NOT_A_DATE

    if f.type == "location":
        if message.location:
            loc = message.location
            if f.max_accuracy_m and loc.accuracy_m and loc.accuracy_m > f.max_accuracy_m:
                return copy.location_inaccurate(f.max_accuracy_m)
            value = {"lat": loc.lat, "lng": loc.lng, "accuracy_m": loc.accuracy_m}
            return (value, "lokasi terlampir", False)
        typed_allowed = not f.answer_modes or "name" in f.answer_modes
        if raw.strip() and typed_allowed:
            return ({"name": raw.strip()}, raw.strip(), False)
        return copy.NEED_LOCATION

    return copy.EMPTY_TEXT


def _heard(message: Inbound) -> bool:
    """A voice note with its transcript, answering a question (roadmap 12.7)."""
    media = message.media
    return media is not None and media.kind == "voice" and bool((message.text or "").strip())


def _voice_unheard(message: Inbound) -> str:
    """Why a voice note did not answer: say which, so the worker knows whether to resend."""
    if message.spoken:
        return copy.VOICE_EMPTY  # transcribed, but no words in it
    if message.voice_status == "off":
        return copy.VOICE_OFF
    if message.voice_status == "failed":
        return copy.VOICE_FAILED
    return copy.VOICE_LATER


def _unreadable(f: FieldDefinition, message: Inbound, reason: str) -> bool:
    """The typed answer was not understood (not: understood but out of range, wrong unit, too
    many choices). Only then can a language model help (roadmap 12.7)."""
    if not (message.text or "").strip():
        return False
    if message.media is not None and not _heard(message):
        return False
    if f.type == "number":
        return reason == copy.NOT_A_NUMBER
    if f.type == "single_choice":
        return reason == copy.NOT_A_CHOICE
    if f.type == "multi_choice":
        return reason != copy.choice_count(f.min, f.max)
    if f.type == "datetime":
        return reason == copy.NOT_A_DATE
    return False


def _failed(
    s: ConversationState, definition: FormDefinition, current: FieldDefinition, reason: str
) -> Step:
    s.failed_attempts += 1
    if s.failed_attempts >= MAX_FAILURES:
        buttons = [Button(copy.HELP, "help")]
        if not _is_required(s, current):
            buttons.insert(0, Button(copy.SKIP, "skip"))
        replies = (
            Outbound(reason, purpose="clarify"),
            Outbound(copy.THREE_FAILS, tuple(buttons), purpose="escalate"),
        )
    else:
        # A second miss on the same question gets other words than the first (copy.vary).
        said = copy.vary(reason, s.failed_attempts - 1)
        replies = (Outbound(said, purpose="clarify"), _question(s, definition, current))
    return Step(s, replies=replies, effects=(AskedAgain(current.key, s.failed_attempts),))


def _committed(
    s: ConversationState,
    ctx: EngineContext,
    definition: FormDefinition,
    ack: str | None = None,
) -> Step:
    """The open field has its answer: apply the rules, then ask the next field or show the
    summary. `ack` is a short "got it" put in front of the next question (not in the brief
    style, and not before the summary, which already lists every answer)."""
    s.failed_attempts = 0
    answered = s.step
    _evaluate_rules(s, definition)
    if s.editing:
        s.editing = False
        step = _show_summary(s, definition, ctx)
    else:
        step = _advance(s, ctx, definition)
        if ack and ctx.agent.style != "brief" and s.status == "asking" and step.replies:
            first = step.replies[0]
            step = replace(
                step, replies=(replace(first, text=f"{ack}\n\n{first.text}"), *step.replies[1:])
            )
    note = _spec_note(definition, s, answered)
    return replace(step, replies=(note, *step.replies)) if note else step


def _spec_note(
    definition: FormDefinition, s: ConversationState, key: str | None
) -> Outbound | None:
    """Tell the worker an answer is outside its specification; it is kept and reviewed."""
    f = definition.field(key) if key else None
    if f is None or f.key not in calc.out_of_spec(definition, s.answers):
        return None
    low, high = calc.spec_range(f, s.answers)
    shown = _display(f, s.answers.get(f.key))
    return Outbound(copy.out_of_spec(f.label, shown, low, high, f.unit), purpose="clarify")


def _advance(s: ConversationState, ctx: EngineContext, definition: FormDefinition) -> Step:
    following = _next_field(s, definition)
    if following is None:
        return _show_summary(s, definition, ctx)
    s.step = following.key
    return Step(
        s, replies=(_with_hint(s, ctx, definition, following, _ask(s, definition, following)),)
    )


def _ask(s: ConversationState, definition: FormDefinition, f: FieldDefinition) -> Outbound:
    """The field's question, or, when a language model read its value from a voice note or a
    photo, "Dicatat *…*. Benar?" so the worker confirms it instead."""
    suggestion = s.ai_suggested.pop(f.key, None)
    if suggestion is None:
        return _question(s, definition, f)
    s.pending = {"field": f.key, **suggestion}
    return _confirm_question(f, suggestion["display"], len(s.answers))


def _next_field(s: ConversationState, definition: FormDefinition) -> FieldDefinition | None:
    return next((f for f in definition.fields if f.asked and f.key not in s.answers), None)


def _is_required(s: ConversationState, f: FieldDefinition) -> bool:
    return f.required or f.key in s.required_by_rules


def _evaluate_rules(s: ConversationState, definition: FormDefinition) -> None:
    """Recompute computed fields and rule effects from all answers, so changing an answer
    also undoes them. Values outside their specification and fields left to a person send the
    report to review."""
    s.answers = calc.apply_formulas(definition, s.answers)
    required: list[str] = []
    reasons: list[str] = []
    for i, rule in enumerate(definition.rules):
        answer = s.answers.get(rule.if_.field)
        if not _equals(answer, rule.if_.equals):
            continue
        if rule.then.require:
            required.append(rule.then.require)
            # A field skipped while optional must be asked again now that it is required.
            if s.answers.get(rule.then.require, "missing") is None:
                del s.answers[rule.then.require]
        if rule.then.needs_review:
            reasons.append(f"rule:{i}")
    for f in definition.fields:
        value = s.answers.get(f.key)
        if f.type == "number" and f.review_above is not None and value is not None:
            if Decimal(str(value)) > Decimal(str(f.review_above)):
                reasons.append(f"review_above:{f.key}")
    reasons.extend(f"out_of_spec:{key}" for key in calc.out_of_spec(definition, s.answers))
    reasons.extend(f"human_only:{key}" for key in calc.missing_human(definition, s.answers))
    s.required_by_rules = required
    s.review_reasons = reasons


def _equals(answer: Any, expected: Any) -> bool:
    if answer is None:
        return False
    if isinstance(answer, list):
        return expected in answer
    if isinstance(expected, bool):
        return answer == expected
    if isinstance(expected, int | float) and not isinstance(expected, bool):
        try:
            return Decimal(str(answer)) == Decimal(str(expected))
        except ArithmeticError:
            return False
    return str(answer) == str(expected)


# --- Several answers in one message (multi-answer-chat.md) -------------------------------------


# A message this long that the rules did not read whole may hold answers they cannot place
# ("lahan pak slamet kira-kira dua hektaran, kena wereng"): a language model may read it.
_MODEL_WORDS = 5


def _many(
    s: ConversationState,
    message: Inbound,
    ctx: EngineContext,
    definition: FormDefinition,
    current: FieldDefinition,
) -> tuple[Step | None, tuple[str, ...]]:
    """ "Jawab sekaligus": a message that answers the open question and other fields ("Pak
    Slamet, 2 ha, terserang"). Each value is read with the chat's own parsers, then all of them
    are confirmed with one tap. The step is None when the message answers the open question
    only: it is then read as before.

    Also the keys a language model may read the message for (`Step.unread_many`): a long
    message whose words the rules did not all use. On the second run (`Inbound.ai_values`) the
    model's values join the rules' ones; a value the rules placed for sure (by its field's name,
    unit or option) keeps the rules' reading."""
    said = strip_emoji(message.text or "")
    if not _may_read_many(message, ctx, said) or s.editing or current.type not in LOOSE_TYPES:
        return None, ()
    if _is_voice_note(message) and not _allows(current, "voice"):
        return None, ()
    open_keys = _open_keys(s, definition, current, message)
    found = extract_loose(
        said,
        definition,
        open_key=current.key,
        answered={*s.answers, *s.ai_suggested},
        today=ctx.today,
        units=ctx.units,
    )
    others = {
        key: read
        for key, value in found.values.items()
        if key != current.key and (read := _read_words(definition, key, value.heard, message, ctx))
    }
    sure_own, own, unread = _own_answer(found, said, definition, current, message, ctx)
    model_keys: tuple[str, ...] = ()
    if message.ai_values is None:
        # A question ("dihitung per petak atau semuanya?") is answered, not read for values.
        worth = (
            len(said.split()) >= _MODEL_WORDS and answer_words(unread) > 0 and not is_question(said)
        )
        model_keys = open_keys if worth and len(open_keys) > 1 else ()
    else:
        read = {
            key: value
            for key, words in message.ai_values.items()
            if key in open_keys and (value := _read_words(definition, key, words, message, ctx))
        }
        if not sure_own:
            # The model tells a name from the words around it ("lahan pak slamet"), and says
            # when the leading words were no answer at all.
            own = read.get(current.key)
        added = {key: v for key, v in read.items() if key != current.key and key not in others}
        others = {**added, **others}
    if not others or own is None and found.unclear_leading and current.type == "short_text":
        return None, model_keys  # "Tani Sehat Makmur": the option word may be part of it
    values = {**({current.key: own} if own is not None else {}), **others}
    if len(values) < 2 and message.ai_values is None:
        return None, model_keys
    s.hinted = True  # the worker already knows
    return _ask_batch(s, ctx, definition, values), model_keys


def _open_keys(
    s: ConversationState, definition: FormDefinition, current: FieldDefinition, message: Inbound
) -> tuple[str, ...]:
    """The fields one message may still answer: the open question first, then every field not
    answered yet that a chat message can fill (and a voice note, when it is one)."""
    voice = _is_voice_note(message)
    rest = tuple(
        f.key
        for f in definition.fields
        if f.key != current.key
        and f.asked
        and f.type in LOOSE_TYPES
        and f.key not in s.answers
        and f.key not in s.ai_suggested
        and (not voice or _allows(f, "voice"))
    )
    return (current.key, *rest)


def _own_answer(
    found: LooseExtraction,
    said: str,
    definition: FormDefinition,
    current: FieldDefinition,
    message: Inbound,
    ctx: EngineContext,
) -> tuple[bool, dict[str, Any] | None, str]:
    """The open question's answer the rules read from the message: (read for sure, by its
    name, unit or option; the answer; the words left unread)."""
    opened = found.values.get(current.key)
    if opened is not None:
        own = _read_words(definition, current.key, opened.heard, message, ctx)
        return own is not None, own, found.rest
    if not found.values:  # nothing placed: the message is one answer to the open question
        own = _read_words(definition, current.key, said, message, ctx)
        whole = own is not None and (
            current.type != "short_text" or len(said.split()) <= SHORT_TEXT_WORDS
        )
        return False, own, "" if whole else said
    words = found.leading
    own = _read_words(definition, current.key, words, message, ctx) if words else None
    if own is not None and current.type == "short_text":
        own = own if len(str(own["value"]).split()) <= SHORT_TEXT_WORDS else None
    unused = "" if own is not None else (words or found.unclear_leading or "")
    return False, own, f"{unused} {found.rest}".strip()


def _report_with_values(s: ConversationState, message: Inbound, ctx: EngineContext) -> Step | None:
    """ "Lapor langsung": outside a report, a message that already gives several answers ("lapor,
    2 ha terserang") starts the report on the active topic with them, to confirm with one tap.
    When a new report asks which topic first, the message waits in `held_text` and is read
    against the chosen topic."""
    definition = ctx.definition
    said = strip_emoji(message.text or "")
    if (
        definition is None
        or message.media is not None
        or message.ai_values is not None
        or s.held_media
        or _is_command(said)
        or not _may_read_many(message, ctx, said)
    ):
        return None
    values = _loose_values(definition, said, (), message, ctx)
    if len(values) < 2:
        return None
    if _picks_topic(s, ctx):
        return _begin(s, ctx, message)  # "Mau lapor yang mana?", holding the message
    s.topic_id = s.topic_id or ctx.topics[0].id
    begun = start(s, ctx).state
    if begun.status != "asking":
        return None
    return _open_with_batch(begun, ctx, definition, values)


def _picks_topic(s: ConversationState, ctx: EngineContext) -> bool:
    """A new report asks which topic first: no active topic among several, or a report on one
    of several was just sent."""
    several = len(ctx.topics) > 1
    return several and (s.topic_id is None or s.status == "submitted")


def _is_command(said: str) -> bool:
    return normalize(said) in _START | _RESUME | _RESTART | _HELP | _SKIP | _DONE


def _loose_values(
    definition: FormDefinition,
    said: str,
    answered: Collection[str],
    message: Inbound,
    ctx: EngineContext,
) -> dict[str, dict[str, Any]]:
    """The values a message gives, outside any question: {value, display} by field key."""
    found = extract_loose(
        said, definition, open_key=None, answered=answered, today=ctx.today, units=ctx.units
    )
    return {
        key: read
        for key, value in found.values.items()
        if (read := _read_words(definition, key, value.heard, message, ctx))
    }


def _open_with_batch(
    begun: ConversationState,
    ctx: EngineContext,
    definition: FormDefinition,
    values: Mapping[str, dict[str, Any]],
    notes: tuple[Outbound, ...] = (),
    hello: str | None = None,
) -> Step:
    """A new report that opens with "Saya catat: … Betul?" instead of its first question."""
    begun.hinted = True
    step = _ask_batch(begun, ctx, definition, values)
    first = step.replies[0]
    opening = copy.greet(ctx.salutation, ctx.topic_label, first.text, ctx.agent.style, hello)
    return replace(step, replies=(*notes, replace(first, text=opening)))


def _held_text(message: Inbound | None) -> str | None:
    """What a worker wrote before choosing a topic, kept to read once the report starts: a
    message that is not a command, or a photo's caption."""
    if message is None or message.button:
        return None
    if message.media is not None:
        said = strip_emoji(message.caption or "").strip()
    else:
        said = strip_emoji(message.text or "").strip()
        if _is_command(said):
            return None
    return said or None


def _caption_notes(
    s: ConversationState, ctx: EngineContext, definition: FormDefinition, caption: str | None
) -> tuple[Outbound, ...]:
    """A photo's caption ("Pak Slamet, 2 ha, terserang") gives values to the fields not answered
    yet. They are kept as suggestions, each confirmed when the bot reaches its question, like
    the values read off a photo."""
    if not caption or not ctx.multi_answers or ctx.voice_mode:
        return ()
    answered = {*s.answers, *s.ai_suggested}
    values = _loose_values(definition, caption, answered, Inbound(text=caption), ctx)
    if not values:
        return ()
    s.ai_suggested.update(values)
    shown = [(_label(definition, key), v["display"]) for key, v in values.items()]
    return (Outbound(copy.caption_read(shown), purpose="collect"),)


def _may_read_many(message: Inbound, ctx: EngineContext, said: str) -> bool:
    """Typed text or a spoken answer, the organization turned the feature on, and not a run
    again with a language model's reading of the open question alone (`ai_values` is the
    reading of the whole message, made for this)."""
    return (
        ctx.multi_answers
        and not ctx.voice_mode
        and bool(said.strip())
        and not message.button
        and (message.media is None or _heard(message))
        and message.ai_text is None
        and message.ai_reply is None
        and message.ai_kind is None
    )


def _read_words(
    definition: FormDefinition, key: str, words: str, message: Inbound, ctx: EngineContext
) -> dict[str, Any] | None:
    """`words` read as the answer to field `key`, by the rules a typed (or spoken) answer to its
    question would meet: {value, display}, or None when they would not be accepted."""
    f = definition.field(key)
    if f is None:
        return None
    outcome = _read(f, Inbound(text=words, spoken=message.spoken), ctx)
    if isinstance(outcome, str):
        return None
    value, display, _ = outcome
    return {"value": value, "display": display}


def _ask_batch(
    s: ConversationState,
    ctx: EngineContext,
    definition: FormDefinition,
    values: Mapping[str, dict[str, Any]],
) -> Step:
    # A list, not a mapping: the state is stored as JSONB, which does not keep key order.
    ordered = [{"key": f.key, **values[f.key]} for f in definition.fields if f.key in values]
    s.batch = {"values": ordered, "choosing": False}
    s.pending = None
    return Step(s, replies=(_batch_question(s, ctx, definition),))


def _batch_question(
    s: ConversationState, ctx: EngineContext, definition: FormDefinition
) -> Outbound:
    values = _batch_values(s)
    lines = [(_label(definition, key), v["display"]) for key, v in values.items()]
    buttons = (Button(copy.BATCH_YES, "batch:yes"), Button(copy.BATCH_FIX, "batch:no"))
    return Outbound(copy.batch_confirm(lines, ctx.agent.style), buttons, purpose="collect")


def _batch_which(s: ConversationState, definition: FormDefinition) -> Outbound:
    values = _batch_values(s)
    buttons = tuple(Button(_label(definition, key), f"batch:fix:{key}") for key in values)
    return Outbound(copy.BATCH_WHICH, buttons, purpose="clarify")


def _batch_values(s: ConversationState) -> dict[str, dict[str, Any]]:
    """The values waiting for "Ya", by field key, in the order the form asks them."""
    return {v["key"]: v for v in (s.batch or {}).get("values", [])}


def _label(definition: FormDefinition, key: str) -> str:
    f = definition.field(key)
    return f.label if f is not None else key


def _resolve_batch(
    s: ConversationState,
    message: Inbound,
    ctx: EngineContext,
    definition: FormDefinition,
    current: FieldDefinition,
) -> Step:
    """The answer to "Saya catat: … Betul?": "Ya" keeps every value; "Ada yang salah" asks which
    one, then asks that field again and keeps the rest. Anything else drops them all and is read
    as the answer to the open question, like a new answer while a guess waits for "Ya"."""
    batch = s.batch or {}
    values = _batch_values(s)
    choosing = bool(batch.get("choosing"))
    button = message.button or ""
    text = normalize(message.text or "")
    if button.startswith("batch:fix:") and button.removeprefix("batch:fix:") in values:
        return _commit_batch(s, ctx, definition, fixed=button.removeprefix("batch:fix:"))
    if text in _RESUME or text in _START:
        return Step(
            s,
            replies=(
                _batch_which(s, definition) if choosing else _batch_question(s, ctx, definition),
            ),
        )
    if choosing and message.text:
        labels = [Choice(key, _label(definition, key)) for key in values]
        picked = parse_choice(message.text, labels)
        if picked is not None and not picked.needs_confirmation:
            return _commit_batch(s, ctx, definition, fixed=picked.value)
    answer = {"batch:yes": True, "batch:no": False}.get(button)
    if answer is None and not choosing and message.text:
        answer = parse_yes_no(message.text)
    if answer is True:
        return _commit_batch(s, ctx, definition)
    if answer is False:
        if len(values) == 1:
            s.batch = None
            return Step(s, replies=(_question(s, definition, current),))
        s.batch = {**batch, "choosing": True}
        return Step(s, replies=(_batch_which(s, definition),))
    if message.text or message.media is not None or message.location is not None:
        s.batch = None
        return _asking(s, message, ctx, definition)
    confirm_first = Outbound(copy.BATCH_CONFIRM_FIRST, purpose="clarify")
    return Step(s, replies=(confirm_first, _batch_question(s, ctx, definition)))


def _commit_batch(
    s: ConversationState,
    ctx: EngineContext,
    definition: FormDefinition,
    fixed: str | None = None,
) -> Step:
    """Keep the confirmed values (all but `fixed`, which is asked again), apply the rules, note
    any value outside its specification, then ask what is still open."""
    values = _batch_values(s)
    s.batch = None
    kept = [key for key in values if key != fixed]
    for key in kept:
        s.answers[key] = values[key]["value"]
    s.failed_attempts = 0
    s.doubt = None
    _evaluate_rules(s, definition)
    notes = tuple(note for key in kept if (note := _spec_note(definition, s, key)) is not None)
    again = definition.field(fixed) if fixed is not None else None
    if again is not None and again.key not in s.answers:
        s.step = again.key
        step = Step(s, replies=(_question(s, definition, again),))
    else:
        step = _advance(s, ctx, definition)
    effect = ReadTogether(tuple(values), fixed)
    return replace(step, replies=(*notes, *step.replies), effects=(*step.effects, effect))


def _with_hint(
    s: ConversationState,
    ctx: EngineContext,
    definition: FormDefinition,
    f: FieldDefinition,
    question: Outbound,
) -> Outbound:
    """Under the first question of a worker's first report on the topic that can be answered
    together with others: "Bisa juga dijawab sekaligus, misalnya: *Nama petani, 2 ha, Sehat*"."""
    if (
        not ctx.multi_answers
        or ctx.voice_mode
        or s.hinted
        or s.pending is not None
        or ctx.last_answers
        or ctx.agent.style == "brief"
        or f.type not in LOOSE_TYPES
    ):
        return question
    rest = [x for x in definition.fields if x.key != f.key and x.asked and x.key not in s.answers]
    others = [e for x in rest if (e := example_without_name(x)) is not None][:2]
    if not others:
        return question
    s.hinted = True
    example = ", ".join([example_without_name(f) or f.label, *others])
    return replace(question, text=f"{question.text}\n{copy.multi_hint(example)}")


# --- Questions and summary ----------------------------------------------------------------------


def _allows(f: FieldDefinition, mode: str) -> bool:
    """The wizard's "cara menjawab" (roadmap 2.10): no modes set means every way the type has.
    A mode the type does not have (e.g. voice for a photo) is left to the type's own rules."""
    if mode not in ANSWER_MODES_BY_TYPE.get(f.type, ()):
        return True
    return not f.answer_modes or mode in f.answer_modes


def _is_voice_note(message: Inbound) -> bool:
    """A voice note, transcribed or not."""
    return message.spoken or (message.media is not None and message.media.kind == "voice")


def _question(s: ConversationState, definition: FormDefinition, f: FieldDefinition) -> Outbound:
    asked = [x for x in definition.fields if x.asked and (x.key in s.answers or x.key == f.key)]
    position = len(asked)
    total = sum(1 for x in definition.fields if x.asked)
    text = f"{position}/{total} {f.question}"
    buttons: list[Button] = []
    if f.type == "single_choice" and len(f.options) <= MAX_BUTTONS and _allows(f, "choose"):
        buttons = [Button(o.label, f"opt:{o.value}") for o in f.options]
    elif f.type in ("single_choice", "multi_choice"):
        listed = "\n".join(f"{i}. {o.label}" for i, o in enumerate(f.options, 1))
        text = f"{text}\n{listed}"
    if f.key in s.remembered and f.key not in s.answers:
        buttons.append(Button(copy.same_button(s.remembered[f.key]), "same"))
    if not _is_required(s, f):
        text = f"{text} {copy.OPTIONAL_HINT}"
        buttons.append(Button(copy.SKIP, "skip"))
    return Outbound(
        text,
        tuple(buttons),
        ask_location=f.type == "location",
        ask_photo=f.type == "photo",
        purpose="collect",
    )


def _confirm_question(f: FieldDefinition, display: str, turn: int = 0) -> Outbound:
    if f.type in ("single_choice", "multi_choice"):
        return Outbound(
            copy.did_you_mean(display),
            (Button(f"{copy.YES}, {display}", "yes"), Button(copy.NOT_THIS, "no")),
            purpose="clarify",
        )
    return Outbound(
        copy.confirm_value(display, turn),
        (Button(copy.YES, "yes"), Button(copy.CHANGE, "no")),
        purpose="clarify",
    )


def _show_summary(s: ConversationState, definition: FormDefinition, ctx: EngineContext) -> Step:
    s.status = "confirming_summary"
    s.step = None
    flagged = calc.out_of_spec(definition, s.answers)
    lines = [(f.label, _summary_value(f, s.answers.get(f.key), flagged)) for f in definition.fields]
    buttons = (Button(copy.SUBMIT, "submit"), Button(copy.EDIT, "edit"))
    return Step(s, replies=(Outbound(copy.summary(lines), buttons, purpose="collect"),))


def _summary_step(
    s: ConversationState, message: Inbound, ctx: EngineContext, definition: FormDefinition
) -> Step:
    button = message.button or ""
    text = normalize(message.text or "")
    if button == "submit" or text in ("kirim", "kirim sekarang") or parse_yes_no(text) is True:
        s.status = "submitted"
        effect = SubmitReport(
            dict(s.answers), bool(s.review_reasons), tuple(s.review_reasons), voice=s.voice
        )
        return Step(s, effects=(effect,))
    if button == "edit" or text in ("ubah", "ubah jawaban") or parse_yes_no(text) is False:
        buttons = tuple(Button(f.label, f"edit:{f.key}") for f in definition.fields if f.asked)
        return Step(s, replies=(Outbound(copy.EDIT_WHICH, buttons, purpose="collect"),))
    editable = (
        definition.field(button.removeprefix("edit:")) if button.startswith("edit:") else None
    )
    if editable is not None and editable.asked:
        key = button.removeprefix("edit:")
        s.status = "asking"
        s.editing = True
        s.step = key
        s.answers.pop(key, None)
        f = definition.field(key)
        assert f is not None
        return Step(s, replies=(_question(s, definition, f),))
    if text in _RESTART:
        return start(s, ctx)
    changed, model_keys = _summary_change(s, message, ctx, definition)
    if changed is not None:
        return replace(changed, unread_many=model_keys)
    return Step(
        s,
        replies=(
            Outbound(
                copy.SUBMIT_FIRST,
                (Button(copy.SUBMIT, "submit"), Button(copy.EDIT, "edit")),
                purpose="clarify",
            ),
        ),
        unread_many=model_keys,
    )


def _summary_change(
    s: ConversationState, message: Inbound, ctx: EngineContext, definition: FormDefinition
) -> tuple[Step | None, tuple[str, ...]]:
    """ "Jawab sekaligus" at the summary (multi-answer-chat.md, phase 3): "luasnya 3 ha bukan 2"
    changes that answer and shows the summary again; nothing is sent before "Kirim". Read like a
    message mid-report, every answered field open again; a long message the rules did not read
    whole may be read by a language model too (`Step.unread_many`)."""
    said = strip_emoji(message.text or "")
    if not _may_read_many(message, ctx, said) or is_question(said):
        return None, ()
    words = as_correction(said)
    found = extract_loose(
        words, definition, open_key=None, answered=(), today=ctx.today, units=ctx.units
    )
    values = {
        key: read
        for key, value in found.values.items()
        if (read := _read_words(definition, key, value.heard, message, ctx))
    }
    voice = _is_voice_note(message)
    keys = tuple(
        f.key
        for f in definition.fields
        if f.asked and f.type in LOOSE_TYPES and (not voice or _allows(f, "voice"))
    )
    model_keys: tuple[str, ...] = ()
    if message.ai_values is None:
        if len(said.split()) >= _MODEL_WORDS and answer_words(found.rest) > 0:
            model_keys = keys
    else:
        read = {
            key: value
            for key, words in message.ai_values.items()
            if key in keys and (value := _read_words(definition, key, words, message, ctx))
        }
        values = {**read, **values}  # what the rules read for sure stays theirs
    if not values:
        return None, model_keys
    changes = {k: v for k, v in values.items() if v["value"] != s.answers.get(k)}
    if not changes:
        buttons = (Button(copy.SUBMIT, "submit"), Button(copy.EDIT, "edit"))
        return Step(s, replies=(Outbound(copy.SUMMARY_SAME, buttons, purpose="clarify"),)), ()
    return _apply_changes(s, ctx, definition, changes), model_keys


def _apply_changes(
    s: ConversationState,
    ctx: EngineContext,
    definition: FormDefinition,
    changes: Mapping[str, dict[str, Any]],
) -> Step:
    """Keep the changed answers and say which they were; then the summary again, or first the
    question a change made necessary ("Terserang" asks for photos)."""
    ordered = [f.key for f in definition.fields if f.key in changes]
    for key in ordered:
        s.answers[key] = changes[key]["value"]
    _evaluate_rules(s, definition)
    lines = [(_label(definition, key), changes[key]["display"]) for key in ordered]
    told = Outbound(copy.summary_changed(lines, ctx.agent.style), purpose="collect")
    notes = tuple(n for key in ordered if (n := _spec_note(definition, s, key)) is not None)
    following = _next_field(s, definition)
    if following is not None:
        s.status = "asking"
        s.step = following.key
        return Step(s, replies=(told, *notes, _question(s, definition, following)))
    summary = _show_summary(s, definition, ctx)
    return Step(summary.state, replies=(told, *notes, *summary.replies))


def _summary_value(f: FieldDefinition, value: Any, flagged: list[str]) -> str:
    if f.human_only and value in (None, "", []):
        return copy.HUMAN_ONLY_PENDING
    shown = _display(f, value)
    return f"{shown} {copy.OUT_OF_SPEC_MARK}" if f.key in flagged else shown


def _display(f: FieldDefinition, value: Any) -> str:
    if value is None:
        return "-"
    if f.type == "number":
        return copy.number(Decimal(str(value))) + (f" {f.unit}" if f.unit else "")
    if f.type == "single_choice":
        return next((o.label for o in f.options if o.value == value), str(value))
    if f.type == "multi_choice":
        labels = {o.value: o.label for o in f.options}
        return ", ".join(str(labels.get(v, v)) for v in value)
    if f.type == "datetime":
        return copy.date(dt.date.fromisoformat(value))
    if f.type == "location":
        return value.get("name") or "lokasi terlampir"
    if f.type in _MEDIA_TYPES:
        return f"{len(value)} {copy.MEDIA_WORD.get(f.type, 'berkas')}"
    return str(value)


def display(f: FieldDefinition, value: Any) -> str:
    """An answer as the summary shows it ("2,5 ha", "Sehat", "3 foto"); used by the wizard test."""
    return _display(f, value)


def resume(state: ConversationState, definition: FormDefinition | None) -> Step:
    """An admin handed the chat back (roadmap 6.4): carry on from the open question, the summary,
    or a fresh start. A chat that was waiting for help gets its three attempts back."""
    s = replace(state, answers=dict(state.answers), failed_attempts=0, pending=None, batch=None)
    current = definition.field(s.step) if definition is not None and s.step else None
    if s.status in ("asking", "needs_help", "taken_over") and current is not None:
        s.status = "asking"
        assert definition is not None
        return Step(s, replies=(Outbound(copy.BACK_FROM_ADMIN), _question(s, definition, current)))
    if s.status == "confirming_summary":
        return Step(
            s,
            replies=(
                Outbound(copy.BACK_FROM_ADMIN),
                Outbound(copy.BACK_TO_SUMMARY, purpose="collect"),
            ),
        )
    if s.status in ("needs_help", "taken_over", "asking"):
        s.status = "idle"
    return Step(s, replies=(Outbound(copy.BACK_FROM_ADMIN_IDLE),))


def _needs_help(s: ConversationState, reason: Any) -> Step:
    s.status = "needs_help"
    return Step(
        s,
        replies=(Outbound(copy.HELP_SENT, purpose="escalate"),),
        effects=(NeedsHelp(reason, s.step),),
    )


def _unit_code(unit: str | None) -> str | None:
    if not unit:
        return None
    return DEFAULT_UNITS.get(unit.strip().lower(), unit.strip().lower())
