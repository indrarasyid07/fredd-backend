## Pengesahan berjenjang (fitur umum Fase 5)

- `settings.approval_steps` di struktur data dan tabel `report_approvals` (migrasi `c45c00de2414`).
- `POST /reports/{id}/sign`: tanda tangan langkah berikutnya dengan kata sandi; langkah terakhir memverifikasi laporan; koreksi terkunci setelah tanda tangan pertama.
- Detail laporan membawa `approval`.
