## Petugas tindak lanjut laporan (Langkah 5.6)

- Tabel `report_assignments` (migrasi `c93d92e79fb2`) dan endpoint `GET /reports/assignees`, `GET/PUT /reports/{id}/assignment`, `POST .../remind`, `POST .../resolve`.
- Petugas adalah anggota aktif organisasi dan menerima email saat ditugaskan atau diingatkan; pengingat paling sering sekali per jam.
- Setiap langkah tercatat di audit log (`report.assign`, `report.reassign`, `report.remind`, `report.resolve`).
