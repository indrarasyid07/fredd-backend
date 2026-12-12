"""Mid-report chatter, the last report's answers, and the worker's own emoji (roadmap 12.7)."""

import pytest

from app.modules.conversations.engine import copy
from app.modules.conversations.engine.machine import handle
from app.modules.conversations.engine.parsers import (
    is_question,
    is_same_as_before,
    is_wait,
    mirrored_emoji,
    parse_greeting,
    says_thank_you,
    strip_emoji,
)
from app.modules.conversations.engine.simulator import SimTopic, Simulator
from app.modules.conversations.engine.types import ConversationState, Inbound
from app.modules.forms.schemas import FormDefinition
from tests.form_definitions import crop_survey

CODE = "K7M29QXA"
NAME_Q = "2/5 Siapa nama petani pemilik lahan?"


@pytest.fixture
def sim() -> Simulator:
    topic = SimTopic(
        "t1", "Dinas Pertanian · Survei", FormDefinition.model_validate(crop_survey()), CODE
    )
    s = Simulator(topics=[topic])
    s.say(CODE)
    s.share_location(-6.9, 107.6, 8)  # now on the farmer's name (short text)
    return s


def _send_one(sim: Simulator) -> None:
    sim.say("Pak Slamet")
    sim.say("1,5")
    sim.tap("opt:healthy")
    sim.tap("skip")
    sim.tap("submit")


# --- Recognisers --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("bentar ya pak", True),
        ("tunggu dulu", True),
        ("otw 🙏", True),
        ("bentar lagi saya kirim fotonya", False),
        ("Pak Slamet", False),
        ("bntr dlu", True),
        ("sebentar ya kak saya cek dulu", True),
        ("tunggu 5 menit pak", True),
        ("bentar saya tanya peternaknya dulu", True),
        ("sapi, bentar saya cek jumlahnya", False),
        ("5", False),
    ],
)
def test_is_wait(text: str, expected: bool) -> None:
    assert is_wait(text) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("sama kayak tadi", True),
        ("sama aja pak", True),
        ("yang tadi", True),
        ("Samadi", False),
        ("sama sekali belum panen", False),
    ],
)
def test_is_same_as_before(text: str, expected: bool) -> None:
    assert is_same_as_before(text) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("kenapa harus foto?", True),
        ("maksudnya luas apa ya", True),
        ("ini diisi apa pak?", True),
        ("1,5?", False),  # a hesitant answer, not a question
        ("Pak Slamet", False),
    ],
)
def test_is_question(text: str, expected: bool) -> None:
    assert is_question(text) is expected


def test_emoji_is_mirrored_and_stripped() -> None:
    assert parse_greeting("pagi 🙏") == "Pagi"
    assert mirrored_emoji("siap pak 💪") == "💪"
    assert mirrored_emoji("siap pak 🔥") == ""  # only friendly ones are echoed
    assert strip_emoji("1,5 👍") == "1,5"


@pytest.mark.parametrize(
    ("text", "expected"),
    [("makasih pak", True), ("🙏", True), ("ok", False), ("baik pak", False)],
)
def test_says_thank_you(text: str, expected: bool) -> None:
    assert says_thank_you(text) is expected


# --- Chatter in the middle of a report ------------------------------------------------------------


def test_greeting_mid_report_is_greeted_back_then_asked_again(sim: Simulator) -> None:
    replies = sim.say("pagi 🙏")
    assert [r.text for r in replies] == ["Pagi juga 🙏 Kita lanjut ya.", NAME_Q]
    assert sim.say("assalamualaikum")[0].text == "Waalaikumsalam. Kita lanjut ya."
    assert sim.state.failed_attempts == 0 and "farmer_name" not in sim.state.answers


def test_thanks_mid_report_gets_a_reaction_only(sim: Simulator) -> None:
    (thumb,) = sim.say("makasih pak")
    assert thumb.reaction == copy.THUMBS_UP
    assert sim.state.step == "farmer_name" and "farmer_name" not in sim.state.answers


def test_ok_on_a_choice_question_is_read_as_an_answer_not_thanks(sim: Simulator) -> None:
    sim.say("Pak Slamet")
    sim.say("1,5")
    replies = sim.say("ok")
    assert all(r.reaction is None for r in replies)
    assert sim.state.failed_attempts == 1  # read, and not one of the options
    assert sim.say("makasih")[0].reaction == copy.THUMBS_UP


def test_wait_is_acknowledged_without_asking_again(sim: Simulator) -> None:
    assert [r.text for r in sim.say("bentar ya")] == [copy.WAIT_OK]
    assert sim.state.failed_attempts == 0


def test_short_free_text_answer_may_be_checked_by_a_model(sim: Simulator) -> None:
    step = handle(sim.state, Inbound(text="Pak Slamet"), sim._context())
    assert step.check_reply == "farmer_name"  # saved, and the service may ask a model
    assert step.state.answers["farmer_name"] == "Pak Slamet"
    one_word = handle(sim.state, Inbound(text="parfum"), sim._context())
    assert one_word.check_reply == "farmer_name"  # one word may be the wrong thing too
    tapped = handle(sim.state, Inbound(text="Pak Slamet", button="same"), sim._context())
    assert tapped.check_reply is None


@pytest.mark.parametrize(
    ("kind", "first"),
    [
        ("wait", copy.WAIT_OK),
        ("chatter", copy.NOT_AN_ANSWER),
        ("question", copy.QUESTION_FALLBACK),
        ("wrong", copy.not_this_answer("lagi di jalan nanti saya kabari", "Nama petani")),
    ],
)
def test_reply_the_model_finds_no_answer_in_is_not_saved(
    sim: Simulator, kind: str, first: str
) -> None:
    said = "lagi di jalan nanti saya kabari"
    step = handle(sim.state, Inbound(text=said, ai_kind=kind), sim._context())
    assert step.replies[0].text == first
    assert "farmer_name" not in step.state.answers
    assert step.state.failed_attempts == 0 and step.state.step == "farmer_name"
    # The next reply is read against the question too.
    answer = handle(step.state, Inbound(text="Pak Slamet"), sim._context())
    assert answer.check_reply == "farmer_name"


@pytest.mark.parametrize("first", ["wait", "chatter", "question", "wrong"])
def test_a_doubt_does_not_let_the_next_wrong_answer_through(sim: Simulator, first: str) -> None:
    step = handle(sim.state, Inbound(text="test", ai_kind=first), sim._context())
    step = handle(step.state, Inbound(text="parfum", ai_kind="wrong"), sim._context())
    assert step.replies[0].text == copy.not_this_answer("parfum", "Nama petani")
    assert "farmer_name" not in step.state.answers
    other = handle(step.state, Inbound(text="oli motor", ai_kind="wrong"), sim._context())
    assert "farmer_name" not in other.state.answers


@pytest.mark.parametrize("kind", ["wait", "chatter", "question", "wrong"])
def test_a_doubted_reply_is_kept_once_the_worker_was_told_to_insist(
    sim: Simulator, kind: str
) -> None:
    told = copy.not_this_answer("Pak Slamet", "Nama petani")
    step = handle(sim.state, Inbound(text="Pak Slamet", ai_kind=kind), sim._context())
    if kind != "wrong":  # named at once when wrong, otherwise the second time
        assert step.replies[0].text != told
        step = handle(step.state, Inbound(text="Pak Slamet", ai_kind=kind), sim._context())
    assert step.replies[0].text == told and "farmer_name" not in step.state.answers
    kept = handle(step.state, Inbound(text="pak slamet 👍"), sim._context())
    assert kept.state.answers["farmer_name"] == "pak slamet" and kept.check_reply is None


def test_chatter_after_a_doubt_tells_how_to_insist(sim: Simulator) -> None:
    step = handle(sim.state, Inbound(text="test", ai_kind="chatter"), sim._context())
    step = handle(step.state, Inbound(text="tes lagi", ai_kind="chatter"), sim._context())
    assert step.replies[0].text == copy.not_this_answer("tes lagi", "Nama petani")


def test_a_draft_saved_with_the_old_doubt_still_loads() -> None:
    state = ConversationState.from_json({"status": "asking", "doubted": "farmer_name"})
    assert state.doubt is None


def test_reply_the_model_reads_as_an_answer_is_saved(sim: Simulator) -> None:
    step = handle(sim.state, Inbound(text="Pak Slamet", ai_kind="answer"), sim._context())
    assert step.state.answers["farmer_name"] == "Pak Slamet" and step.check_reply is None


def test_question_without_a_model_gets_the_fixed_line_then_the_question(sim: Simulator) -> None:
    step = handle(sim.state, Inbound(text="kenapa harus nama petani?"), sim._context())
    assert step.off_script == "farmer_name"  # the service may ask a model
    assert [r.text for r in step.replies] == [copy.QUESTION_FALLBACK, NAME_Q]
    assert step.state.failed_attempts == 0 and "farmer_name" not in step.state.answers


def test_question_on_a_number_question_is_not_a_failed_attempt(sim: Simulator) -> None:
    sim.say("Pak Slamet")
    replies = sim.say("maksudnya luas apa ya?")
    assert replies[0].text == copy.QUESTION_FALLBACK
    assert sim.state.failed_attempts == 0


def test_question_with_the_models_answer(sim: Simulator) -> None:
    said = "kenapa harus nama petani?"
    step = handle(
        sim.state, Inbound(text=said, ai_reply="Biar petugas tahu lahan siapa."), sim._context()
    )
    assert step.off_script is None
    assert [r.text for r in step.replies] == ["Biar petugas tahu lahan siapa.", NAME_Q]


def test_emoji_in_an_answer_is_ignored_and_echoed(sim: Simulator) -> None:
    sim.say("Pak Slamet 👍")
    assert sim.state.answers["farmer_name"] == "Pak Slamet"
    typed = sim.say("1,5 💪")[0].text
    assert typed.startswith("Siap, *1,5 ha* 💪")
    assert sim.state.answers["land_area"] == "1.5"


# --- The last report's answers ------------------------------------------------------------------


def test_same_button_repeats_the_last_reports_short_answer(sim: Simulator) -> None:
    _send_one(sim)
    sim.say("mulai")
    question = sim.share_location(-6.9, 107.6, 8)[-1]
    assert [b.label for b in question.buttons] == ["Sama: Pak Slamet"]
    assert sim.tap("same")[0].text.startswith("3/5")  # tapped: straight on
    assert sim.state.answers["farmer_name"] == "Pak Slamet"


def test_typed_same_repeats_it_too(sim: Simulator) -> None:
    _send_one(sim)
    sim.say("mulai")
    sim.share_location(-6.9, 107.6, 8)
    assert "*Pak Slamet*" in sim.say("sama kayak tadi")[0].text
    assert sim.state.answers["farmer_name"] == "Pak Slamet"


def test_no_same_button_on_a_first_report(sim: Simulator) -> None:
    sim.say("mulai ulang")
    question = sim.share_location(-6.9, 107.6, 8)[-1]
    assert question.buttons == ()
    sim.say("sama kayak tadi")  # nothing to repeat: taken as the name
    assert sim.state.answers["farmer_name"] == "sama kayak tadi"


def test_same_button_label_is_kept_short() -> None:
    assert copy.same_button("Bapak Slamet Riyadi Wibowo") == "Sama: Bapak Slamet Riyadi…"
    assert len(copy.same_button("x" * 60)) <= 30


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("Budi Santoso", "Kak Budi"),
        ("budi", "Kak Budi"),
        ("Pak Slamet", "Pak Slamet"),  # an admin's honorific is kept
        ("ibu rina", "Bu Rina"),
        ("Muhammad Rizky", "Kak Rizky"),
        ("M. Fajar", "Kak Fajar"),
        ("🌾🌾", ""),
        (None, ""),
    ],
)
def test_worker_is_addressed_with_kak_and_their_first_name(name: str | None, shown: str) -> None:
    assert copy.address(name) == shown


def test_wrong_answer_is_named_with_the_fields_label() -> None:
    said = copy.not_this_answer("parfum", "Jenis ternak")
    assert said.startswith('Hmm, "parfum" sepertinya bukan jenis ternak.')
    assert "kirim lagi" in said
    assert "bukan pH tanah" in copy.not_this_answer("x", "pH tanah")
