# Review keamanan & isolasi tenant — Desember 2026 (Langkah 10.1)

Tanggal: 2 Desember 2026 · Cakupan: seluruh endpoint `fredd-backend` di `development` (110 endpoint) dan
frontend `fredd-frontend` · Checklist: skill `fluctuz-tenant-security-review`.

## Cara menguji

1. **Peta guard.** Semua endpoint didaftar beserta dependency-nya. 93 endpoint memakai
   `get_current_member` (workspace dari sesi, B-051) dengan peran minimum; 15 publik (auth, pratinjau
   undangan, health, webhook Telegram, devtools khusus development); 2 hanya butuh login (`/auth/me`,
   terima undangan). Kini dijaga tes `tests/unit/test_route_guards.py`: endpoint baru tanpa guard
   gagal sampai diberi guard atau dicatat sebagai publik beserta alasannya.
2. **Uji penetrasi lokal.** Backend dijalankan terhadap database lokal terpisah berisi data demo
   (workspace A "Fluctuz Indonesia") ditambah satu penyerang, admin workspace pribadinya sendiri:
   - setiap endpoint ber-id (43) dipanggil penyerang dengan id milik A → semua 403/404;
   - penyerang mengirim `X-Workspace-Id` milik A ke semua endpoint tenant → semua 403/404;
   - semua endpoint daftar (GET) dari workspace penyerang dipindai untuk 176 id milik A → tidak ada;
   - id milik A diselipkan di body (`report_id`, `subject_id`, `owner_user_id` temuan; `form_id`
     ekspor) → ditolak 404/422;
   - reviewer memanggil endpoint `form_editor`/`admin`, dan form_editor memanggil endpoint `admin`
     → semua 403.
3. **Review kode** untuk butir checklist yang tidak terjangkau uji di atas.

## Temuan

| # | Tingkat | Temuan | Status |
|---|---|---|---|
| 1 | Sedang | **Email terdaftar bisa ditebak dari waktu respons login.** `app/modules/auth/service.py`: `user is None or not verify_password(...)` berhenti di bagian pertama, jadi hash tidak pernah dihitung untuk email yang tidak terdaftar (±7 ms vs ±35 ms). Hash dummy yang dimaksudkan untuk menyamakan waktu tidak pernah terpakai. | Diperbaiki; tes `test_unknown_email_still_hashes_the_password` |
| 2 | Sedang | **EXIF foto tidak dihapus.** Foto dari chat disimpan apa adanya (`app/modules/conversations/media.py`); EXIF bisa memuat lokasi dan perangkat penyuluh. Foto hanya ada di bucket privat dengan signed URL, jadi risikonya terbatas pada anggota workspace. | Dikerjakan di Langkah 5.1 (foto aman) |
| 3 | Ringan | **Webhook keluar: celah DNS rebinding.** `check_url` me-resolve host dan menolak alamat non-publik, lalu httpx me-resolve ulang saat mengirim. Https wajib, redirect tidak diikuti, dan pengecekan diulang setiap pengiriman. | Diterima; bisa ditutup dengan mengirim ke IP yang sudah dicek |
| 4 | Ringan | **`POST /invites/preview` tanpa rate limit.** Token undangan 256-bit (`secrets.token_urlsafe(32)`) dan disimpan sebagai hash, jadi tebakan tidak praktis. | Diterima |
| 5 | Info | **Server development publik** memakai `ENVIRONMENT=development` (cookie tanpa `Secure`, `/api/docs` terbuka, isi email dicatat di log). `/devtools` tidak terjangkau karena Caddy hanya meneruskan `/api/*` dan `/webhooks/*`. | Sudah terdokumentasi di fredd-infra; ganti ke `staging` saat domain + TLS ada |

## Yang sudah dicek dan sesuai

- **Isolasi tenant:** lookup by id memakai `workspace_id` dari sesi; id workspace lain → 404; referensi id di body divalidasi ke workspace aktif; ekspor difilter workspace dan tercatat di `audit_logs`; ekspor tidak memuat nomor HP penyuluh.
- **Peran:** `require_role` sesuai tabel hak akses; tidak ada endpoint yang mengubah `users.platform_role`.
- **Sesi & auth:** cookie `HttpOnly; SameSite=Lax; Secure` (di luar development); pesan login salah seragam; rate limit login, daftar, verifikasi, lupa/reset kata sandi per IP dan per email; token acak `secrets` dan disimpan sebagai hash.
- **Webhook & kode gabung:** secret Telegram dibandingkan dengan `hmac.compare_digest`; kode gabung dari `secrets.choice`, tebakan salah dibatasi; webhook keluar hanya https ke alamat publik tanpa redirect.
- **Berkas:** foto dicek ukuran dan tipe dari isi berkas; bucket privat dengan signed URL berumur pendek; penyimpanan lokal tidak menyajikan berkas.
- **Error & log:** respons 500 hanya `internal_error` + `request_id`; tidak ada token, kata sandi, atau isi pesan di log (kecuali isi email di development, butir 5).
- **Frontend:** `/app/**` dijaga `proxy.ts` dan 401 dari API (PR 0.6b); tidak ada rahasia di `NEXT_PUBLIC_*` (hanya `MAP_STYLE_URL`, `SITE_URL`); `dangerouslySetInnerHTML` hanya untuk JSON-LD dari konstanta; semua panggilan API lewat `src/lib/api/client.ts`; tombol aksi disembunyikan sesuai `can()` yang selaras dengan peran backend; kode gabung dan nomor HP tidak masuk URL.
