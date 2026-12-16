## Diagnostik AI tanpa akses server

- `GET /agent/ai-diagnostics` (admin) menampilkan pengaturan AI server (penyedia, model, host endpoint LLM dan STT, jenis kunci API tanpa kuncinya), daftar panggilan penyedia yang gagal, dan, dengan `?check=speech` atau `?check=llm`, satu panggilan langsung memakai pengaturan server.
- Setiap kegagalan transkripsi pesan suara, unduhan pesan suara, pembacaan jawaban AI, dan pemeriksaan foto kini dicatat di Redis (`ai:errors`, 50 terakhir, 7 hari) beserta status HTTP dan pesan dari penyedia, dengan kunci API disamarkan. Log WARNING `ai <job> failed: …` juga memuat pesan itu.
