"""Jawab sekaligus (multi-answer-chat.md): one message answers several fields, confirmed with one
tap; "Ada yang salah" asks only the wrong one again; a message answering one field reads as
before."""

import pytest

from app.modules.conversations.engine import copy
from app.modules.conversations.engine.simulator import SimTopic, Simulator
from app.modules.conversations.engine.types import AgentVoice, Inbound, Media, ReadTogether
from app.modules.forms.schemas import FormDefinition
from tests.form_definitions import crop_survey

CODE = "K7M29QXA"


def _crop(**land_area: object) -> FormDefinition:
    data = crop_survey()
    data["fields"][2].update(land_area)
    return FormDefinition.model_validate(data)


def _sim(multi: bool = True, definition: FormDefinition | None = None) -> Simulator:
    topic = SimTopic("t1", "Dinas Pertanian · Survei", definition or _crop(), CODE)
    sim = Simulator(topics=[topic], multi_answers=multi)
    sim.say("GABUNG K7M2-9QXA")
    sim.share_location(-6.9, 107.6, 8)
    assert sim.state.step == "farmer_name"
    return sim


def _batch_lines(sim: Simulator) -> dict[str, str]:
    return {v["key"]: v["display"] for v in (sim.state.batch or {})["values"]}


# --- Reading several answers --------------------------------------------------------------------


def test_one_message_fills_several_fields_with_one_confirmation() -> None:
    sim = _sim()
    replies = sim.say("Pak Slamet, padinya 2 ha, terserang wereng")
    assert len(replies) == 1
    assert replies[0].text == (
        "Saya catat:\n"
        "• Nama petani: *Pak Slamet*\n"
        "• Luas lahan: *2 ha*\n"
        "• Kondisi tanaman: *Terserang*\n"
        "Betul?"
    )
    assert [b.value for b in replies[0].buttons] == ["batch:yes", "batch:no"]
    assert sim.state.answers.keys() == {"location"}  # nothing kept before "Ya"

    replies = sim.tap("batch:yes")
    assert sim.state.answers["farmer_name"] == "Pak Slamet"
    assert sim.state.answers["land_area"] == "2"
    assert sim.state.answers["condition"] == "infected"
    # "Terserang" makes the photos required, so they are asked without "Lewati".
    assert sim.state.step == "photos"
    assert replies[-1].text.startswith("5/5 ")
    assert all(b.value != "skip" for b in replies[-1].buttons)
    assert sim.read_together == [ReadTogether(("farmer_name", "land_area", "condition"))]


def test_typed_yes_confirms_too() -> None:
    sim = _sim()
    sim.say("Pak Slamet 2 ha sehat")
    sim.say("betul")
    assert sim.state.answers["condition"] == "healthy" and sim.state.step == "photos"


def test_open_question_left_unread_is_asked_after() -> None:
    sim = _sim()
    sim.say("2 ha, sehat")
    assert _batch_lines(sim) == {"land_area": "2 ha", "condition": "Sehat"}
    replies = sim.tap("batch:yes")
    assert sim.state.step == "farmer_name"
    assert replies[-1].text.startswith("4/5 Siapa nama petani")


def test_wrong_value_is_asked_again_and_the_rest_kept() -> None:
    sim = _sim()
    sim.say("Pak Slamet, 2 ha, sehat")
    which = sim.tap("batch:no")[-1]
    assert which.text == copy.BATCH_WHICH
    assert [b.value for b in which.buttons] == [
        "batch:fix:farmer_name",
        "batch:fix:land_area",
        "batch:fix:condition",
    ]
    asked = sim.tap("batch:fix:land_area")[-1]
    assert "Berapa luas lahannya?" in asked.text
    assert sim.state.answers["farmer_name"] == "Pak Slamet"
    assert sim.state.answers["condition"] == "healthy"
    assert "land_area" not in sim.state.answers
    sim.say("3")
    assert sim.state.answers["land_area"] == "3" and sim.state.step == "photos"
    assert sim.read_together == [
        ReadTogether(("farmer_name", "land_area", "condition"), fixed="land_area")
    ]


def test_wrong_value_can_be_named_in_words() -> None:
    sim = _sim()
    sim.say("Pak Slamet, 2 ha, sehat")
    sim.tap("batch:no")
    sim.say("luas lahan")
    assert sim.state.step == "land_area" and "land_area" not in sim.state.answers


def test_a_new_answer_instead_drops_the_values() -> None:
    sim = _sim()
    sim.say("Pak Slamet, 2 ha, sehat")
    sim.say("Bu Sari")
    assert sim.state.batch is None
    assert sim.state.answers["farmer_name"] == "Bu Sari"
    assert "land_area" not in sim.state.answers and sim.state.step == "land_area"


def test_lanjut_shows_the_confirmation_again() -> None:
    sim = _sim()
    sim.say("Pak Slamet, 2 ha, sehat")
    again = sim.say("lanjut")[-1]
    assert again.text.startswith("Saya catat:") and sim.state.batch is not None


def test_brief_style_lists_on_one_line() -> None:
    sim = _sim()
    sim.agent = AgentVoice(style="brief")
    text = sim.say("Pak Slamet, 2 ha, sehat")[-1].text
    assert text == (
        "Tercatat: Nama petani *Pak Slamet* · Luas lahan *2 ha* · Kondisi tanaman *Sehat*. Betul?"
    )


def test_values_outside_specification_are_noted_after_confirming() -> None:
    sim = _sim(definition=_crop(spec_low=1, spec_high=10))
    sim.say("Pak Slamet, 20 ha, sehat")
    replies = sim.tap("batch:yes")
    assert replies[0].text == copy.out_of_spec("Luas lahan", "20 ha", 1, 10, "ha")
    assert "out_of_spec:land_area" in sim.state.review_reasons


def test_spoken_answer_reads_several_fields() -> None:
    sim = _sim()
    message = Inbound(
        text="pak slamet dua hektar terserang", spoken=True, media=Media("voice", "v.ogg")
    )
    sim._receive(message)
    # The condition only takes typed or tapped answers (its "cara menjawab"), so a voice note
    # does not fill it.
    assert _batch_lines(sim) == {"farmer_name": "pak slamet", "land_area": "2 ha"}


# --- Read as before -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "answers",
    [
        ["Pak Slamet", "1,5", "sehat"],
        ["Tani Sehat Makmur", "satu setengah", "ya", "terserang hama"],
        ["Pak Slamet", "2 ha", "Sehat"],
        ["Pak Budi 2", "dua", "ya", "perlu perhatian"],
    ],
)
def test_single_answers_read_exactly_as_before(answers: list[str]) -> None:
    on, off = _sim(), _sim(multi=False)
    for said in answers:
        got_on = [r.text.split("\n" + copy.multi_hint(""))[0] for r in on.say(said)]
        got_off = [r.text for r in off.say(said)]
        assert got_on == got_off
        assert on.state.answers == off.state.answers
    assert on.read_together == []


def test_option_inside_a_name_is_not_read_apart() -> None:
    sim = _sim()
    sim.say("Tani Sehat Makmur, 2 ha")
    # "Sehat" may be part of the name: the message is the name, as before.
    assert sim.state.batch is None and sim.state.answers["farmer_name"] == "Tani Sehat Makmur, 2 ha"


def test_off_by_default() -> None:
    sim = _sim(multi=False)
    sim.say("Pak Slamet, 2 ha, sehat")
    assert sim.state.batch is None
    assert sim.state.answers["farmer_name"] == "Pak Slamet, 2 ha, sehat"


def test_voice_mode_topics_keep_their_own_flow() -> None:
    topic = SimTopic("t1", "Lab", _crop(), CODE, voice_mode=True)
    sim = Simulator(topics=[topic], multi_answers=True)
    sim.say("GABUNG K7M2-9QXA")
    sim.say("nama petani Pak Slamet luas lahan 2 ha kondisi tanaman sehat")
    assert sim.state.batch is None
    assert sim.state.answers["farmer_name"] == "Pak Slamet"


def test_changing_one_answer_from_the_summary_reads_one_answer() -> None:
    sim = _sim()
    sim.say("Pak Slamet, 2 ha, sehat")
    sim.tap("batch:yes")
    sim.tap("skip")  # the photos, optional when the plants are healthy
    assert sim.state.status == "confirming_summary"
    sim.tap("edit")
    sim.tap("edit:farmer_name")
    sim.say("Bu Sari, 3 ha")
    assert sim.state.batch is None and sim.state.answers["farmer_name"] == "Bu Sari, 3 ha"


# --- Hint and reporting directly ----------------------------------------------------------------


def test_hint_under_the_first_question_that_can_be_answered_together() -> None:
    topic = SimTopic("t1", "Dinas Pertanian · Survei", _crop(), CODE)
    sim = Simulator(topics=[topic], multi_answers=True)
    first = sim.say("GABUNG K7M2-9QXA")[-1].text
    assert copy.multi_hint("") not in first  # the location question cannot be
    second = sim.share_location(-6.9, 107.6, 8)[-1].text
    assert second.endswith(copy.multi_hint("Nama petani, 2 ha, Sehat"))
    third = sim.say("Pak Slamet")[-1].text
    assert "sekaligus" not in third  # once per report


def test_no_hint_once_the_worker_has_reported() -> None:
    sim = _sim()
    sim.say("Pak Slamet, 2 ha, sehat")
    sim.tap("batch:yes")
    sim.tap("skip")
    sim.tap("submit")
    assert len(sim.reports) == 1
    sim.say("mulai")
    texts = sim.share_location(-6.9, 107.6, 8)
    assert all("sekaligus" not in r.text for r in texts)


def test_report_starts_with_its_values() -> None:
    sim = _sim()
    sim.say("Pak Slamet, 2 ha, sehat")
    sim.tap("batch:yes")
    sim.tap("skip")
    sim.tap("submit")
    replies = sim.say("lapor, pak budi 1,5 ha perlu perhatian")
    assert len(replies) == 1
    assert replies[0].text.startswith(
        "Halo Pak Budi! Kita isi laporan *Dinas Pertanian · Survei* ya."
    )
    assert "• Luas lahan: *1,5 ha*" in replies[0].text
    assert sim.state.status == "asking"
    asked = sim.tap("batch:yes")[-1]
    assert sim.state.answers["condition"] == "attention"
    assert asked.ask_location  # the first question still open


def test_report_with_values_needs_one_topic() -> None:
    first = SimTopic("t1", "Dinas · Survei", _crop(), CODE)
    second = SimTopic("t2", "Dinas · Lain", _crop(), "ABCDEFGH")
    sim = Simulator(topics=[first, second], multi_answers=True)
    sim.say("GABUNG K7M2-9QXA")
    sim.say("ABCD-EFGH")
    sim.state.status = "submitted"
    sim.say("2 ha, sehat")
    assert sim.state.batch is None
