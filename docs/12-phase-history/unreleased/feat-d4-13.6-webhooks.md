## Webhook keluar (fitur umum Fase 6)

- Tabel `webhooks` dan `webhook_deliveries` (migrasi `66cc7fa125dc`); cron `webhooks.deliver_due` tiap menit.
- Kejadian `report.verified` dan `finding.opened` dikirim dengan tanda tangan HMAC-SHA256, diulang bila gagal.
- Endpoint admin `/webhooks` (buat, ubah, hapus, uji ping, riwayat kiriman); hanya https ke alamat publik.
