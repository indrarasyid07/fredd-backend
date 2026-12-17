"""The words a voice note is likely to hold, sent with it to the speech model as its prompt.

Without them the model writes what an ordinary Indonesian sentence would hold: a crop's local
name, a farmer group or an option label comes back as a similar common word, and the answer no
longer matches. The hint is built for each voice note from the topic's form and the
organization's own reference data, the question being asked last: Whisper-style models only read
the end of a long prompt (224 tokens), so what is cut for length is the least likely to be said.
Plain text, the same for every provider that takes a prompt.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.modules.forms.constants import SPOKEN_TYPES
from app.modules.forms.schemas import FieldDefinition, FormDefinition

# About 200 Whisper tokens of Indonesian, under the 224 the model reads.
MAX_CHARS = 600
# A long question keeps its start: the words after this are rarely the ones said back.
QUESTION_CHARS = 160
# Each field adds at most this many option labels and other words.
WORDS_PER_FIELD = 12


@dataclass(frozen=True)
class SpeechHint:
    text: str
    # Words of the listed terms (options, units, local names): an answer can repeat several of
    # them in a row, so a transcript made only of these is never taken for the hint read back.
    terms: frozenset[str] = field(default_factory=frozenset)


# Used when there is no topic to build from (and by the diagnostics check).
DEFAULT = SpeechHint(
    "Laporan lapangan penyuluh pertanian: nama petani, luas lahan dalam hektar, "
    "kondisi tanaman, hama dan penyakit, padi, jagung, cabai, angka dan tanggal."
)


def words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def _unique(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    kept: list[str] = []
    for item in items:
        item = " ".join(item.split())
        if item and item.lower() not in seen:
            seen.add(item.lower())
            kept.append(item)
    return kept


def _said_words(f: FieldDefinition) -> list[str]:
    """Words an answer to this field may contain: its options, the other names for it, its
    unit and the words said for the unit."""
    unit = [f.unit] if f.unit else []
    options = [o.label for o in f.options]
    return _unique([*options, *f.voice_cues, *unit, *f.unit_aliases])[:WORDS_PER_FIELD]


def _field_item(f: FieldDefinition) -> str:
    said = _said_words(f)
    return f"{f.label} ({', '.join(said)})" if said else f.label


def _question(f: FieldDefinition) -> str:
    question = " ".join(f.question.split())
    if len(question) > QUESTION_CHARS:
        question = question[:QUESTION_CHARS].rsplit(" ", 1)[0] + "…"
    return question


@dataclass
class _Section:
    label: str
    items: list[str]
    separator: str = ", "

    def text(self) -> str:
        return f"{self.label}: {self.separator.join(self.items)}." if self.items else ""


def build(
    topic: str,
    definition: FormDefinition | None,
    *,
    asking: str | None = None,
    remembered: str | None = None,
    vocabulary: Sequence[str] = (),
) -> SpeechHint:
    """The hint for a voice note in a topic. `asking`: the key of the field being asked, whose
    question and words go last; `remembered`: the worker's answer to it in the last report;
    `vocabulary`: the organization's own names (farmer groups, commodities and their aliases),
    most likely first."""
    fields = [f for f in (definition.fields if definition else []) if f.asked]
    fields = [f for f in fields if f.type in SPOKEN_TYPES]
    current = next((f for f in fields if f.key == asking), None)
    others = [f for f in fields if f is not current]

    terms: set[str] = set()
    for item in [
        *vocabulary,
        *(f.label for f in fields),
        *(w for f in fields for w in _said_words(f)),
    ]:
        terms.update(words(item))
    if remembered:
        terms.update(words(remembered))

    # Least likely to be said first: cut from the front when the hint is too long.
    sections = [
        _Section("Istilah", _unique(vocabulary)),
        _Section("Isian", [_field_item(f) for f in others], "; "),
    ]
    closing = ""
    if current is not None:
        said = _unique([*([remembered] if remembered else []), *_said_words(current)])
        closing = f"Pertanyaan: {_question(current)}"
        sections.append(_Section("Pilihan" if current.options else "Kata", said))

    topic = " ".join(topic.split())
    # "Laporan Kesehatan Ternak" already says what it is.
    named = topic if topic.lower().startswith("laporan") else f"Laporan lapangan {topic}"
    opening = f"{named}: angka, satuan, tanggal dan nama."

    def text() -> str:
        parts = [
            opening,
            *(s.text() for s in sections[:2]),
            closing,
            *(s.text() for s in sections[2:]),
        ]
        return " ".join(p for p in parts if p)

    hint = text()
    while len(hint) > MAX_CHARS:
        section = next((s for s in sections if s.items), None)
        if section is None:
            break
        section.items.pop()
        hint = text()
    return SpeechHint(hint[:MAX_CHARS], frozenset(terms))
