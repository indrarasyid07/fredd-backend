## Log panggilan AI dan biaya per laporan

- Setiap panggilan model (membaca jawaban, kalimat, foto, transkripsi pesan suara, cek foto, dan lainnya) kini disimpan di tabel baru `ai_calls`: model, endpoint, token, lama panggilan, berhasil atau gagal, dan biaya dalam USD. Isi pesan dan jawaban model tidak disimpan.
- Untuk nilai dari model yang dikonfirmasi penyuluh, dicatat apakah nilai itu disimpan, diubah, ditolak, atau dibuang bersama drafnya.
- `GET /api/v1/agent/ai-usage?days=30` (admin) merangkum biaya, biaya per laporan, kecepatan, kegagalan, dan tingkat penerimaan per job dan per model. Uji coba chat dihitung terpisah.
- `AI_PRICES` (opsional) memberi harga model di luar tabel OpenAI bawaan, mis. Gemma atau Whisper di penyedia lain. Migrasi baru menambah tabel `ai_calls`.
