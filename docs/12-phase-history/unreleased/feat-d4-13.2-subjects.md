## Subjek (fitur umum Fase 2)

- Tabel `subjects` dan `reports.subject_id` (migrasi `33207627dd67`).
- Isian teks pendek berperan `subject` dengan `subject_kind`: jawabannya menautkan laporan ke subjek yang cocok (kode atau nama) atau membuat subjek baru; koreksi memindahkan laporan.
- Endpoint `GET/POST /subjects`, `GET /subjects/kinds`, `GET/PATCH /subjects/{id}`; `GET /reports?subject_id=` untuk riwayat; daftar dan detail laporan membawa `subject`.
