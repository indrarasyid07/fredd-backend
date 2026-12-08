## Operasional pelaporan: pengingat jadwal, hak data, unduhan terjadwal, ringkasan harian

- Pengingat jadwal lapor: bot mengingatkan penyuluh sekali saat laporan terjadwal (`check_every_hours`) terlambat; cron `conversations.send_schedule_reminders`.
- Peran isian `person` (Nama orang); ekspor `anonymize_farmers` kini berjalan (inisial). Templat bawaan menandai isian nama petani dan sejenisnya; jalankan `uv run python -m scripts.seed templates`.
- Penghapusan data organisasi: `/data-deletion` (admin, ketik nama organisasi, berjalan 7 hari kemudian, bisa dibatalkan, email ke admin). Tabel `data_deletion_requests` (migrasi `421dff2f659b`), cron `data_deletion.run_due`.
- Unduhan terjadwal: `/reports/export-schedules`, tabel `report_export_schedules` (migrasi `892bafe70014`), cron `reports.run_export_schedules`, email tautan ke penerima; penerima boleh membuka ekspornya.
- Ringkasan harian lewat email: `/digest`, tabel `digest_subscriptions` (migrasi `3301cb51104c`), cron `digests.send_due`.
