## Temuan dan tindak lanjut (fitur umum Fase 3)

- Tabel `findings` dan `finding_code_counters` (migrasi `2d04bf62c8a8`).
- Nilai di luar batas spesifikasi membuka temuan otomatis; petugas bisa membuka temuan manual.
- Endpoint `GET/POST /findings`, `GET /findings/summary`, `GET/PATCH /findings/{id}`; detail laporan membawa `findings[]`.
- Verifikasi laporan ditolak `409 findings_open` selama ada temuan terbuka.
