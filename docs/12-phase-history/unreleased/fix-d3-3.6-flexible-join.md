## Bergabung lebih lentur, tanpa loop konfirmasi

- Perbaikan: penyuluh yang pindah/tambah ke topik organisasi lain terjebak loop "Sudah betul?" → "Pilihan ini sudah tidak berlaku" → kirim kode → "Sudah tergabung". Tombol konfirmasi kini menyebut ikatannya (`join:keep:{assignment_id}`), jadi tetap berfungsi kapan pun ditekan; chat yang sudah terjebak pulih tanpa migrasi (ketik *mulai*, tekan **Ya, betul**).
- Kode topik lain selalu **menambah** topik dan menjadikannya aktif; pertanyaan "Pindah / Tambah topik / Batal" dihapus (tombol lama masih dilayani sampai kedaluwarsa). Konfirmasi + persetujuan data cukup sekali per organisasi (B-XXX).
- `topik` → **Keluar dari topik ini** melepas satu topik (dengan konfirmasi); `topik` tetap bisa dipakai saat topik aktif belum dikonfirmasi.
- Persetujuan admin saat chat sedang di topik lain: pesan persetujuan langsung membawa tombol konfirmasi, tanpa kirim kode lagi.
- Teks bergabung dan topik ditulis ulang mengikuti persona (tombol **Ya, betul** / **Bukan**); nama organisasi hanya disebut di konfirmasi/persetujuan data dan di tombol topik bila chat punya topik dari lebih dari satu organisasi.
