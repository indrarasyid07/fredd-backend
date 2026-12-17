## Foto yang dipakai ulang ditandai untuk ditinjau

- Setiap foto laporan kini diberi sidik jari saat masuk. Bila foto laporan baru sama dengan foto laporan lain di organisasi yang sama, termasuk setelah dikompres ulang atau diperkecil oleh HP atau Telegram, laporan itu masuk antrean tinjau dengan alasan "Foto sama dengan laporan …".
- Di halaman laporan, foto itu menautkan laporan sebelumnya (`photos[].duplicate_of`).
- Penyuluh tidak diberi tahu. Foto organisasi lain tidak pernah dibandingkan. Tanpa model AI.
- Batas kemiripan diatur `PHOTO_DUPLICATE_DISTANCE` (bawaan 5 bit dari 64; negatif = mati). Migrasi baru menambah `report_photos.photo_hash` dan `duplicate_of_id`.
