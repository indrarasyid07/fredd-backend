## Sesi aktif di Pengaturan > Keamanan (Langkah 9.3)

- `GET /auth/sessions`, `DELETE /auth/sessions/{id}`, `POST /auth/sessions/revoke-others`: pengguna melihat dan mengeluarkan browser lain miliknya sendiri. Sesi yang sedang dipakai tidak bisa dikeluarkan dari sini (pakai Keluar); sesi orang lain selalu `404`.
- Perbaikan: job retensi malam kini memakai retensi yang diatur di Pengaturan (`retention_conversations_months`, `retention_photos_months`). Sebelumnya ia membaca kunci `settings["retention"]` yang tidak pernah diisi, sehingga pengaturan retensi tidak berpengaruh.
