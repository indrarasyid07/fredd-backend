## Laporan baru muncul tanpa refresh (Langkah 6.1 + 6.5)

- `GET /events` (SSE): event `report.created`, `report.updated`, `worker.activity`, `worker.joined`, `conversation.needs_help`, `export.ready` untuk workspace aktif, dengan putar ulang lewat `Last-Event-ID`.
- Event dikirim lewat Redis Streams hanya setelah transaksi commit; tanpa isi laporan atau nama.
