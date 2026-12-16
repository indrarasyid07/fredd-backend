## Tombol lokasi tidak menempel, dan alasan pesan suara tidak terbaca

- Tombol "📍 Kirim lokasi" (keyboard balasan Telegram) dihapus oleh pesan bot berikutnya yang tanpa tombol. Sebelumnya keyboard itu tidak pernah dihapus, jadi muncul di setiap pertanyaan setelah langkah lokasi.
- Pesan suara yang tidak terbaca kini dijawab sesuai alasannya (`payload.voice_status`): fitur suara belum aktif untuk topik ini (tanpa penyedia STT, atau "Suara & foto" dimatikan di Pengaturan agent), rekaman gagal diproses, atau rekaman tanpa ucapan. Kalimat lama tetap dipakai bila alasannya tidak diketahui (simulator, uji coba).
- Transkrip yang ternyata kalimat petunjuk (prompt) STT, yang dikembalikan model untuk rekaman pendek atau pelan, dianggap tanpa ucapan dan tidak lagi tersimpan sebagai jawaban.
- `uv run python -m scripts.try_voice voice.ogg` mentranskripsi berkas suara persis seperti bot (penyedia, model, dan petunjuk dari `.env`), tanpa database.
