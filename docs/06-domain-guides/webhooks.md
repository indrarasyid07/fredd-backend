# Webhook keluar

Fitur umum Fase 6 (K8, B-XXX): sistem milik workspace (LIS, ERP/MES, sistem klinik) menerima kejadian Fluctuz lewat HTTP POST yang ditandatangani.

## Kejadian

| `event` | Kapan | Isi |
|---|---|---|
| `report.verified` | Laporan diverifikasi (satu langkah) atau tanda tangan terakhir rantai pengesahan | `report {id, code, form_id, form_version_id, subject_id, extension_worker_id, received_at, verified_at, fields[{key, label, value, display, unit, out_of_spec}]}` |
| `finding.opened` | Temuan dibuka (otomatis, manual, atau pemeriksaan terlewat) | `finding {id, code, title, severity, source, report_id, subject_id, form_id, extension_worker_id}` |
| `ping` | `POST /webhooks/{id}/test` | `webhook_id` |

Setiap body juga membawa `event` dan `occurred_at`.

## Pengiriman

- Outbox `webhook_deliveries` ditulis dalam transaksi yang sama dengan perubahannya; cron `webhooks.deliver_due` tiap menit mengirim (maks. 50 per putaran, `FOR UPDATE SKIP LOCKED`).
- Header: `X-Fluctuz-Event`, `X-Fluctuz-Delivery` (id unik; penerima memakainya untuk menolak duplikat), `X-Fluctuz-Timestamp`, `X-Fluctuz-Signature: sha256=<hex HMAC-SHA256(secret, "<timestamp>.<body>")>`.
- 2xx = terkirim. Selain itu dicoba lagi setelah 1, 5, 30, 120, 720 menit, lalu `failed`. Redirect tidak diikuti; batas waktu 10 detik. `ping` tidak diulang.
- Alamat: hanya `https` dan host yang resolve ke alamat publik (`ipaddress.is_global`), diperiksa saat disimpan **dan** saat mengirim; selain itu `422 unsafe_webhook_url`.

## Endpoint (admin)

`GET/POST /webhooks` (maks. 5; rahasia penandatangan hanya di respons pembuatan), `PATCH/DELETE /webhooks/{id}`, `POST /webhooks/{id}/test`, `GET /webhooks/{id}/deliveries` (20 terakhir). Audit `webhook.created`, `webhook.updated`, `webhook.deleted`.
