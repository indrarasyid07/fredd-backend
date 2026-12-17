"""What the worker did with a model's values (reporting._tag, reporting._ai_outcomes): values
waiting for "Ya" carry the calls that gave them, and once they stop waiting each call learns
whether its value was kept, changed, rejected or dropped."""

import uuid

from app.modules.conversations import reporting
from app.modules.conversations.engine.types import ConversationState

READ, HEARD = str(uuid.uuid4()), str(uuid.uuid4())


def _waiting() -> ConversationState:
    state = ConversationState(status="asking", step="ph", answers={"sample": "S-1"})
    state.batch = {
        "values": [
            {"key": "ph", "value": "6.8", "display": "6,8", "calls": [READ]},
            {"key": "temp", "value": "25", "display": "25 °C", "calls": [READ]},
        ],
        "choosing": False,
    }
    state.ai_suggested = {"note": {"value": "keruh", "display": "keruh", "calls": [HEARD]}}
    return state


def test_a_reading_tags_its_fields_and_a_voice_note_everything_new() -> None:
    before = reporting._waiting(ConversationState(status="asking", step="ph"))
    state = ConversationState(status="asking", step="ph")
    state.batch = {"values": [{"key": "ph", "value": "6.8"}, {"key": "temp", "value": "25"}]}
    state.ai_suggested = {"note": {"value": "keruh"}}
    reporting._tag(state, [(READ, {"ph"})], before, heard=HEARD)
    calls = {v["key"]: v["calls"] for v in state.batch["values"]}
    assert calls == {"ph": sorted([READ, HEARD]), "temp": [HEARD]}
    assert state.ai_suggested["note"]["calls"] == [HEARD]


def test_a_value_waiting_before_the_voice_note_is_not_the_voice_notes() -> None:
    state = _waiting()
    before = reporting._waiting(state)
    reporting._tag(state, [], before, heard=HEARD)
    assert state.batch is not None
    assert [v["calls"] for v in state.batch["values"]] == [[READ], [READ]]


def test_nothing_is_decided_while_the_values_still_wait() -> None:
    state = _waiting()
    assert reporting._ai_outcomes(reporting._waiting(state), state) == {}


def test_kept_changed_and_rejected() -> None:
    before = reporting._waiting(_waiting())
    after = ConversationState(
        status="asking", step="note", answers={"sample": "S-1", "ph": "6.8", "temp": "26"}
    )
    after.ai_suggested = _waiting().ai_suggested  # still waiting
    assert reporting._ai_outcomes(before, after) == {
        uuid.UUID(READ): {"ph": "kept", "temp": "changed"}
    }
    after.answers.pop("temp")
    assert reporting._ai_outcomes(before, after)[uuid.UUID(READ)]["temp"] == "rejected"


def test_a_draft_started_again_or_cancelled_drops_them() -> None:
    before = reporting._waiting(_waiting())
    restarted = ConversationState(status="asking", step="sample", answers={})
    cancelled = ConversationState(status="idle")
    for after in (restarted, cancelled):
        assert reporting._ai_outcomes(before, after) == {
            uuid.UUID(READ): {"ph": "dropped", "temp": "dropped"},
            uuid.UUID(HEARD): {"note": "dropped"},
        }
