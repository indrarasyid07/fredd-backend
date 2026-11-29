## Jadwal pemeriksaan (fitur umum Fase 4)

- Struktur data bisa punya interval pemeriksaan (`check_every_hours`) per penyuluh atau per subjek (`check_scope`).
- Cron tiap 15 menit membuka temuan "Pemeriksaan terlewat" sekali per keterlambatan; laporan baru memulai hitungan ulang.
- Temuan mendapat kolom `form_id` dan `extension_worker_id` (migrasi `d65cfc5d9211`).
