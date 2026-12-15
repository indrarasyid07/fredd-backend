## Tombol kamera di chat Telegram

- Pertanyaan isian foto kini punya tombol **📷 Buka kamera** (Mini App Telegram). Tombol membuka kamera belakang langsung di Telegram; foto yang diambil masuk ke chat seperti foto lewat 📎 dan bot membalas seperti biasa (B-XXX).
- Endpoint baru `POST /api/v1/telegram-camera/photos` (launch data Telegram bertanda tangan, foto JPEG mentah). Penolakan (tanpa topik, bukan foto, terlalu besar, penyimpanan mati, terlalu sering) tampil di halaman kamera, bukan di chat.
- Tombol hanya muncul bila `APP_BASE_URL` memakai https.
