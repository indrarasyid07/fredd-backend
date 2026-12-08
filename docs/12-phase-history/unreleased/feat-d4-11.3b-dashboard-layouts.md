## Dashboard per struktur yang diatur admin (11.3b)

- `GET/PUT/DELETE /dashboard/forms/{form_id}/layout`: admin dan editor struktur menyusun widget satu struktur dari katalog (KPI, laporan per hari, wilayah teratas, laporan terbaru, peta, komposisi isian pilihan, ringkasan isian angka); `422 invalid_widget` bila widget tidak cocok dengan isian.
- `GET/PUT /dashboard/settings`: struktur yang dibuka dashboard pertama kali (`default_form_id`, `null` = semua struktur).
- `GET /dashboard/forms/{id}` kini mengembalikan `layout` (`null` = bawaan sektor).
- Migrasi: tabel `dashboard_layouts` dan `dashboard_settings`.
