# Analitik (Laporan & Analitik)

Modul `app/modules/analytics/` (hanya membaca) melayani layar `/app/analytics` (Langkah 11.3). Semua angka dihitung backend; frontend hanya memformat (B-044). Setiap query difilter `workspace_id` sesi dan **tidak menghitung laporan yang ditolak**, sama seperti dashboard.

## Periode dan filter

- `period`: `7d`, `30d` (bawaan), `90d`. Periode = N hari kalender terakhir di zona waktu workspace, dari 00.00 hari pertama sampai sekarang. **Periode sebelumnya** = N hari tepat sebelum itu.
- `form_id`: satu struktur data. Id dari workspace lain tidak menghasilkan apa-apa (bukan 404, tidak membocorkan keberadaan).
- `region_id`: kabupaten/kota atau kecamatan. Laporan yang wilayahnya sama dengan id itu atau kecamatan di bawahnya. Untuk peringkat penyuluh, yang dipakai wilayah penyuluh.
- `channel`: `whatsapp` / `telegram`, kanal penyuluh (punya Telegram id atau tidak), sama seperti dashboard dan daftar laporan.

## Definisi angka (B-XXX)

| Angka | Definisi |
|---|---|
| Total laporan | Laporan dalam periode yang lolos filter; `delta_pct` = (sekarang − sebelumnya) ÷ sebelumnya × 100, `null` bila sebelumnya 0 |
| Kejadian ditandai | Laporan berkondisi `infected`; `percent` dari total laporan |
| Kepatuhan lapor | Penyuluh `active` yang sudah bergabung sebelum akhir periode. Per penyuluh: hari dengan ≥1 laporan ÷ hari sejak bergabung (atau sejak awal periode). KPI = jumlah hari berlaporan ÷ jumlah hari wajib seluruh penyuluh. Belum ada jadwal wajib lapor, jadi **setiap hari dihitung** |
| Otomatisasi agent | Percakapan di balik laporan periode itu yang **tidak** diambil alih admin (event aktivitas `taken_over`) dalam periode. `null` bila tidak ada laporan lewat percakapan (mis. data seed) |
| Waktu respons agent | **Median** detik dari pesan masuk penyuluh ke balasan keluar berikutnya di percakapan yang sama, hanya jeda < 5 menit (jeda lebih lama = orang, bukan bot). Filter wilayah tidak berlaku (pesan tidak punya lokasi) |
| Komposisi kondisi | Jumlah per `healthy`/`attention`/`infected`; persen dari laporan berkondisi, totalnya tepat 100 (sisa terbesar); `unknown` = tanpa kondisi |
| Kanal | Jumlah dan persen per `whatsapp`/`telegram` |
| Tren harian | Laporan dan kejadian per hari dalam periode, hari kosong = 0 |
| Peta panas | **Selalu 8 minggu terakhir** (blok 7 hari yang berakhir hari ini), 6 wilayah teratas. Baris = kabupaten/kota; bila `region_id` diisi, baris = kecamatan di dalamnya (laporan tanpa kecamatan tidak ikut) |
| Peringkat penyuluh | Urut kepatuhan, lalu jumlah laporan, lalu nama; `completeness_percent` = laporan lengkap ÷ laporan penyuluh itu |

## Belum ada

- Wawasan AI (Langkah 11.4) dan laporan terjadwal/riwayat (11.2): layar menampilkan "Segera hadir".
- Periode kustom.
- Cache Redis: belum perlu (±8 query agregat per ringkasan, <1 detik pada data demo). Bila berat, pakai cache 15 detik seperti dashboard atau materialized view.

## Tes

`tests/api/v1/analytics/`: periode & jendela pembanding, kepatuhan per hari penyuluh sejak bergabung, filter kanal/struktur/wilayah, tren harian & 8 minggu peta panas, isolasi workspace, validasi input, serta otomatisasi & waktu respons dari alur Telegram sungguhan dan takeover.
