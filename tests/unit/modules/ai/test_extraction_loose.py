"""Several answers in one chat message (multi-answer-chat.md): values placed by their field's
name, by their unit, or as an option only one field offers; the open question wins ties."""

import datetime as dt
from collections.abc import Collection

import pytest

from app.modules.ai.extraction import (
    answer_words,
    as_correction,
    example_without_name,
    extract_loose,
)
from app.modules.forms.schemas import FormDefinition
from tests.form_definitions import crop_survey

CROP = FormDefinition.model_validate(crop_survey())
TODAY = dt.date(2026, 12, 17)

# Two number fields with the same unit, a yes/no choice, a price, and a several-choice field.
FARM = FormDefinition.model_validate(
    {
        "fields": [
            {"key": "farmer", "type": "short_text", "label": "Nama petani", "question": "?"},
            {"key": "planted", "type": "number", "label": "Luas tanam", "question": "?",
             "unit": "ha"},
            {"key": "attacked", "type": "number", "label": "Luas serangan", "question": "?",
             "unit": "ha"},
            {"key": "price", "type": "number", "label": "Harga", "question": "?", "unit": "Rp"},
            {"key": "sprayed", "type": "single_choice", "label": "Sudah disemprot", "question": "?",
             "options": [{"value": "yes", "label": "Ya"}, {"value": "no", "label": "Tidak"}]},
            {"key": "pests", "type": "multi_choice", "label": "Hama", "question": "?",
             "options": [{"value": "bph", "label": "Wereng"}, {"value": "rat", "label": "Tikus"}]},
            {"key": "notes", "type": "long_text", "label": "Catatan", "question": "?"},
        ],
        "rules": [],
    }
)  # fmt: skip


def _read(
    text: str,
    open_key: str | None = "farmer_name",
    answered: Collection[str] = ("location",),
    definition: FormDefinition = CROP,
) -> dict[str, object]:
    found = extract_loose(text, definition, open_key=open_key, answered=answered, today=TODAY)
    return {key: value.value for key, value in found.values.items()}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Pak Slamet, padinya 2 ha, terserang wereng", {"land_area": "2", "condition": "infected"}),
        ("Pak Slamet 2 ha terserang", {"land_area": "2", "condition": "infected"}),
        (
            "terserang wereng, luasnya setengah hektar",
            {"condition": "infected", "land_area": "0.5"},
        ),
        ("1,5 ha perlu perhatian", {"land_area": "1.5", "condition": "attention"}),
        ("2ha, sehat", {"land_area": "2", "condition": "healthy"}),
        # Two different areas: the field gets neither.
        ("2 ha, 3 ha", {}),
        # A number without its unit could be anything.
        ("Pak Slamet, 15, sehat", {"condition": "healthy"}),
        # A typo is not placed without the field's name (it would need confirming on its own).
        ("2 ha, terserng", {"land_area": "2"}),
        # Out of range (max 500 ha): left to the question, where the bot says the limits.
        ("600 ha, sehat", {"condition": "healthy"}),
    ],
)
def test_values_placed_without_their_names(text: str, expected: dict[str, object]) -> None:
    assert _read(text) == expected


def test_values_after_their_names() -> None:
    text = "nama petani Pak Slamet luas lahan 1,5 ha kondisi tanaman perlu perhatian"
    assert _read(text, open_key=None, answered=()) == {
        "farmer_name": "Pak Slamet",
        "land_area": "1.5",
        "condition": "attention",
    }


def test_answered_fields_are_never_read_again() -> None:
    assert _read("Pak Slamet, 2 ha, sehat", answered=("location", "land_area")) == {
        "condition": "healthy"
    }


def test_open_question_wins_a_shared_unit() -> None:
    found = _read("2 ha", open_key="attacked", answered=(), definition=FARM)
    assert found == {"attacked": "2"}
    # Not the open question, two fields in ha: neither.
    assert _read("Pak Slamet, 2 ha", open_key="farmer", answered=(), definition=FARM) == {}


def test_rupiah_amount_finds_its_field() -> None:
    found = _read("Pak Slamet, Rp 15.000", open_key="farmer", answered=(), definition=FARM)
    assert found == {"price": "15000"}


def test_weak_options_need_the_field_name() -> None:
    assert _read("ya", open_key="farmer", answered=(), definition=FARM) == {}
    named = _read("sudah disemprot ya", open_key=None, answered=(), definition=FARM)
    assert named == {"sprayed": "yes"}


def test_several_choices_need_the_field_name() -> None:
    assert _read("Pak Slamet, wereng", open_key="farmer", answered=(), definition=FARM) == {}
    named = _read("hama wereng dan tikus", open_key=None, answered=(), definition=FARM)
    assert named == {"pests": ["bph", "rat"]}


def test_long_text_is_never_filled() -> None:
    assert "notes" not in _read("catatan aman semua", open_key=None, answered=(), definition=FARM)


@pytest.mark.parametrize(
    ("text", "leading", "unclear"),
    [
        ("Pak Slamet, padinya 2 ha, terserang", "Pak Slamet", None),
        # A number with its unit ends a short answer, an option word may be part of it.
        ("Pak Slamet 2 ha terserang", "Pak Slamet", None),
        ("Tani Sehat Makmur", None, "Tani"),
        ("2 ha, sehat", None, None),
    ],
)
def test_words_before_the_first_value(text: str, leading: str | None, unclear: str | None) -> None:
    found = extract_loose(text, CROP, open_key="farmer_name", answered=(), today=TODAY)
    assert (found.leading, found.unclear_leading) == (leading, unclear)


def test_examples_for_the_hint() -> None:
    fields = {f.key: f for f in CROP.fields}
    assert example_without_name(fields["land_area"]) == "2 ha"
    assert example_without_name(fields["condition"]) == "Sehat"
    assert example_without_name(fields["farmer_name"]) is None
    assert example_without_name(next(f for f in FARM.fields if f.key == "sprayed")) is None


# --- What the rules leave unread (phase 2: worth a language model's reading) ------------------


@pytest.mark.parametrize(
    ("text", "rest"),
    [
        ("Pak Slamet, padinya 2 ha, terserang wereng", "padinya wereng"),
        ("Pak Slamet, 2 ha, terserang ya", "ya"),
        ("lahan pak slamet 2 ha, kena wereng parah", "kena wereng parah"),
        # Nothing placed: the whole message.
        ("Haji Ahmad Sutrisno", "Haji Ahmad Sutrisno"),
    ],
)
def test_the_words_left_unread(text: str, rest: str) -> None:
    found = extract_loose(text, CROP, open_key="farmer_name", answered=(), today=TODAY)
    assert found.rest == rest


def test_words_that_hold_no_answer_are_not_counted() -> None:
    assert answer_words("ya sih, kira-kira") == 0
    assert answer_words("padinya wereng") == 2


def test_leading_words_that_hold_no_answer_are_not_the_open_questions_answer() -> None:
    found = extract_loose("kira2 setengah hektar", CROP, open_key="farmer_name", answered=())
    assert found.leading is None and found.unclear_leading is None
    assert found.values["land_area"].value == "0.5"


# --- Corrections at the summary (phase 3) -----------------------------------------------------


@pytest.mark.parametrize(
    ("said", "read"),
    [
        # The old value after "bukan" goes, up to a separator or the new value.
        ("luasnya 3 ha bukan 2 ha", "luas nya 3 ha"),
        ("nama petani Bu Sari bukan Pak Slamet", "nama petani Bu Sari"),
        ("kondisinya bukan sehat tapi terserang", "kondisi nya terserang"),
        # Words that only say an answer is wrong.
        ("nama petaninya salah, harusnya Bu Sari", "nama petani nya Bu Sari"),
        ("ganti nama petani jadi Bu Sari", "nama petani Bu Sari"),
        ("yang benar luasnya 1,5 ha", "luas nya 1,5 ha"),
        # Short words ending in "nya" stay whole.
        ("punya Bu Sari", "punya Bu Sari"),
    ],
)
def test_a_correction_as_the_reader_reads_it(said: str, read: str) -> None:
    assert as_correction(said) == read


def test_a_field_name_is_not_left_unread() -> None:
    found = extract_loose("nama petani Bu Sari, 2 ha", CROP, open_key=None, answered=())
    assert found.rest == ""
