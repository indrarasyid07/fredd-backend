# Dashboard

Data di balik halaman `/app` ([frontend ui/dashboard.md](https://github.com/indrarasyid07/fredd-frontend/blob/development/docs/06-domain-guides/ui/dashboard.md)): ringkasan angka, peta, daftar laporan terbaru, ekspor, dan event realtime. Format respons: [api-conventions.md](../03-api/api-conventions.md#format-respons).

**Status: sebagian dibangun** (20 November 2026): `GET /dashboard/summary` **ada (4.2)**, `GET /reports` dan `GET /reports/{id}` **ada (4.3)**, lihat [endpoints.md](../03-api/endpoints.md#laporan-field-reports); `summary`, `map`, `count`, SSE, dan ekspor masih rancangan. Tampilan frontend sudah dibangun dengan data contoh; daftar kebutuhan per elemen layar: [backend-needs.md](https://github.com/indrarasyid07/fredd-frontend/blob/development/docs/06-domain-guides/ui/backend-needs.md). Semua endpoint di bawah **menunggu modul `workspaces`, `forms`, `extension_workers`, dan `reports`** (urutannya di [roadmap](../10-roadmap/roadmap.md)); dashboard hanya membaca, tidak menulis data lapangan.

## Prinsip

- **Server menghitung, klien menampilkan.** Semua angka, persen, dan insight dihitung di backend dari kueri atas `reports`; frontend hanya memformat dan menskalakan batang.
- **Satu zona waktu per workspace** (`workspaces.timezone`, bawaan `Asia/Jakarta`). "Hari ini", "kemarin", dan batas 7/30 hari memakai tengah malam zona itu; semua timestamp dikirim ISO 8601 dengan offset.
- **Terbatas pada workspace sesi.** Tiap kueri memfilter `workspace_id` dari keanggotaan sesi; id dari klien tidak pernah dipercaya tanpa dicek ke workspace itu.
- **Laporan ditolak tidak dihitung** (5.3): semua kueri dashboard memakai `review_status <> 'rejected'`; nilai isian (`report_values`) dari laporan ditolak juga diabaikan. KPI "perlu ditinjau" per struktur = `needs_review` + `re_requested`.
- **Peran:** `reviewer` ke atas membaca dashboard. Ekspor butuh `form_editor` ke atas.
- **Kondisi** = kolom `reports.condition` (`healthy`, `attention`, `infected`, atau null). Kolom ini disalin dari isian struktur data yang ditandai berperan `condition` (lihat [Kondisi laporan](#kondisi-laporan)). Laporan tanpa kondisi dihitung terpisah sebagai `unknown`.

## Definisi angka

| Angka | Definisi |
|---|---|
| `reports_today` | `COUNT(*)` laporan dengan `received_at` ≥ awal hari ini (zona workspace) |
| `delta_pct` | `(hari ini − kemarin sampai jam yang sama) / kemarin × 100`, satu desimal; `null` bila kemarin 0 |
| `trend` | Jumlah laporan per hari untuk 7 hari terakhir (untuk garis tren kecil) |
| `active_workers` | Penyuluh `status = active` yang punya ≥ 1 laporan hari ini |
| `total_workers` | Penyuluh `status = active` (tidak termasuk "menunggu undangan") |
| `not_reported` | `total − active` |
| `monitored_land.area_ha` | Jumlah isian luas (ha) dari laporan **terbaru per titik lahan** dalam 30 hari terakhir. "Titik lahan" = lokasi yang dibulatkan ke grid 50 m per penyuluh dan struktur |
| `monitored_land.points` | Jumlah titik lahan unik pada rentang yang sama |
| `monitored_land.regencies` | Jumlah kabupaten/kota berbeda di antara titik itu |
| `completion.percent` | Laporan hari ini dengan semua isian wajib terisi ÷ laporan hari ini × 100, dibulatkan; `null` bila 0 laporan |
| `completion.blurry_rejected` | Foto hari ini yang diminta ulang karena buram: pesan masuk `kind = photo` dengan `payload.media_refused = "blurry"` (5.1). Foto buram yang tetap disimpan setelah diminta ulang tidak dihitung |
| `conditions` | Hitungan per kondisi untuk laporan pada **rentang yang dipilih** (`range`) |
| persen kondisi | Dibulatkan dengan metode sisa terbesar sehingga jumlahnya 100 |
| `top_infected_regions` | Maksimal 2 wilayah dengan `infected` terbanyak (pada rentang); kosong bila tidak ada |
| `top_regions` | 3 wilayah dengan laporan terbanyak pada rentang |

Rentang `range`: `today` (bawaan), `7d`, `30d`. KPI, grafik 7 hari, dan "terbaru" **tidak** mengikuti `range`; hanya `conditions`, `top_infected_regions`, `top_regions`, dan data peta.

## Endpoint

Semua di bawah `/api/v1`, `reviewer` ke atas kecuali disebut lain.

### `GET /dashboard/summary?range=today|7d|30d`

```json
{
  "as_of": "2026-11-13T10:30:00+07:00",
  "timezone": "Asia/Jakarta",
  "kpis": {
    "reports_today": { "value": 128, "yesterday_same_time": 114, "delta_pct": 12.3, "trend": [58, 41, 96, 91, 108, 117, 128] },
    "workers": { "active": 9, "total": 12, "not_reported": 3 },
    "monitored_land": { "area_ha": 1842.0, "points": 214, "regencies": 6 },
    "completion": { "percent": 79, "blurry_rejected": 5 }
  },
  "daily": [
    { "date": "2026-11-07", "count": 58 }, { "date": "2026-11-08", "count": 41 },
    { "date": "2026-11-09", "count": 96 }, { "date": "2026-11-10", "count": 91 },
    { "date": "2026-11-11", "count": 108 }, { "date": "2026-11-12", "count": 117 },
    { "date": "2026-11-13", "count": 128 }
  ],
  "conditions": {
    "range": "today", "total": 128,
    "items": [
      { "key": "healthy", "count": 74, "percent": 58 },
      { "key": "attention", "count": 35, "percent": 27 },
      { "key": "infected", "count": 19, "percent": 15 }
    ],
    "unknown": 0,
    "top_infected_regions": [{ "region_id": "…", "name": "Cianjur", "count": 7 }, { "region_id": "…", "name": "Purwakarta", "count": 5 }]
  },
  "top_regions": [{ "region_id": "…", "name": "Cianjur", "count": 24 }, { "region_id": "…", "name": "Garut", "count": 21 }, { "region_id": "…", "name": "Bandung Barat", "count": 19 }],
  "setup": { "form_created": true, "test_run_done": false, "channel_and_worker": false, "has_reports": true }
}
```

`daily` selalu 7 entri berurutan (hari tanpa laporan bernilai 0), hari ini terakhir. `hourly` = `{yesterday: [24], today: [24]}`, jumlah laporan per jam (jam 0–23 di zona workspace), untuk peta jam sibuk di Laporan masuk; jam yang belum lewat hari ini bernilai 0. Cache lama tanpa `hourly` dianggap tidak ada (dihitung ulang). **Dibangun (4.2) dengan tambahan:** `previous_daily` (7 hari sebelum `daily`, garis pembanding di grafik) dan `channels` (`whatsapp`/`telegram` dalam persen untuk 7 hari itu, jumlah 100). Wilayah di `top_regions` dan `top_infected_regions` adalah **kabupaten/kota** (laporan berwilayah kecamatan dihitung ke induknya). `setup.test_run_done` (Langkah 4.5) benar bila workspace punya entri audit `form.test_run`, yang ditulis saat uji coba chat di wizard selesai (Langkah 3.12); sebelum 3.12 nilainya selalu `false`. Keempat penanda berdiri sendiri: langkah yang selesai lebih dulu tetap tercentang walau langkah sebelumnya belum. `completion.blurry_rejected` selalu 0 sampai skor buram (5.1). Cache **tidak** dibuang saat laporan baru (modul laporan berada di bawah dashboard); laporan baru tampil paling lambat 15 detik, pembuangan lewat event `report.created` menyusul bersama SSE (6.1). `setup` mengatur kondisi kosong dan checklist. Cache Redis 15 detik per `(workspace, range)`, dibuang saat ada `report.created`.

### `GET /dashboard/map?range=&form_id=&color_by=&value=`

**Status implementasi (28 November 2026, Langkah 5.2):** ada di `/dashboard/map` (bukan `/reports/map`, B-XXX), dengan `color_field` umum untuk sektor lain, `privacy` untuk sektor kesehatan, dan batas wilayah lewat `GET /dashboard/boundaries`. Rincian di [endpoints.md](../03-api/endpoints.md). Bentuk di bawah adalah rancangan awal.

```json
{
  "range": "today",
  "total": 128,
  "legend": { "healthy": 74, "attention": 35, "infected": 19, "unknown": 0 },
  "regions": [
    { "region_id": "…", "name": "Cianjur", "centroid": [107.14, -6.82], "count": 24,
      "by_condition": { "healthy": 12, "attention": 5, "infected": 7 },
      "color": "infected", "latest_report_id": "…" }
  ],
  "points": [{ "id": "…", "lat": -6.8214, "lng": 107.1402, "condition": "infected" }],
  "truncated": false
}
```

- **`color` wilayah**: `infected` bila porsi `infected` ≥ `alert_threshold` (bawaan 0,25) dari laporan wilayah itu, `attention` bila `infected + attention` ≥ ambang (dan bukan infected), selain itu `healthy`. Ambang di `workspaces.settings.map_alert_threshold`. Wilayah tanpa laporan tidak dikirim.
- **`points`** maksimal 2.000 per respons (terbaru dahulu); bila lebih, `truncated: true` dan klien menampilkan peringatan "Menampilkan 2.000 titik terbaru". Titik hanya berisi yang perlu digambar; detail diambil lewat `/reports/{id}`.
- `centroid` dari `reference_data` wilayah (GeoJSON), `[lng, lat]`.
- Batas dan nama wilayah untuk peta dasar: `GET /reference-data?type=region&geometry=true` (di-cache lama; berubah jarang).

### `GET /reports/{id}`

Rincian untuk panel detail:

```json
{
  "id": "…", "code": "LP-2411-0248", "form": { "id": "…", "name": "Survei Kondisi Tanaman" },
  "received_at": "2026-11-13T10:24:00+07:00",
  "worker": { "id": "…", "name": "Budi Santoso", "region": "Cianjur", "channel": "whatsapp" },
  "location": { "lat": -6.8214, "lng": 107.1402, "accuracy_m": 12, "village": "Sukamulya", "district": "Warungkondang" },
  "region": { "id": "…", "name": "Cianjur", "report_count": 24 },
  "fields": [
    { "label": "Nama petani", "type": "text", "value": "Pak Slamet" },
    { "label": "Komoditas", "type": "choice", "value": "Padi" },
    { "label": "Luas lahan", "type": "number", "value": 1.5, "unit": "ha" },
    { "label": "Kondisi tanaman", "type": "condition", "value": "infected" }
  ],
  "photos": [{ "id": "…", "url": "…", "thumb_url": "…", "expires_at": "…" }],
  "review": { "needs_review": true, "reason": "Luas lahan di atas 50 ha menunggu konfirmasi petugas senior." }
}
```

**Bentuk yang dibangun (4.3)** sedikit berbeda dari contoh di atas: tiap isian berisi `key`, `label`, `type` (jenis isian struktur), `value` (jawaban mentah), `display` (teks siap tampil), `unit`; `worker` tanpa `region`; `region` tanpa `report_count`; foto `{id, field_key, position, url, expires_at}` tanpa `thumb_url` (menyusul 5.1); `review.reasons` berupa daftar kalimat. `fields` mengikuti urutan dan label **versi struktur data saat laporan dibuat** (`form_versions.definition`), jadi laporan lama tetap terbaca setelah struktur berubah. URL foto bertanda tangan, berlaku 15 menit. `region.report_count` mengikuti rentang aktif di dashboard bila `range` dikirim.

### `GET /reports?limit=5&sort=-received_at`

Daftar ringkas untuk "Laporan terbaru" (juga dipakai tabel laporan nanti): `id`, `code`, `worker` (id, nama), `region`, `commodity`, `condition`, `received_at`.

Tabel **Laporan masuk** (`/app/incoming-reports`) memakai endpoint yang sama dengan `q` (cari kode, nama penyuluh, atau nama wilayah; `ILIKE`, ≤ 100 karakter), filter `condition`, dan halaman berikutnya lewat cursor ("Muat lebih banyak").

### `GET /reports/count`

`range=today|7d|30d|custom&from=&to=&form_id=&region_id=&condition=` → `{ "count": 128 }`. Dipakai ringkasan jendela unduh; `from`/`to` untuk `custom` (tanggal lokal, maksimal rentang 366 hari). Tanpa filter apa pun kecuali rentang, memakai indeks `(workspace_id, received_at)`.

### Ekspor

| Method | Path | Peran | Catatan |
|---|---|---|---|
| POST | `/reports/exports` | form_editor | Membuat pekerjaan; `200` + `{ id, status, … }` (aturan proyek: tanpa 202); `429` bila ≥ 3 ekspor berjalan untuk workspace |
| GET | `/reports/exports/{id}` | pembuat atau admin | `{ status, row_count, filename, expires_at, error }` |
| GET | `/reports/exports/{id}/download` | pembuat atau admin | Berkas langsung lewat API, bukan `download_url` bertanda tangan (B-XXX): tiap unduhan bisa diaudit dan penyimpanan lokal di dev ikut bekerja |

**Status implementasi (28 November 2026, Langkah 5.4):** Excel dan CSV ada; PDF (11.2), `include.map`, email/notifikasi > 50.000 baris, dan SSE `export.ready` kini ada (6.1). Batas 50.000 baris per berkas; di atasnya ekspor gagal dengan alasan. `include.photos` di Excel = kolom "Jumlah foto". Filter wilayah kabupaten mencakup laporan yang tercatat di kecamatannya.

```json
{
  "format": "pdf",
  "range": { "type": "7d" },
  "form_id": "…", "region_ids": [], "conditions": [],
  "include": { "map": true, "photos": true, "gps": true },
  "anonymize_farmers": false
}
```

- `format`: `pdf`, `xlsx`, `csv`. `range.type`: `today`, `7d`, `30d`, `custom` (dengan `from`, `to`). `region_ids`/`conditions` kosong = semua.
- **Pekerjaan Taskiq**, bukan di request. Status: `queued` → `running` → `done` | `failed`. Klien memantau lewat SSE (`export.ready`) dengan cadangan polling 2 detik.
- Berkas ditulis ke penyimpanan objek (bucket privat), `download_url` bertanda tangan 15 menit, berkas dihapus setelah 7 hari. Ekspor di atas **50.000 laporan** ditulis sama tetapi tautannya juga dikirim lewat email dan notifikasi.
- **CSV** mengabaikan `include.map` dan `include.photos` (server menolak `true` untuk keduanya dengan `422`). **`anonymize_farmers`** mengganti nama petani dengan inisial di ketiga format.
- **PDF:** ringkasan, grafik, peta statis, dan tabel; **Excel:** satu lembar per struktur data, kolom mengikuti isiannya.
- Tiap permintaan ekspor dan tiap unduhan dicatat di `audit_logs` (siapa, filter, jumlah baris). Berkas tidak berisi nomor HP penyuluh.
- **Samarkan nama petani (B-XXX):** `anonymize_farmers` menulis isian berperan `person` (Nama orang) sebagai inisial ("Pak Slamet" → "P. S."), juga di susunan kolom klien. Peran `person` hanya untuk teks pendek; templat bawaan menandai isian nama petani/peternak/nelayan/pemilik.
- **Unduhan terjadwal (B-XXX):** lihat `/reports/export-schedules` di [endpoints.md](../03-api/endpoints.md). Penerima jadwal boleh melihat dan mengunduh ekspornya.
- **Kolom sesuai format klien (B-XXX):** `columns: [{source, header}]` (maks. 200) membuat berkas berisi hanya kolom itu, dengan urutan dan judul itu, agar bisa langsung diimpor ke sistem klien. Wajib `form_id`. `source` = nilai tetap (`code`, `worker`, `received_at`, `region`, `complete`, `needs_review`, `latitude`, `longitude`, `accuracy_m`, `photo_count`) atau `field:<key>`; isian harus ada di versi terkini (`422 invalid_export` di `columns.N.source`). Pilihan dan judul bawaannya: `GET /reports/exports/columns?form_id=`. Dengan `columns`, `include.gps`/`include.photos` tidak berlaku: klien memilih sendiri. Isian yang hilang di versi lama laporan menjadi sel kosong. Susunan terakhir per struktur diingat di peramban (bukan di server).
- Ekspor terjadwal ("Jadwalkan berkala") ditunda ke Fase 6; belum ada endpoint.

## Event realtime (SSE)

**Ada (6.1, 3 Desember 2026).** `GET /events` (reviewer ke atas; satu aliran per tab dashboard). Workspace dari header `X-Workspace-Id` atau, karena `EventSource` di browser tidak bisa mengirim header, dari `?workspace_id=`; keduanya dicek terhadap keanggotaan pengguna seperti endpoint tenant lain (B-051). Header `Cache-Control: no-cache, no-transform` mencegah lapisan gzip (proxy dev Next.js) menahan aliran. Format `id:` + `event:` + `data:` JSON, `retry: 3000`; klien yang tersambung ulang mengirim `Last-Event-ID` dan server memutar ulang hingga 100 event yang terlewat, tanpa duplikat. Heartbeat komentar `: ping` setelah 20 detik tanpa event. Aliran ditutup setelah 15 menit lalu browser tersambung ulang sendiri, sehingga sesi dan peran dicek ulang (sesi yang dicabut berhenti menerima event).

| Event | Data | Dipicu |
|---|---|---|
| `report.created` | `{ id, code, form_id, region_id, condition, lat, lng, received_at, needs_review }` | Laporan baru disimpan (`reports.service.create_report`) |
| `report.updated` | `{ id, needs_review, status }`; "Setujui yang lolos": `{ count, status }` | Disetujui, ditandatangani tuntas, ditolak, atau dikoreksi |
| `worker.activity` | `{ worker_id, last_report_at }` | Penyuluh mengirim laporan |
| `worker.joined` | `{ worker_id, form_id }` | Penyuluh mengonfirmasi bergabung ("Ya, tetap") |
| `conversation.needs_help` | `{ conversation_id }` | Percakapan butuh bantuan (minta admin atau aturan ambil alih); klien memuat ulang jumlahnya |
| `export.ready` | `{ id, status }` (`done`/`failed`) | Ekspor selesai atau gagal |

Event kecil: id dan beberapa nilai, tanpa isi laporan atau nama. Penulis memanggil `events.emit(db, …)` di dalam transaksinya; event baru dikirim setelah **commit** (listener `after_commit` SQLAlchemy), lewat **Redis Streams** `events:{workspace_id}` (`XADD MAXLEN ~ 1000`), bukan pub/sub, agar putar ulang mungkin (B-047). Pengiriman *best effort*: Redis mati tidak menggagalkan chat atau request.

## Kondisi laporan

Dashboard menganggap "kondisi tanaman" sebagai satu isian struktur data yang ditandai **peran `condition`** (jenis isian pilihan dengan tiga nilai standar: Sehat, Perlu perhatian, Terserang). Saat laporan disimpan, nilainya disalin ke `reports.condition`. Struktur tanpa isian berperan `condition` menghasilkan laporan `unknown` ("Tanpa kondisi"). Penandaan peran ini **belum ada** di desain struktur data dan harus ditambahkan di [forms.md](https://github.com/indrarasyid07/fredd-frontend/blob/development/docs/06-domain-guides/ui/forms.md) sebelum irisan 1 (pertanyaan terbuka frontend no. 5); isian luas lahan memakai peran `area` dengan cara yang sama (`reports.area_ha`).

## Model data tambahan

| Tabel / kolom | Isi | Catatan |
|---|---|---|
| `reports.area_ha` | numeric, null | Disalin dari isian berperan `area` |
| `reports.plot_key` | text | Hash grid 50 m + penyuluh + struktur; untuk "titik lahan unik" |
| `reports.complete` | boolean | Semua isian wajib terisi |
| `report_exports` | `workspace_id`, `requested_by`, `params` JSONB, `status`, `object_key`, `row_count`, `error`, `created_at`, `finished_at`, `expires_at` | Satu baris per ekspor |
| `dashboard_layouts` | `workspace_id`, `form_id` (unik per workspace), `widgets` JSONB (daftar datar widget), `updated_by` | Tata letak yang diatur admin/editor (11.3b); tanpa baris = bawaan sektor |
| `dashboard_settings` | `workspace_id` (unik), `default_form_id` (null = semua struktur, `SET NULL` saat struktur dihapus) | Dashboard yang dibuka pertama kali |
| `workspaces.settings.map_alert_threshold` | float 0–1, bawaan 0,25 | Ambang warna pin wilayah |

Indeks: `reports (workspace_id, received_at DESC)`, `reports (workspace_id, region_id, received_at DESC)`, `reports (workspace_id, condition, received_at DESC)`, `reports (workspace_id, plot_key, received_at DESC)`. `reports.code` tetap format `LP-YYMM-NNNN` ([data-model](../04-database/data-model.md#detail-penting)).

## Dashboard per struktur yang diatur sendiri (11.3b)

- Urutan tampilan saat membuka `/app/dashboard` tanpa `?view`: `dashboard_settings.default_form_id` → bila workspace hanya punya satu struktur terbit, struktur itu → selain itu semua struktur (`?view=all` memaksa semua struktur).
- Tata letak satu struktur: `dashboard_layouts.widgets` bila ada, selain itu tata letak bawaan sektor (`sector_code` dari templat wizard; FE `layoutForSector`).
- Hanya katalog widget, hanya isian struktur itu sendiri, tanpa query bebas (D17). Semua angka tetap dari `GET /dashboard/forms/{id}`.

## Performa dan cache

- `summary` dan `map` untuk satu workspace dihitung dalam satu transaksi baca dengan CTE; target p95 < 300 ms pada 100.000 laporan.
- Hasil di-cache di Redis (15 detik) dan dibuang saat event `report.created` bagi workspace itu, sehingga lonjakan laporan tidak menjalankan ulang kueri berat berkali-kali (maksimal sekali per 2 detik per workspace).
- `points` dibatasi 2.000; bila pemakaian nyata membutuhkan lebih, pindah ke tile vektor yang dihasilkan server (Fase lanjutan).

## Tes wajib

| # | Skenario | Harapan |
|---|---|---|
| 1 | Workspace A tidak melihat laporan workspace B di `summary`, `map`, `reports/{id}`, `count`, dan ekspor | Hanya data sendiri; id milik B → `404` |
| 2 | `daily` untuk hari tanpa laporan | 7 entri, nilai 0 |
| 3 | Batas hari di zona `Asia/Jakarta` (laporan 23.59 dan 00.01) | Jatuh ke hari yang benar |
| 4 | `delta_pct` saat kemarin 0 | `null` |
| 5 | Persen kondisi 3 nilai tidak bulat | Jumlah tepat 100 |
| 6 | Warna wilayah di sekitar ambang (24% vs 25%) | `attention`/`infected` sesuai aturan |
| 7 | Lebih dari 2.000 titik | `truncated: true`, 2.000 terbaru |
| 8 | Laporan lama setelah struktur berubah | `fields` memakai versi lama |
| 9 | Ekspor CSV dengan `include.photos = true` | `422` |
| 10 | Ekspor oleh `reviewer` | `403` |
| 11 | `anonymize_farmers` | Tidak ada nama petani lengkap di berkas |
| 12 | SSE: sambung ulang dengan `Last-Event-ID` | Event terlewat diputar ulang, tidak ada duplikat |

## Irisan pengerjaan

| Irisan | Isi | Syarat |
|---|---|---|
| 1 | `summary` + `reports` (daftar, detail) | Tabel `reports`, `report_photos`, `extension_workers`, `workspaces` |
| 2 | `reports/map` + data wilayah + tile peta | `reference_data` wilayah Jawa Barat (seeder `reference`) |
| 3 | `/events` SSE + Redis Streams | Pengirim laporan (ingest) |
| 4 | `count` + ekspor CSV/Excel | Pekerjaan Taskiq, penyimpanan objek |
| 5 | Ekspor PDF (peta statis + grafik) | Irisan 4 |
| 6 | Seeder `demo`: workspace, 12 penyuluh, ~150 laporan 14 hari | Irisan 1 |

Irisan 6 dikerjakan bersama irisan 1 agar frontend punya data nyata untuk dikembangkan ([seed-data.md](../09-seeding/seed-data.md)).

## Pertanyaan terbuka

| # | Pertanyaan | Usulan |
|---|---|---|
| 1 | Penyimpanan objek (R2/S3/MinIO) untuk foto dan ekspor | Mengikuti keputusan penyimpanan foto laporan; satu bucket privat |
| 2 | Pustaka PDF (WeasyPrint, headless browser) dan peta statis | WeasyPrint untuk teks/tabel; peta statis dari tile milik sendiri |
| 3 | Penyedia tile peta | PMTiles milik sendiri (lihat frontend dashboard.md, F-037) |
| 4 | Ambang `blur_score` penolakan foto | Ditetapkan bersama modul foto laporan |
| 5 | Batas titik lahan 50 m | Tinjau setelah ada data nyata |
