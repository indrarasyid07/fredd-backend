## Antrean tinjauan laporan

- Kolom `reports.review_status` (migrasi baru, data lama diisi: terverifikasi = `approved`, perlu ditinjau = `needs_review`, lainnya `auto_approved`) plus `rejected_at`, `rejected_by_user_id`, `rejection_reason`.
- `POST /reports/{id}/approve`, `POST /reports/{id}/reject` (alasan wajib), `POST /reports/approve-passing` ("Setujui yang lolos"), `GET /reports/review-summary`; `GET /reports` menerima `review_status` dan barisnya membawa `review_status` + `review_reason`.
- Detail laporan: `review.status`, `rejected_at`, `rejected_by`, `rejection_reason`.
- Laporan ditolak tidak lagi dihitung di dashboard, tidak bisa dikoreksi, dan tidak dihitung "menunggu" di halaman Voice. `verify` (Voice Lab) juga menandai laporan `approved`.
- Belum: minta konfirmasi penyuluh (`re_requested`), tindak lanjut (5.6).
