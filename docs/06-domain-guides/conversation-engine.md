# Conversation Engine

Modul `conversations/`. Menjalankan satu `form_version` sebagai percakapan dengan satu penyuluh, sama untuk WhatsApp dan Telegram.

## Prinsip

- **Deterministik dulu.** Urutan pertanyaan, aturan, dan validasi ditentukan kode. LLM hanya dipakai sebagai fallback di titik tertentu, dan hasil tebakannya selalu dikonfirmasi ke penyuluh.
- **Satu pertanyaan per pesan**, dengan penanda kemajuan (`3/5`).
- **Tidak ada jawaban yang hilang.** Setiap jawaban valid langsung masuk `draft_answers`.

## State

```
idle → joining → identifying → choosing_form → asking(step) → confirming_summary → submitted
                                   ↘ needs_help (setelah 3 kali gagal atau pertanyaan di luar alur)
                                   ↘ taken_over (admin membalas)
```

`conversations.step` menunjuk `field.key` yang sedang ditanyakan.

## Langkah per pesan masuk

1. Kenali penyuluh dari `chat_contexts` dan `extension_workers` (`phone_e164` / `telegram_chat_id`). Pesan yang berisi **kode gabung** yang dikenali memicu state `joining`: validasi kode, buat atau temukan ikatan, lalu lanjut. Tidak terikat dan bukan kode → balas cara bergabung, berhenti. Lihat [join-codes.md](join-codes.md).
2. Bila ada beberapa struktur aktif, atau penyuluh terikat ke lebih dari satu topik (bisa di organisasi berbeda), tawarkan pilihan berisi nama organisasi dan topik.
3. Validasi jawaban sesuai tipe `field`:

| Tipe | Validasi deterministik | Fallback |
|---|---|---|
| `number` | parser angka Indonesia ("1,5", "1.5", "satu setengah", "2 ha"), `min`/`max` | LLM bila parser gagal → konfirmasi |
| `choice` | cocok persis/alias/fuzzy dengan `options` atau `reference_data.aliases` | LLM → konfirmasi "Maksudnya Padi, ya?" |
| `text` | panjang min/maks | – |
| `photo` | jumlah min/maks, ukuran, skor buram (variansi tepi via Pillow, `app/core/images.py`): di bawah `PHOTO_BLUR_THRESHOLD` diminta ulang **sekali**, foto berikutnya disimpan apa adanya | – |
| `location` | pesan lokasi kanal, `max_accuracy_m` | – |
| `date` | parser tanggal Indonesia ("kemarin", "12/11") | LLM → konfirmasi |
| suara | speech-to-text → diperlakukan sebagai teks → konfirmasi | – |

4. Valid → simpan ke `draft_answers`, reset `failed_attempts`, terapkan `rules`, tentukan pertanyaan berikutnya.
5. Tidak valid → balas alasan + contoh ("Tulis angka, contoh: 1,5"), `failed_attempts += 1`. Pada 3 → tawarkan "Lewati" (bila tidak wajib) atau "Minta bantuan admin" → status `needs_help`, muncul di antrean Aktivitas Agent.
6. Semua isian terjawab → kirim ringkasan dengan pilihan "Kirim sekarang" / "Ubah jawaban".
7. Kirim → buat `reports` dalam satu transaksi bersama update `conversations.status = submitted`, salin kolom filter, terapkan aturan `review_above` → `needs_review`, balas kode laporan.

## Alur laporan di chat (Langkah 3.7)

**Ada.** `conversations/reporting.py` menjalankan mesin murni untuk chat yang punya topik aktif (setelah `joining.route` tidak menangani pesannya), di dalam transaksi `process_chat`:

- Memuat ikatan aktif chat, penyuluh, dan `conversations` (dibuat bila belum ada). Ikatan yang belum dikonfirmasi ("Ya, tetap") tidak menerima laporan: bot mengulang pertanyaan konfirmasi. `taken_over` → diam.
- **Versi struktur:** laporan baru memakai `forms.current_version_id` dan menyimpannya di `conversations.form_version_id`; draf (`asking`/`confirming_summary`) tetap memakai versi itu walau versi baru terbit. Struktur yang tidak `pilot`/`active` → "… sedang tidak menerima laporan".
- **Konteks mesin:** sapaan = nama depan penyuluh, "hari ini" di zona workspace, daftar topik = semua ikatan aktif identitas chat itu di semua organisasi (label "Organisasi · Struktur"), id topik = `form_id`.
- **Pesan masuk → `Inbound`:** teks, tombol, lokasi (`lat`, `lng`, `horizontal_accuracy`), media (kunci penyimpanan; `telegram:<file_id>` bila salinan gagal dibuat, lihat "Media" di bawah). Jenis lain → "Jenis pesan ini belum bisa saya baca…".
- **Efek:** `SubmitReport` → `reports.service.create_report` dalam transaksi yang sama dengan `status = submitted`, lalu "Laporan *LP-…* tersimpan"; `SelectTopic` → pindah ikatan aktif chat lalu mulai/lanjutkan draf topik itu; `NeedsHelp` → `status = needs_help` + audit `conversation.needs_help` (antrean Aktivitas menyusul di Langkah 6); `ClaimCode` (kode polos di luar pertanyaan) → `joining.claim`.
- **Kata perintah 3.0** ditangani sebelum mesin: `berhenti` (konfirmasi → semua ikatan chat `left`, draf dibuang, `next_reminder_at` dihapus, konteks chat dikosongkan, audit `extension_worker.opted_out`), `batal` (konfirmasi → draf dibuang), `mulai ulang` (konfirmasi bila ada draf), `mulai` saat ada draf → [Lanjutkan] [Mulai ulang], `topik` (tombol semua topik; draf tiap topik tetap tersimpan), `bantuan` (daftar perintah + [Minta bantuan admin]).
- **Media (3.8):** sebelum mesin berjalan, worker menyalin foto/video/berkas ke penyimpanan (`app/modules/conversations/media.py`) di bawah organisasi topik aktif chat; chat tanpa topik tidak pernah diunduh. Ukuran > 20 MB atau isi yang tidak cocok dengan jenisnya → "Berkasnya terlalu besar…" / "Berkas ini tidak bisa saya terima…". Telegram atau penyimpanan gagal → jawaban memakai `telegram:<file_id>` (tetap berlaku untuk bot), tidak ada jawaban hilang. Foto sebelum `mulai` dan album: lihat di bawah; foto saat pertanyaan teks → [Lanjutkan] [Mulai ulang]. Pilih topik lain di organisasi berbeda → foto yang ditahan tidak dipindah ("Mohon kirim ulang fotonya"), karena berkasnya tersimpan di organisasi asal.
- **Foto aman (5.1):** gambar dibuka dengan Pillow lalu disimpan ulang tanpa EXIF/XMP (lokasi dan perangkat), setelah diputar tegak sesuai orientasi EXIF; berkas yang hanya berawalan seperti gambar ditolak "Berkas ini tidak bisa saya terima…". Di sampingnya disimpan thumbnail `<kunci>.thumb.jpg` (sisi terpanjang 192 px) dan `blur_score` di payload pesan, lalu disalin ke `report_photos`. Sidik jari gambar (`photo_hash`, dHash 64 bit dari salinan abu-abu 9×8) ikut disimpan; gambar yang terlalu rata (lensa tertutup, satu warna) tidak diberi sidik jari. Foto buram (bukan bagian album) → "Fotonya kurang jelas (buram)…", pesan ditandai `media_refused = "blurry"` (angka `blurry_rejected` di dashboard); foto berikutnya diterima walau masih buram dan tampil dengan tanda buram untuk peninjau. Retensi menghapus thumbnail bersama fotonya.
- Simulator `/devtools` bisa mengirim lokasi dan foto untuk mencoba alur ini.
- **Foto yang dipakai ulang:** saat laporan dibuat (`reports/duplicates.py`), tiap foto bersidik jari dibandingkan dengan semua foto laporan lain di **organisasi yang sama** (penyuluh dan struktur apa pun). Selisih ≤ `PHOTO_DUPLICATE_DISTANCE` bit (bawaan 5; dikompres ulang atau diperkecil berubah ≤ 3 bit, foto lain berbeda ≥ 12) = foto yang sama: foto terdekat dicatat di `duplicate_of_id`, dan laporan masuk antrean tinjau dengan alasan pertama `duplicate_photo:<kode laporan sebelumnya>` ("Foto sama dengan laporan 2612-0042", paling banyak 3). Penyuluh tidak diberi tahu; baris Aktivitas `report_received` berstatus `needs_review`. Foto dalam satu laporan tidak dibandingkan satu sama lain. Tanpa model AI.
- **Tombol kamera:** Telegram tidak punya tombol "minta foto" seperti `request_location`, jadi pertanyaan isian foto (`Outbound.ask_photo`, juga balasan "Foto ke-N sudah masuk" selama masih boleh menambah) membawa tombol inline `web_app` **📷 Buka kamera** di baris pertama. Tombol membuka halaman `{APP_BASE_URL}/tg/camera` (Mini App, frontend) yang langsung menyalakan kamera belakang; fotonya dikirim ke `POST /api/v1/telegram-camera/photos` dengan launch data bertanda tangan Telegram (`app/modules/channels/telegram_webapp.py`). Server menyimpannya sebagai pesan foto masuk biasa di chat itu (`app/modules/conversations/camera.py`: batas laju, EXIF dibuang, skor buram, thumbnail, organisasi topik aktif) lalu menjalankan job chat, sehingga balasan bot, album, foto buram, dan foto sebelum `mulai` sama persis dengan foto 📎. Ditolak di halaman (bukan di chat): tanpa topik, bukan foto, terlalu besar, penyimpanan mati. Tombol hanya muncul bila `APP_BASE_URL` https (syarat Mini App); WhatsApp tidak punya padanannya. Kirim foto lewat 📎 tetap berlaku.

## Mesin murni (Langkah 3.3)

`engine/machine.py`: `handle(state, pesan, ctx) → Step(state, replies, effects)`, tanpa database dan kanal. `ConversationState` berbentuk JSON (status, `topic_id`, `step`, `answers`, `required_by_rules`, `review_reasons`, `failed_attempts`, `pending`, `editing`). `EngineContext` dimuat service per pesan: sapaan ("Pak Budi"), hari ini di zona workspace, topik yang terikat, `FormDefinition` topik aktif, alias satuan.

- **Efek** dijalankan service: `ClaimCode` (teks berbentuk kode; di tengah laporan hanya bila berformat `XXXX-XXXX`/berawalan `gabung`/`kode`/`/start`, agar nama 8 huruf tidak salah baca; status tidak diubah sehingga kode tak dikenal tidak menghapus progres), `SelectTopic` (lalu service memanggil `start`), `SubmitReport` (jawaban, `needs_review`, alasan; lalu `report_saved(code)`), `NeedsHelp`.
- **Bertanya:** satu pertanyaan per pesan bernomor "3/5", didahului tanda terima singkat untuk jawaban sebelumnya ("Siap.", "Oke, *1,5 ha* tercatat."; hanya untuk jawaban yang diketik atau diucapkan, tidak sesudah ketukan tombol; tidak ada di gaya `brief`; lihat [agent-persona.md](agent-persona.md)); pilihan tunggal ≤ 10 jadi tombol (bila cara menjawab `choose` diizinkan, Langkah 2.10), lebih banyak/beberapa pilihan jadi daftar bernomor; pesan suara untuk isian yang mematikan `voice` dijawab `TYPE_INSTEAD`; isian tidak wajib diberi tombol "Lewati"; lokasi meminta tombol bagikan lokasi.
- **Konfirmasi tebakan:** angka yang ditulis dengan kata ("Saya catat *1,5 ha* ya, betul?", susunan katanya bergantian) dan pilihan salah ketik ("Maksudnya *Sehat*, ya?"); jawaban baru di tengah konfirmasi dibaca sebagai jawaban.
- **Obrolan di tengah laporan** (`_small_talk`, sebelum membaca jawaban; tidak untuk tombol dan media; di isian teks panjang hanya "bentar"): sapaan → `greeting_mid` + pertanyaan; terima kasih/"ok" → reaksi 👍 (di isian pilihan dan ya/tidak hanya ucapan terima kasih sungguhan, karena "ok"/"baik" bisa jawaban; pilihan yang terbaca selalu didahulukan); "bentar"/"tunggu" → `WAIT_OK` (`is_wait`: kata minta waktu, termasuk singkatan "bntr", "sbntr", "ntar", ditemani kata yang bukan jawaban seperti "dulu", "saya cek", "tanya peternaknya", paling banyak 8 kata); pertanyaan (kata tanya di depan, atau berakhir "?" dengan ≥ 3 kata dan tidak terbaca sebagai jawaban) → `QUESTION_FALLBACK` + pertanyaan, dengan `Step.off_script` (kunci isian). Service lalu meminta model (`answers.get_explainer().explain`, skema JSON ketat, maksimal 280 karakter, tanpa tautan) bila `read_free_answers` hidup, dan menjalankan mesin sekali lagi dengan `Inbound.ai_reply`. Tidak satu pun menambah `failed_attempts`.
- **Jawaban teks dicek terhadap pertanyaannya** (`Step.check_reply`): isian teks pendek/panjang selalu "terbaca", jadi setiap balasan yang diketik (maksimal 120 karakter, bukan tombol) disimpan seperti biasa sambil diberi `check_reply`. Bila `read_free_answers` hidup, service bertanya ke model (`answers.get_reply_checker().reply_kind`, skema JSON ketat: `answer`/`wait`/`question`/`chatter`/`wrong`) dengan pertanyaan sebagai konteks, ditambah ringkasan struktur (`_form_brief`): sektor dan komoditas pilihan wizard, deskripsi struktur, semua pertanyaannya, dan jawaban yang sudah masuk di laporan ini. Jadi "parfum" salah di struktur ternak, tapi bisa benar di struktur stok toko kosmetik. `answer` atau gagal → jawaban tetap tersimpan. Selain itu mesin dijalankan lagi dengan `Inbound.ai_kind`: `wait` → `WAIT_OK`, `question` → seperti pertanyaan di atas (model menjelaskan), `chatter` → `NOT_AN_ANSWER` + pertanyaan, `wrong` (jelas bukan hal yang ditanya: "parfum" untuk jenis ternak) → `not_this_answer` ("Hmm, "parfum" sepertinya bukan jenis ternak. … Kalau memang itu jawabannya, kirim lagi saja.") + pertanyaan. Tidak dihitung gagal. Setiap balasan baru dicek lagi, jadi "test" lalu "parfum" sama-sama ditanyakan ulang; yang diterima tanpa dicek hanya balasan yang **sama** dikirim lagi sesudah bot menyebut keraguannya (`ConversationState.doubt`: isian, balasan, `named`). `wait`/`question` yang sama dua kali dan `chatter` sesudah keraguan apa pun juga dibalas `not_this_answer`, jadi jawaban asli yang diragukan model tidak bisa berputar. Model diminta memilih `answer` bila ragu ("tidak tahu", "belum" adalah jawaban).
- **Jawaban kemarin:** `EngineContext.last_answers` = jawaban laporan terakhir penyuluh di topik itu. `start` menyimpan isian teks singkat yang terisi ke `state.remembered`; pertanyaannya diberi tombol "Sama: …" (`same`), dan "sama kayak tadi" diketik juga diterima.
- **Emoji:** jawaban dibaca setelah emoji dibuang (`strip_emoji`); emoji ramah milik penyuluh dipakai lagi di tanda terima dan sapaan (`mirrored_emoji`).
- **Gagal:** alasan + contoh, lalu pertanyaan diulang; kali ke-3 menawarkan "Lewati" (bila tidak wajib) dan "Minta bantuan admin" → `needs_help` (bot diam sampai admin).
- **Aturan:** dihitung ulang dari semua jawaban setiap kali ada jawaban (mengubah jawaban juga membatalkan efek aturan); `require` membuat isian wajib dan menanyakan ulang yang sempat dilewati; `needs_review` dan `review_above` menjadi alasan tinjauan (`rule:<i>`, `review_above:<key>`).
- **Media:** foto/video/berkas dikumpulkan sampai `max` atau "selesai" (minimal `min`). Pesan suara untuk pertanyaan biasa dibaca dari transkripnya (lihat "Jawaban yang dibaca AI").
- **Ringkasan:** "Kirim sekarang" → `SubmitReport`; "Ubah jawaban" → pilih isian → tanya ulang → kembali ke ringkasan. "lanjut" mengulang pertanyaan saat ini, "mulai ulang" mengosongkan draf, "mulai" setelah terkirim membuka laporan baru (memilih topik bila lebih dari satu). Setelah terkirim, sapaan saja ("pagi pak", "assalamualaikum") dibalas dengan sapaan yang sama ("Pagi, Pak Budi. Mau lapor lagi? Ketik *mulai* ya."), dan ucapan terima kasih atau "ok" diberi **reaksi 👍 pada pesan pekerja** (`Outbound.reaction`, satu kali; sesudahnya diam), bukan kalimat. Pesan lain setelah terkirim (ketukan kedua pada "Kirim sekarang", obrolan lain) **tidak** membuka laporan baru: bot membalas sekali "Laporan Anda sudah tersimpan. Ketik *mulai* bila ingin melapor lagi.", lalu diam sampai `mulai`, foto, atau (mode suara) pesan berisi hasil. `taken_over`: bot diam.
- `engine/simulator.py`: `FakeChannel` + `Simulator` (service tiruan di memori) untuk tes dan simulator chat (3.9).

## Kata perintah resmi (Langkah 3.0)

Diputuskan 20 November 2026 (B-XXX). Tidak peka huruf besar/kecil, spasi berlebih diabaikan, garis miring di depan boleh (`/lanjut`). Perintah dikenali di semua state kecuali `taken_over` (bot diam; pesan diteruskan ke admin) dan `joining` (yang berlaku tombol konfirmasi). Di tengah pertanyaan teks, kata perintah yang **persis** sama (seluruh pesan) dibaca sebagai perintah, bukan jawaban.

| Perintah | Alias | Perilaku | Konfirmasi |
|---|---|---|---|
| `mulai` | `/start` tanpa kode, `lapor`, `laporan baru` | Mulai laporan baru. Ada draf → tawarkan [Lanjutkan] [Mulai ulang]. Lebih dari satu topik → pilih topik dulu | – |
| `lanjut` | `lanjutkan` | Ulangi pertanyaan terakhir dari draf. Tanpa draf → seperti `mulai` | – |
| `mulai ulang` | `ulang dari awal`, `/ulang` | Kosongkan draf, mulai dari isian pertama versi yang sama | Ya, karena jawaban hilang |
| `topik` | `ganti topik` | Tampilkan topik yang terikat (organisasi · topik) untuk dipilih. Draf topik lama tetap tersimpan. Hanya satu topik → sebutkan topiknya | – |
| `batal` | `batalkan` | Buang draf yang sedang diisi, kembali ke `idle` | Ya |
| `bantuan` | `tolong`, `help`, `minta bantuan` | Daftar perintah singkat + tombol [Minta bantuan admin] (→ `needs_help`) | – |
| `rekap` | `/rekap`, `progres`, `progress`, `laporan saya`, `rekap laporan` | Laporan penyuluh ini minggu ini (Senin, zona workspace) di organisasi topik aktif: jumlah, berapa hari ini, berapa masih menunggu tinjauan (yang ditolak tidak dihitung), dan draf yang belum selesai | – |
| `berhenti` | `/berhenti` | Opt-out (wajib menurut kebijakan WhatsApp): lepas **semua** ikatan chat ini, lihat di bawah | Ya |
| `stop` | `/stop`, `keluar` | **Bukan** opt-out (8 Desember 2026: pekerja yang mengetik "stop" hampir selalu bermaksud laporan ini). Ada draf → seperti `batal`. Tanpa draf → "Kalau mau berhenti menerima pesan dari saya, ketik *berhenti*." Saat WhatsApp dipakai, kata STOP dari kebijakan WhatsApp perlu ditinjau ulang | Ya, bila ada draf |

Kata `ya/tidak` tetap dibaca sebagai jawaban konfirmasi (`parse_yes_no`), bukan perintah. `selesai` hanya berarti "cukup" saat mengumpulkan foto.

**`berhenti`.** Bot bertanya "Berhenti menerima pesan dari Fluctuz untuk semua topik di chat ini? Draf yang belum terkirim akan dibuang." [Ya, berhenti] [Batal]. Setelah "Ya": semua `form_assignments` aktif chat itu menjadi `left`, penyuluh yang tidak punya topik lain menjadi `left`, `chat_contexts` dikosongkan, draf dibuang, `next_reminder_at` dihapus, audit `extension_worker.opted_out`. Balasan terakhir: "Baik, saya tidak akan kirim pesan lagi. Kalau berubah pikiran, ketik *mulai* saja." Laporan yang sudah terkirim tidak dihapus. **Kembali tanpa kode:** selama 30 hari (`joining.COMEBACK_SECONDS`, catatan di Redis `opted-out:<channel>:<chat>`), `mulai`/`lanjut`/`/start` dari chat itu menghidupkan lagi topik yang ditinggalkan lewat `berhenti` (audit `extension_worker.came_back`), lalu laporan langsung dimulai. Tidak berlaku bila admin memblokir penyuluh sesudahnya atau topiknya tidak lagi terbuka (`pilot`/`active`). Sesudah 30 hari, atau di luar itu, bergabung lagi dengan mengirim kode (ikatan dihidupkan lagi).

**Album foto (3.5b).** Telegram mengirim tiap foto album sebagai update sendiri dengan `media_group_id` yang sama. Job chat memegang kunci chat lalu menunggu sampai foto album terbaru yang belum diproses berumur ≥ `ALBUM_QUIET_SECONDS` (1,5 detik, diukur dengan jam database; paling lama `ALBUM_MAX_WAIT_SECONDS` 6 detik), sehingga seluruh album diproses dalam satu putaran. Album yang menjawab isian media mengingat isian itu (`state.media_field`): balasan hitungan (`Outbound.progress`) dari foto sebelumnya diganti oleh foto berikutnya, jadi bot membalas sekali. Foto setelah `max` tercapai tetap milik isian itu dan diabaikan dengan satu pemberitahuan.

**Foto sebelum `mulai`.** Pesan sambutan mengajak "Kirim foto lahan atau ketik *mulai*". Foto (atau album) yang dikirim saat `idle` dengan satu topik aktif memulai laporan baru: foto disimpan sebagai jawaban **isian foto pertama** (urutan definisi), lalu bot menanyakan isian lain mulai dari isian pertama yang belum terjawab. Batas `max` isian itu tetap berlaku (kelebihan diabaikan dengan pemberitahuan). Struktur tanpa isian foto → laporan tetap dimulai, foto diabaikan dengan pemberitahuan "Topik ini tidak meminta foto". Lebih dari satu topik → bot menanyakan topik dulu, foto disimpan sementara di draf dan dipakai setelah topik dipilih. Ada draf yang belum selesai → foto diperlakukan sebagai jawaban pertanyaan saat ini (bila isian foto) atau bot menawarkan [Lanjutkan] [Mulai ulang].

## Pengurai jawaban (Langkah 3.2)

`app/modules/conversations/engine/parsers.py`: fungsi murni tanpa I/O; mengembalikan `None` bila jawaban tidak terbaca dengan yakin (mesin lalu bertanya ulang dengan contoh, tidak menebak).

| Fungsi | Membaca | Catatan |
|---|---|---|
| `parse_number(text, units=)` | `1,5` · `1.5` · `1.500` (ribuan) · `1.500,75` · `Rp 1.250.000,-` · `2 ha` · `2ha` · `sekitar 2 hektar` · `3/4` · `1 1/2` · `satu setengah` · `dua koma lima` · `dua ratus lima puluh` · `satu juta dua ratus ribu` | Koma = desimal; titik + tepat 3 angka = ribuan, selain itu desimal. Satuan dikembalikan sebagai kode (`ha`, `kg`, `quintal`, `rupiah`, `person`...); alias tambahan dari data rujukan lewat `units` (sejak 2.9 diisi dari satuan platform dan milik workspace: nama dan alias → kode, huruf kecil; dipakai di bot dan uji Agent AI). Gagal: `banyak`, `1-2`, `2 atau 3`, `dua tiga` |
| `parse_date(text, today=)` | `hari ini` · `kemarin` · `kemarin lusa` · `2 hari lalu` · `seminggu lalu` · nama hari (hari itu atau sebelumnya) · `12/11` · `12/11/26` · `2026-11-12` · `12 nov 2026` · `tgl 3 agustus` | Laporan tentang masa lalu: tanggal-bulan yang jatuh di masa depan berarti tahun lalu; masa depan (`minggu depan`) gagal. `today_in(tz)` memberi hari ini di zona workspace |
| `parse_choice(text, options)` | nomor urut (`2`, `no 2`) · label/nilai/alias persis (`pari` → Padi) · frasa dengan kata pengisi (`sehat semua`, `terserang hama`) · salah ketik (`pdi`) | Salah ketik lewat **rapidfuzz** (`ratio` ≥ 80, selisih ≥ 5 dari pesaing) ditandai `needs_confirmation` → mesin bertanya "Maksudnya Padi, ya?". Ambigu → gagal |
| `parse_multi_choice` | `padi, jagung dan cengek` · `1, 3` | Mengembalikan pilihan unik + bagian yang tidak dikenali |
| `parse_yes_no` | `ya/iya/ok/sudah/siap` · `tidak/tdk/gak/belum/bukan` | Campuran → gagal |

Tes: tabel kasus + tes properti **hypothesis** (bilangan bulat berpemisah ribuan, desimal berkoma, tanggal penuh) + **time-machine** untuk batas hari di zona waktu.

## Pilihan jawaban di kanal

| Jumlah pilihan | WhatsApp | Telegram |
|---|---|---|
| ≤ 3 | Reply buttons | Inline keyboard |
| 4–10 | List message | Inline keyboard |
| > 10 | Minta ketik, cocokkan dengan alias/fuzzy | Minta ketik, cocokkan dengan alias/fuzzy |

## Draf dan pengingat

- Penyuluh berhenti di tengah → `next_reminder_at = last_inbound_at + 24 jam`, digeser ke luar `quiet_hours` dalam `workspace.timezone`.
- Cron mengirim pengingat yang jatuh tempo. Di WhatsApp ini selalu di luar jendela 24 jam, jadi wajib template (lihat [messaging-channels.md](messaging-channels.md)).
- Balasan "lanjut" melanjutkan dari `step` terakhir; "mulai ulang" mengosongkan draf.
- **Ada (7.1)** di `app/modules/conversations/reminders.py`:
  - Setiap pesan penyuluh pada draf (`asking`/`confirming_summary`) menjadwalkan `next_reminder_at = waktu pesan + 24 jam`, digeser ke akhir `quiet_hours` (boleh melewati tengah malam) di zona workspace, dan mengatur ulang hitungan `state.reminders_sent`. Status lain (terkirim, `needs_help`, `taken_over`, `idle`) → tanpa pengingat.
  - Cron `conversations.send_draft_reminders` tiap 5 menit (batch 200, `FOR UPDATE SKIP LOCKED`): pesan "Halo <nama>, laporan *<struktur>* Anda belum selesai…" dengan tombol Lanjutkan / Mulai ulang, maksimal **2 pengingat** per draf (B-XXX), jeda 24 jam (di luar jam tenang).
  - Draf yang tidak dilanjutkan **7 hari** sejak pesan terakhir penyuluh diarsipkan: jawaban dibuang, percakapan `idle`, tanpa pesan ke penyuluh, kejadian `draft_archived` di log Aktivitas.
  - Tanpa pengingat untuk penyuluh `unreachable`/`left`/`blocked`, percakapan yang diambil alih, atau topik yang bukan topik aktif chat (hanya menunggu arsip).
  - Kejadian `reminder_sent` (`details.reminder` = 1 atau 2) di log Aktivitas.
  - Belum: templat WhatsApp untuk pengingat (8.3), kuota kirim per organisasi (7.3).

### Pengingat jadwal lapor (B-XXX)

Struktur dengan `check_every_hours` (cakupan penyuluh): saat waktu sejak laporan terakhir (atau sejak bergabung) lewat dari interval, bot mengirim satu pengingat dengan tombol **Lapor sekarang** (`lapor`), lalu tidak lagi sampai ada laporan baru. Hanya bila penyuluh aktif, topik aktif chat adalah struktur itu, tidak ada draf terbuka, tidak diambil alih, agent tidak dijeda, di luar jam tenang, dan dalam anggaran kirim. Kejadian `reminder_sent` dengan `details.kind = "schedule"`. Cron `conversations.send_schedule_reminders` tiap 15 menit. Sisi supervisor tetap temuan `missed_check`.

## Jawab sekaligus

Bila `multi_answers` hidup, pesan yang menjawab isian saat ini **dan** isian lain ("Pak Slamet, 2 ha, terserang") dibaca sekaligus dan dikonfirmasi dalam satu pesan (`ConversationState.batch`, efek `ReadTogether` → kejadian `answers_read_together`). Pesan yang hanya menjawab satu isian dibaca seperti biasa.

- **Pesan panjang (≥ 5 kata):** bila aturan menyisakan kata yang bisa berisi jawaban, `Step.unread_many` meminta layanan membacanya sekali dengan model bahasa (`read_sentence`, `Inbound.ai_values`).
- **Takarir foto:** `Inbound.caption` mengisi saran untuk isian berikutnya.
- **Beberapa topik:** pesan yang dikirim sebelum topik dipilih menunggu di `held_text` dan dibaca untuk topik yang dipilih.
- **Di ringkasan:** "luasnya 3 ha bukan 2" mengubah jawaban itu dan menampilkan ringkasan lagi (`_summary_change`); tidak ada yang terkirim sebelum "Kirim".

Rincian: [multi-answer-chat.md](multi-answer-chat.md).

## Jawaban yang dibaca AI (Langkah 12.7)

Parser tetap yang pertama membaca. AI (`LLM_PROVIDER=openai`, `app/modules/ai/answers.py`) hanya dipanggil bila parser **tidak mengerti** jawaban untuk isian angka, pilihan, pilihan ganda, atau tanggal (mis. "kira2 setengah hektar lebih dikit", "daunnya bolong dimakan ulat"). Jawaban yang terbaca tetapi tidak sah (di luar rentang, satuan lain) tidak dikirim ke model.

- Mesin menandai jawaban seperti itu dengan `Step.unread` (kunci isian). Service lalu meminta model menulis ulang jawaban ke bentuk yang dibaca parser ("0,5", "Terserang", "2026-11-24") dengan skema JSON ketat, dan menjalankan mesin sekali lagi dengan `Inbound.ai_text`.
- Nilai dari AI tetap melewati aturan yang sama (rentang, satuan, opsi) dan **selalu dikonfirmasi** ke penyuluh ("Saya catat *0,5 ha* ya, betul?") sebelum disimpan.
- **Pesan suara** sebagai jawaban (`STT_PROVIDER=openai`, `ai/speech.py`) ditranskripsi, lalu dibaca seperti jawaban ketik; jawaban lisan juga **selalu** dikonfirmasi karena bisa salah dengar. Isian bertipe `voice` tetap menyimpan berkas suaranya.
- Gagal jaringan, batas waktu (`LLM_TIMEOUT_SECONDS`), penolakan, atau jawaban aneh = perilaku tanpa AI (bertanya ulang dengan contoh).
- Topik **Voice Lab**: satu kalimat yang mengisi banyak isian juga bisa dibaca AI untuk isian yang terlewat (`Step.unread_voice` → `Inbound.ai_values`), tiap nilai dikonfirmasi satu per satu; lihat [voice-lab.md](voice-lab.md#kalimat-yang-dibaca-ai-langkah-127).
- **Baca struk dan foto** (isian foto/dokumen dengan `read_values`): foto yang dikirim ke isian itu (juga foto yang dikirim sebelum "mulai") disimpan, lalu mesin menandai `Step.read_photo` + `read_keys` (isian teks singkat, angka, pilihan, dan tanggal yang belum terjawab; **bukan** teks panjang/catatan). Service membaca foto dari penyimpanan dan meminta model (`answers.get_photo_reader().read_photo`, detail gambar tinggi, skema JSON ketat, nama + pertanyaan tiap isian) membaca nilainya, lalu menjalankan mesin lagi dengan `Inbound.ai_values`. Nilai lolos aturan yang sama → "Dari fotonya, sepertinya: … Saya pastikan satu per satu ya." dan tiap isian dikonfirmasi saat gilirannya ("Dicatat *125,5 kg*. Benar?"); jawaban yang sudah ada tidak pernah diganti. Tidak terbaca apa pun → "Isi fotonya belum bisa saya baca…" lalu ditanyakan biasa. Gagal/model mati/foto hanya rujukan Telegram → diam, ditanyakan biasa. Mengikuti Pengaturan agent `voice_and_photos`. Uji nyata (gpt-5.4-mini, nota gabah buatan): tanggal, pembeli (toko di kepala nota, bukan penjual), komoditas, berat "1.250,5 kg", harga, total terbaca benar; foto sawah biasa → tidak ada nilai.
- **Cek foto** (`ai/vision.py`, job setelah laporan tersimpan): model melihat tiap foto dengan nama, deskripsi, dan pertanyaan struktur, plus jawaban pilihan dan angka laporan (tanpa teks bebas, yang bisa berisi nama orang), lalu menulis catatan untuk peninjau di `report_photos.ai_note`. Berlaku untuk struktur jenis apa pun (tanaman, ternak, perikanan, lab basah); untuk lab ia membandingkan angka di layar alat dengan nilai laporan ("berbeda dengan laporan").
- Organisasi bisa mematikan keduanya di Pengaturan agent (`read_free_answers`, `voice_and_photos`); topik Voice Lab selalu ditranskripsi karena tidak bisa jalan tanpanya.
- Setiap panggilan model disimpan di `ai_calls` dengan biaya, kecepatan, dan apakah penyuluh menyimpan, mengubah, atau menolak nilainya; lihat [ai-call-log.md](ai-call-log.md).

## Pengaturan agent

Satu pengaturan per organisasi di `workspaces.settings["agent"]` (modul `app/modules/agent/`, endpoint di [endpoints.md](../03-api/endpoints.md#pengaturan-agent)), dibaca bot di setiap pesan, jadi perubahan berlaku mulai pesan berikutnya tanpa restart.

| Kolom | Pengaruh |
|---|---|
| `name` (bawaan "Fluctuz") | Cara agent memperkenalkan diri setelah penyuluh bergabung |
| `style`: `friendly` (bawaan) / `brief` | Sapaan setelah bergabung, kalimat pembuka laporan, tanda terima tiap jawaban, dan kalimat "laporan tersimpan". Contoh pembuka: "Halo Budi! Kita isi laporan *S* ya." / "Laporan *S*.". Gaya `formal` dihapus (4 Des 2026); pengaturan lama yang menyimpannya dibaca sebagai `friendly`. |
| `greeting` (null = bawaan gaya) | Sapaan sendiri setelah bergabung |
| `read_free_answers` | AI membaca jawaban tidak baku (di atas) |
| `voice_and_photos` | Transkripsi pesan suara sebagai jawaban dan catatan AI pada foto |
| `multi_answers` (bawaan mati) | Jawab sekaligus: satu pesan mengisi beberapa isian, dikonfirmasi sekali tekan ([multi-answer-chat.md](multi-answer-chat.md)) |

- Nilai bawaan menghasilkan kalimat lama **persis sama**. Pertanyaan tetap dari struktur data; pengaturan ini hanya mengubah kalimat di sekitarnya (`engine/copy.py`: `greet`, `report_saved`, `after_keep`; `EngineContext.agent` berisi `AgentVoice`).
- Nilai tersimpan yang tidak sah lagi (versi lama) diabaikan dan diganti nilai bawaan.
- **Percakapan uji** (`POST /agent/test`): tanpa status di server. Dasbor mengirim seluruh percakapan setiap kali; server memutarnya ulang dengan mesin murni dan efek tiruan (`SubmitReport` → kode `UJI-0001`, tidak ada yang disimpan; `NeedsHelp` dan `ClaimCode` hanya dicatat sebagai kejadian). Bacaan AI dikembalikan (`ai_text`) dan dikirim balik di putaran berikutnya agar model tidak dipanggil ulang.
- Wizard struktur data (langkah 4, 5, 7) menampilkan pengaturan ini dan memakai `POST /agent/preview?topic=` untuk kalimat pembuka dan penutup yang sebenarnya.

## Angka Aktivitas Agent (Langkah 6.2)

`GET /agent/stats` (`app/modules/agent/stats.py`) menghitung angka layar Aktivitas Agent untuk **hari ini** di zona waktu workspace, dibanding **kemarin dari tengah malam sampai jam yang sama** (B-XXX). Semua query difilter `workspace_id`.

| Angka | Definisi |
|---|---|
| Percakapan hari ini | Percakapan yang menerima pesan penyuluh hari ini; "penyuluh aktif" = penyuluh dari percakapan itu |
| Laporan dikumpulkan agent | Laporan dari chat (`conversation_id` terisi) hari ini, kecuali yang ditolak |
| Tingkat otomatisasi | Dari percakapan hari ini, bagian yang tidak diambil alih admin hari ini (`taken_over`) |
| Perlu diambil alih | Percakapan berstatus `needs_help` sekarang; mendesak = alasan terakhir `failed_attempts` atau aturan berprioritas `urgent` (sama dengan kartu antrean) |
| Waktu respons | Median detik dari pesan penyuluh ke pesan bot berikutnya, hanya jeda < 5 menit; pesan admin tidak dihitung |
| Per jam | Percakapan yang menerima pesan penyuluh pada jam itu; "diambil alih" = percakapan yang dibalas admin pada jam itu |
| Pembagian tugas | Pesan bot hari ini menurut `messages.payload.purpose`; pengingat draf = `remind`; pesan admin tidak dihitung |
| Status kanal | Baris `channels` (bot bersama atau milik workspace) + snapshot cek kesehatan terakhir (`bot-health`, tiap 5 menit). Masalah webhook Telegram hanya menandai Telegram; worker mati atau antrean kirim macet menandai semua kanal. `pending`/`failed_today` hanya pesan workspace ini |

**Tujuan pesan bot** (`Outbound.purpose`, disimpan di `messages.payload.purpose`): `collect` (pertanyaan isian, sapaan, ringkasan, laporan tersimpan, konfirmasi media/suara/foto terbaca), `clarify` (jawaban tidak bisa dipakai, "wajib diisi", "konfirmasi dulu", tebakan yang perlu dikonfirmasi, topik tidak dikenal), `escalate` ("gagal 3 kali", "diteruskan ke admin"), `other` (bawaan: bergabung, pemberitahuan, kembali dari admin). Pesan lama tanpa `purpose` dihitung `other`.

**Klarifikasi di log:** setiap jawaban yang gagal (`_failed`) memberi efek `AskedAgain(field, attempt)` → kejadian `clarification_asked` (`status = done`, `details` = `field`, `field_label`, `attempt`, `form_name`). Bila AI membaca ulang jawaban dan berhasil, langkah pertama dibuang sehingga tidak ada kejadian.

## Takeover

- Admin mengambil alih (`taken_over_by` diisi lewat UPDATE bersyarat). Selama itu pesan penyuluh tetap disimpan dan ditampilkan ke admin, tetapi Fluctuz tidak membalas.
- Worker membaca ulang status takeover tepat sebelum mengirim, agar balasan Fluctuz tidak menyela admin.
- "Kembalikan ke Fluctuz" melanjutkan dari `step` saat ini.
- **Ada (6.4)** di `app/modules/conversations/takeover.py`:
  - `POST /conversations/{id}/takeover` (admin): `status = taken_over`; `state.status` tetap menyimpan posisi mesin. Admin lain → `409 conversation_taken_over` ("Percakapan ini sudah ditangani <nama>"); mengulang oleh admin yang sama tidak apa-apa.
  - `POST /conversations/{id}/messages` (hanya admin yang mengambil alih, selain itu `403 not_taken_over_by_you`): pesan keluar dengan `payload.admin_user_id/admin_name`, dikirim lewat worker. WhatsApp di luar jendela 24 jam → `409 whatsapp_window_closed` (templat menyusul di 8.3).
  - `POST /conversations/{id}/release` (admin mana pun; tanpa takeover → `409 conversation_not_taken_over`): `machine.resume` menanyakan lagi isian yang terbuka dengan pengantar `BACK_FROM_ADMIN`, jatah percobaan diatur ulang; ringkasan → minta *lanjut*; selain itu `idle`.
  - Kembali otomatis setelah **4 jam** tanpa balasan admin (B-XXX), cron tiap 10 menit, dicatat sebagai `auto_released` di log Aktivitas.
  - `service.deliver` membaca ulang status sebelum mengirim balasan bot; balasan yang terlanjur ditulis saat takeover dimulai ditandai `failed` dan tidak dikirim.
  - Kejadian `taken_over`, `released`, `auto_released` di `activity_events`, plus audit `conversation.taken_over` / `conversation.released`.

## Jeda agent (Langkah 6.6)

Admin menjeda agent untuk seluruh organisasi (`POST /agent/pause`, `/agent/resume`; `app/modules/agent/pause.py`, disimpan di `workspaces.settings["agent_pause"]`, terpisah dari pengaturan agent agar menyimpan pengaturan tidak membatalkan jeda). Selama dijeda, `reporting.handle` tidak menjalankan mesin: pesan tetap disimpan dan tampil, penyuluh menerima `AGENT_PAUSED` **sekali per jeda** (`state.pause_notified` = waktu jeda), percakapan yang diambil alih tetap diam. Cron pengingat menunda draf yang jatuh tempo 1 jam (`PAUSED_RETRY`), sehingga pengingat dan aturan "tidak membalas" tidak berjalan. Setelah dilanjutkan tidak ada pesan susulan; pesan penyuluh berikutnya diproses dari pertanyaan yang terbuka (B-XXX).

## Aturan ambil alih (Langkah 6.7)

Admin mengatur aturan JIKA/MAKA di Pengaturan agent › Aturan ambil alih (`GET/PUT /agent/rules`, disimpan di `workspaces.settings["agent_rules"]`; `app/modules/agent/rules.py`). Pencocokan deterministik, tanpa model bahasa. Bila belum pernah disimpan, empat aturan contoh dari desain tampil dalam keadaan **mati** (B-XXX).

| Pemicu | Dicek di | Tindakan |
|---|---|---|
| `keyword`: pesan penyuluh memuat kata/frasa (utuh, tanpa beda huruf besar/kecil, tanda baca diabaikan) | `reporting._handle`, setelah kata perintah dan sebelum mesin; tidak saat `needs_help`/`taken_over` | `handover`: percakapan `needs_help` + balasan `HELP_SENT`; `notify`: `rule_alert`, bot lanjut seperti biasa |
| `condition`: laporan terkirim dengan kondisi `attention`/`infected` | `reporting._submit` | hanya `notify` (`rule_alert` dengan kode laporan) |
| `no_reply`: tidak membalas N jam setelah pengingat kedua (7.1) | cron pengingat; `next_reminder_at` dimajukan ke waktu itu | `handover` atau `notify`, sekali per draf (`state.rule_escalated`; dibuka lagi bila penyuluh membalas) |
| `blurry_photo`: N foto buram berturut-turut | `reporting._blurry_photo`, sebelum mesin; tidak saat `needs_help`/`taken_over` | sekali tepat saat hitungan tercapai: `handover` (foto tidak dipakai, balasan `HELP_SENT`) atau `notify` (`rule_alert`, `trigger = "blurry_photo"`) |

`handover` dari aturan dicatat sebagai `needs_help` dengan `details.reason = "rule"`, `rule_id`, `rule_name`, `priority`; antrean "Perlu ambil alih" membaca `help.rule_name` dan `help.priority` (`urgent` → Mendesak). Penugasan ke peran "Koordinator wilayah/Petugas jaga" dan notifikasi WA/Email belum ada: semua admin melihat antrean dan log yang sama.

## Pesan keluar tanpa dobel (Langkah 3.0, ada sejak 3.5/3.9a)

Setiap balasan dicatat dulu sebagai baris `messages` keluar `pending` (dalam transaksi yang sama dengan pemrosesan pesan masuk), baru dikirim ke kanal. Hasil kirim: `sent` + `external_id`; timeout → `uncertain` dan **tidak** dikirim ulang otomatis (pesan mungkin sudah sampai); galat lain → `failed`; `403` (bot diblokir) → penyuluh `unreachable`. `deliver` mengunci baris (`FOR UPDATE SKIP LOCKED`) dan hanya mengirim baris yang masih `pending`, sehingga dua worker tidak mengirim pesan yang sama. Pesan yang dibuat di luar pemrosesan chat (mis. persetujuan admin, 4.6) memakai job `conversations.deliver` dengan aturan yang sama. Kirim ulang manual untuk `failed`/`uncertain` ada di Langkah 7.2.

**Tidak ada balasan yang tertinggal (B-XXX).** Sebelum memanggil kanal, `deliver` menyimpan baris sebagai `uncertain` (attempts + 1) lalu commit; hasil kirim menimpanya menjadi `sent`/`failed`. Bila proses mati di tengah panggilan, baris tetap `uncertain` dan tidak dikirim ulang. Jadi `pending` selalu berarti "belum pernah dicoba". Cron `conversations.sweep_pending_messages` tiap menit mengambil baris `pending` berumur > 2 menit (job-nya hilang atau mati sebelum mengirim) dan mengirimnya lewat `conversations.deliver`; baris > 1 jam ditandai `failed` dengan `error = "not sent: left pending too long"` karena sudah tidak nyambung dengan percakapan.

## Antrean kirim yang adil (rancangan Langkah 3.0, dibangun di 7.3)

Satu bot dipakai semua organisasi, jadi batas kirim kanal (Telegram ±30 pesan/detik per bot dan 1 pesan/detik per chat; WhatsApp sesuai tier nomor) dibagi bersama. Rancangan:

| Jalur | Isi | Aturan |
|---|---|---|
| **Interaktif** | Balasan atas pesan penyuluh, konfirmasi bergabung, kabar persetujuan admin, pesan admin saat takeover | Selalu didahulukan; tidak dibatasi kuota organisasi, hanya batas kanal per chat |
| **Proaktif** | Pengingat draf, pengumuman/broadcast, pesan terjadwal | Antrean terpisah; token bucket Redis **per organisasi** (`send-budget:{workspace_id}`) dengan jatah per menit sesuai paket, plus batas global per bot; jatuh tempo di jam tenang ditunda |

Pekerja kirim mengambil dari jalur interaktif lebih dulu, lalu proaktif secara round-robin antar organisasi, sehingga satu organisasi yang mengirim pengumuman besar tidak menunda balasan organisasi lain. Kuota harian per paket (D12/9.1) dihitung dari jalur proaktif.

**Ada (7.3)** di `app/modules/channels/send_limits.py`, dengan jendela tetap di Redis yang dipakai bersama semua worker (bukan antrean kirim terpisah):

- `service.deliver` memanggil `wait_for_slot(kanal, chat, proactive=…)` sebelum setiap kirim: ≤ `BOT_PER_SECOND` (30) per detik per bot, dan pesan proaktif hanya boleh memakai `PROACTIVE_PER_SECOND` (20) di antaranya, sehingga 10 slot per detik selalu tersisa untuk balasan percakapan aktif. 1 pesan per detik per chat. Menunggu paling lama 10 detik lalu tetap mengirim (429 dari Telegram dicoba ulang, 7.2).
- Proaktif = `payload.reminder` (pengingat draf) atau `payload.proactive` (pengumuman nanti).
- Jatah per organisasi: `take_budget(workspace_id)` = `PROACTIVE_PER_MINUTE` (30) pengingat per menit per organisasi (`send-budget:{workspace_id}:{menit}`). Pengingat yang melewati jatah tidak dibuang dan tidak dihitung: `next_reminder_at` digeser 1 menit (tetap di luar jam tenang). Satu angka untuk semua paket sampai billing (9.1).
- Redis mati → batas dilewati dengan peringatan di log, supaya bot tetap menjawab.
- Round-robin antar organisasi tidak diperlukan selama jatah per organisasi berlaku; antrean terpisah dipertimbangkan lagi bila broadcast besar dibangun.

## Urutan pemrosesan

**Ada (3.5):** `process_chat_job(channel_id, chat_id)` mengambil kunci Redis `chat-lock:{channel_id}:{chat_id}` (`SET NX`, 120 dtk); job lain untuk chat yang sama langsung keluar, dan pemegang kunci memeriksa ulang pesan baru setelah melepasnya. Pesan diurutkan `channel_sent_at`, lalu `update_id` Telegram (tanggal Telegram hanya sampai detik). Balasan dicatat sebagai baris keluar `pending` dalam transaksi yang sama dengan `processed_at`, lalu dikirim satu per satu: `sent` + `external_id`, `uncertain` saat timeout (tidak dikirim ulang otomatis), atau `failed` (403 → penyuluh `unreachable`). Chat tanpa ikatan hanya dibalas cara bergabung (satu kali per rombongan pesan) dan tidak membuat apa pun di organisasi mana pun; klaim kode menyusul di 3.6, alur laporan di 3.7.


Satu job Taskiq per chat (B-XXX). Job mengambil kunci Redis `chat:{channel_id}:{chat_id}` (hanya satu pemroses per chat; job lain untuk chat yang sama keluar tanpa kerja), membaca semua pesan `processed_at IS NULL` urut `channel_sent_at`, memprosesnya satu per satu, lalu memeriksa ulang pesan baru sebelum melepas kunci. Ini menjamin "Ya" lalu "Ubah" diproses sesuai urutan kirim.
