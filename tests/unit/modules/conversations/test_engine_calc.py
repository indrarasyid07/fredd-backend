"""The bot with computed fields, specification limits and fields left to a person."""

from app.modules.conversations.engine import copy
from app.modules.conversations.engine.simulator import SimTopic, Simulator
from app.modules.forms.schemas import FormDefinition
from tests.unit.modules.forms.test_calc import clinic

CODE = "K7M29QXA"


def _sim() -> Simulator:
    topic = SimTopic("t1", "Klinik · Catatan pasien", FormDefinition.model_validate(clinic()), CODE)
    sim = Simulator(topics=[topic])
    sim.say("GABUNG K7M2-9QXA")
    return sim


def test_computed_and_human_fields_are_not_asked() -> None:
    sim = _sim()
    first = sim.channel.sent[-1]
    assert "1/3" in first.text  # spesies, berat, suhu: dosis is computed, asesmen is the vet's
    sim.tap("opt:kucing")
    sim.say("4,2")
    replies = sim.say("38,5")
    summary = replies[-1].text
    assert "Dosis: *0,42 mg*" in summary
    assert f"Asesmen: *{copy.HUMAN_ONLY_PENDING}*" in summary
    sim.tap("submit")
    (report,) = sim.reports
    assert report["answers"]["dosis"] == "0.42"
    assert "asesmen" not in report["answers"]
    # Waits for the vet's assessment: in the review queue until then.
    assert report["needs_review"] and "human_only:asesmen" in report["review_reasons"]


def test_out_of_spec_is_kept_noted_and_reviewed() -> None:
    sim = _sim()
    sim.tap("opt:kucing")
    sim.say("4")
    replies = sim.say("39,4")  # a cat: 38,1–39,2 °C
    assert replies[0].text.startswith("Catatan: Suhu *39,4 °C* di luar batas 38,1–39,2 °C.")
    assert f"Suhu: *39,4 °C {copy.OUT_OF_SPEC_MARK}*" in replies[-1].text
    sim.tap("submit")
    assert "out_of_spec:suhu" in sim.reports[0]["review_reasons"]


def test_editing_an_input_recomputes() -> None:
    sim = _sim()
    sim.tap("opt:anjing")
    sim.say("10")
    sim.say("38")
    sim.tap("edit")
    sim.tap("edit:berat")
    replies = sim.say("12")
    assert "Dosis: *1,2 mg*" in replies[-1].text


def test_only_asked_fields_can_be_edited() -> None:
    sim = _sim()
    sim.tap("opt:kucing")
    sim.say("4")
    sim.say("38,5")
    menu = sim.tap("edit")[-1]
    assert [b.value for b in menu.buttons] == ["edit:spesies", "edit:berat", "edit:suhu"]
    sim.tap("edit:dosis")  # an old or forged button: not asked, still at the summary
    assert sim.state.status == "confirming_summary"
