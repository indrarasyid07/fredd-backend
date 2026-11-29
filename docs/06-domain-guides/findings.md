# Temuan

Temuan = hal yang perlu ditindaklanjuti (fitur umum Fase 3, K5; B-XXX): nilai di luar batas spesifikasi, pemeriksaan terlewat (Fase 4), atau apa pun yang dicatat petugas. Dipakai sebagai deviasi/CAPA (GMP), "perlu tindakan" (klinik), serangan hama (pertanian).

## Siklus

1. **Dibuka.** Fluctuz membuka satu temuan per nilai di luar batas saat laporan dibuat (`source = out_of_spec`, judul "Suhu 39,4 °C di luar batas 38,1–39,2 °C", tingkat `major`). Petugas (peninjau ke atas) membuka temuan manual dari laporan atau subjek (`manual`).
2. **Ditindaklanjuti.** Penanggung jawab (anggota workspace), tenggat (tanggal), kategori bebas (mis. kelas deviasi), tingkat `minor`/`major`/`critical`, daftar tindakan `[{text, done}]` (maks. 30), status `open` → `in_progress`.
3. **Ditutup.** `resolved` wajib penyelesaian (`422 resolution_required`), atau `cancelled`. `resolved_at`/`resolved_by` dicatat.

Laporan tidak bisa diverifikasi selama temuannya terbuka (`409 findings_open` di `POST /reports/{id}/verify` dan persetujuan antrean tinjauan). `overdue` = terbuka dan tenggat lewat (zona waktu workspace).

## Data

`findings`: `code` (TM-YYMM-NNNN, unik per workspace; nomor dari `finding_code_counters` dengan upsert atomik), `source`, `report_id`, `subject_id` (ikut subjek laporan), `field_key`, `title`, `detail`, `severity`, `category`, `status`, `owner_user_id`, `due_date`, `actions` JSONB, `resolution`, `resolved_at`, `resolved_by_user_id`, `created_by_user_id` (null = dibuka Fluctuz). Modul `findings` membaca laporan, subjek, dan pengguna lewat SQL saja; `reports` memanggil `findings.service`.

## Endpoint (peninjau ke atas)

| Metode | Path | Isi |
|---|---|---|
| GET | `/findings` | Cursor, terbaru di atas; `status=open\|done\|all` (bawaan `open`), `report_id`, `subject_id`, `mine`, `overdue` |
| GET | `/findings/summary` | `open`, `overdue`, `mine` |
| POST | `/findings` | Temuan manual; laporan, subjek, atau penanggung jawab di luar workspace → `422 invalid_finding_link`; audit `finding.created` |
| GET | `/findings/{id}` | Detail dengan label laporan, subjek, penanggung jawab; workspace lain → `404 finding_not_found` |
| PATCH | `/findings/{id}` | Ubah judul, uraian, tingkat, kategori, penanggung jawab, tenggat, tindakan, status, penyelesaian; audit `finding.updated` |

Detail laporan membawa `findings[]` (`id`, `code`, `title`, `severity`, `status`).

## Jadwal pemeriksaan (Fase 4)

Struktur data dengan `settings.check_every_hours` (1–720) dan `settings.check_scope` (B-XXX):

- `worker` (bawaan): setiap penyuluh aktif yang ditugaskan (`form_assignments.status = active`) harus melapor struktur ini paling lambat setiap N jam.
- `subject`: setiap subjek aktif dengan jenis isian subjek struktur itu (`subject_kind` versi terbit) harus dilaporkan paling lambat setiap N jam (oleh siapa pun).

Cron `findings.open_missed_checks` (tiap 15 menit, `checks.py`) membuka satu temuan `missed_check` (tingkat `major`, `form_id` dan `extension_worker_id` atau `subject_id`) ketika jeda sejak laporan terakhir (atau sejak ditugaskan/ditambahkan) melewati interval. Tidak dibuka lagi sampai laporan baru memulai hitungan ulang. Laporan yang ditolak tidak dihitung. Belum ada pengingat bot otomatis untuk jadwal ini; temuan dan antreannya yang menjadi pengingat.
