"""Starter fields from a spreadsheet (wizard "Impor dari Excel / CSV"). Nothing is stored.

Two layouts, told apart by the header row:

- **template**: one row per field under the header ``Label | Tipe | Pertanyaan | Wajib | Satuan |
  Pilihan`` (the file offered for download in the wizard). Read as written; a row that cannot be
  read is skipped with a warning.
- **columns**: a sheet the workspace already uses, one column per answer (``Tanggal | Nama petani
  | Luas (ha) | ...``). Every column becomes a field; its kind is guessed from the header and from
  the values below it. Rule-based, not AI: the admin checks the result in step 3.
"""

import csv
import io
import re
import unicodedata
import zipfile
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any, Literal

from app.modules.forms.constants import CONDITION_VALUES, MAX_FIELDS, MAX_OPTIONS
from app.modules.forms.errors import ImportFileInvalid

MAX_BYTES = 2 * 1024 * 1024
# A zip bomb guard for .xlsx: the unpacked parts together.
MAX_UNPACKED_BYTES = 40 * 1024 * 1024
MAX_ROWS = 1000
MAX_COLUMNS = 80
# Rows looked at to find the header (a sheet may start with a title or blank rows).
HEADER_SCAN = 10
MAX_CHOICES = 15

Cell = str | int | float | bool | datetime | date | time | None
Layout = Literal["columns", "template"]


@dataclass
class ImportResult:
    layout: Layout
    sheet: str | None
    rows_read: int
    fields: list[dict[str, Any]]
    skipped: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# --- Reading the file -------------------------------------------------------------------------


def read_table(filename: str, content: bytes) -> tuple[list[list[Cell]], str | None]:
    """Rows of the first sheet (or the CSV), trailing empty cells trimmed."""
    if not content.strip():
        raise ImportFileInvalid("Berkas kosong.")
    if len(content) > MAX_BYTES:
        raise ImportFileInvalid("Berkas lebih dari 2 MB. Hapus baris data yang tidak perlu.")
    name = filename.lower()
    if content[:4] == b"\xd0\xcf\x11\xe0" or name.endswith(".xls"):
        raise ImportFileInvalid(
            "Format .xls lama belum didukung. Simpan ulang sebagai .xlsx atau .csv."
        )
    if content[:2] == b"PK" or name.endswith((".xlsx", ".xlsm")):
        rows, sheet = _read_xlsx(content)
    elif name.endswith((".csv", ".txt", ".tsv")) or not name.rpartition(".")[1]:
        rows, sheet = _read_csv(content), None
    else:
        raise ImportFileInvalid("Unggah berkas .xlsx atau .csv.")
    return [_trim(r) for r in rows], sheet


def _read_xlsx(content: bytes) -> tuple[list[list[Cell]], str | None]:
    from openpyxl import load_workbook

    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(i.file_size for i in archive.infolist()) > MAX_UNPACKED_BYTES:
                raise ImportFileInvalid("Isi berkas Excel terlalu besar.")
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except ImportFileInvalid:
        raise
    except Exception as exc:  # noqa: BLE001 - any parse failure is the same answer to the admin
        raise ImportFileInvalid(
            "Berkas Excel tidak bisa dibaca. Pastikan formatnya .xlsx."
        ) from exc
    try:
        if not book.worksheets:
            raise ImportFileInvalid("Berkas Excel tidak berisi sheet.")
        sheet = book.worksheets[0]
        rows: list[list[Cell]] = [
            [c if isinstance(c, Cell) else str(c) for c in r]
            for r in sheet.iter_rows(
                max_row=MAX_ROWS + HEADER_SCAN, max_col=MAX_COLUMNS, values_only=True
            )
        ]
        return rows, sheet.title
    finally:
        book.close()


def _read_csv(content: bytes) -> list[list[Cell]]:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - cp1252 decodes almost anything
        raise ImportFileInvalid("Berkas CSV tidak bisa dibaca. Simpan sebagai CSV UTF-8.")
    lines = text.splitlines()
    delimiter: str | None = None
    # Excel's "sep=;" first line.
    if lines and re.fullmatch(r"sep=.", lines[0].strip()):
        delimiter = lines[0].strip()[-1]
        text = "\n".join(lines[1:])
    if delimiter is None:
        sample = "\n".join(text.splitlines()[:HEADER_SCAN])
        counts = {d: sample.count(d) for d in (";", ",", "\t", "|")}
        delimiter = max(counts, key=lambda d: counts[d]) if any(counts.values()) else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows: list[list[Cell]] = []
    for i, row in enumerate(reader):
        if i >= MAX_ROWS + HEADER_SCAN:
            break
        rows.append(list(row[:MAX_COLUMNS]))
    return rows


def _trim(row: Sequence[Cell]) -> list[Cell]:
    cells = [c.strip() if isinstance(c, str) else c for c in row]
    while cells and _empty(cells[-1]):
        cells.pop()
    return cells


def _empty(cell: Cell) -> bool:
    return cell is None or (isinstance(cell, str) and not cell.strip())


# --- Text helpers -----------------------------------------------------------------------------


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9%°/&]+", " ", text).split())


def to_key(label: str, taken: set[str], fallback: str = "field") -> str:
    """Same rule as the wizard's toKey: "Luas lahan (ha)" -> "luas_lahan_ha", unique in `taken`."""
    base = re.sub(r"[^a-z0-9]+", "_", _norm(label).replace("°", "")).strip("_")
    if base[:1].isdigit():
        base = f"{fallback}_{base}"
    base = base[:45] or fallback
    key, n = base, 2
    while key in taken:
        key, n = f"{base}_{n}", n + 1
    taken.add(key)
    return key


def _capitalize(text: str) -> str:
    return text[:1].upper() + text[1:]


def _cell_text(cell: Cell) -> str:
    if cell is None:
        return ""
    if isinstance(cell, float) and cell.is_integer():
        return str(int(cell))
    return " ".join(str(cell).split())


def default_question(label: str, type_: str) -> str:
    """Same wording as the wizard's defaultQuestion."""
    low = label.lower()
    match type_:
        case "location":
            return f"Di mana {low} yang dikunjungi hari ini?"
        case "number":
            return f"Berapa {low}?"
        case "single_choice":
            return f"Bagaimana {low}?"
        case "multi_choice":
            return f"Pilih semua yang sesuai untuk {low}."
        case "datetime":
            return f"Kapan {low}?"
        case "photo":
            return f"Boleh kirim 1 sampai 3 foto untuk {low}?"
        case "video":
            return f"Boleh kirim video untuk {low}?"
        case "voice":
            return f"Ceritakan {low} lewat pesan suara."
        case "document":
            return f"Boleh kirim foto {low}?"
        case "signature":
            return f"Mohon tanda tangan untuk {low}."
        case "long_text":
            return f"Ada {low}?"
        case _:
            return f"Siapa {low}?" if low.startswith("nama") else f"Apa {low}?"


# --- Entry point ------------------------------------------------------------------------------


def import_fields(filename: str, content: bytes) -> ImportResult:
    rows, sheet = read_table(filename, content)
    head_at = _header_row(rows)
    if head_at is None:
        raise ImportFileInvalid("Tidak ada baris judul kolom di berkas ini.")
    header = [_cell_text(c) for c in rows[head_at]]
    body = [r for r in rows[head_at + 1 :][:MAX_ROWS] if any(not _empty(c) for c in r)]
    if _is_template(header):
        result = _from_template(header, body, sheet)
    else:
        result = _from_columns(header, body, sheet)
    if not result.fields:
        raise ImportFileInvalid("Tidak ada kolom yang bisa dijadikan isian.")
    if len(result.fields) > MAX_FIELDS:
        result.warnings.append(
            f"Hanya {MAX_FIELDS} isian pertama yang dipakai; {len(result.fields) - MAX_FIELDS} "
            "lainnya dilewati."
        )
        result.fields = result.fields[:MAX_FIELDS]
    _give_roles(result.fields)
    return result


def _header_row(rows: list[list[Cell]]) -> int | None:
    """The first of the first few rows filled at least half as wide as the widest one: a title
    row above the header has one cell, and a data row may run wider than its header."""
    counts = [sum(not _empty(c) for c in row) for row in rows[:HEADER_SCAN]]
    widest = max(counts, default=0)
    if not widest:
        return None
    need = max(1, min(2, widest), -(-widest // 2))
    return next(i for i, n in enumerate(counts) if n >= need)


# --- Template layout --------------------------------------------------------------------------

TEMPLATE_COLUMNS = {
    "label": ("label", "nama isian", "isian", "judul kolom"),
    "type": ("tipe", "type", "jenis isian", "tipe isian"),
    "question": ("pertanyaan", "question", "pertanyaan chat"),
    "required": ("wajib", "required", "wajib diisi"),
    "unit": ("satuan", "unit"),
    "options": ("pilihan", "options", "opsi", "pilihan jawaban"),
}

TYPE_WORDS: dict[str, str] = {
    "teks": "short_text",
    "teks pendek": "short_text",
    "text": "short_text",
    "short text": "short_text",
    "teks panjang": "long_text",
    "paragraf": "long_text",
    "long text": "long_text",
    "angka": "number",
    "bilangan": "number",
    "number": "number",
    "pilihan": "single_choice",
    "pilihan tunggal": "single_choice",
    "single choice": "single_choice",
    "beberapa pilihan": "multi_choice",
    "pilihan ganda": "multi_choice",
    "multi choice": "multi_choice",
    "tanggal": "datetime",
    "tanggal & jam": "datetime",
    "tanggal jam": "datetime",
    "waktu": "datetime",
    "datetime": "datetime",
    "lokasi": "location",
    "lokasi gps": "location",
    "gps": "location",
    "location": "location",
    "foto": "photo",
    "photo": "photo",
    "video": "video",
    "suara": "voice",
    "pesan suara": "voice",
    "voice": "voice",
    "dokumen": "document",
    "struk": "document",
    "struk / dokumen": "document",
    "struk/dokumen": "document",
    "document": "document",
    "tanda tangan": "signature",
    "signature": "signature",
}
TRUE_WORDS = {"ya", "y", "yes", "true", "1", "wajib", "v", "x"}
FALSE_WORDS = {"tidak", "tdk", "t", "n", "no", "false", "0", "opsional", "boleh kosong"}


def _template_index(header: list[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for i, cell in enumerate(header):
        name = _norm(cell)
        for column, words in TEMPLATE_COLUMNS.items():
            if column not in found and name in words:
                found[column] = i
    return found


def _is_template(header: list[str]) -> bool:
    found = _template_index(header)
    return "label" in found and "type" in found


def _split_options(text: str) -> list[str]:
    sep = next((s for s in (";", "|", "\n", "/", ",") if s in text), None)
    parts = text.split(sep) if sep else [text]
    out: list[str] = []
    for part in parts:
        label = " ".join(part.split())[:100]
        if label and label.lower() not in {o.lower() for o in out}:
            out.append(label)
    return out


def _from_template(header: list[str], body: list[list[Cell]], sheet: str | None) -> ImportResult:
    at = _template_index(header)
    result = ImportResult(layout="template", sheet=sheet, rows_read=len(body), fields=[])
    keys: set[str] = set()
    labels: set[str] = set()

    def cell(row: list[Cell], column: str) -> str:
        i = at.get(column)
        return _cell_text(row[i]) if i is not None and i < len(row) else ""

    for n, row in enumerate(body, start=1):
        line = f"Baris {n}"
        label = _capitalize(cell(row, "label"))[:100]
        if not label:
            continue
        type_word = _norm(cell(row, "type"))
        type_ = TYPE_WORDS.get(type_word) or (type_word.replace(" ", "_") if type_word else "")
        if type_ not in set(TYPE_WORDS.values()):
            shown = cell(row, "type") or "(kosong)"
            result.warnings.append(f"{line} ({label}): tipe “{shown}” tidak dikenal; dilewati.")
            continue
        if _norm(label) in labels:
            result.warnings.append(f"{line} ({label}): nama isian sudah dipakai; dilewati.")
            continue
        required_word = _norm(cell(row, "required"))
        required = type_ != "long_text"
        if required_word in TRUE_WORDS:
            required = True
        elif required_word in FALSE_WORDS:
            required = False
        elif required_word:
            result.warnings.append(
                f"{line} ({label}): kolom Wajib “{required_word}” dianggap “ya”."
            )
            required = True
        options = (
            _split_options(cell(row, "options"))
            if type_ in ("single_choice", "multi_choice")
            else []
        )
        if type_ in ("single_choice", "multi_choice") and len(options) < 2:
            result.warnings.append(
                f"{line} ({label}): pilihan kurang dari 2, dijadikan teks pendek."
            )
            type_, options = "short_text", []
        if len(options) > MAX_OPTIONS:
            result.warnings.append(
                f"{line} ({label}): hanya {MAX_OPTIONS} pilihan pertama dipakai."
            )
            options = options[:MAX_OPTIONS]
        unit = cell(row, "unit")[:20] if type_ == "number" else ""
        question = cell(row, "question")[:500] or default_question(label, type_)
        labels.add(_norm(label))
        result.fields.append(
            _field(label, type_, question, required, keys, unit=unit, options=options)
        )
    return result


# --- Columns layout ---------------------------------------------------------------------------

SKIP_HEADERS = {"no", "no.", "nomor", "nomor urut", "no urut", "#", "urut"}
# Columns a form tool adds by itself (Google Forms, Microsoft Forms, KoboToolbox): Fluctuz already
# knows when a report came in and who sent it.
SYSTEM_HEADERS = {
    "timestamp",
    "cap waktu",
    "email address",
    "alamat email",
    "username",
    "start time",
    "completion time",
    "waktu mulai",
    "waktu selesai",
    "start",
    "end",
    "submission time",
    "uuid",
    "id",
}
LAT_HEADERS = {"lat", "latitude", "lintang", "y"}
LON_HEADERS = {"lon", "lng", "long", "longitude", "bujur", "x"}
# Header words that decide the kind before any value is read (values are file names or links).
HEADER_KINDS: list[tuple[str, str]] = [
    (r"\b(lokasi|koordinat|titik|gps|geotag)\b", "location"),
    (r"\bvideo\b", "video"),
    (r"\b(foto|gambar|dokumentasi|photo)\b", "photo"),
    (r"\b(pesan suara|rekaman|voice note)\b", "voice"),
    (r"\b(tanda tangan|ttd|paraf)\b", "signature"),
    (r"\b(struk|nota|kwitansi|kuitansi|dokumen|lampiran|bukti)\b", "document"),
]
# Headers whose numbers are identifiers, not amounts.
ID_HEADERS = r"\b(nik|nip|telp|telepon|hp|wa|whatsapp|nomor|no|kode|id|kk|npwp|rt|rw|kodepos)\b"
NUMBER_HEADERS = (
    r"\b(jumlah|luas|berat|volume|panjang|lebar|tinggi|harga|biaya|suhu|ph|populasi|padat|"
    r"nominal|usia|umur|hasil panen|pengeluaran|pendapatan|total|debit|persen|produksi|"
    r"produktivitas|dosis|kadar|kedalaman)\b"
)
DATE_HEADERS = r"\b(tanggal|tgl|waktu|jam|date|timestamp)\b"
LONG_HEADERS = r"\b(catatan|keterangan|deskripsi|uraian|kronologi|gejala|penyebab|masukan|saran)\b"
CHOICE_HEADERS = (
    r"\b(kondisi|status|jenis kelamin|komoditas|kategori|tingkat|kualitas|prioritas|jenis|"
    r"fase|tahap|kelas|golongan)\b"
)
UNIT_WORDS: list[tuple[str, str]] = [
    (r"\bluas\b", "ha"),
    (r"\b(berat|hasil panen|produksi)\b", "kg"),
    (r"\b(harga|biaya|nominal|pengeluaran|pendapatan)\b", "Rp"),
    (r"\bsuhu\b", "°C"),
    (r"\b(persen|persentase)\b", "%"),
    (r"\b(usia|umur)\b", "tahun"),
]
DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%d/%m/%y",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
)
COORDINATES = re.compile(r"^\s*-?\d{1,3}(?:[.,]\d+)?\s*[,; ]\s*-?\d{1,3}(?:[.,]\d+)?\s*$")
CONDITION_LABELS = {"sehat": "healthy", "perlu perhatian": "attention", "terserang": "infected"}


def _number(cell: Cell) -> float | None:
    if isinstance(cell, bool):
        return None
    if isinstance(cell, int | float):
        return float(cell)
    if not isinstance(cell, str):
        return None
    text = re.sub(r"(?i)^rp\.?\s*|\s*(%|ha|kg|m|cm|ekor|orang)$", "", cell.strip()).replace(" ", "")
    if not re.fullmatch(r"-?[\d.,]+", text) or not re.search(r"\d", text):
        return None
    # Identifiers: a leading zero ("0812...") is never an amount.
    if re.fullmatch(r"0\d+", text):
        return None
    if "," in text and "." in text:
        text = (
            text.replace(".", "").replace(",", ".")
            if text.rfind(",") > text.rfind(".")
            else text.replace(",", "")
        )
    elif "," in text:
        text = text.replace(",", ".") if text.count(",") == 1 else text.replace(",", "")
    elif text.count(".") > 1 or re.fullmatch(r"-?\d{1,3}\.\d{3}", text):
        # 1.500 and 1.500.000 are thousands in Indonesian sheets.
        text = text.replace(".", "")
    try:
        return float(text)
    except ValueError:
        return None


def _is_date(cell: Cell) -> bool:
    if isinstance(cell, datetime | date):
        return True
    if not isinstance(cell, str):
        return False
    text = cell.strip()
    for fmt in DATE_FORMATS:
        try:
            datetime.strptime(text, fmt)
            return True
        except ValueError:
            continue
    return False


def _from_columns(header: list[str], body: list[list[Cell]], sheet: str | None) -> ImportResult:
    result = ImportResult(layout="columns", sheet=sheet, rows_read=len(body), fields=[])
    keys: set[str] = set()
    labels: dict[str, int] = {}
    names = [_norm(h) for h in header]
    lat = next((i for i, n in enumerate(names) if n in LAT_HEADERS), None)
    lon = next((i for i, n in enumerate(names) if n in LON_HEADERS), None)
    pair = lat is not None and lon is not None

    for i, raw in enumerate(header):
        if not raw:
            if any(i < len(r) and not _empty(r[i]) for r in body):
                result.skipped.append(f"Kolom {_column_name(i)} (tanpa judul)")
            continue
        if names[i] in SKIP_HEADERS:
            result.skipped.append(f"{raw} (nomor urut)")
            continue
        if names[i] in SYSTEM_HEADERS or names[i].startswith("_"):
            result.skipped.append(f"{raw} (dicatat otomatis oleh Fluctuz)")
            continue
        if pair and i == lon:
            continue
        values = [r[i] if i < len(r) else None for r in body]
        if pair and i == lat:
            label, type_, options, unit = "Lokasi", "location", [], ""
            result.warnings.append(
                f"Kolom {raw} dan {header[lon or 0]} digabung menjadi isian Lokasi (GPS)."
            )
        else:
            label, type_, options, unit = _guess(raw, values)
        filled = [v for v in values if not _empty(v)]
        required = type_ != "long_text" and (not body or len(filled) == len(body))
        same = _norm(label)
        if same in labels:
            labels[same] += 1
            label = f"{label} {labels[same]}"
        else:
            labels[same] = 1
        result.fields.append(
            _field(
                label,
                type_,
                default_question(label, type_),
                required,
                keys,
                unit=unit,
                options=options,
            )
        )
    return result


def _column_name(i: int) -> str:
    name = ""
    i += 1
    while i:
        i, rest = divmod(i - 1, 26)
        name = chr(65 + rest) + name
    return name


def _guess(raw: str, values: list[Cell]) -> tuple[str, str, list[str], str]:
    """Label, kind, choices and unit for one column."""
    label, listed, unit = _split_header(raw)
    low = _norm(label)
    filled = [v for v in values if not _empty(v)]
    texts = [_cell_text(v) for v in filled]

    if len(listed) >= 2:
        return label, "single_choice", listed, ""
    for pattern, kind in HEADER_KINDS:
        if re.search(pattern, low):
            return label, kind, [], ""
    if texts and all(COORDINATES.match(t) for t in texts):
        return label, "location", [], ""
    is_id = bool(re.search(ID_HEADERS, low))
    if filled:
        if all(_is_date(v) for v in filled):
            return label, "datetime", [], ""
        if not is_id and all(_number(v) is not None for v in filled):
            return label, "number", [], unit or _unit_for(low)
        choice = _choices(texts, hinted=bool(re.search(CHOICE_HEADERS, low)))
        if choice:
            return label, *choice, ""
        if re.search(LONG_HEADERS, low) or sum(map(len, texts)) / len(texts) > 80:
            return label, "long_text", [], ""
        return label, "short_text", [], ""
    # No data rows: the header alone.
    if re.search(DATE_HEADERS, low):
        return label, "datetime", [], ""
    if not is_id and (unit or re.search(NUMBER_HEADERS, low)):
        return label, "number", [], unit or _unit_for(low)
    if re.search(LONG_HEADERS, low):
        return label, "long_text", [], ""
    return label, "short_text", [], ""


def _split_header(raw: str) -> tuple[str, list[str], str]:
    """'Tingkat serangan (ringan/sedang/berat)' -> choices; 'Luas (ha)' -> unit."""
    text = " ".join(raw.split())
    match = re.search(r"\s*[\(\[]([^()\[\]]*)[\)\]]\s*$", text)
    listed: list[str] = []
    unit = ""
    if match:
        inner = match.group(1).strip()
        parts = [p.strip() for p in re.split(r"[/;|]", inner) if p.strip()]
        if len(parts) >= 2:
            listed = [_capitalize(p)[:100] for p in parts][:MAX_OPTIONS]
            text = text[: match.start()]
        elif 0 < len(inner) <= 12:
            unit = inner
            text = text[: match.start()]
    label = _capitalize(text.strip(" :-_"))[:100] or "Isian"
    return label, listed, unit


def _unit_for(low: str) -> str:
    return next((unit for pattern, unit in UNIT_WORDS if re.search(pattern, low)), "")


def _choices(texts: list[str], *, hinted: bool) -> tuple[str, list[str]] | None:
    """A column of a few repeated answers is a choice; "a, b" answers make it a multi choice."""
    if not texts or any(len(t) > 60 for t in texts):
        return None
    split = [re.split(r"\s*[;,]\s*", t) for t in texts]
    if sum(len(s) > 1 for s in split) * 3 >= len(texts):
        tokens = _ranked(p for s in split for p in s if p)
        if 2 <= len(tokens) <= MAX_CHOICES:
            return "multi_choice", tokens
    ranked = _ranked(texts)
    few = len(ranked) <= MAX_CHOICES and len(ranked) * 2 <= len(texts)
    if len(ranked) >= 2 and (few or (hinted and len(ranked) <= MAX_OPTIONS)):
        return "single_choice", ranked
    return None


def _ranked(values: Iterable[str]) -> list[str]:
    """Distinct answers (case-insensitive), most frequent first, written as first seen."""
    counts: Counter[str] = Counter()
    shown: dict[str, str] = {}
    for value in values:
        k = value.lower()
        counts[k] += 1
        shown.setdefault(k, _capitalize(value))
    return [shown[k] for k, _ in counts.most_common()][:MAX_OPTIONS]


# --- Building fields --------------------------------------------------------------------------


def _field(
    label: str,
    type_: str,
    question: str,
    required: bool,
    keys: set[str],
    *,
    unit: str = "",
    options: list[str] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "key": to_key(label, keys),
        "type": type_,
        "label": label,
        "question": question,
        "required": required,
    }
    if type_ == "number" and unit:
        out["unit"] = unit
    if options:
        values: set[str] = set()
        out["options"] = [{"value": to_key(o, values, "option"), "label": o} for o in options]
    return out


def _give_roles(fields: list[dict[str, Any]]) -> None:
    """The first crop-condition choice and the first hectare number feed the dashboard."""
    condition = next(
        (
            f
            for f in fields
            if f["type"] == "single_choice"
            and f.get("options")
            and {_norm(o["label"]) for o in f["options"]} <= set(CONDITION_LABELS)
        ),
        None,
    )
    if condition is not None:
        condition["role"] = "condition"
        for option in condition["options"]:
            option["value"] = CONDITION_LABELS[_norm(option["label"])]
        assert all(o["value"] in CONDITION_VALUES for o in condition["options"])
    area = next(
        (
            f
            for f in fields
            if f["type"] == "number" and f.get("unit") == "ha" and "luas" in _norm(f["label"])
        ),
        None,
    )
    if area is not None:
        area["role"] = "area"
