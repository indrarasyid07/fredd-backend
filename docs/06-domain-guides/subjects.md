# Subjek

Subjek = benda yang dilaporkan berulang dan punya riwayat: batch produksi, pasien hewan, lahan, kolam, aset, sampel (fitur umum Fase 2, K3; keputusan B-XXX). Satu tabel umum untuk semua sektor; jenisnya hanya teks (`kind`).

## Dari struktur data ke subjek

- Struktur data punya paling banyak satu isian berperan `subject`: teks pendek dengan `subject_kind` (kunci, mis. `pasien`, `batch`, `lahan`). Bot menanyakannya seperti isian biasa ("Pasien mana? Ketik kode atau nama.").
- Saat laporan dibuat (`reports.create_report`), jawabannya dicocokkan ke `subjects` dengan jenis yang sama: **kode dulu, lalu nama**, tanpa membedakan huruf besar dan spasi ganda. Tidak ada yang cocok → subjek baru dibuat dengan kode = nama = jawaban. Laporan menyimpan `subject_id`.
- Koreksi isian subjek (`POST /reports/{id}/corrections`) mencocokkan ulang dan memindahkan laporan.
- Mengarsipkan subjek tidak memutus laporan lamanya; laporan baru yang menyebut kode yang sama tetap menempel ke subjek itu.

## Tabel `subjects`

| Kolom | Arti |
|---|---|
| `workspace_id` | Pemilik; setiap query difilter workspace sesi |
| `kind` | Jenis, dari `subject_kind` isian (≤ 40) |
| `code` | Yang diketik atau diucapkan (≤ 60); unik per workspace + jenis, tanpa membedakan huruf besar (`subjects_code_uq` pada `lower(code)`) |
| `name` | Nama tampilan (≤ 120); bawaan = kode |
| `status` | `active` / `archived` |
| `attributes` | JSONB bebas (≤ 30 kunci; nilai teks ≤ 200, angka, ya/tidak), diisi di dashboard |

`reports.subject_id` → `subjects.id` (`ON DELETE SET NULL`, berindeks). Jumlah laporan dan laporan terakhir dihitung dari `reports` (tanpa yang ditolak).

## Endpoint

| Metode | Path | Peran | Isi |
|---|---|---|---|
| GET | `/subjects` | reviewer | Cursor (`updated_at`, `id`), terbaru diubah di atas; filter `kind`, `q` (kode/nama), `status`. Tiap baris: `report_count`, `last_report_at` |
| GET | `/subjects/kinds` | reviewer | Jenis yang punya subjek aktif: `kind`, `label` ("Pasien"), `count` |
| POST | `/subjects` | form_editor | `{kind, code, name?, attributes?}`; kode ganda dalam jenis yang sama → `409 subject_code_taken`; audit `subject.created` |
| GET | `/subjects/{id}` | reviewer | Detail; workspace lain → `404 subject_not_found` |
| PATCH | `/subjects/{id}` | form_editor | `code`, `name`, `status`, `attributes` (diganti utuh); audit `subject.updated` |

Riwayat subjek = `GET /reports?subject_id=`. Daftar dan detail laporan membawa `subject {id, kind, code, name}`.
