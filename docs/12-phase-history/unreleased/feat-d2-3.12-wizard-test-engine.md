## Langkah Uji wizard memakai mesin bot (Langkah 3.12)

- `POST /forms/{id}/test-sessions`: chat uji diputar ulang dengan mesin percakapan yang sama dengan bot, pada draf struktur dan pengaturan agent tersimpan. Mendukung teks, tombol, lokasi, foto, dan pesan suara (transkrip). Tidak ada percakapan, laporan, atau pesan yang dibuat.
- Laporan uji yang terkirim dicatat sebagai audit `form.test_run`, yang mencentang "Uji coba chat" di checklist persiapan (4.5).
- Uji Agent AI (`POST /agent/test`) dan langkah Uji kini berbagi kode putar-ulang yang sama; `ChatInput` menerima `location`, `photo`, dan `voice`.
