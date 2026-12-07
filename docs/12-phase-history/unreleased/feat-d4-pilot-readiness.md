## Siap pilot: hasil pilot, kolom ekspor klien, templat agribisnis

- `GET /analytics/pilot?form_id=&start=`: penyuluh bergabung dan melapor, persentase laporan selesai, median waktu ke laporan pertama, retensi per minggu, dan draf berhenti per isian.
- Kejadian `draft_archived` kini mencatat `details.step` (isian yang sedang ditanyakan) untuk titik putus.
- Ekspor: `columns: [{source, header}]` di `POST /reports/exports` untuk susunan kolom klien; `GET /reports/exports/columns?form_id=` memberi pilihannya.
- Templat: sektor baru "Agribisnis" dengan tiga templat (kunjungan lapangan petugas, demplot & uji produk, taksasi produksi kebun); katalog 9 sektor, 37 templat. Jalankan `uv run python -m scripts.seed templates` di tiap lingkungan.
- `.env.example`: `PRIVACY_POLICY_URL` menunjuk `/privacy`.
- Dokumen: [integration-guide.md](../../06-domain-guides/integration-guide.md) untuk tim TI klien (webhook dan ekspor).
