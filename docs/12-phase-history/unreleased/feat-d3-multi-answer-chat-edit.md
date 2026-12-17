## Jawab sekaligus (fase 3): ubah jawaban dengan kalimat di ringkasan

- Di ringkasan, "luasnya 3 ha bukan 2", "nama petaninya salah, harusnya Bu Sari", atau "kondisinya bukan sehat tapi terserang" mengubah jawaban itu. Bot menyebut yang diubah, lalu menampilkan ringkasan baru dengan **Kirim** dan **Ubah jawaban**; tidak ada yang terkirim sebelum "Kirim".
- Bila perubahan membuat isian lain wajib (mis. foto untuk "Terserang"), isian itu ditanyakan dulu.
- Nilai yang sama dengan yang tercatat dijawab "Itu sudah sama dengan yang tercatat…".
- Pesan panjang yang tidak terbaca utuh oleh aturan dibaca model bahasa seperti di fase 2.
- Di belakang sakelar `multi_answers`. Pertanyaan dan kalimat tanpa nilai tetap mendapat jawaban lama, dan tombol **Ubah jawaban** tidak berubah.
- `ai.extraction.as_correction` merapikan kalimat koreksi (nilai lama setelah "bukan", "salah", "harusnya", "-nya"). Nama isian yang disebut tidak lagi dihitung sebagai kata yang belum terbaca.
