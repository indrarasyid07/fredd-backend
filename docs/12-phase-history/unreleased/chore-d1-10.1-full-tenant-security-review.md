## Review keamanan & isolasi tenant (Langkah 10.1)

- Login dengan email yang tidak terdaftar kini sama lambatnya dengan kata sandi salah, sehingga email terdaftar tidak bisa ditebak dari waktu respons.
- Tes baru `tests/unit/test_route_guards.py`: setiap endpoint wajib dijaga workspace + peran, kecuali yang tercatat publik.
- Hasil review dan uji penetrasi: [security-review-2026-12.md](../../05-security-and-access/security-review-2026-12.md).
