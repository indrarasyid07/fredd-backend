"""Jawab sekaligus, phase 2 (multi-answer-chat.md): a language model reads a long message the
rules did not read whole; a photo's caption gives values; with several topics the message waits
for the topic to be chosen."""

from collections.abc import Mapping

from app.modules.conversations.engine import copy
from app.modules.conversations.engine.simulator import SimTopic, Simulator
from app.modules.conversations.engine.types import ConversationState
from app.modules.conversations.models import Message
from app.modules.conversations.reporting import to_inbound
from app.modules.forms.schemas import FormDefinition
from tests.form_definitions import crop_survey

CODE = "K7M29QXA"
OTHER_CODE = "P4R8T2WX"
CROP = FormDefinition.model_validate(crop_survey())
EVERY_KEY = ("farmer_name", "land_area", "condition")


class Model:
    """The language model: answers every reading with `values`, and remembers what it read."""

    def __init__(self, values: Mapping[str, str]) -> None:
        self.values = values
        self.read: list[tuple[tuple[str, ...], str]] = []

    def __call__(self, keys: tuple[str, ...], said: str) -> Mapping[str, str]:
        self.read.append((keys, said))
        return self.values


def _sim(model: Model | None = None, multi: bool = True) -> Simulator:
    topic = SimTopic("t1", "Dinas Pertanian · Survei", CROP, CODE)
    sim = Simulator(topics=[topic], multi_answers=multi, read_many=model)
    sim.say("GABUNG K7M2-9QXA")
    sim.share_location(-6.9, 107.6, 8)
    assert sim.state.step == "farmer_name"
    return sim


def _batch(sim: Simulator) -> dict[str, str]:
    return {v["key"]: v["display"] for v in (sim.state.batch or {})["values"]}


# --- A language model reads a long message ------------------------------------------------------


def test_a_long_message_the_rules_cannot_place_is_read_by_the_model() -> None:
    model = Model({"farmer_name": "Pak Slamet", "land_area": "2", "condition": "infected"})
    sim = _sim(model)
    said = "lahannya pak slamet kira-kira dua hektaran kena hama"
    replies = sim.say(said)
    assert model.read == [(EVERY_KEY, said)]
    assert _batch(sim) == {
        "farmer_name": "Pak Slamet",
        "land_area": "2 ha",
        "condition": "Terserang",
    }
    assert replies[-1].text.startswith("Saya catat:")
    sim.tap("batch:yes")
    assert sim.state.answers["condition"] == "infected" and sim.state.step == "photos"


def test_the_rules_reading_stands_where_it_is_sure() -> None:
    # The model disagrees on the area and the condition; the rules found both by their unit and
    # their option, so their reading is the one confirmed.
    model = Model({"farmer_name": "Pak Slamet", "land_area": "3", "condition": "healthy"})
    sim = _sim(model)
    sim.say("Pak Slamet, padinya 2 ha, terserang wereng")
    assert _batch(sim) == {
        "farmer_name": "Pak Slamet",
        "land_area": "2 ha",
        "condition": "Terserang",
    }


def test_the_model_tells_the_name_from_the_words_around_it() -> None:
    sim = _sim(Model({"farmer_name": "Pak Slamet", "land_area": "2"}))
    sim.say("lahan pak slamet 2 ha, kena wereng parah")
    assert _batch(sim) == {"farmer_name": "Pak Slamet", "land_area": "2 ha"}


def test_leading_words_the_model_finds_no_name_in_are_dropped() -> None:
    sim = _sim(Model({"land_area": "2"}))
    sim.say("lahannya yang di blok barat 2 ha, kena wereng parah")
    assert _batch(sim) == {"land_area": "2 ha"}
    sim.tap("batch:yes")
    assert sim.state.step == "farmer_name" and "farmer_name" not in sim.state.answers


def test_the_model_finding_nothing_keeps_the_rules_reading() -> None:
    for values in ({}, {"farmer_name": "Pak Slamet", "land_area": "2"}):
        sim = _sim(Model(values))
        sim.say("Pak Slamet, padinya 2 ha, terserang wereng")
        assert _batch(sim) == {
            "farmer_name": "Pak Slamet",
            "land_area": "2 ha",
            "condition": "Terserang",
        }


def test_the_model_reading_only_the_open_question_is_confirmed_as_before() -> None:
    model = Model({"land_area": "0.5"})
    sim = _sim(model)
    sim.say("Pak Slamet")
    replies = sim.say("kurang lebih separuh dari sawah bapaknya kemarin")
    assert model.read == [
        (("land_area", "condition"), "kurang lebih separuh dari sawah bapaknya kemarin")
    ]
    assert sim.state.batch is None
    assert sim.state.pending is not None and sim.state.pending["value"] == "0.5"
    assert "0,5 ha" in replies[-1].text


def test_answered_fields_are_not_read_again() -> None:
    model = Model({"farmer_name": "Bu Sari", "condition": "healthy"})
    sim = _sim(model)
    sim.say("Pak Slamet")
    sim.say("dua hektaran kurang lebih, tanamannya sehat semua")
    assert model.read[0][0] == ("land_area", "condition")
    assert "farmer_name" not in _batch(sim)
    assert sim.state.answers["farmer_name"] == "Pak Slamet"


def test_messages_read_whole_by_the_rules_do_not_ask_the_model() -> None:
    for said in (
        "Pak Slamet",
        "Pak Slamet, 2 ha, terserang ya",  # "ya" holds no answer
        "Haji Ahmad Sutrisno bin Abdul Karim",  # a whole name within the short-text limit
        "2 ha sehat",
    ):
        model = Model({"farmer_name": "x"})
        sim = _sim(model)
        sim.say(said)
        assert model.read == [], said
        assert sim.model_asked == [], said


def test_a_question_is_not_read_for_values() -> None:
    sim = _sim(Model({"farmer_name": "x"}))
    sim.say("luasnya dihitung per petak atau semuanya ya?")
    assert sim.model_asked == []


def test_the_model_is_not_asked_when_the_feature_is_off() -> None:
    model = Model({"farmer_name": "Pak Slamet", "land_area": "2"})
    sim = _sim(model, multi=False)
    sim.say("lahan pak slamet 2 ha, kena wereng parah")
    assert sim.model_asked == [] and sim.state.batch is None


def test_a_long_answer_to_the_last_open_field_does_not_ask_the_model() -> None:
    sim = _sim(Model({"condition": "healthy"}))
    sim.say("Pak Slamet")
    sim.say("2")
    sim.say("kondisinya sehat semua tidak ada masalah sama sekali")
    assert sim.model_asked == []  # nothing else is left to answer


# --- A photo's caption -------------------------------------------------------------------------


def _photo_first() -> FormDefinition:
    data = crop_survey()
    fields = data["fields"]
    data["fields"] = [fields[0], fields[4], *fields[1:4]]
    return FormDefinition.model_validate(data)


def test_a_caption_on_the_photo_question_fills_the_fields_after_it() -> None:
    topic = SimTopic("t1", "Survei", _photo_first(), CODE)
    sim = Simulator(topics=[topic], multi_answers=True)
    sim.say("GABUNG K7M2-9QXA")
    sim.share_location(-6.9, 107.6, 8)
    assert sim.state.step == "photos"
    replies = sim.send_media("photo", "media/p1.jpg", caption="Pak Slamet, 2 ha, terserang")
    # No question is open for the name, so it is only placed with its field's name.
    assert replies[0].text == copy.caption_read(
        [("Luas lahan", "2 ha"), ("Kondisi tanaman", "Terserang")]
    )
    assert sim.state.ai_suggested.keys() == {"land_area", "condition"}
    sim.tap("done")
    assert sim.state.step == "farmer_name" and sim.state.pending is None
    asked = sim.say("Pak Slamet")[-1]
    assert sim.state.pending == {"field": "land_area", "value": "2", "display": "2 ha"}
    assert "2 ha" in asked.text


def test_a_caption_on_a_photo_before_mulai_fills_the_report_it_starts() -> None:
    sim = _sim()
    sim.state = ConversationState(status="idle", topic_id="t1")
    replies = sim.send_media("photo", "media/p1.jpg", caption="2 ha, terserang")
    assert sim.state.answers["photos"] == ["media/p1.jpg"]
    assert copy.caption_read([("Luas lahan", "2 ha"), ("Kondisi tanaman", "Terserang")]) in [
        r.text for r in replies
    ]
    assert sim.state.ai_suggested.keys() == {"land_area", "condition"}
    assert sim.state.held_text is None


def test_a_caption_is_not_read_when_the_feature_is_off() -> None:
    topic = SimTopic("t1", "Survei", _photo_first(), CODE)
    sim = Simulator(topics=[topic], multi_answers=False)
    sim.say("GABUNG K7M2-9QXA")
    sim.share_location(-6.9, 107.6, 8)
    replies = sim.send_media("photo", "media/p1.jpg", caption="Pak Slamet, 2 ha, terserang")
    assert sim.state.ai_suggested == {}
    assert all("keterangan" not in r.text for r in replies)


def test_a_caption_is_never_read_as_a_command_or_an_answer() -> None:
    sim = _sim()
    sim.say("Pak Slamet")
    sim.send_media("photo", "media/p1.jpg", caption="batal")
    assert sim.state.status == "asking" and sim.state.step == "land_area"


# --- Several topics: the message waits for the topic -------------------------------------------


def _two_topics() -> Simulator:
    crop = SimTopic("t1", "Survei Tanaman", CROP, CODE)
    other = SimTopic("t2", "Survei Lain", FormDefinition.model_validate(crop_survey()), OTHER_CODE)
    sim = Simulator(topics=[crop, other], multi_answers=True)
    sim.say("GABUNG K7M2-9QXA")
    sim.say("GABUNG P4R8-T2WX")
    sim.state = ConversationState(status="idle")
    return sim


def test_with_several_topics_the_message_is_read_once_the_topic_is_chosen() -> None:
    sim = _two_topics()
    picker = sim.say("lapor, Pak Slamet 2 ha terserang")[-1]
    assert picker.text == copy.CHOOSE_TOPIC
    assert sim.state.held_text == "lapor, Pak Slamet 2 ha terserang"
    replies = sim.tap("topic:t1")
    assert "Saya catat:" in replies[-1].text
    assert _batch(sim) == {"land_area": "2 ha", "condition": "Terserang"}
    assert sim.state.held_text is None
    sim.tap("batch:yes")
    assert sim.state.step == "location"


def test_a_held_message_without_values_starts_the_report_as_usual() -> None:
    sim = _two_topics()
    sim.say("halo")
    replies = sim.tap("topic:t1")
    assert sim.state.batch is None and sim.state.step == "location"
    assert "Di mana lahan" in replies[-1].text


def test_commands_are_not_held() -> None:
    sim = _two_topics()
    sim.say("mulai")
    assert sim.state.status == "choosing_form" and sim.state.held_text is None


def test_a_stored_photo_brings_its_caption_apart_from_text() -> None:
    stored = Message(kind="photo", body="Pak Slamet, 2 ha", payload={"file_id": "f1"})
    inbound = to_inbound(stored)
    assert inbound is not None
    assert inbound.caption == "Pak Slamet, 2 ha" and inbound.text is None
