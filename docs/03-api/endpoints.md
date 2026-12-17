# Endpoints

Sketsa awal. Sumber kebenaran setelah implementasi adalah OpenAPI yang di-generate FastAPI. Semua respons JSON memakai [format standar](api-conventions.md#format-respons). Semua di bawah prefix `/api/v1` kecuali webhook.

Kolom "Peran" = peran minimum: `reviewer` < `form_editor` < `admin`.

## Auth & sesi

Rincian request, respons, dan error per endpoint: [auth.md](../06-domain-guides/auth.md). Kolom "Irisan" = urutan pengerjaan; irisan 1-4 sudah dibangun (16 November 2026), `/auth/sessions` belum.

| Irisan | Method | Path | Peran | Keterangan |
|---|---|---|---|---|
| 1 | POST | `/auth/login` | publik | Email + kata sandi → `MeResponse` + cookie sesi; rate limit |
| 1 | POST | `/auth/logout` | opsional | Cabut sesi saat ini; selalu `200`, `data: null` |
| 1 | GET | `/auth/me` | login | `MeResponse`: user + keanggotaan workspace |
| 9.3 | GET | `/auth/sessions` | login | Sesi aktif milik sendiri, `current` menandai sesi ini |
| 9.3 | DELETE | `/auth/sessions/{id}` | login | Keluarkan satu sesi lain; `404` bukan milik sendiri, `409 current_session` |
| 9.3 | POST | `/auth/sessions/revoke-others` | login | Keluarkan semua sesi lain; `data.revoked` |
| 2 | POST | `/auth/register` | publik | Email, nama, instansi, kata sandi; kirim email verifikasi |
| 2 | POST | `/auth/verify-email` | publik | Token dari email; sukses langsung membuat sesi |
| 2 | POST | `/auth/verify-email/resend` | publik | Selalu `200` |
| 3 | POST | `/auth/password/forgot` | publik | Selalu `200` (tidak membocorkan email terdaftar) |
| 3 | POST | `/auth/password/reset` | publik | Token 30 menit + kata sandi baru; cabut semua sesi |
| 4 | GET | `/auth/google/login` | publik | Redirect ke Google (bukan JSON) |
| 4 | GET | `/auth/google/callback` | publik | Buat sesi, redirect ke `next` (bukan JSON) |
| – | GET | `/auth/sessions` | login | Sesi aktif milik user |
| – | DELETE | `/auth/sessions/{id}` | login | Keluarkan sesi lain |

## Workspace & anggota

| Method | Path | Peran |
|---|---|---|
| GET, PATCH | `/workspace` | reviewer / admin — **ada** (Langkah 1.5): pengaturan workspace aktif (nama, jenis organisasi, zona waktu WIB/WITA/WIT, format tanggal, awal pekan, jam operasional, jam tenang, retensi, `member_count`). `PATCH` hanya mengubah field yang dikirim; `null` menghapus jam operasional/jam tenang; tercatat `workspace.updated` (B-057) |
| GET | `/members` | admin — **ada** (Langkah 1.6): daftar anggota + `last_active_at`, pagination cursor |
| GET, POST | `/members/invites` | admin — **ada** (Langkah 1.6): daftar undangan terbuka (`pending`/`expired`), undang `{email, role}` (email yang sama → undangan lama diganti); anggota aktif → `409 already_member`; workspace Perorangan → `409 personal_workspace` (B-055) |
| POST | `/members/invites/{id}/resend` | admin — **ada**: tautan baru + 7 hari lagi; tautan lama mati |
| DELETE | `/members/invites/{id}` | admin — **ada**: batalkan undangan; id workspace lain → `404 invite_not_found` |
| POST | `/invites/preview` | publik — **ada**: `{token}` → nama workspace, email, peran, pengundang; tidak berlaku → `404 invite_invalid` |
| POST | `/invites/accept` | login (tanpa `X-Workspace-Id`) — **ada**: `{token}` → langsung jadi anggota aktif; email beda → `403 invite_email_mismatch` |
| PATCH, DELETE | `/members/{id}` | admin — **ada**: ubah peran (`{role}`), keluarkan; admin terakhir → `409 last_admin`; id workspace lain → `404 member_not_found`; tercatat di `audit_logs` |
| GET | `/audit-logs` | admin — **ada**: terbaru dulu, pagination cursor; `actor_name`, `action`, `target`, `details` |
| POST | `/workspace/export` | admin |
| DELETE | `/workspace` | admin (konfirmasi nama workspace di body) |

## Struktur data (forms)

| Method | Path | Peran |
|---|---|---|
| GET, POST | `/forms` | reviewer / form_editor. **Ada**: daftar terbaru dulu (cursor), filter `?project_id=` (2.8); POST membuat form `draft` + versi 1 sebagai draf, `project_id` opsional (proyek workspace ini, lain → 404 `project_not_found`) |
| PUT | `/forms/{id}/project` | form_editor. **Ada (2.8)**: `{project_id}` memindahkan struktur ke proyek, `null` = keluar dari proyek; berlaku di semua status |
| POST | `/forms/import` | form_editor. **Ada**: `{filename, content_base64}` (≤ 2 MB `.xlsx`/`.csv`) → isian awal (`layout` `template`/`columns`, `sheet`, `rows_read`, `fields`, `skipped[]`, `warnings[]`); tidak menyimpan apa pun; tak terbaca → 422 `import_file_invalid`. Lihat [forms.md](../06-domain-guides/forms.md#impor-dari-excel--csv) |
| GET, PATCH | `/forms/{id}` | reviewer / form_editor (hanya draf). **Ada**: PATCH = autosave wizard (`name`, `description`, `definition`, `settings`); tanpa draf → 409 `form_not_editable` |
| POST, DELETE | `/forms/{id}/draft` | form_editor. **Ada**: POST membuka struktur aktif untuk diubah: draf versi berikutnya, salinan versi aktif; idempoten (draf yang terbuka dikembalikan); audit `form.draft_opened`; diarsipkan → 409 `form_archived`. DELETE membuang draf itu, versi aktif tetap; audit `form.draft_discarded`; form yang belum pernah terbit → 409 `draft_is_only_version`. Lihat [forms.md](../06-domain-guides/forms.md#mengubah-struktur-yang-sudah-aktif) |
| GET | `/form-templates` | reviewer. **Ada**: katalog template wizard per sektor |
| GET | `/forms/{id}/versions` | reviewer |
| POST | `/forms/{id}/validate` | form_editor (periksa otomatis). **Ada**: selalu 200 dengan `{valid, errors[], warnings[]}`; tiap masalah punya `code`, `message`, `field` bertitik (`fields.2.question`); tanpa draf → 409 |
| POST | `/forms/{id}/voice-test` | form_editor. **Ada (12.2)**: `{text}` (≤ 1.000 karakter, kalimat yang akan diucapkan analis) → nilai yang terbaca memakai draf yang sedang disunting (atau versi terbit bila tanpa draf): `values[]` (`key`, `label`, `value`, `display`, `confidence`, `confident`, `heard`, `doubt`) dan `missing[]` isian wajib yang belum disebut. Tidak menyimpan apa pun. Lihat [voice-lab.md](../06-domain-guides/voice-lab.md) |
| POST | `/forms/{id}/test-sessions` | form_editor. **Ada (3.12)**: `{messages: [{text?, button?, location?: {lat, lng}, photo?, voice?, ai_text?}]}` (maks. 40), diputar ulang dari awal tiap panggilan dengan **mesin bot** pada draf (atau versi terbit bila tanpa draf) dan pengaturan agent tersimpan. Balikan `turns`, `status`, `answers` (`{key, label, value}` seperti ringkasan bot). Tidak ada percakapan, laporan, atau pesan yang dibuat. Pesan terakhir yang mengirim laporan mencatat audit `form.test_run` (checklist 4.5). Draf belum lengkap → 422 `draft_not_testable` |
| POST | `/forms/{id}/pilot` | admin (body: daftar extension_worker_id) |
| POST | `/forms/{id}/publish` | admin. **Ada**: draf → versi terbit (`published_at`, `current_version_id`), status `active`, audit `form.publish`; masih ada masalah → 422 `form_has_problems`; tanpa draf → 409 `form_not_editable`; diarsipkan → 409 `form_archived` |
| POST | `/forms/{id}/archive` | admin. **Ada**: status `archived`, audit `form.archive`, idempoten; form arsip tidak bisa diubah atau dipublikasikan |
| GET | `/form-templates` | form_editor |

## Proyek (folder struktur data, Langkah 2.8)

| Method | Path | Peran |
|---|---|---|
| GET, POST | `/projects` | reviewer / form_editor. **Ada**: daftar menurut nama dengan `form_count`; POST `{name}` (≤ 60, spasi dirapikan, unik per workspace tanpa beda huruf → 409 `project_name_taken`), audit `project.create` |
| PATCH, DELETE | `/projects/{id}` | form_editor. **Ada**: ganti nama (audit `project.rename`); hapus hanya foldernya, struktur di dalamnya menjadi tanpa proyek (audit `project.delete`); proyek workspace lain → 404 `project_not_found` |

## Data rujukan

| Method | Path | Peran |
|---|---|---|
| GET, POST | `/reference-data?type=region\|commodity\|farmer_group\|unit` | reviewer / form_editor. **POST ada (2.9)**: entri milik workspace `{type: commodity\|farmer_group\|unit, value, code?, aliases[]}`; nama/kode kembar (termasuk data platform) → `409 reference_item_duplicate`; wilayah tidak bisa ditambah. **GET ada**: filter `parent_id`, `level`, `q` (nama/alias), `geometry=true` (GeoJSON, maks. 50 baris); data platform + milik workspace |
| GET | `/reference-data/locate?lat=&lng=` | reviewer. **Ada**: kecamatan, kab/kota, provinsi dari titik GPS |
| GET | `/reference-data/summary` | reviewer. **Ada (2.9)**: jumlah baris per jenis, `platform` dan `workspace` |
| PATCH, DELETE | `/reference-data/{id}` | form_editor. **Ada (2.9)**: hanya entri milik workspace; baris platform → `403 reference_item_read_only`, milik workspace lain → `404`. Hapus mengosongkan tautan di laporan dan penyuluh (SET NULL) |
| POST | `/reference-data/import` | form_editor. **Ada (2.9)**: `{type, csv}` (teks CSV ≤ 256 KB, ≤ 2.000 baris; pemisah `,` `;` atau tab; kolom `nama`, `kode`, `alias` dipisah `;`). Semua atau tidak sama sekali: galat per baris di `errors[].field` = `rows.<n>.<kolom>` (n dari 1 = baris data pertama). Nama/kode milik workspace → diperbarui; nama platform → ditolak. Berkas tak terbaca → `422 reference_import_invalid` (`field: csv`) |

## Penyuluh (extension workers)

| Method | Path | Peran |
|---|---|---|
| GET | `/extension-workers` | reviewer. **Ada (4.4)**: filter `status` (boleh berulang), `channel` (`telegram`/`whatsapp`), `form_id` (punya topik aktif), `q` (nama); `sort` = `newest` (bawaan), `last_active`, `name`; cursor. Tiap baris: `name`, `status`, `pending_reason`, `channel`, `telegram_username`, `phone_e164`, `region` (`id`, `name`), `joined_at`, `confirmed_at`, `last_active_at`, `topic` (terbaru: `form_id`, `form_name`, `join_code`), `topic_count`. Penyuluh dibuat lewat kode gabung, bukan POST |
| GET | `/extension-workers/summary` | reviewer. **Ada (4.4)**: `total`, `active`, `pending_approval`, `inactive` (left + blocked + unreachable), `new_this_week` (aktif, bergabung 7 hari terakhir), `manual_approval_forms`. Angka laporan menyusul bersama tabel `reports` |
| GET, PATCH | `/extension-workers/{id}` | GET reviewer, PATCH admin. **Ada (4.4)**: GET = baris daftar + `name_source` + `topics` (semua topik, aktif dulu: `form_name`, `status`, `join_code`, `joined_at`, `left_at`). PATCH `name` (→ `name_source = admin`), `region_id` (wilayah yang terlihat workspace, salah → `422 unknown_region` di `region_id`; `null` mengosongkan); audit `extension_worker.updated`. DELETE belum (data laporan harus tetap) |
| GET | `/extension-workers/{id}/reports` | reviewer. Belum: menunggu tabel `reports` (4.0) |
| GET, PATCH | `/forms/{id}/join-code` | reviewer / admin (PATCH: admin). **Ada**: kode (`K7M2-9QXA`), status, `approval_mode`, `max_uses`, `expires_at`, `use_count`, `claimable` (kode aktif dan form pilot/aktif), tautan WhatsApp/Telegram (null bila bot belum diatur). PATCH: `status` (`active`/`paused`), `approval_mode`, `max_uses`, `expires_at` |
| POST | `/forms/{id}/join-code/rotate` | admin. **Ada (3.10)**: kode lama `revoked` (+`revoked_at`), kode baru dengan `approval_mode`, `max_uses`, `expires_at` (bila belum lewat) dan status jeda yang sama, `use_count` 0; audit `join_code.rotated`. Penyuluh yang sudah bergabung tetap terhubung |
| POST | `/extension-workers/{id}/approve` | admin. **Ada (4.6)**: hanya untuk `pending_approval` (selain itu `409 extension_worker_not_pending`; workspace lain `404 extension_worker_not_found`). Penyuluh `active`, topik terbaru dibuka di chat dan bot mengirim "Permintaan Anda sudah disetujui… Sudah benar?" dengan tombol Ya, tetap / Bukan, ganti (bila chat sedang di topik lain, topik itu tetap dan bot hanya mengabarkan). Audit `extension_worker.approved` |
| POST | `/extension-workers/{id}/block`, `/unblock` | admin. **Ada (4.6, diperluas 4.4)**: block untuk penyuluh berstatus apa pun selain `blocked` (`409 extension_worker_already_blocked`): semua topik aktif `left`, `chat_contexts` yang menunjuk topik itu dikosongkan, tanpa pesan ke penyuluh; kode organisasi ini dibalas "kode tertutup". Unblock hanya dari `blocked` (`409 extension_worker_not_blocked`) → `left`; penyuluh bergabung lagi dengan mengirim kode. Audit `extension_worker.blocked` / `.unblocked` |
| POST | `/extension-workers/{id}/move-identity` | admin. **Ada (7.5)**: body `{from_extension_worker_id}` = data yang dibuat saat penyuluh bergabung lagi dari HP/akun barunya. Data `{id}` mengambil identitas baru; topik, draf, laporan, dan aktivitas ikut pindah; data baru dihapus; akun lama tidak lagi diarahkan ke topik organisasi ini. Audit `extension_worker.identity_moved` (kontak disamarkan). Sama → 422 `cannot_move_to_itself`; workspace lain → 404 |
| ~~POST~~ | ~~`/extension-workers/invites`, `/invites/{id}/resend`~~ | dihapus (B-048) |

## Dashboard

Rancangan, belum dibangun. Rincian, skema respons, dan definisi angka: [dashboard.md](../06-domain-guides/dashboard.md).

| Method | Path | Peran |
|---|---|---|
| GET | `/dashboard/forms/{form_id}?range=today\|7d\|30d` | reviewer. **Ada (4.7)**: data widget generik satu struktur (D17): `total`, `daily` 7 hari, setiap isian pilihan (`choices`: nilai, label, jumlah, persen; pilihan tunggal berjumlah 100, pilihan ganda = bagian laporan yang menjawab) dan angka (`numbers`: count, sum, avg, min, max) menurut urutan versi terkini (nilai dari versi lama tetap dihitung), kabupaten teratas. Struktur workspace lain → `404`. **11.3a**: `form.sector_code`, `form.template_code`, `form.has_location`, dan `kpis` (`previous_total` rentang sebelumnya sampai jam yang sama, `delta_pct`, `workers_reporting`, `complete_percent`, `needs_review`) |
| GET | `/dashboard/forms/{form_id}/layout` | reviewer. **Ada (11.3b, B-XXX)**: widget yang disimpan untuk struktur (`widgets[]`: `type` `form_kpis`/`form_daily`/`regions`/`form_latest`/`map`/`composition`/`measure`, `field`, `mode`, `color_by`), `null` = tata letak bawaan sektor. Struktur workspace lain → 404 |
| PUT | `/dashboard/forms/{form_id}/layout` | form_editor. **Ada (11.3b)**: `{widgets}` 1–40, urutan = urutan tampil. `composition` butuh isian pilihan, `measure` isian angka, `map` butuh isian lokasi (`color_by` opsional: pilihan tunggal); widget sama (jenis + isian) tidak boleh dua kali; kunci yang tidak dipakai jenisnya dikosongkan. `422 invalid_widget` dengan `field` `widgets.N[.field]`; struktur belum terbit → `422`. `GET /dashboard/forms/{id}` mengembalikan `layout` (widget yang isiannya sudah dihapus dari struktur dibuang) |
| DELETE | `/dashboard/forms/{form_id}/layout` | form_editor. **Ada (11.3b)**: kembali ke tata letak bawaan sektor; `200` + `{form_id, widgets: null}` |
| GET | `/dashboard/settings` | reviewer. **Ada (11.3b)**: `default_form_id`, struktur yang dibuka dashboard; `null` = semua struktur |
| PUT | `/dashboard/settings` | form_editor. **Ada (11.3b)**: `{default_form_id}` (`null` = semua struktur); struktur workspace lain → 404 |
| GET | `/dashboard/map?range=&form_id=&color_by=&value=` | reviewer. **Ada (5.2)**: `total`, `located`, `color_field` (`kind` `condition`/`choice`, `key`, `label`, `values[]` dengan jumlah, tanpa saringan nilai), `regions[]` (kabupaten; laporan kecamatan dihitung ke kabupatennya: `count`, `by_value`, `color` = warna ambang `map_alert_threshold` untuk kondisi atau nilai terbanyak, `centroid` `[lng, lat]`, `latest_report_id`), `points[]` (≤ 2.000 terbaru: `id`, `lat`, `lng`, `value`, `approximate` bila akurasi tak diketahui atau > 50 m), `truncated`. Pewarna: kondisi bila tanpa `form_id`; dengan struktur: `color_by`, peran `condition`, peran `status`, lalu isian pilihan tunggal pertama. Sektor `health`: `privacy: regions_only`, tanpa titik, wilayah < 5 laporan dibuang (`hidden_regions`). Struktur workspace lain → 404 |
| GET | `/dashboard/boundaries?id=…` | reviewer. **Ada (5.2)**: batas wilayah (maks. 100 `id`) sebagai GeoJSON FeatureCollection yang disederhanakan (`ST_SimplifyPreserveTopology` ±100 m, 5 desimal); `Cache-Control: private, max-age=86400` |
| GET | `/dashboard/field-workers?range=today\|7d\|30d` | reviewer. **Ada (5.2, Pantauan Lapangan)**: semua penyuluh aktif (maks. 500, aktivitas terbaru dahulu) dengan `reports` di rentang, `latest` (laporan terbaru: kode, struktur, kondisi, wilayah, `lat`/`lng`, `approximate`; titik `null` untuk struktur sektor kesehatan), `tone` (kondisi laporan terbaru, `healthy` bila tanpa kondisi, `inactive` bila tidak melapor) dan `group` (`active`/`needs`/`inactive`); `counts` per tab, `legend` per warna, dan `kpis` (penyuluh melapor vs rentang sebelumnya sampai jam yang sama, laporan + `reports_delta_pct`, porsi WhatsApp/Telegram, kasus perlu perhatian + terserang, kecamatan dan kabupaten berlaporan) |
| GET | `/dashboard/summary?range=today\|7d\|30d` | reviewer. **Ada (4.2)**: KPI, `daily` + `previous_daily` (7 + 7 hari), `hourly` (`yesterday` dan `today`, masing-masing 24 angka per jam di zona workspace; untuk peta jam sibuk Laporan masuk), `channels` (persen 7 hari), kondisi + wilayah Terserang teratas (mengikuti `range`), `top_regions` (kabupaten), `setup` (`form_created`, `channel_and_worker`, `has_reports`). Cache Redis 15 dtk per (workspace, rentang); lihat [dashboard.md](../06-domain-guides/dashboard.md) |

Peta, jumlah, ekspor, dan SSE untuk dashboard ada di bagian Laporan dan Aktivitas di bawah.

## Laporan (field reports)

| Method | Path | Peran |
|---|---|---|
| GET | `/reports` | reviewer. **Ada (4.3)**: terbaru dahulu (`received_at`, cursor); filter `form_id`, `extension_worker_id`, `region_id`, `condition` (boleh berulang; `unknown` = tanpa kondisi), `needs_review`, `since` (inklusif), `until` (eksklusif), `voice` (Voice Lab 12.4: `true` hanya laporan dari pesan suara, baris membawa `transcript`), `q` (≤ 100 karakter: cari di kode laporan, nama penyuluh, dan nama wilayah, tidak peka huruf besar/kecil). Baris: kode, struktur, penyuluh, kanal, wilayah, kondisi, `area_ha`, `photo_count`, `needs_review`, `complete`, `received_at` |
| GET | `/reports/map` | Dipindah ke `GET /dashboard/map` (5.2, B-XXX) |
| GET | `/reports/count` | reviewer. **Ada (5.4)**: `?range=today|7d|30d|custom&from=&to=&form_id=&region_id=&condition=` (`region_id`/`condition` boleh berulang; kabupaten mencakup kecamatannya; hari menurut zona workspace, `custom` maks 366 hari) → `{count}` untuk jendela unduh |
| GET | `/reports/photos` | reviewer (galeri) |
| GET | `/reports/{id}` | reviewer. **Ada (4.3)**: isian berlabel menurut **versi struktur saat laporan dibuat** (`value` mentah + `display` Bahasa Indonesia, mis. "1,5 ha", "Terserang", "Dilewati"), lokasi, wilayah, foto dengan URL bertanda tangan (`STORAGE_PRESIGN_EXPIRY_SECONDS`; `url: null` bila foto masih rujukan Telegram atau penyimpanan lokal), `photos[].ai_note` (catatan AI untuk peninjau, 12.7; null bila belum/tidak diperiksa), `photos[].duplicate_of` (`{report_id, code}` laporan sebelumnya di organisasi yang sama yang memuat foto yang sama; null bila tidak ada atau laporan itu sudah dihapus), alasan tinjauan dalam kalimat, dan `voice` (12.4: transkrip, URL rekaman bertanda tangan, kata yang didengar + keyakinan per isian; null untuk laporan chat). Workspace lain → `404 report_not_found` |
| GET | `/reports/assignees` | reviewer. **Ada (5.6)**: anggota aktif organisasi yang bisa jadi petugas tindak lanjut (`user_id`, `name`, `role`; tanpa email), urut nama |
| GET, PUT | `/reports/{id}/assignment` | reviewer. **Ada (5.6, D15)**: GET = penugasan atau `null`; PUT `{assignee_user_id, note}` menugaskan/mengganti petugas (anggota aktif, lain → 422 `assignee_not_member`), petugas menerima email, audit `report.assign`/`report.reassign`; PUT pada laporan yang sudah ditangani membuka lagi |
| POST | `/reports/{id}/assignment/remind` | reviewer. **Ada (5.6)**: email pengingat, paling sering sekali per jam (409 `reminder_too_soon`), audit `report.remind`; belum ditugaskan → 409 `assignment_missing`, sudah ditangani → 409 `assignment_resolved` |
| POST | `/reports/{id}/assignment/resolve` | reviewer. **Ada (5.6)**: "Tandai ditangani", audit `report.resolve` |
| POST | `/reports/{id}/corrections` | reviewer. **Ada (12.5)**: `{field_key, value, reason}` (alasan wajib ≥ 3 karakter). Nilai diketik dibaca dengan aturan suara/chat (angka + satuan isian, pilihan, tanggal, teks); kolom filter, `report_values`, dan kelengkapan dihitung ulang; riwayat `report_corrections` + audit `report.corrected`. Isian lokasi/media/tidak dikenal → `422 field_not_correctable`; tak terbaca atau satuan lain → `422 invalid_correction`; laporan terverifikasi → `409 report_already_verified`. Isian terhitung (`formula`) → `422 field_not_correctable` dan dihitung ulang dari koreksi isian masukannya; dipakai juga untuk mengisi isian `human_only` |
| POST | `/reports/{id}/verify` | reviewer. **Ada (12.5)**: `verified_at` + `verified_by_user_id`, `review_status = approved` (5.3), audit `report.verified`; sudah terverifikasi → `409 report_already_verified`, sudah ditolak → `409 report_already_rejected`. Isian `human_only` masih kosong → `409 human_fields_missing`; struktur dengan rantai pengesahan → `409 approval_required`. Detail membawa `verification` dan `corrections[]`; daftar membawa `verified` dan menerima filter `verified=true\|false` |
| GET | `/reports/voice-summary` | reviewer. **Ada (12.4)**: angka halaman Voice; `?extension_worker_id=` untuk profil satu analis. `total`, `pending`, `verified`, `today`, `yesterday`, `today_telegram`, `today_whatsapp`, `this_month`, `last_month` (hari dan bulan menurut zona workspace), `confidence_7d` (rata-rata keyakinan semua nilai yang terbaca dari ucapan 7 hari terakhir, 0–1; null bila tidak ada), `corrected_share_30d` (bagian Voice 30 hari terakhir yang punya ≥ 1 koreksi; null bila tidak ada), `most_corrected` (label isian yang paling sering dikoreksi 30 hari terakhir, menurut versi struktur laporannya). Klien hanya memformat (B-044) |
| GET | `/reports/voice-export` | form_editor. **Ada (12.6)**: `?form_id=&format=csv|xlsx&since=&until=`; langsung mengirim berkas (`Content-Disposition: attachment`) berisi laporan **suara yang sudah diverifikasi** dari satu struktur, terlama dulu: Nomor, Analis, Diterima, Diverifikasi oleh, Waktu verifikasi, lalu satu kolom per isian (isian media tidak ikut). Waktu dalam zona workspace; CSV UTF-8 ber-BOM, angka bertitik; Excel menyimpan angka sebagai angka. Maks 5.000 baris → `422 export_too_large`; struktur lain workspace → `404 form_not_found`. Audit `report.voice_exported` |
| GET | `/reports/review-summary` | reviewer. **Ada (5.3)**: `?form_id=&extension_worker_id=&since=&until=` → jumlah per status tinjauan (`total`, `auto_approved`, `needs_review`, `re_requested`, `approved`, `rejected`) untuk tab dan KPI antrean. Antrean sendiri = `GET /reports?review_status=…` (boleh berulang); baris membawa `review_status` dan `review_reason` (alasan pertama, kalimat Indonesia) |
| POST | `/reports/{id}/approve` | reviewer. **Ada (5.3)**: "Setujui laporan" = langkah yang sama dengan `verify` (nilai dikunci, `verified_at`/`verified_by_user_id` terisi), `review_status = approved`, audit `report.approved`. Sudah disetujui → `409 report_already_verified`; sudah ditolak → `409 report_already_rejected` |
| POST | `/reports/{id}/reject` | reviewer. **Ada (5.3)**: `{reason}` (3–500 karakter) → `review_status = rejected`, `rejected_at`, `rejected_by_user_id`, `rejection_reason`; audit `report.rejected`. Laporan ditolak tidak dihitung di dashboard dan tidak bisa dikoreksi, disetujui, atau ditolak lagi (`409`) |
| POST | `/reports/approve-passing` | reviewer. **Ada (5.3)**: "Setujui yang lolos": `{form_id?, extension_worker_id?, since?, until?}` (`until` eksklusif) → semua laporan `auto_approved` di jendela itu menjadi `approved` → `{approved}`; satu audit `report.approved_passing` (jumlah + ≤ 100 kode) |
| POST | `/reports/{id}/request-confirmation` | reviewer. **Belum (5.3 irisan 2)**: bot meminta konfirmasi ke penyuluh, `review_status = re_requested`; menyentuh mesin percakapan (D3) |
| PUT | `/reports/{id}/follow-up` | reviewer (status, assignee, prioritas, catatan). **Ditunda ke 5.6** (menunggu D15) |
| POST | `/reports/exports` | form_editor. **Ada (5.4)**: badan seperti di [dashboard.md](../06-domain-guides/dashboard.md#ekspor) → `200` + `ReportExportOut` (`status` `queued`); job Taskiq `reports.write_export` menulis berkas ke penyimpanan privat. Excel satu lembar per struktur, CSV wajib `form_id`. `422 export_format_unavailable` (PDF, Langkah 11.2), `422 invalid_export` (peta, foto di CSV, rentang, `columns` tanpa `form_id` atau dengan sumber yang tidak dikenal/tidak ada di struktur). `columns` (opsional, maks. 200 `{source, header}`) = hanya kolom itu, dengan urutan dan judul itu. `anonymize_farmers` menulis isian berperan `person` sebagai inisial. `429 too_many_exports` (≥ 3 berjalan). Lebih dari 50.000 baris → ekspor `failed` dengan alasan. Audit `report.export_requested` |
| GET | `/reports/exports/columns` | form_editor. **Ada**: pilihan kolom untuk ekspor dengan susunan klien (`form_id` wajib): nilai tetap (`code`, `worker`, `received_at`, `region`, `complete`, `needs_review`, `latitude`, `longitude`, `accuracy_m`, `photo_count`) lalu `field:<key>` dari versi terkini, masing-masing dengan judul bawaan. Struktur workspace lain → `404` |
| GET/POST | `/reports/export-schedules` | form_editor. **Ada**: unduhan terjadwal (maks. 10 per workspace): `form_id`, `format` (`xlsx`/`csv`), `frequency` (`daily` = kemarin, `weekly` = 7 hari sampai kemarin, wajib `weekday` 0=Senin), `hour` lokal, `columns`, `anonymize_farmers`, `recipient_user_ids` (anggota disetujui, 1–20). Cron `reports.run_export_schedules` tiap 15 menit membuat ekspor biasa lalu mengirim email berisi tautan `/app/reports/exports/{id}` (tanpa lampiran). `422 invalid_export`, `422 too_many_export_schedules`. Audit `report.export_scheduled` |
| PATCH/DELETE | `/reports/export-schedules/{id}` | form_editor. **Ada**: `{active}` menjeda/melanjutkan (lanjut = slot berikutnya, tanpa susulan); hapus. Workspace lain → `404 export_schedule_not_found` |
| GET | `/reports/exports/{id}` | pembuat / penerima jadwalnya / admin (semua peran boleh memanggil). **Ada (5.4)**: `status` (`queued`/`running`/`done`/`failed`/`expired`), `format`, `row_count`, `filename`, `error`, `created_at`, `finished_at`, `expires_at`. Orang lain → `404 export_not_found` |
| GET | `/reports/exports/{id}/download` | pembuat / penerima jadwalnya / admin. **Ada (5.4)**: berkas langsung (`Content-Disposition: attachment`), tiap unduhan diaudit `report.export_downloaded`. Belum selesai → `409 export_not_ready`; lewat 7 hari → `410 export_expired` (cron `reports.expire_exports` menghapus berkas tiap malam) |

| POST | `/reports/{id}/sign` | reviewer. **Ada (fitur umum Fase 5)**: tanda tangan langkah pengesahan berikutnya dengan kata sandi; langkah terakhir memverifikasi. Lihat [approvals.md](../06-domain-guides/approvals.md) |

## Subjek

Batch, pasien, lahan, kolam, aset (fitur umum Fase 2). **Ada**: `GET/POST /subjects`, `GET /subjects/kinds`, `GET/PATCH /subjects/{id}`; riwayat lewat `GET /reports?subject_id=`. Rincian di [subjects.md](../06-domain-guides/subjects.md).

## Temuan

Tindak lanjut dengan penanggung jawab, tenggat, dan tindakan (fitur umum Fase 3). **Ada**: `GET/POST /findings`, `GET /findings/summary`, `GET/PATCH /findings/{id}`; verifikasi laporan dengan temuan terbuka → `409 findings_open`. Rincian di [findings.md](../06-domain-guides/findings.md).

## Webhook keluar

Admin. **Ada (fitur umum Fase 6)**: `GET/POST /webhooks`, `PATCH/DELETE /webhooks/{id}`, `POST /webhooks/{id}/test`, `GET /webhooks/{id}/deliveries`. Kejadian `report.verified`, `finding.opened`, ditandatangani HMAC-SHA256. Rincian di [webhooks.md](../06-domain-guides/webhooks.md).

## Aktivitas & percakapan

| Method | Path | Peran |
|---|---|---|
| GET | `/activity` | reviewer. **Ada (6.2)**: log Aktivitas Agent, terbaru di atas, cursor (`occurred_at`, `id`); filter `type` = salah satu jenis kejadian (`report_received`, `needs_help`, `clarification_asked`, …). `clarification_asked` (B-XXX): jawaban tidak bisa dipakai dan ditanyakan lagi, `details` = `field`, `field_label`, `attempt`. Tiap baris: `type`, `status` (`done`, `needs_review`, `needs_help`), `channel`, `extension_worker {id, name}` (null untuk sistem), `conversation_id`, `details` (`form_name` + `report_id`/`code` atau `reason`/`field`/`field_label`) |
| GET | `/events` | reviewer. **Ada (6.1)**: SSE `text/event-stream`; `report.created`, `report.updated`, `worker.activity`, `worker.joined`, `conversation.needs_help`, `export.ready`; `Last-Event-ID` memutar ulang ≤100 event; aliran ditutup tiap 15 menit ([dashboard.md](../06-domain-guides/dashboard.md#event-realtime-sse)) |
| GET | `/conversations?status=needs_help` | reviewer. **Ada (6.3)**: terakhir berubah di atas, cursor (`updated_at`, `id`); `status` opsional = `needs_help` \| `taken_over`. Tiap baris: penyuluh, struktur, kanal, `step`, `last_inbound_at`, dan `help {reason, field, field_label, at}` selama `needs_help` |
| GET | `/conversations/{id}` | reviewer. **Ada (6.3)**: baris daftar + 50 pesan terakhir (terlama dulu; `delivery_status` hanya pesan keluar, Telegram tidak pernah `read`). Workspace lain → `404 conversation_not_found` |
| POST | `/conversations/{id}/takeover` | admin (409 `conversation_taken_over` bila sudah diambil admin lain). **Ada (6.4)**: mengembalikan detail percakapan; respons percakapan kini menyertakan `taken_over_by {id, name}`, `taken_over_at`, `whatsapp_window_expires_at` (null untuk Telegram) |
| POST | `/conversations/{id}/messages` | admin (hanya pemilik takeover, selain itu 403 `not_taken_over_by_you`). **Ada (6.4)**: body `{text}` 1–2000 karakter; mengembalikan pesan (`admin_name`); WhatsApp di luar 24 jam → 409 `whatsapp_window_closed` |
| POST | `/conversations/{id}/release` | admin (kembalikan ke Fluctuz). **Ada (6.4)**: tanpa takeover → 409 `conversation_not_taken_over`; otomatis setelah 4 jam tanpa balasan admin |
| POST | `/agent/pause`, `/agent/resume` | admin |

## Pengaturan agent

Satu pengaturan per organisasi, dipakai bot untuk semua struktur data. Lihat [conversation-engine.md](../06-domain-guides/conversation-engine.md#pengaturan-agent).

| Method | Path | Peran |
|---|---|---|
| GET | `/agent/settings` | reviewer. **Ada**: `name`, `style` (`friendly`/`brief`), `greeting` (null = sapaan bawaan gaya), `read_free_answers`, `voice_and_photos`, `updated_at`, plus `ai_available` / `voice_available` (server punya penyedia LLM / STT OpenAI). Belum pernah disimpan → nilai bawaan |
| PUT | `/agent/settings` | admin. **Ada**: body = lima kolom di atas (`name` 1–40 karakter, `greeting` ≤ 200; spasi dirapikan; kolom lain → 422). Disimpan di `workspaces.settings["agent"]`, berlaku mulai pesan berikutnya; audit `agent.settings_updated` dengan daftar kolom yang berubah |
| GET | `/agent/rules` | reviewer. **Ada (6.7)**: `rules[]` (`id`, `name`, `enabled`, `trigger` = `keyword {keywords}` \| `blurry_photo {times}` \| `condition {equals: attention\|infected}` \| `no_reply {hours}`, `action` = `handover`\|`notify`, `priority` = `normal`\|`urgent`), `updated_at`, `available_triggers` (tanpa `blurry_photo` sampai 5.1). Belum pernah disimpan → empat aturan contoh, semuanya mati |
| PUT | `/agent/rules` | admin. **Ada (6.7)**: ganti seluruh daftar (maks 20, id unik; `condition` hanya `notify` → selain itu 422). Audit `agent.rules_updated` |
| GET | `/agent/stats` | reviewer. **Ada (6.2)**: angka Aktivitas Agent untuk hari ini (zona workspace) dibanding kemarin sampai jam yang sama: `kpis` (`conversations {value, previous, delta_pct}`, `active_workers`, `reports`, `automation {percent, previous_percent}`, `needs_help {value, urgent}`, `response {median_seconds, previous_median_seconds}`), `hourly[]` (`hour`, `conversations`, `taken_over`) dari jam 0 sampai sekarang, `tasks` (`collect`, `remind`, `clarify`, `escalate`, `other` dengan `count`/`percent`, total = pesan bot hari ini), `channels` (`items[] {type, status: connected\|problem\|disabled\|not_connected}`, `pending`, `failed_today`, `checked_at`). Definisi di [conversation-engine.md](../06-domain-guides/conversation-engine.md#angka-aktivitas-agent) |
| GET | `/agent/status` | reviewer. **Ada (6.6)**: `paused`, `paused_at`, `paused_by` (nama admin); dipakai banner dashboard |
| POST | `/agent/pause`, `/agent/resume` | admin. **Ada (6.6)**: jeda/lanjutkan agent untuk seluruh organisasi (idempoten; audit `agent.paused`/`agent.resumed`). Selama dijeda: pesan penyuluh tetap disimpan, bot membalas sekali per penyuluh per jeda, pengingat dan aturan ambil alih berhenti, takeover tetap bisa |
| POST | `/agent/preview` | reviewer. **Ada**: body = pengaturan yang dicoba, `?topic=` opsional (judul laporan; bawaan contoh struktur). Mengembalikan `after_join`, `report_start`, `report_opening` (kalimat pembuka saja), `report_saved`. Tidak menyimpan apa pun |
| POST | `/agent/test` | admin. **Ada**: `{form_id, settings, messages[]}` (≤ 40 pesan `{text?, button?, ai_text?}`). Server memutar ulang seluruh percakapan lewat mesin percakapan yang sama dengan pengaturan yang dicoba dan mengembalikan `turns[]` (`message`, `replies[]` dengan tombol, `events[]`, `ai_text`) dan `status`. Tidak menyimpan percakapan, laporan, atau penyuluh; bacaan AI dikembalikan agar putaran berikutnya tidak memanggil model lagi. Struktur tanpa versi terbit → 409 `form_not_testable` |
| GET | `/agent/ai-diagnostics` | admin. **Ada**: mengapa pesan suara atau pembacaan AI gagal di server, tanpa akses shell. `config`: pengaturan AI server (penyedia, model, host endpoint LLM dan STT; kunci API hanya jenisnya: `missing`/`openai`/`openrouter`/`groq`/`other`, atau `uses OPENAI_API_KEY`). `errors`: panggilan penyedia yang gagal (terbaru dahulu, maks. 50, disimpan 7 hari di Redis `ai:errors`): `job` (`speech`/`voice_download`/`media_storage`/`answers`/`photo_check`), endpoint (host penyedia; `api.telegram.org` untuk unduhan, host bucket atau `local disk` untuk penyimpanan), model (kosong untuk unduhan dan penyimpanan), kelas error, status HTTP, pesan penyedia (kunci disamarkan), `request_id`. `?check=speech` / `?check=llm` (boleh berulang): satu panggilan langsung dengan pengaturan server (1 detik hening untuk STT, "selusin" untuk LLM). Pengaturan dan error milik server, bukan organisasi |
| GET | `/agent/ai-usage` | admin. **Ada**: log panggilan AI organisasi selama `?days=` (1–90, bawaan 30). `totals`: panggilan, gagal, `cost_usd` (chat + job; uji coba chat terpisah di `test_cost_usd`), token, `audio_seconds`, laporan lewat chat yang tidak ditolak, `cost_per_report_usd` (null bila tidak ada laporan), `unpriced_calls` (model tanpa harga). `outcomes`: kept/changed/rejected/dropped + `accepted_pct`. `jobs[]` (terbanyak dahulu): panggilan, gagal, median `latency_ms`, biaya, hasil. `models[]` (termahal dahulu): model, endpoint, panggilan, biaya, tanpa harga. Biaya dalam USD sebagai angka. Lihat [ai-call-log.md](../06-domain-guides/ai-call-log.md) |

## Kanal

| Method | Path | Peran |
|---|---|---|
| GET | `/bots` | semua anggota. **Ada (3.10)**: daftar `{type, name, handle, url, available}` untuk WhatsApp dan Telegram dari env `WHATSAPP_PUBLIC_NUMBER` / `TELEGRAM_BOT_USERNAME`; `available: false` bila belum diatur di lingkungan itu |
| GET | `/channels/logs` | admin (aktivitas pesan organisasi di bot bersama). **Ada (7.2)**: terbaru di atas, cursor (`created_at`, `id`); `status=failed` = "Susul yang gagal" (pesan keluar `failed`/`uncertain` yang tidak dicoba ulang lagi). Tanpa isi pesan; kontak disamarkan (`+62 811-****-1234`, `•••6789`); `failure` = `blocked`, `network`, `rejected`, `taken_over`, `timeout`, `other`; `retrying` |
| POST | `/channels/logs/{message_id}/resend` | admin. **Ada (7.2)**: kirim ulang pesan keluar `failed` (audit `message.resent`); selain itu 409 `message_not_resendable`; workspace lain 404 `channel_message_not_found` |
| POST | `/telegram-camera/photos` | tanpa sesi; header `X-Telegram-Init-Data` (launch data Mini App yang ditandatangani Telegram, dicek HMAC dengan token bot, maks. 24 jam). **Ada**: isi body = foto JPEG mentah (≤ `MEDIA_MAX_BYTES`). Disimpan sebagai pesan foto masuk biasa di chat pengirim (`payload.source = "camera"`), lalu job chat jalan seperti foto yang dikirim lewat 📎; bot membalas di chat. 404 `camera_unavailable` (tanpa bot atau `APP_BASE_URL` bukan https), 401 `camera_not_from_telegram`, 409 `camera_no_topic`, 413 `camera_photo_too_large`, 415 `camera_not_a_photo`, 429 `camera_too_many`, 503 `camera_storage_down` |
| ~~POST, DELETE~~ | ~~`/channels/telegram`, `/channels/whatsapp`, `/channels/{id}/test`, `/channels/{id}`~~ | dihapus (B-048): organisasi tidak menghubungkan kanal |

## Analitik

| Method | Path | Peran |
|---|---|---|
| GET | `/analytics/summary` | reviewer. **Ada (11.3)**: KPI periode (`period` = `7d`/`30d`/`90d`, bawaan `30d`) dibanding periode sebelumnya, komposisi kondisi, kanal, opsi filter wilayah |
| GET | `/analytics/trends` | reviewer. **Ada (11.3)**: laporan & kejadian per hari, peta panas wilayah per minggu (8 minggu) |
| GET | `/analytics/extension-workers` | reviewer. **Ada (11.3)**: peringkat kepatuhan penyuluh aktif (`limit` 1–20, bawaan 5; peringkat, bukan daftar ber-cursor) |
| GET | `/analytics/pilot` | reviewer. **Ada**: hasil pilot satu struktur (`form_id` wajib, `start` opsional = hari penyuluh pertama bergabung): bergabung, melapor, laporan, draf ditinggal, persentase selesai, median menit ke laporan pertama, retensi per minggu (maks. 26), draf berhenti per isian. Tidak memakai filter periode/wilayah/kanal |
| GET/PUT | `/digest` | reviewer ke atas, untuk diri sendiri. **Ada**: `{subscribed, hour}`; PUT `{subscribed}`. Cron `digests.send_due` tiap jam mengirim ringkasan hari kemarin mulai pukul 07.00 waktu workspace, sekali per hari: jumlah laporan, Terserang, menunggu tinjauan, temuan baru/terbuka, pemeriksaan terlewat. Angka saja, tanpa nama |
| GET/POST | `/data-deletion` | admin. **Ada**: status (`current`, `preview` jumlah yang akan dihapus, `grace_days` 7); POST `{confirm_name}` (nama organisasi persis) menjadwalkan penghapusan 7 hari lagi. `422 deletion_name_mismatch`, `422 deletion_personal_workspace`, `409 deletion_already_scheduled`. Email ke semua admin saat dijadwalkan dan selesai; audit `data.deletion_requested`/`data.deletion_done` |
| POST | `/data-deletion/cancel` | admin. **Ada**: membatalkan yang terjadwal; `404 deletion_not_scheduled`. Audit `data.deletion_cancelled` |

Ketiga yang pertama menerima filter yang sama: `period`, `form_id`, `region_id` (kabupaten/kota atau kecamatan; laporan di wilayah itu dan kecamatannya), `channel` (`whatsapp`/`telegram`). Definisi angka: [analytics.md](../06-domain-guides/analytics.md).

## Webhook (tanpa `/api/v1`)

| Method | Path | Keterangan |
|---|---|---|
| GET | `/webhooks/whatsapp` | Verifikasi `hub.challenge` dari Meta |
| POST | `/webhooks/whatsapp` | Pesan masuk + status; wajib `X-Hub-Signature-256` |
| POST | `/webhooks/telegram` | Wajib header `X-Telegram-Bot-Api-Secret-Token`; satu URL untuk bot platform |

## Paket dan tagihan

Rincian: [billing-and-plans.md](../06-domain-guides/billing-and-plans.md#endpoint).

| Method | Path | Peran |
|---|---|---|
| GET | `/billing/plans?type=personal\|organization` | publik |
| GET | `/billing/subscription`, `/billing/usage` | login |
| POST | `/billing/checkout`, `/billing/cancel` | admin |
| POST | `/webhooks/payments/{provider}` (tanpa `/api/v1`) | penyedia pembayaran, tanda tangan wajib |

## Artikel

Rancangan, belum dibangun. Rincian: [articles.md](../06-domain-guides/articles.md). Peran di kolom ini adalah **peran platform** (`content_author` < `content_editor`), bukan peran workspace.

| Method | Path | Peran |
|---|---|---|
| GET | `/public/articles`, `/public/articles/{slug}`, `/public/article-categories` | publik |
| GET, POST | `/articles` | content_author |
| GET, PATCH, DELETE | `/articles/{id}` | content_author (draf milik sendiri) / content_editor |
| POST | `/articles/{id}/submit` | content_author |
| POST | `/articles/{id}/return`, `/publish`, `/schedule`, `/unpublish`, `/archive`, `/restore` | content_editor |
| PUT | `/articles/{id}/featured` | content_editor |
| GET, POST | `/articles/{id}/revisions`, `/articles/{id}/revisions/{rev}/restore` | content_author (lihat) / content_editor (pulihkan) |
| POST | `/article-media` | content_author (multipart) |
| GET, POST, PATCH, DELETE | `/article-categories` | GET content_author, sisanya content_editor |

## Publik (untuk website)

| Method | Path | Keterangan |
|---|---|---|
| POST | `/public/leads` | Form kontak/demo dari landing page, dengan rate limit |
