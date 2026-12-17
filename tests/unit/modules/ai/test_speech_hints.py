"""The speech hint (speech_hints.py): built from the topic's form and the organization's own names,
the question being asked last, and cut from the least likely words when too long."""

from types import SimpleNamespace
from typing import Any

from app.modules.ai import speech, speech_hints
from app.modules.ai.speech import OpenAISpeechToText
from app.modules.forms.schemas import FormDefinition

CROPS = {
    "fields": [
        {"key": "farmer", "type": "short_text", "label": "Nama petani",
         "question": "Siapa nama petaninya?"},
        {"key": "pest", "type": "multi_choice", "label": "Hama",
         "question": "Hama apa yang menyerang?", "voice_cues": ["OPT"],
         "options": [{"value": "wereng", "label": "Wereng coklat"},
                     {"value": "tikus", "label": "Tikus"},
                     {"value": "ulat", "label": "Ulat grayak"}]},
        {"key": "area", "type": "number", "label": "Luas lahan", "question": "Berapa luasnya?",
         "unit": "ha", "unit_aliases": ["hektar", "bau"]},
        {"key": "photo", "type": "photo", "label": "Foto lahan", "question": "Kirim fotonya"},
        {"key": "yield", "type": "number", "label": "Hasil", "question": "-",
         "formula": "area * 5"},
    ],
    "rules": [],
}  # fmt: skip
DEFINITION = FormDefinition.model_validate(CROPS)


def test_the_question_being_asked_comes_last_with_its_options() -> None:
    hint = speech_hints.build("Pemantauan Hama", DEFINITION, asking="pest")
    assert hint.text.startswith("Laporan lapangan Pemantauan Hama:")
    assert hint.text.endswith(
        "Pertanyaan: Hama apa yang menyerang? Pilihan: Wereng coklat, Tikus, Ulat grayak, OPT."
    )
    # The other spoken fields, with their units and the words said for them.
    assert "Isian: Nama petani; Luas lahan (ha, hektar, bau)." in hint.text


def test_fields_nobody_says_are_left_out() -> None:
    hint = speech_hints.build("Pemantauan Hama", DEFINITION)
    assert "Foto lahan" not in hint.text  # a photo is sent, not said
    assert "Hasil" not in hint.text  # computed, never asked
    assert "Pertanyaan" not in hint.text  # nothing asked: every field weighs the same


def test_organization_names_and_the_last_answer_are_hinted() -> None:
    hint = speech_hints.build(
        "Pemantauan Hama",
        DEFINITION,
        asking="farmer",
        remembered="Pak Darmo",
        vocabulary=["Poktan Sri Rejeki", "pari", "Pari"],
    )
    assert "Istilah: Poktan Sri Rejeki, pari." in hint.text  # repeated names once
    assert hint.text.endswith("Pertanyaan: Siapa nama petaninya? Kata: Pak Darmo.")


def test_a_long_hint_drops_the_least_likely_words_first() -> None:
    vocabulary = [f"Kelompok Tani Nomor {i}" for i in range(60)]
    hint = speech_hints.build("Pemantauan Hama", DEFINITION, asking="pest", vocabulary=vocabulary)
    assert len(hint.text) <= speech_hints.MAX_CHARS
    assert "Kelompok Tani Nomor 0," in hint.text  # the most likely names stay
    assert "Kelompok Tani Nomor 59" not in hint.text
    assert hint.text.endswith("Ulat grayak, OPT.")  # the question is never cut


def test_a_long_question_keeps_its_start() -> None:
    long = {**CROPS["fields"][0], "question": "Siapa nama petaninya? " + "Tolong lengkap. " * 20}
    definition = FormDefinition.model_validate({"fields": [long], "rules": []})
    hint = speech_hints.build("Uji", definition, asking="farmer")
    question = hint.text.split("Pertanyaan: ")[1]
    assert question.startswith("Siapa nama petaninya?") and question.endswith("…")
    assert len(question) <= speech_hints.QUESTION_CHARS + 1


def test_without_a_form_only_the_topic_is_hinted() -> None:
    hint = speech_hints.build("Kunjungan", None)
    assert hint.text == "Laporan lapangan Kunjungan: angka, satuan, tanggal dan nama."
    hint = speech_hints.build("Laporan  Kesehatan Ternak", None)
    assert hint.text == "Laporan Kesehatan Ternak: angka, satuan, tanggal dan nama."


def test_options_said_in_a_row_are_an_answer_not_the_hint_read_back() -> None:
    hint = speech_hints.build("Pemantauan Hama", DEFINITION, asking="pest")
    assert not speech.is_hint_echo("Wereng coklat, tikus, ulat grayak", hint)
    assert speech.is_hint_echo("Pertanyaan: Hama apa yang menyerang?", hint)
    assert speech.is_hint_echo("Hama apa yang menyerang? Pilihan: Wereng coklat", hint)
    assert speech.is_hint_echo(hint.text, hint)


class _Recorder:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return SimpleNamespace(text=self.text)


async def test_the_hint_is_sent_as_the_prompt() -> None:
    hint = speech_hints.build("Pemantauan Hama", DEFINITION, asking="pest")
    recorder = _Recorder("wereng coklat sama tikus")
    client = SimpleNamespace(audio=SimpleNamespace(transcriptions=recorder))
    stt = OpenAISpeechToText(client, "gpt-4o-mini-transcribe")  # type: ignore[arg-type]
    transcript = await stt.transcribe(b"OggS\x00audio", "audio/ogg", hint=hint)
    assert transcript.text == "wereng coklat sama tikus"
    assert recorder.calls[0]["prompt"] == hint.text


async def test_without_a_hint_the_general_one_is_sent() -> None:
    recorder = _Recorder("Satu hektar.")
    client = SimpleNamespace(audio=SimpleNamespace(transcriptions=recorder))
    stt = OpenAISpeechToText(client, "gpt-4o-mini-transcribe")  # type: ignore[arg-type]
    await stt.transcribe(b"OggS\x00audio", "audio/ogg")
    assert recorder.calls[0]["prompt"] == speech_hints.DEFAULT.text
