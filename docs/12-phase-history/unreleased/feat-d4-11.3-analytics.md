## Laporan & Analitik dari data nyata (Langkah 11.3)

- Modul baru `analytics` (baca saja) dengan `GET /analytics/summary`, `GET /analytics/trends`, `GET /analytics/extension-workers` untuk peninjau ke atas. Filter sama di ketiganya: `period` (`7d`/`30d`/`90d`), `form_id`, `region_id`, `channel`.
- Ringkasan: total laporan dibanding periode sebelumnya, kejadian (`infected`), kepatuhan lapor, otomatisasi agent (percakapan tanpa takeover), median waktu respons bot, komposisi kondisi, kanal, dan opsi filter wilayah.
- Tren: laporan & kejadian per hari, peta panas laporan per kabupaten/kota (atau per kecamatan bila wilayah dipilih) untuk 8 minggu terakhir.
- Peringkat kepatuhan penyuluh aktif dengan kelengkapan laporan.
- Tanpa migrasi. Definisi angka: `docs/06-domain-guides/analytics.md` (B-XXX).
