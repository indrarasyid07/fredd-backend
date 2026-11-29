## Balasan tertinggal dan cek kesehatan saat polling

- Cron `conversations.sweep_pending_messages` (tiap menit) mengirim balasan yang tertinggal `pending` lebih dari 2 menit, dan menandai `failed` yang lebih dari 1 jam (B-XXX).
- `deliver` menyimpan `uncertain` sebelum memanggil kanal, sehingga proses yang mati di tengah kiriman tidak menyebabkan pesan dobel.
- `scripts.telegram_poll` menulis `telegram:polling`; selama itu cek kesehatan bot tidak melaporkan webhook kosong, dan status Telegram di Aktivitas Agent tidak lagi "Bermasalah" karena polling.
