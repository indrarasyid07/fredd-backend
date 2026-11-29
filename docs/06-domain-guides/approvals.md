# Pengesahan berjenjang

Fitur umum Fase 5 (K6, B-XXX): laporan sebuah struktur disahkan oleh beberapa orang berurutan, misalnya operator → penyelia → QA, atau perawat → dokter.

## Setelan

`settings.approval_steps` pada struktur data: maks. 5 langkah `{name (≤ 40), user_ids (1–10 anggota)}`. Kosong = satu langkah "Verifikasi" seperti sebelumnya (`POST /reports/{id}/verify`). Tetap tiga peran workspace; penanda tangan dipilih per langkah (keputusan fitur umum dasar).

## Menandatangani

`POST /reports/{id}/sign` `{password, comment?}` (peninjau ke atas):

- Menandatangani **langkah berikutnya** saja (urutan tetap); bukan penanda tangan langkah itu → `403 not_your_step`.
- Kata sandi akun penanda tangan diperiksa ulang (argon2, sama dengan login): salah → `422 wrong_password` (field `password`); akun tanpa kata sandi (hanya Google) → `409 password_not_set`.
- Syarat sama dengan verifikasi: isian petugas kosong → `409 human_fields_missing`; temuan terbuka → `409 findings_open`.
- Setiap tanda tangan disimpan di `report_approvals` (langkah, nama langkah, penanda tangan, komentar, waktu; unik per laporan + langkah) dan diaudit `report.signed`. Tanda tangan **terakhir** memverifikasi laporan (`verified_at`, `review_status = approved`, audit `report.verified`).
- Sejak tanda tangan pertama nilai terkunci: koreksi → `409 report_signed`.
- Struktur dengan rantai: `POST /verify` → `409 approval_required`; struktur tanpa rantai: `POST /sign` → `409 approval_not_set`.

Detail laporan membawa `approval {steps[{index, name, signers[], signed_by, signed_at, comment}], current}` (null tanpa rantai).

Belum: batas percobaan kata sandi khusus tanda tangan, arti tanda tangan selain "disetujui", dan klaim kepatuhan CPOB/21 CFR Part 11.
