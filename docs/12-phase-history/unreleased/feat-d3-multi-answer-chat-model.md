## Jawab sekaligus (fase 2)

- Pesan panjang (≥ 5 kata, bukan pertanyaan) yang tidak terbaca utuh oleh aturan dibaca sekali oleh model bahasa untuk isian saat ini dan semua isian yang belum terjawab: "lahannya pak slamet kira-kira dua hektaran kena hama" → nama petani, luas, kondisi dalam satu konfirmasi. Nilai yang aturan temukan pasti (nama isian, satuan, label pilihan) tetap memakai bacaan aturan; model menggantikan tebakan nama dari kata di depan kalimat. Bila model hanya membaca isian saat ini, bot bertanya "Maksudnya …?" seperti sebelumnya.
- `read_sentence` menerima `asked` (isian yang baru ditanyakan); prompt-nya kini untuk pesan ketik maupun pesan suara. Voice Lab tidak berubah.
- Takarir foto dibaca (`Inbound.caption`): nilainya menjadi saran yang dikonfirmasi satu per satu, di pertanyaan foto maupun foto sebelum `mulai`. Takarir tidak pernah dibaca sebagai perintah atau jawaban.
- "Lapor langsung" dengan beberapa topik:
  - Dengan topik aktif, pesan langsung dibaca untuk topik itu.
  - Saat bot menanyakan topik, pesan disimpan (`held_text`) dan dibaca untuk topik yang dipilih, termasuk antar-organisasi untuk pesan ketik.
- `POST /agent/test` mengembalikan `ai_values` dan memutarnya ulang tanpa memanggil model lagi. Frontend Pengaturan agent mengirimnya kembali.
- Kata di depan kalimat yang tidak berisi jawaban ("kira2 setengah hektar") tidak lagi dijadikan jawaban isian saat ini.
