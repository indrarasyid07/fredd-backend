"""Jawab sekaligus, phase 3 (multi-answer-chat.md): at the summary, a sentence changes answers
("luasnya 3 ha bukan 2"); the summary is shown again and nothing is sent before "Kirim"."""

from collections.abc import Mapping

from app.modules.conversations.engine import copy
from app.modules.conversations.engine.simulator import SimTopic, Simulator
from app.modules.conversations.engine.types import AgentVoice
from app.modules.forms.schemas import FormDefinition
from tests.form_definitions import crop_survey

CROP = FormDefinition.model_validate(crop_survey())
EVERY_KEY = ("farmer_name", "land_area", "condition")


def _at_summary(
    multi: bool = True, model: Mapping[str, str] | None = None, read: list[str] | None = None
) -> Simulator:
    def read_many(keys: tuple[str, ...], said: str) -> Mapping[str, str]:
        if read is not None:
            read.append(said)
        return model or {}

    topic = SimTopic("t1", "Survei", CROP, "K7M29QXA")
    sim = Simulator(topics=[topic], multi_answers=multi, read_many=read_many)
    sim.say("GABUNG K7M2-9QXA")
    sim.share_location(-6.9, 107.6, 8)
    sim.say("Pak Slamet")
    sim.say("2")
    sim.tap("opt:healthy")
    sim.tap("skip")
    assert sim.state.status == "confirming_summary"
    sim.model_asked.clear()
    return sim


def test_a_sentence_changes_the_answer_and_shows_the_summary_again() -> None:
    sim = _at_summary()
    told, summary = sim.say("luasnya 3 ha bukan 2")
    assert told.text == "Sudah saya ubah: Luas lahan *3 ha*."
    assert "• Luas lahan: *3 ha*" in summary.text
    assert [b.value for b in summary.buttons] == ["submit", "edit"]
    assert sim.state.status == "confirming_summary" and sim.reports == []
    sim.tap("submit")
    assert sim.reports[0]["answers"]["land_area"] == "3"


def test_corrections_are_read_in_everyday_words() -> None:
    for said, key, value in (
        ("nama petaninya salah, harusnya Bu Sari", "farmer_name", "Bu Sari"),
        ("ganti nama petani jadi Bu Sari", "farmer_name", "Bu Sari"),
        ("yang benar luasnya 1,5 ha", "land_area", "1.5"),
        ("kondisinya perlu perhatian", "condition", "attention"),
    ):
        sim = _at_summary()
        sim.say(said)
        assert sim.state.answers[key] == value, said


def test_several_answers_change_at_once() -> None:
    sim = _at_summary()
    told = sim.say("luas lahan 3 ha, nama petani Bu Sari")[0]
    assert told.text == "Sudah saya ubah: Nama petani *Bu Sari* · Luas lahan *3 ha*."


def test_the_same_value_changes_nothing() -> None:
    sim = _at_summary()
    (same,) = sim.say("luasnya 2 ha")
    assert same.text == copy.SUMMARY_SAME
    assert [b.value for b in same.buttons] == ["submit", "edit"]


def test_a_change_that_needs_another_answer_asks_it_first() -> None:
    sim = _at_summary()
    told, question = sim.say("kondisinya bukan sehat tapi terserang")
    assert told.text == "Sudah saya ubah: Kondisi tanaman *Terserang*."
    # "Terserang" makes the photos required.
    assert sim.state.status == "asking" and sim.state.step == "photos"
    assert question.text.startswith("5/5 ")
    sim.send_media("photo", "media/p1.jpg")
    sim.tap("done")
    assert sim.state.status == "confirming_summary"


def test_brief_style() -> None:
    sim = _at_summary()
    sim.agent = AgentVoice(style="brief")
    assert sim.say("luasnya 3 ha")[0].text == "Diubah: Luas lahan *3 ha*."


def test_words_that_change_nothing_ask_to_send_or_edit_as_before() -> None:
    for said in ("oke mantap", "luasnya dihitung per petak atau semuanya?"):
        sim = _at_summary()
        (reply,) = sim.say(said)
        assert reply.text == copy.SUBMIT_FIRST, said
        assert sim.model_asked == [], said


def test_switched_off_the_summary_reads_no_sentence() -> None:
    sim = _at_summary(multi=False)
    (reply,) = sim.say("luasnya 3 ha bukan 2")
    assert reply.text == copy.SUBMIT_FIRST
    assert sim.state.answers["land_area"] == "2"


def test_a_long_sentence_the_rules_cannot_read_goes_to_the_model() -> None:
    read: list[str] = []
    sim = _at_summary(model={"farmer_name": "Bu Sari"}, read=read)
    said = "maaf tadi keliru tulis, yang punya lahan itu ibu sari istrinya"
    told = sim.say(said)[0]
    assert read == [said]
    assert sim.model_asked == [EVERY_KEY]
    assert told.text == "Sudah saya ubah: Nama petani *Bu Sari*."


def test_the_rules_reading_stands_where_it_is_sure() -> None:
    sim = _at_summary(model={"land_area": "4", "farmer_name": "Bu Sari"})
    sim.say("luasnya 3 ha bukan 2, yang punya lahan ibu sari istrinya")
    assert sim.state.answers["land_area"] == "3"
    assert sim.state.answers["farmer_name"] == "Bu Sari"
