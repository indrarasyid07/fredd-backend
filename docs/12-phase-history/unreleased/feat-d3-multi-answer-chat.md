## Jawab sekaligus (fase 1)

- Satu pesan penyuluh (ketik, atau suara yang ditranskripsi) bisa mengisi beberapa isian struktur mode `chat`: "Pak Slamet, 2 ha, terserang" → nama petani, luas, kondisi. Nilai ditemukan lewat nama isian ("luas lahan 2 ha"), satuan yang hanya dimiliki satu isian ("2 ha", "Rp 15.000"), atau label pilihan tunggal yang hanya ada di satu isian ("terserang"); pertanyaan saat ini menang bila bentrok. Tanpa model bahasa.
- Semua nilai dari satu pesan dikonfirmasi dalam satu pesan "Saya catat: … Betul?" [Ya, betul] [Ada yang salah]. "Ada yang salah" → pilih isian yang salah → hanya isian itu ditanyakan ulang. Pesan lain di tengah konfirmasi membuang nilai-nilainya dan dibaca sebagai jawaban biasa. Aturan, catatan di luar batas, dan antrean tinjauan berlaku untuk setiap nilai.
- "Lapor langsung": di luar laporan, pesan yang memberi ≥ 2 nilai langsung memulai laporan dengan nilai itu (hanya bila penyuluh punya satu topik).
- Petunjuk "Bisa juga dijawab sekaligus, misalnya: …" sekali di laporan pertama penyuluh pada topik itu.
- Sakelar organisasi `multi_answers` di Pengaturan agent ("Jawab sekaligus"), bawaan mati. Kejadian baru `answers_read_together` (`fields`, `count`, `fixed`) di Aktivitas Agent; migrasi `b58fcf02fb8d`.
- Pesan yang hanya menjawab satu isian, topik Voice Lab, dan mengubah jawaban dari ringkasan tidak berubah.
