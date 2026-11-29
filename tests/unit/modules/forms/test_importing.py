"""Spreadsheet import (wizard "Impor dari Excel / CSV"): layouts, guessed kinds, limits."""

import io
from datetime import datetime
from typing import Any

import pytest
from openpyxl import Workbook

from app.modules.forms.errors import ImportFileInvalid
from app.modules.forms.importing import import_fields
from app.modules.forms.schemas import FormDefinition


def _xlsx(rows: list[list[Any]], *, title: str = "Rekap") -> bytes:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = title
    for row in rows:
        sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _by_label(fields: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {f["label"]: f for f in fields}


def test_columns_of_an_existing_sheet_become_fields() -> None:
    content = _xlsx(
        [
            ["REKAP LAPORAN NOVEMBER"],  # a title row above the header
            [],
            [
                "No",
                "Tanggal",
                "Nama Petani",
                "Komoditas",
                "Luas (ha)",
                "Kondisi",
                "Latitude",
                "Longitude",
                "Foto",
                "Catatan",
                "No HP",
            ],
            [
                1,
                datetime(2026, 11, 1),
                "Ujang",
                "Padi",
                1.5,
                "Sehat",
                -6.9,
                107.6,
                "a.jpg",
                "",
                "0812",
            ],
            [
                2,
                datetime(2026, 11, 2),
                "Asep",
                "Jagung",
                2,
                "Terserang",
                -6.8,
                107.5,
                "b.jpg",
                "Wereng di petak utara",
                "0813",
            ],
            [
                3,
                datetime(2026, 11, 3),
                "Dedi",
                "Padi",
                0.75,
                "Perlu perhatian",
                -6.7,
                107.4,
                "",
                "",
                "0814",
            ],
            [
                4,
                datetime(2026, 11, 4),
                "Iwan",
                "Padi",
                1,
                "Sehat",
                -6.6,
                107.3,
                "c.jpg",
                "",
                "0815",
            ],
        ]
    )
    result = import_fields("rekap.xlsx", content)
    assert (result.layout, result.sheet, result.rows_read) == ("columns", "Rekap", 4)
    fields = _by_label(result.fields)
    assert list(fields) == [
        "Tanggal",
        "Nama Petani",
        "Komoditas",
        "Luas",
        "Kondisi",
        "Lokasi",
        "Foto",
        "Catatan",
        "No HP",
    ]
    assert fields["Tanggal"]["type"] == "datetime"
    assert fields["Nama Petani"]["type"] == "short_text"
    assert fields["Nama Petani"]["question"] == "Siapa nama petani?"
    assert fields["Komoditas"]["type"] == "single_choice"
    assert [o["label"] for o in fields["Komoditas"]["options"]] == ["Padi", "Jagung"]
    assert (fields["Luas"]["type"], fields["Luas"]["unit"]) == ("number", "ha")
    assert fields["Luas"]["role"] == "area"
    assert fields["Kondisi"]["role"] == "condition"
    assert {o["value"] for o in fields["Kondisi"]["options"]} == {
        "healthy",
        "infected",
        "attention",
    }
    assert fields["Lokasi"]["type"] == "location"
    assert fields["Foto"]["type"] == "photo"
    assert fields["Foto"]["required"] is False  # one row left it empty
    assert fields["Catatan"]["type"] == "long_text"
    assert fields["No HP"]["type"] == "short_text"  # phone numbers are not amounts
    assert "No (nomor urut)" in result.skipped
    FormDefinition.model_validate({"fields": result.fields})


def test_semicolon_csv_with_indonesian_numbers_and_listed_choices() -> None:
    content = (
        b"sep=;\n"
        b"Tanggal;Harga jual;Berat panen;Tingkat serangan (ringan/sedang/berat);Hama ditemukan\n"
        b"01/11/2026;Rp 15.000;1.250,5;ringan;wereng, tikus\n"
        b"02/11/2026;Rp 14.500;980;berat;tikus\n"
        b"03/11/2026;Rp 16.000;1.100;sedang;wereng, walang sangit\n"
    )
    fields = _by_label(import_fields("panen.csv", content).fields)
    assert fields["Tanggal"]["type"] == "datetime"
    assert (fields["Harga jual"]["type"], fields["Harga jual"]["unit"]) == ("number", "Rp")
    assert (fields["Berat panen"]["type"], fields["Berat panen"]["unit"]) == ("number", "kg")
    serangan = fields["Tingkat serangan"]
    assert [o["label"] for o in serangan["options"]] == ["Ringan", "Sedang", "Berat"]
    assert fields["Hama ditemukan"]["type"] == "multi_choice"
    assert [o["label"] for o in fields["Hama ditemukan"]["options"]][:2] == ["Wereng", "Tikus"]


def test_header_only_sheet_is_guessed_from_the_names() -> None:
    content = b"Nama kelompok,Jumlah anggota,Tanggal pertemuan,Keterangan\n"
    fields = _by_label(import_fields("kosong.csv", content).fields)
    assert fields["Nama kelompok"]["type"] == "short_text"
    assert fields["Jumlah anggota"]["type"] == "number"
    assert fields["Tanggal pertemuan"]["type"] == "datetime"
    assert fields["Keterangan"]["type"] == "long_text"
    assert fields["Jumlah anggota"]["required"] is True


def test_fluctuz_template_rows_are_read_as_written() -> None:
    content = _xlsx(
        [
            ["Label", "Tipe", "Pertanyaan", "Wajib", "Satuan", "Pilihan"],
            ["Luas lahan", "Angka", "Berapa luasnya?", "ya", "ha", ""],
            ["Komoditas", "Pilihan", "Tanam apa?", "ya", "", "Padi; Jagung; Cabai"],
            ["Hama", "Beberapa pilihan", "", "tidak", "", "Wereng|Tikus"],
            ["Foto lahan", "foto", "", "", "", ""],
            ["Catatan", "Teks panjang", "", "", "", ""],
            ["Salah", "angkaa", "", "", "", ""],
            ["Status", "pilihan", "", "", "", "Satu"],
            ["Komoditas", "teks", "", "", "", ""],
        ],
        title="Struktur data",
    )
    result = import_fields("template.xlsx", content)
    assert result.layout == "template"
    fields = _by_label(result.fields)
    assert list(fields) == ["Luas lahan", "Komoditas", "Hama", "Foto lahan", "Catatan", "Status"]
    assert (fields["Luas lahan"]["unit"], fields["Luas lahan"]["role"]) == ("ha", "area")
    assert fields["Luas lahan"]["question"] == "Berapa luasnya?"
    assert [o["label"] for o in fields["Komoditas"]["options"]] == ["Padi", "Jagung", "Cabai"]
    assert fields["Hama"]["type"] == "multi_choice"
    assert fields["Hama"]["required"] is False
    assert fields["Hama"]["question"] == "Pilih semua yang sesuai untuk hama."
    assert fields["Foto lahan"]["type"] == "photo"
    assert fields["Catatan"]["required"] is False
    assert fields["Status"]["type"] == "short_text"
    assert len(result.warnings) == 3  # unknown type, one option, label used twice
    assert any("angkaa" in w for w in result.warnings)
    FormDefinition.model_validate({"fields": result.fields})


@pytest.mark.parametrize(
    ("filename", "content", "message"),
    [
        ("a.csv", b"   ", "kosong"),
        ("a.xls", b"\xd0\xcf\x11\xe0rest", ".xls"),
        ("a.pdf", b"%PDF-1.4", ".xlsx atau .csv"),
        ("a.xlsx", b"PK\x03\x04broken", "tidak bisa dibaca"),
        ("a.csv", b"x" * (2 * 1024 * 1024 + 1), "2 MB"),
        ("a.csv", b"No\n1\n2\n", "Tidak ada kolom"),
    ],
)
def test_unreadable_files_are_refused(filename: str, content: bytes, message: str) -> None:
    with pytest.raises(ImportFileInvalid, match=message):
        import_fields(filename, content)


def test_too_many_columns_keep_the_first_fifty() -> None:
    content = (",".join(f"Kolom {i}" for i in range(60)) + "\n").encode()
    result = import_fields("lebar.csv", content)
    assert len(result.fields) == 50
    assert any("50 isian pertama" in w for w in result.warnings)


def test_twin_headers_get_distinct_labels_and_keys() -> None:
    content = b"Nama,Nama,Luas lahan (m2)\nA,B,10\n"
    fields = import_fields("kembar.csv", content).fields
    assert [f["label"] for f in fields] == ["Nama", "Nama 2", "Luas lahan"]
    assert [f["key"] for f in fields] == ["nama", "nama_2", "luas_lahan"]
    assert fields[2]["unit"] == "m2"
    assert "role" not in fields[2]  # not hectares


def test_form_tool_exports_drop_their_own_columns() -> None:
    content = (
        b"Timestamp,Email Address,Nama Penyuluh,Tanggal kunjungan,Ada serangan OPT?\n"
        b"2026/11/01 08:12:00,a@x.id,Dina,2026/11/01 08:00,Ya\n"
        b"2026/11/02 09:30:00,b@x.id,Rudi,2026/11/02 09:00,Tidak\n"
        b"2026/11/03 10:01:00,c@x.id,Dina,2026/11/03 10:00,Ya\n"
        b"2026/11/04 07:45:00,d@x.id,Sari,2026/11/04 07:30,Tidak\n"
    )
    result = import_fields("google-form.csv", content)
    fields = _by_label(result.fields)
    assert list(fields) == ["Nama Penyuluh", "Tanggal kunjungan", "Ada serangan OPT?"]
    assert fields["Tanggal kunjungan"]["type"] == "datetime"
    assert fields["Ada serangan OPT?"]["type"] == "single_choice"
    assert result.skipped == [
        "Timestamp (dicatat otomatis oleh Fluctuz)",
        "Email Address (dicatat otomatis oleh Fluctuz)",
    ]
