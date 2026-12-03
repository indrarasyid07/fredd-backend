"""The wizard's "cara menjawab" per question (roadmap 2.10) as the engine applies it."""

from typing import Any

from app.modules.conversations.engine import copy
from app.modules.conversations.engine.simulator import SimTopic, Simulator
from app.modules.forms.schemas import FormDefinition

CODE = "K7M29QXA"
OPTIONS = [{"value": "sehat", "label": "Sehat"}, {"value": "terserang", "label": "Terserang"}]


def _sim(**condition: Any) -> Simulator:
    definition = {
        "fields": [
            {"key": "area", "type": "number", "label": "Luas", "question": "Berapa luasnya?",
             "unit": "ha", "answer_modes": ["type"]},
            {"key": "condition", "type": "single_choice", "label": "Kondisi",
             "question": "Bagaimana kondisinya?", "options": OPTIONS, **condition},
        ],
        "rules": [],
    }  # fmt: skip
    topic = SimTopic("t1", "Dinas · Survei", FormDefinition.model_validate(definition), CODE)
    return Simulator(topics=[topic])


def test_no_modes_means_every_way() -> None:
    sim = _sim()
    sim.say(CODE)
    question = sim.say("2")[0]
    assert [b.label for b in question.buttons] == ["Sehat", "Terserang"]


def test_choices_without_buttons_are_listed_to_type() -> None:
    sim = _sim(answer_modes=["type"])
    sim.say(CODE)
    question = sim.say("2")[0]
    assert question.buttons == () and "1. Sehat\n2. Terserang" in question.text
    sim.say("terserang")
    assert sim.state.answers["condition"] == "terserang"


def test_buttons_only_still_reads_a_typed_option() -> None:
    sim = _sim(answer_modes=["choose"])
    sim.say(CODE)
    assert [b.label for b in sim.say("2")[0].buttons] == ["Sehat", "Terserang"]
    sim.say("sehat")
    assert sim.state.answers["condition"] == "sehat"


def test_voice_is_refused_where_it_is_turned_off() -> None:
    sim = _sim(answer_modes=["choose", "voice"])
    sim.say(CODE)
    assert sim.speak("dua hektar")[0].text == copy.TYPE_INSTEAD  # "Luas" allows typing only
    assert "area" not in sim.state.answers
    sim.say("2")
    sim.speak("sehat")  # "Kondisi" allows voice
    assert sim.state.answers["condition"] == "sehat"
