## Angka Aktivitas Agent

- `GET /agent/stats` (reviewer): kartu ringkasan hari ini dibanding kemarin, percakapan per jam, pembagian tugas pesan bot, dan status kanal (B-XXX).
- Mesin percakapan menandai tujuan setiap balasan (`collect`, `clarify`, `escalate`, `other`) di `messages.payload.purpose`.
- Kejadian baru `clarification_asked` di `GET /activity` setiap kali jawaban ditanyakan ulang (migrasi constraint `activity_events.type`).
