"""Reading several field values out of one spoken sentence (roadmap 12.1, Voice Lab).

    "Sampel S-2041, pH 6,8, suhu 25 derajat, volume 50 mililiter"
      → sample = "S-2041", ph = 6.8, temp = 25 (°C), volume = 50 (mL)

Deterministic, no network: each field is found by its cues (its label, its key, and the spoken
examples an admin adds in roadmap 12.2), and the words up to the next cue are read with the
same parsers as the chat (numbers, choices, dates). Every value carries a confidence; anything
below `CONFIDENT` is asked again (roadmap 12.3), never silently kept. A language model may later
read what this cannot (roadmap 12.7), still under the same rule.
"""

import datetime as dt
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

from app.modules.conversations.engine.parsers import (
    DEFAULT_UNITS,
    Choice,
    ParsedNumber,
    parse_choice,
    parse_date,
    parse_multi_choice,
    parse_number,
    parse_yes_no,
)
from app.modules.forms.constants import SPOKEN_TYPES
from app.modules.forms.schemas import DraftFormDefinition, FieldDefinition, FormDefinition

# At or above: kept as heard. Below: the analyst is asked to confirm or repeat.
CONFIDENT = 0.7
# More words than this in a short text answer, or a comma, and it is doubtful.
SHORT_TEXT_WORDS = 6

# Units said in labs, on top of the chat's (ha, kg, °C, rupiah...). Alias → unit code.
LAB_UNITS: dict[str, str] = {
    "ml": "ml",
    "mililiter": "ml",
    "milliliter": "ml",
    "liter": "l",
    "mg": "mg",
    "miligram": "mg",
    "milligram": "mg",
    "gram": "g",
    "mikroliter": "ul",
    "µl": "ul",
    "ul": "ul",
    "ppm": "ppm",
    "mg/l": "mg_l",
    "persen": "percent",
    "%": "percent",
    "rpm": "rpm",
    "menit": "minute",
    "detik": "second",
    "jam": "hour",
    "kelvin": "kelvin",
    "mol": "mol",
    "molar": "molar",
}
UNITS = {**DEFAULT_UNITS, **LAB_UNITS}

# Words between a cue and its value that carry nothing ("pH-nya adalah 6,8").
_FILLER = re.compile(r"^(?:(?:nya|adalah|yaitu|ialah|sebesar|=|:)(?:\s+|$|(?=\d)))+", re.IGNORECASE)
_TRIM = " ,.;:-–—\t"
# A minus sign is a dash right before a digit ("suhu -20 derajat"); it is kept by `_trim`.
_NEGATIVE = re.compile(r"^[-−]\d")


def _trim(words: str) -> str:
    """The words without separators around them, keeping a leading minus sign."""
    trimmed = words.strip(_TRIM)
    return "-" + trimmed if _NEGATIVE.match(words.strip()) else trimmed


@dataclass(frozen=True)
class ExtractedValue:
    field_key: str
    # Stored like a chat answer: numbers as decimal strings, choices as their value (a list for
    # multiple choice), dates as ISO strings, text as said.
    value: Any
    display: str
    confidence: float
    # The words this value was read from, for highlighting in the transcript.
    heard: str
    # Why the confidence is low, for the question asked again; None when confident.
    doubt: str | None = None


@dataclass
class Extraction:
    values: list[ExtractedValue] = field(default_factory=list)
    # Required fields that were not said at all.
    missing: list[str] = field(default_factory=list)

    def value(self, key: str) -> ExtractedValue | None:
        return next((v for v in self.values if v.field_key == key), None)

    @property
    def unsure(self) -> list[ExtractedValue]:
        return [v for v in self.values if v.confidence < CONFIDENT]


def unit_code(unit: str | None) -> str | None:
    """A field's unit ("°C", "mL", "ha") as the code spoken units map to."""
    if not unit:
        return None
    return UNITS.get(unit.strip().lower(), unit.strip().lower())


def extract(
    text: str,
    definition: FormDefinition | DraftFormDefinition,
    *,
    cues: Mapping[str, Sequence[str]] | None = None,
    today: dt.date | None = None,
) -> Extraction:
    """Every field value said in `text`. Each field's `voice_cues` and `unit_aliases` (roadmap
    12.2) are used; `cues` adds more spoken names per field key."""
    said = re.sub(r"\s+", " ", text).strip()
    fields = [f for f in definition.fields if f.type in SPOKEN_TYPES and f.asked]
    found = _locate(said, fields, cues or {})
    out = Extraction()
    for i, (_start, end, f) in enumerate(found):
        stop = found[i + 1][0] if i + 1 < len(found) else len(said)
        words = _trim(_FILLER.sub("", _trim(said[end:stop])))
        value = _read(f, words, today or dt.date.today())
        if value is not None:
            out.values.append(value)
    heard = {v.field_key for v in out.values}
    out.missing = [
        f.key for f in definition.fields if f.required and f.asked and f.key not in heard
    ]
    return out


def _cues(f: FieldDefinition, extra: Sequence[str]) -> list[str]:
    names = [f.label, f.key.replace("_", " "), *f.voice_cues, *extra]
    return sorted({n.strip().lower() for n in names if n.strip()}, key=len, reverse=True)


def _locate(
    said: str, fields: list[FieldDefinition], cues: Mapping[str, Sequence[str]]
) -> list[tuple[int, int, FieldDefinition]]:
    """(start, end, field) of the first cue of each field, in the order spoken. Longer cues win
    over shorter ones they overlap ("suhu ruang" before "suhu")."""
    candidates: list[tuple[int, int, FieldDefinition]] = []
    for f in fields:
        for cue in _cues(f, cues.get(f.key, ())):
            pattern = re.compile(rf"(?<![\w]){re.escape(cue)}(?![\w])", re.IGNORECASE)
            candidates.extend((m.start(), m.end(), f) for m in pattern.finditer(said))
    candidates.sort(key=lambda c: (c[0], -(c[1] - c[0])))
    taken: list[tuple[int, int, FieldDefinition]] = []
    seen: set[str] = set()
    for start, end, f in candidates:
        if f.key in seen or any(start < e and end > s for s, e, _ in taken):
            continue
        taken.append((start, end, f))
        seen.add(f.key)
    return sorted(taken, key=lambda c: c[0])


def read_value(
    f: FieldDefinition, words: str, today: dt.date | None = None
) -> ExtractedValue | None:
    """One field's value from words already known to be its answer (a supervisor's correction,
    roadmap 12.5), read with the same rules as a spoken sentence."""
    return _read(f, _trim(words), today or dt.date.today())


def _read(f: FieldDefinition, words: str, today: dt.date) -> ExtractedValue | None:
    if not words:
        return None
    if f.type == "number":
        return _number(f, words)
    if f.type in ("single_choice", "multi_choice"):
        return _choice(f, words)
    if f.type == "datetime":
        day = parse_date(words, today=today)
        if day is None:
            return ExtractedValue(f.key, None, words, 0.0, words, "Tanggal tidak terbaca")
        return ExtractedValue(f.key, day.isoformat(), day.strftime("%d/%m/%Y"), 0.9, words)
    if f.type == "short_text" and ("," in words or len(words.split()) > SHORT_TEXT_WORDS):
        # A short answer (a sample number, a name) that ran on: it likely swallowed the next
        # values because their names were not recognised ("S-9 asamnya netral tujuh, ...").
        return ExtractedValue(f.key, words, words, 0.5, words, "Sepertinya ikut terbawa kata lain")
    # Free text is kept as said; it is never wrong, only possibly misheard.
    return ExtractedValue(f.key, words, words, 0.75, words)


def _number(f: FieldDefinition, words: str) -> ExtractedValue:
    expected = unit_code(f.unit)
    # Words the admin listed for this field's unit ("derajat") mean exactly that unit.
    own = {a.lower(): expected for a in f.unit_aliases if expected}
    parsed = parse_number(words, {**LAB_UNITS, **own})
    if parsed is None:
        return ExtractedValue(f.key, None, words, 0.0, words, "Angka tidak terbaca")
    text = f"{parsed.value.normalize():f}"
    display = text.replace(".", ",") + (f" {f.unit}" if f.unit else "")
    if parsed.unit and expected and parsed.unit != expected:
        doubt = f"Satuan yang terdengar bukan {f.unit}"
        return ExtractedValue(f.key, text, display, 0.4, words, doubt)
    if f.min is not None and parsed.value < f.min or f.max is not None and parsed.value > f.max:
        return ExtractedValue(f.key, text, display, 0.5, words, "Di luar batas isian")
    # A unit said and matching is the surest; none said is still likely right.
    confidence = 0.95 if parsed.unit and expected else 0.85
    return ExtractedValue(f.key, text, display, confidence, words)


def _choice(f: FieldDefinition, words: str) -> ExtractedValue:
    options = [Choice(o.value, o.label) for o in f.options]
    if f.type == "multi_choice":
        result = parse_multi_choice(words, options)
        if not result.matches:
            return ExtractedValue(f.key, None, words, 0.0, words, "Pilihan tidak dikenali")
        values = [m.value for m in result.matches]
        display = ", ".join(m.label for m in result.matches)
        unsure = result.unknown or any(m.needs_confirmation for m in result.matches)
        doubt = "Sebagian pilihan tidak dikenali" if unsure else None
        return ExtractedValue(f.key, values, display, 0.5 if unsure else 0.9, words, doubt)
    match = parse_choice(words, options)
    if match is None:
        return ExtractedValue(f.key, None, words, 0.0, words, "Pilihan tidak dikenali")
    if match.needs_confirmation:
        return ExtractedValue(f.key, match.value, match.label, 0.5, words, "Mirip pilihan lain")
    return ExtractedValue(f.key, match.value, match.label, 0.9, words)


# --- Several answers in one chat message (multi-answer-chat.md) ---------------------------------
#
#     open question "Siapa nama petani?", message "Pak Slamet, padinya 2 ha, terserang wereng"
#       → land_area = 2 (by its unit), condition = infected (by its option), leading "Pak Slamet"
#
# Unlike `extract`, most chat answers do not name their fields, so a value is also placed without
# its cue, but only where it can belong to one field: a number with a unit only one field has,
# an option label only one field offers. The open question wins every tie. The engine reads each
# value again with its own parsers and the worker confirms them all before any is kept.

# Fields one message may fill. Never long text: a note is the worker's own words.
LOOSE_TYPES = ("short_text", "number", "single_choice", "multi_choice", "datetime")
# Where one value ends and the next begins in a typed answer.
# A comma between digits is a decimal comma ("1,5 ha"), not a separator.
_SEPARATOR = re.compile(r"(?<!\d),|,(?!\d)|[;\n]|\.(?=\s)|\s(?:dan|serta)(?=\s)", re.IGNORECASE)
# Options too common to place without their field's name ("ya", "tidak ada", "lainnya").
_WEAK_OPTIONS = {
    "ya", "iya", "tidak", "tdk", "ada", "tidak ada", "belum", "sudah", "bukan", "lain",
    "lainnya", "lain-lain", "normal", "baik",
}  # fmt: skip
_MIN_OPTION_CHARS = 3
# A number is read from at most this many words before its unit ("dua setengah ha").
_NUMBER_WORDS = 4
_TOKEN = re.compile(r"[^\s,;]+")
_RUPIAH = re.compile(r"(?<![\w])rp\.?\s*\d[\d.]*(?:,\d+)?(?:,-)?", re.IGNORECASE)
# Unit codes that are the same unit written two ways.
_SAME_UNIT = {"rp": "rupiah"}
# Words that carry no answer of their own: what is left of a message once its values are read is
# only worth a language model's reading when it holds other words.
_NO_ANSWER = {
    "ya", "iya", "yg", "yang", "dan", "atau", "di", "ke", "dari", "untuk", "nya", "sih", "nih",
    "deh", "dong", "kak", "pak", "bu", "mas", "mbak", "tapi", "juga", "itu", "ini", "sudah",
    "udah", "sekitar", "kira", "kira-kira", "kira2", "kurang", "lebih", "ok", "oke", "terima",
    "kasih", "makasih", "tolong", "dicatat", "catat", "lapor", "laporan",
}  # fmt: skip


@dataclass(frozen=True)
class _Span:
    start: int
    end: int
    value: ExtractedValue
    # How it was found: after the field's name ("luas 2 ha"), by its unit ("2 ha"), or as an
    # option only one field offers ("terserang").
    by: Literal["name", "unit", "option"]


@dataclass
class LooseExtraction:
    # Field key → value, for the fields found (the open question's included).
    values: dict[str, ExtractedValue] = field(default_factory=dict)
    # The words before the first value, when a separator or a field's name ends them
    # ("Pak Slamet, 2 ha"): the answer to the open question when it was not found as a value.
    leading: str | None = None
    # The same words when nothing marks where they end ("Tani Sehat Makmur"): a value inside
    # them may be part of the answer, so the engine reads the message as one answer instead.
    unclear_leading: str | None = None
    # The words outside every value, every field's name and the leading words ("padinya",
    # "wereng"); the whole message when no value was found.
    rest: str = ""


def extract_loose(
    text: str,
    definition: FormDefinition,
    *,
    open_key: str | None,
    answered: Collection[str],
    today: dt.date | None = None,
    units: Mapping[str, str] | None = None,
) -> LooseExtraction:
    """The values one chat message gives for the open question (`open_key`) and for the fields
    not `answered` yet."""
    said = re.sub(r"[ \t]+", " ", text).strip()
    fields = [
        f
        for f in definition.fields
        if f.asked and f.type in LOOSE_TYPES and (f.key == open_key or f.key not in answered)
    ]
    spans: list[_Span] = []
    day = today or dt.date.today()
    located = _locate(said, fields, {})
    # Text after its name ends at the next value, so it is read once the others are found.
    _cued(said, [c for c in located if c[2].type != "short_text"], located, spans, day)
    _by_unit(said, fields, open_key, spans, units or {})
    _by_option(said, fields, open_key, spans)
    _cued(said, [c for c in located if c[2].type == "short_text"], located, spans, day)
    spans.sort(key=lambda s: s.start)
    out = LooseExtraction(values={s.value.field_key: s.value for s in spans}, rest=said)
    if spans:
        lead_end = _leading(out, said, spans[0])
        # A field's name is no answer either ("kondisi terserang": the option is the value).
        named = [(start, end) for start, end, _ in located]
        covered = [(0, lead_end), *((s.start, s.end) for s in spans), *named]
        out.rest = _outside(said, covered)
    return out


def _outside(said: str, covered: list[tuple[int, int]]) -> str:
    """The parts of `said` outside the `covered` ranges, joined by spaces."""
    parts, pos = [], 0
    for start, end in sorted(covered):
        if start > pos:
            parts.append(said[pos:start])
        pos = max(pos, end)
    parts.append(said[pos:])
    return " ".join(p.strip(_TRIM) for p in parts if p.strip(_TRIM))


def answer_words(text: str) -> int:
    """How many words of `text` could hold an answer: not fillers like "ya", "sih", "kira-kira"
    and not separators."""
    return sum(
        1
        for token in _TOKEN.findall(text)
        if (bare := token.strip(_TRIM + "!?()\"'").lower()) and bare not in _NO_ANSWER
    )


def _leading(out: LooseExtraction, said: str, first: _Span) -> int:
    """The words before the first value. They end cleanly at a separator ("Pak Slamet, padinya
    2 ha": "Pak Slamet"), at a field's name, or at a number with its unit, none of which is part
    of a short answer. An option word may be ("Tani Sehat Makmur"): then they are unclear.
    Returns where the leading words end (0 when there are none)."""
    before = said[: first.start]
    cut = _SEPARATOR.search(before)
    clean = cut is not None or first.by in ("name", "unit")
    end = cut.start() if cut else len(before)
    words = _trim(_FILLER.sub("", _trim(before[:end])))
    if not answer_words(words):
        return end  # "kira-kira 2 ha": nothing there to answer with
    if clean:
        out.leading = words
    else:
        out.unclear_leading = words
    return end


def _confident(value: ExtractedValue | None) -> bool:
    return (
        value is not None
        and value.value is not None
        and value.confidence >= CONFIDENT
        and value.doubt is None
    )


def _free(spans: list[_Span], start: int, end: int) -> bool:
    return all(end <= s.start or start >= s.end for s in spans)


def _cued(
    said: str,
    these: list[tuple[int, int, FieldDefinition]],
    located: list[tuple[int, int, FieldDefinition]],
    spans: list[_Span],
    today: dt.date,
) -> None:
    """Values after their field's name ("luas 2 ha", "nama petani Pak Slamet"): the words up to
    the next name, value or separator, shortened from the end until they read as the field's
    value. `these` are the names to read, out of all `located`."""
    for start, end, f in these:
        following = [s for s, _, _ in located if s >= end] + [
            s.start for s in spans if s.start >= end
        ]
        stop = min(following, default=len(said))
        region = said[end:stop]
        cut = _SEPARATOR.search(region)
        # Several choices are listed with the same separators ("wereng dan tikus").
        if f.type != "multi_choice" and cut is not None and region[: cut.start()].strip():
            region = region[: cut.start()]
        tokens = list(_TOKEN.finditer(region))
        while tokens and _is_filler(tokens[0].group()):
            tokens.pop(0)  # "pH-nya adalah 6,8": the words between name and value
        if not tokens:
            continue
        lengths = [len(tokens)] if f.type == "short_text" else range(len(tokens), 0, -1)
        for count in lengths:
            first, last = tokens[0], tokens[count - 1]
            words = region[first.start() : last.end()]
            if f.type == "short_text" and len(words.split()) > SHORT_TEXT_WORDS:
                break
            value = _read(f, _trim(words), today)
            if _confident(value) and _free(spans, start, end + last.end()):
                assert value is not None
                spans.append(_Span(start, end + last.end(), value, by="name"))
                break


def _is_filler(word: str) -> bool:
    bare = word.strip(_TRIM)
    return not bare or bool(_FILLER.fullmatch(bare + " "))


def _has_value(spans: list[_Span], key: str) -> bool:
    """A field already read after its name keeps that value."""
    return any(s.value.field_key == key for s in spans)


def _unit_aliases(
    fields: list[FieldDefinition], units: Mapping[str, str]
) -> tuple[dict[str, str], dict[str, list[FieldDefinition]]]:
    """Every word that names a unit (alias → unit code), and the number fields by unit code."""
    aliases = {**UNITS, **{k.lower(): v for k, v in units.items()}}
    by_unit: dict[str, list[FieldDefinition]] = {}
    for f in fields:
        code = unit_code(f.unit)
        if f.type != "number" or code is None:
            continue
        code = _SAME_UNIT.get(code, code)
        by_unit.setdefault(code, []).append(f)
        aliases[f.unit.strip().lower()] = code  # type: ignore[union-attr]
        aliases.update({a.strip().lower(): code for a in f.unit_aliases if a.strip()})
    return aliases, by_unit


def _by_unit(
    said: str,
    fields: list[FieldDefinition],
    open_key: str | None,
    spans: list[_Span],
    units: Mapping[str, str],
) -> None:
    """Numbers said with a unit ("2 ha", "setengah hektar", "Rp 15.000") placed in the one field
    with that unit; the open question first. A field given two different numbers gets none."""
    aliases, by_unit = _unit_aliases(fields, units)
    if not by_unit:
        return
    names = "|".join(re.escape(a) for a in sorted(aliases, key=len, reverse=True))
    pattern = re.compile(rf"(?:(?<![\w])|(?<=\d))(?:{names})(?![\w])", re.IGNORECASE)
    found: dict[str, list[tuple[int, int, ExtractedValue]]] = {}
    matches = [(m.start(), m.end(), m.group()) for m in pattern.finditer(said)]
    matches += [(m.start(), m.end(), "") for m in _RUPIAH.finditer(said)]
    for start, end, alias in matches:
        read = _number_before(said, start, end, alias, aliases)
        if read is None:
            continue
        begin, parsed = read
        code = _SAME_UNIT.get(parsed.unit or "", parsed.unit or "")
        owners = by_unit.get(code, [])
        target = next((f for f in owners if f.key == open_key), None)
        if target is None and len(owners) == 1:
            target = owners[0]
        if target is None or _has_value(spans, target.key) or not _free(spans, begin, end):
            continue
        value = _in_bounds(target, parsed, said[begin:end])
        if value is not None:
            found.setdefault(target.key, []).append((begin, end, value))
    for occurrences in found.values():
        if len({v.value for _, _, v in occurrences}) == 1:
            begin, end, value = occurrences[0]
            spans.append(_Span(begin, end, value, by="unit"))


def _number_before(
    said: str, start: int, end: int, alias: str, aliases: Mapping[str, str]
) -> tuple[int, ParsedNumber] | None:
    """The number a unit belongs to: the longest run of words before it (within its part of the
    sentence) that reads as a number. A rupiah amount carries its number already."""
    if not alias:
        parsed = parse_number(said[start:end], aliases)
        return (start, parsed) if parsed is not None and parsed.unit else None
    before = said[:start]
    separators = list(_SEPARATOR.finditer(before))
    offset = separators[-1].end() if separators else 0
    tokens = list(_TOKEN.finditer(before, offset))[-_NUMBER_WORDS:]
    for i in range(len(tokens)):
        begin = tokens[i].start()
        parsed = parse_number(f"{said[begin:start].strip()} {alias}", aliases)
        if parsed is not None and parsed.unit:
            return begin, parsed
    return None


def _in_bounds(f: FieldDefinition, parsed: ParsedNumber, heard: str) -> ExtractedValue | None:
    if f.min is not None and parsed.value < f.min or f.max is not None and parsed.value > f.max:
        return None  # out of range: asked as usual, where the bot says the limits
    text = f"{parsed.value.normalize():f}"
    display = text.replace(".", ",") + (f" {f.unit}" if f.unit else "")
    return ExtractedValue(f.key, text, display, 0.95, heard)


def _by_option(
    said: str, fields: list[FieldDefinition], open_key: str | None, spans: list[_Span]
) -> None:
    """Option labels said without their field's name ("terserang") placed in the one field
    offering them; an option the open question also offers is the open question's. Single
    choice only: several choices need their field's name. A field given two different options
    gets none."""
    owners: dict[str, set[str]] = {}
    for f in fields:
        if f.type not in ("single_choice", "multi_choice"):
            continue
        for o in f.options:
            for phrase in (o.label, o.value.replace("_", " ")):
                phrase = re.sub(r"\s+", " ", phrase.strip().lower())
                if _strong(phrase):
                    owners.setdefault(phrase, set()).add(f.key)
    by_key = {f.key: f for f in fields}
    found: dict[str, list[tuple[int, int, ExtractedValue]]] = {}
    taken: list[tuple[int, int]] = []
    for phrase in sorted(owners, key=len, reverse=True):
        keys = owners[phrase]
        key = open_key if open_key in keys else (next(iter(keys)) if len(keys) == 1 else None)
        f = by_key.get(key or "")
        if f is None or f.type != "single_choice" or _has_value(spans, f.key):
            continue
        pattern = re.compile(rf"(?<![\w]){re.escape(phrase)}(?![\w])", re.IGNORECASE)
        for m in pattern.finditer(said):
            if not _free(spans, m.start(), m.end()) or any(
                m.start() < e and m.end() > s for s, e in taken
            ):
                continue
            value = _choice(f, m.group())
            if _confident(value):
                found.setdefault(f.key, []).append((m.start(), m.end(), value))
                taken.append((m.start(), m.end()))
    for occurrences in found.values():
        if len({v.value for _, _, v in occurrences}) == 1:
            start, end, value = occurrences[0]
            spans.append(_Span(start, end, value, by="option"))


def _strong(phrase: str) -> bool:
    """An option label distinct enough to place without its field's name."""
    return (
        len(phrase) >= _MIN_OPTION_CHARS
        and phrase not in _WEAK_OPTIONS
        and parse_yes_no(phrase) is None
        and not phrase.isdigit()
    )


# Changing answers at the summary ("luasnya 3 ha bukan 2", "nama petaninya salah, harusnya Bu
# Sari"): the old value after "bukan" ends at a separator or where the new one is introduced.
_OLD_VALUE = re.compile(
    r"\b(?:bukan|bkn)\s+.*?"
    r"(?=[,;\n]|\s(?:tapi|tetapi|melainkan|harusnya|seharusnya|mestinya)\b|$)",
    re.IGNORECASE,
)
# Words that only say an answer is wrong, with the separators around them.
_CORRECTING = re.compile(
    r"[\s,;:]*\b(?:yang benar|yg benar|benarnya|seharusnya|semestinya|harusnya|mestinya"
    r"|(?:di)?(?:ganti|ubah)(?: jadi)?|salah|tapi|tetapi|melainkan|jadi)\b[\s,;:]*",
    re.IGNORECASE,
)
# "petaninya", "luasnya": "-nya" stands apart, so the field's name is found.
_NYA = re.compile(r"\b(\w{3,}?)nya\b", re.IGNORECASE)


def as_correction(text: str) -> str:
    """A correction at the summary, as `extract_loose` reads it: the old value after "bukan"
    and the words that only say an answer is wrong are dropped ("luasnya 3 ha bukan 2" → "luas
    nya 3 ha")."""
    said = _OLD_VALUE.sub(" ", text)
    said = _CORRECTING.sub(" ", said)
    said = _NYA.sub(r"\1 nya", said)
    return re.sub(r"\s+", " ", said).strip()


def example_without_name(f: FieldDefinition) -> str | None:
    """A value of `f` a message can give without the field's name, for the bot's hint: a number
    with its unit ("2 ha"), or an option distinct enough ("Sehat"). None for other fields."""
    if f.type == "number" and f.unit:
        low, high = f.min, f.max
        sample = 2.0 if (low is None or low <= 2) and (high is None or high >= 2) else low or high
        shown = f"{Decimal(str(sample)).normalize():f}".replace(".", ",")
        return f"{shown} {f.unit}"
    if f.type == "single_choice":
        return next(
            (o.label for o in f.options if _strong(re.sub(r"\s+", " ", o.label.lower()))), None
        )
    return None
