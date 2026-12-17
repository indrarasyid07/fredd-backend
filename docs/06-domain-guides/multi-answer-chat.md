# Jawab Sekaligus (multi-answer chat)

**Status: fase 1, 2, dan 3 dibangun (17 Desember 2026), di belakang sakelar `multi_answers` (bawaan mati).** Fitur ini membuat satu pesan penyuluh bisa mengisi beberapa isian sekaligus di struktur mode `chat`, bukan hanya di topik Voice Lab. Dokumen ini melengkapi [conversation-engine.md](conversation-engine.md) dan [voice-lab.md](voice-lab.md). Bagian "Yang berbeda dari rancangan" di bawah mencatat keputusan yang berubah saat dibangun.

## Masalah

Di mode `chat`, mesin membaca setiap pesan hanya untuk isian yang sedang ditanyakan (`_asking` → `_read(current, …)`). Penyuluh yang sudah tahu isi laporannya tetap harus menunggu tiap pertanyaan:

```
Bot:  2/5 Siapa nama petani pemilik lahan?
Pak:  Pak Slamet, padinya 2 ha, terserang wereng
Bot:  Siap. 3/5 Berapa luas lahannya?          ← sudah dijawab
Pak:  2 ha tadi
Bot:  Oke, *2 ha* tercatat. 4/5 Bagaimana kondisi tanamannya?   ← sudah dijawab
```

Akibatnya:

- **Lambat dan menjengkelkan** bagi penyuluh yang sedang di lahan.
- **Mahal di WhatsApp.** Sejak 1 Okt 2026 setiap balasan bot di jendela 24 jam ditagih (sekitar Rp357 per pesan di Indonesia setelah 1.000 pesan gratis per nomor per bulan). Laporan 8 isian ≈ 11 pesan bot ≈ Rp3.900.
- **"Nama petani" tersimpan salah.** Isian teks pendek menerima seluruh kalimat "Pak Slamet, padinya 2 ha, terserang wereng" apa adanya.

Pengambil isian Voice Lab (`ai/extraction.py`) sudah bisa mengisi banyak isian dari satu kalimat, tetapi hanya dengan **penanda**: nama isian harus diucapkan ("luas 2 ha, kondisi terserang"). Jawaban ketik di chat biasanya tanpa penanda ("2 ha terserang"), jadi pengambil itu tidak cukup.

## Tujuan dan batas

Tujuan:

- Satu pesan (ketik atau suara) mengisi semua isian yang bisa dikenali dengan pasti; bot hanya menanyakan sisanya.
- Paling banyak **satu** pesan konfirmasi untuk semua nilai yang terbaca dari satu pesan.
- Pesan yang hanya menjawab pertanyaan saat ini berperilaku **persis sama** seperti sekarang.

Batas (tidak berubah):

- **Deterministik dulu.** Aturan yang membaca; model bahasa hanya cadangan (fase 2) dan nilainya dibaca ulang dengan aturan yang sama.
- **Tidak ada nilai yang disimpan diam-diam.** Setiap nilai tambahan ditampilkan dan dikonfirmasi.
- **Jawaban yang sudah ada tidak pernah diganti** oleh fitur ini. Mengubah jawaban tetap lewat ringkasan ("Ubah jawaban").
- Topik Voice Lab (`input_mode = "voice"`) tetap memakai alurnya sendiri.

## Contoh alur

Struktur "Survei Kondisi Tanaman" (`tests/form_definitions.py::crop_survey`): lokasi, nama petani, luas (ha), kondisi (Sehat / Perlu perhatian / Terserang), foto (wajib bila Terserang).

```
Bot:  2/5 Siapa nama petani pemilik lahan?
      Boleh langsung sekaligus, misalnya: *Pak Budi, 1,5 ha, Sehat*
Pak:  Pak Slamet, padinya 2 ha, terserang wereng
Bot:  Saya catat:
      • Nama petani: *Pak Slamet*
      • Luas lahan: *2 ha*
      • Kondisi tanaman: *Terserang*
      Betul?                          [Ya, betul] [Ada yang salah]
Pak:  [Ya, betul]
Bot:  5/5 Boleh kirim 1 sampai 3 foto lahannya?   [📷 Buka kamera]
```

Tiga pertanyaan menjadi satu konfirmasi. Kata "padinya" dan "wereng" tidak cocok dengan isian mana pun dan dibuang dari jawaban nama (lihat "Sisa kalimat" di bawah).

Bila ada yang salah:

```
Pak:  [Ada yang salah]
Bot:  Yang mana yang salah?           [Nama petani] [Luas lahan] [Kondisi tanaman]
Pak:  [Luas lahan]
Bot:  3/5 Berapa luas lahannya?
```

Isian lain dari pesan itu tetap tersimpan; hanya isian yang dipilih ditanyakan ulang.

## Alur di mesin

```mermaid
flowchart TD
    A[Pesan teks / transkrip suara saat status asking] --> B{Fitur aktif, mode chat,<br/>tanpa pending, isian saat ini<br/>bukan media / lokasi / teks panjang?}
    B -- tidak --> Z[Alur sekarang, tidak berubah]
    B -- ya --> C[Kata perintah, obrolan, Sama: ...<br/>tetap ditangani lebih dulu]
    C --> D[Pembaca sekaligus:<br/>cari nilai isian LAIN yang belum terjawab]
    D -- tidak ada --> Z
    D -- ada --> E[Sisa kalimat dibaca untuk isian saat ini<br/>dengan pengurai yang sama]
    E --> F[Satu pesan konfirmasi berisi semua nilai]
    F -- Ya --> G[Simpan semua, terapkan aturan,<br/>catatan di luar batas, tanya isian berikutnya]
    F -- Ada yang salah --> H[Pilih isian yang salah → tanya ulang isian itu,<br/>sisanya disimpan]
    F -- pesan lain --> I[Konfirmasi dibuang,<br/>pesan dibaca untuk isian saat ini]
```

Letaknya di `_asking` (`engine/machine.py`): setelah `pending`, kata perintah, "Lewati", "Sama: …", dan `_small_talk`, sebelum `_read(current, …)`. Dengan begitu sapaan, "bentar", pertanyaan, dan jawaban satu isian tidak pernah masuk jalur baru.

## Pembaca sekaligus

Fungsi murni baru di `app/modules/ai/extraction.py`, berdampingan dengan `extract` (keduanya tanpa jaringan):

```python
def extract_loose(
    text: str,
    definition: FormDefinition,
    *,
    open_key: str,            # isian yang sedang ditanyakan
    answered: Collection[str],
    today: dt.date,
) -> LooseExtraction           # values: list[ExtractedValue], leftover: str
```

Isian yang boleh diisi: tipe `SPOKEN_TYPES`, `asked`, belum terjawab, bukan `open_key`. Tidak pernah: media, lokasi, `human_only`, `formula`, `long_text`.

Dua cara menemukan nilai, keduanya harus **pasti** (keyakinan ≥ `CONFIDENT`, tanpa `doubt`):

1. **Dengan penanda** (sama dengan `extract`): label, kunci, atau `voice_cues` isian disebut. "nama petani Pak Slamet", "luas 2 ha". `voice_cues` yang sekarang dipakai Voice Lab ikut berlaku di chat.
2. **Tanpa penanda**, hanya bila nilainya hanya bisa milik satu isian:

| Tipe | Diterima tanpa penanda bila | Contoh |
|---|---|---|
| `single_choice`, `multi_choice` | Kata cocok **persis atau alias** (bukan salah ketik/fuzzy) dengan label pilihan, dan label itu hanya ada di satu isian yang tersisa | "terserang" → Kondisi tanaman |
| `number` | Angka **bersatuan**, dan hanya satu isian tersisa dengan satuan itu (`unit` atau `unit_aliases`) | "2 ha" → Luas lahan |
| `datetime` | Tanggal terbaca pasti, dan hanya satu isian tanggal tersisa | "kemarin" → Tanggal kunjungan |
| `short_text` | Tidak pernah (teks bebas tidak bisa dikenali tanpa penanda; lihat sisa kalimat) | – |

Aturan bentrok:

- **Pertanyaan saat ini menang.** Kata yang cocok dengan pilihan isian saat ini dan isian lain dianggap milik isian saat ini.
- Dua nilai berbeda untuk satu isian ("2 ha … 3 ha") → isian itu tidak diisi; ditanyakan seperti biasa.
- Satu kata hanya dipakai satu isian (rentang yang sudah dipakai tidak dibaca lagi, sama seperti `_locate`).
- Angka tanpa satuan tidak pernah diambil tanpa penanda: terlalu mudah salah tempat.

### Sisa kalimat

Setelah rentang nilai tambahan dibuang, sisa kalimat (dirapikan dari koma, "dan", kata pengisi seperti `_FILLER`) dibaca untuk isian saat ini dengan `_read` yang sama:

- Isian saat ini teks pendek: sisa = jawabannya, **tetapi** kata yang jelas sambungan nilai lain (kata benda tanpa makna isian, mis. "padinya", "wereng") tidak bisa dipisahkan dengan aturan. Rancangan fase 1: sisa dipotong di pemisah pertama (koma, titik koma, " dan ") dan hanya potongan pertama yang dipakai bila kalimat diawali jawabannya ("Pak Slamet, …"). Potongan lain diabaikan. Bila hasilnya masih lebih dari `SHORT_TEXT_WORDS` kata, jalur baru dibatalkan dan pesan dibaca seperti sekarang.
- Isian saat ini angka/pilihan/tanggal: sisa dibaca pengurainya. Tidak terbaca → isian saat ini tidak masuk konfirmasi dan ditanyakan lagi setelahnya (bukan kegagalan, `failed_attempts` tidak bertambah).
- Sisa kosong → penyuluh hanya menjawab isian lain; isian saat ini ditanyakan lagi setelah konfirmasi.

## Konfirmasi gabungan

Satu pesan untuk semua nilai dari satu pesan penyuluh, termasuk nilai isian saat ini:

- Teks gaya `friendly`: "Saya catat:\n• *Label*: *nilai*\n…\nBetul?". Gaya `brief`: "Tercatat: Label *nilai* · … Betul?". Nilai selalu tebal dan persis seperti yang disimpan ([agent-persona.md](agent-persona.md#yang-tidak-boleh-berubah)).
- Tombol: `Ya, betul` (`batch:yes`) dan `Ada yang salah` (`batch:no`). Dua tombol, muat di batas 3 tombol balasan WhatsApp.
- `purpose = "collect"`.
- Hanya satu nilai yang terbaca (isian saat ini tidak terbaca, satu isian lain terbaca) → tetap memakai konfirmasi gabungan, agar penyuluh tahu isian mana yang terisi.

Jawaban penyuluh:

| Balasan | Hasil |
|---|---|
| `Ya, betul` / "ya" / "betul" (`parse_yes_no` = True) | Semua nilai masuk `answers`, `_evaluate_rules`, catatan di luar batas untuk **setiap** isian yang baru terisi (sekarang `_spec_note` hanya untuk satu isian), lalu `_advance` |
| `Ada yang salah` / "tidak" | "Yang mana yang salah?" dengan tombol per isian di konfirmasi (`batch:fix:<key>`). Pilih satu → isian itu ditanyakan dengan pertanyaan biasa, sisanya disimpan. Kanal merender tombol > 3 sebagai daftar, seperti `EDIT_WHICH` |
| Pesan lain | Konfirmasi dibuang, pesan dibaca sebagai jawaban isian saat ini (perilaku `_resolve_pending` sekarang) |

Ringkasan di akhir tetap ada, jadi kesalahan yang lolos masih bisa diubah sebelum kirim.

## Memulai laporan dengan isi ("lapor langsung")

Sekarang, di mode chat, pesan di luar laporan (`idle`, `submitted`) hanya memulai laporan bila berupa kata perintah atau foto. Rancangan: pesan teks atau suara yang **bukan** kata perintah, sapaan, atau terima kasih, dan yang dibaca pembaca sekaligus menjadi **≥ 2 isian pasti**, langsung memulai laporan (`start`) lalu masuk konfirmasi gabungan. Contoh: "lapor, pak slamet 2 ha terserang".

- Hanya bila penyuluh punya **satu** topik aktif. Lebih dari satu → perilaku sekarang (pilih topik); menahan pesan sampai topik dipilih menyusul.
- Di `submitted`, pesan seperti itu tidak lagi dijawab `ALREADY_SAVED` melainkan memulai laporan baru. Pesan lain tetap seperti sekarang.
- Pada pesan pertama tidak ada `open_key`; isian pertama yang belum terjawab ditanyakan setelah konfirmasi.

## Petunjuk untuk penyuluh

Penyuluh perlu tahu fitur ini ada. Baris petunjuk ditambahkan ke pertanyaan pertama yang bisa dijawab sekaligus:

- Hanya bila `EngineContext.last_answers` kosong (laporan pertama penyuluh di topik itu) dan struktur punya ≥ 2 isian yang bisa dibaca tanpa penanda.
- Contoh dibuat dari struktur: label pilihan pertama, angka contoh dengan satuan isian (`copy.multi_hint(example)`): "Boleh langsung sekaligus, misalnya: *Pak Budi, 1,5 ha, Sehat*".
- Tidak di gaya `brief`. Kata terlarang persona (mohon, silakan, Anda, format, …) tidak dipakai.

## Yang berbeda dari rancangan (fase 1)

- **Tanggal hanya dengan penanda.** Tanggal tanpa nama isiannya tidak diambil: mencari tanggal di tengah kalimat terlalu mudah salah baca angka biasa.
- **Sisa kalimat.** Kata sebelum nilai pertama menjadi jawaban isian saat ini bila diakhiri pemisah ("Pak Slamet, padinya 2 ha" → "Pak Slamet"), nama isian, atau angka bersatuan ("Pak Slamet 2 ha" → "Pak Slamet"). Bila diakhiri label pilihan tanpa pemisah ("Tani Sehat Makmur"), kata pilihan itu bisa bagian dari jawaban: untuk isian teks pendek, pesan dibaca seperti sebelumnya (satu jawaban utuh). Bagian lain sisa kalimat ("padinya", "wereng") diabaikan.
- **Pilihan yang terlalu umum** ("Ya", "Tidak", "Ada", "Lainnya", "Normal", "Baik", dan kata ya/tidak lain) dan pilihan ganda hanya diambil dengan nama isiannya. Salah ketik tidak pernah diambil tanpa nama isian.
- **Cara menjawab dihormati.** Nilai dari pesan suara tidak mengisi isian yang `answer_modes`-nya mematikan `voice` (sama seperti jawaban suara biasa).
- **Nilai di luar `min`/`max`** tidak dimasukkan ke konfirmasi; isiannya ditanyakan seperti biasa, dan di sana bot menyebut batasnya.
- **"Lapor langsung"** hanya untuk pesan ketik (pesan suara di luar laporan belum ditranskripsi sebagai jawaban).
- **Penyimpanan:** `ConversationState.batch = {"values": [{key, value, display}], "choosing": bool}`. Daftar, bukan peta, karena `conversations.state` disimpan sebagai JSONB yang tidak menjaga urutan kunci.
- **Kejadian** `answers_read_together` dicatat saat konfirmasi diterima: `details.fields` (kunci dipisah koma), `count`, `fixed` (isian yang dipilih "Ada yang salah", atau null). Butuh migrasi `b58fcf02fb8d` karena `activity_events.type` dibatasi CHECK.
- **Petunjuk:** contoh dibuat dari isian saat ini (labelnya bila teks, mis. "Nama petani") ditambah dua isian lain yang bisa dibaca tanpa nama: "Bisa juga dijawab sekaligus, misalnya: *Nama petani, 2 ha, Sehat*".
- **Mengubah jawaban dari ringkasan** (`editing`) tidak memakai jalur ini; itu fase 3.

## Yang dibangun di fase 2

### Cadangan model bahasa

Putaran pertama `handle` mengisi `Step.unread_many` (isian saat ini lebih dulu, lalu semua isian `LOOSE_TYPES` yang belum terjawab dan belum disarankan) bila semua ini benar:

- sakelar hidup, pesan ketik atau suara terbaca, bukan sedang mengubah jawaban dari ringkasan;
- pesan ≥ 5 kata dan bukan pertanyaan ("dihitung per petak atau semuanya?" tetap dijawab, bukan dibaca);
- aturan menyisakan kata yang bisa berisi jawaban (`LooseExtraction.rest` dikurangi kata seperti "ya", "sih", "kira-kira"; `answer_words`);
- masih ada isian lain yang bisa diisi.

Jadi "Pak Slamet, 2 ha, terserang ya" dan nama enam kata tidak pernah memanggil model; "Pak Slamet, padinya 2 ha, terserang wereng" memanggil (sisa "padinya wereng").

Layanan (`reporting._engine`) memanggil `read_sentence(..., asked=<isian saat ini>)` sekali, lalu menjalankan `handle` lagi dengan `Inbound.ai_values`. Prompt kini menyebut "message, typed or a voice note" dan pertanyaan yang baru ditanyakan; Voice Lab memanggil tanpa `asked`, jadi masukannya tidak berubah.

Menggabungkan nilai pada putaran kedua:

| Asal | Siapa menang |
|---|---|
| Nilai yang aturan temukan pasti (lewat nama isian, satuan, atau label pilihan) | Aturan. Model tidak bisa menggantinya ("2 ha" tetap 2 ha meski model membaca 2,5) |
| Jawaban isian saat ini dari kata di depan kalimat (tebakan aturan) | Model. "lahan pak slamet 2 ha" → *Pak Slamet*; bila model tidak menemukan jawaban di sana, tebakan itu dibuang dan isiannya ditanyakan setelah konfirmasi |
| Isian yang tidak ditemukan aturan | Model, dibaca ulang dengan pengurai yang sama |
| Isian yang sudah terjawab | Tidak pernah (tidak dikirim ke model) |

Bila model hanya menemukan jawaban isian saat ini, nilainya dipakai seperti `ai_text` lama: "Maksudnya *0,5 ha*?" Bila model tidak menemukan apa pun, langkah dari aturan tetap berlaku dan pemeriksaan lama (`unread` → `_ai_reading`, `check_reply`) tetap berjalan. Jadi pesan yang dibaca model memakai satu panggilan, kecuali model tidak menemukan apa pun.

### Takarir foto

`to_inbound` mengisi `Inbound.caption`, terpisah dari `text`: takarir tidak pernah dibaca sebagai perintah ("batal"), kode, atau jawaban pertanyaan yang terbuka. Takarir hanya dibaca dengan aturan (tanpa model) dan tanpa pertanyaan terbuka, jadi nama tanpa penanda tidak diambil:

- **Foto di pertanyaan foto:** nilai takarir menjadi saran (`ai_suggested`) dan dikonfirmasi satu per satu saat pertanyaannya tiba, seperti nilai dari foto struk. Satu pesan "Dari keterangan fotonya: Luas lahan *2 ha* · Kondisi tanaman *Terserang*. Saya pastikan satu-satu ya." Takarir dibaca lebih dulu, jadi pembacaan foto (`read_values`) tidak menanyakan isian yang sama.
- **Foto sebelum `mulai`:** sama, di laporan yang dimulai foto itu.

Saran dipilih ketimbang konfirmasi gabungan karena pertanyaan foto masih bisa menerima foto berikutnya; konfirmasi gabungan yang menunggu akan dibuang foto kedua.

### "Lapor langsung" dengan beberapa topik

- **Topik aktif sudah jelas** (penyuluh baru bergabung ke topik kedua, status `idle`): pesan langsung dibaca untuk topik aktif. Fase 1 mensyaratkan tepat satu topik; syarat itu kini "laporan baru tidak perlu memilih topik" (`_picks_topic`).
- **Bot menanyakan topik** (beberapa topik, setelah laporan terkirim, atau tanpa topik aktif): pesan yang memberi ≥ 2 nilai menurut struktur topik aktif menampilkan "Mau lapor yang mana?" dan disimpan di `ConversationState.held_text`. Sebelumnya bot menjawab "Laporannya sudah tersimpan". Setelah topik dipilih, `start()` membacanya untuk struktur topik itu dan membuka laporan dengan konfirmasi gabungan (≥ 2 nilai), atau dengan pertanyaan pertama seperti biasa.
- **Saat berpindah topik:** `_switch` membawa `held_text` (dan foto yang ditahan) ke percakapan topik yang dipilih, termasuk bila yang dipilih topik yang sama (`choosing_form` tidak lagi menghapusnya). Takarir ikut fotonya dan hanya pindah di organisasi yang sama; pesan ketik pindah ke organisasi mana pun, karena penyuluh menulisnya untuk topik yang lalu ia pilih. Sakelar organisasi tujuan yang menentukan apakah pesan itu dibaca. Kata perintah ("mulai") tidak disimpan.

### Uji chat agent

`POST /agent/test` memutar ulang `unread_many`: `ChatTurnOut.ai_values` mengembalikan bacaan model (`{}` = sudah dibaca, tidak ada), dan dasbor mengirimnya kembali sebagai `ChatInput.ai_values`, jadi putaran ulang tidak memanggil model lagi. Uji di wizard (`/forms/{id}/test-sessions`) memakai pemutar ulang yang sama, tetapi frontend-nya belum menyimpan bacaan AI (sama seperti `ai_text`).

## Yang dibangun di fase 3

Di ringkasan, kalimat yang menyebut jawaban baru mengubahnya: "luasnya 3 ha bukan 2", "nama petaninya salah, harusnya Bu Sari", "kondisinya bukan sehat tapi terserang". Sebelumnya bot hanya menjawab "Kirim dulu atau ubah" dan penyuluh harus menekan **Ubah jawaban**, memilih isian, lalu menjawab ulang.

- **Membaca:** `ai.extraction.as_correction` merapikan kalimat koreksi lebih dulu:
  - nilai lama setelah "bukan" dibuang, sampai pemisah atau kata yang memperkenalkan nilai baru ("tapi", "harusnya");
  - kata yang hanya menyatakan salah dibuang ("salah", "harusnya", "yang benar", "ganti jadi");
  - "-nya" dipisah dari kata di depannya, agar "petaninya" dikenali sebagai nama isian.

  Lalu `extract_loose` membacanya tanpa pertanyaan terbuka, dengan semua isian terbuka lagi (`answered=()`). Aturannya sama dengan fase 1: nama isian, satuan, label pilihan. Teks pendek hanya dengan nama isiannya.
- **Model bahasa:** sama dengan fase 2. Pesan ≥ 5 kata yang menyisakan kata berisi jawaban mengisi `Step.unread_many` dengan semua isian yang bisa diubah; nilai yang aturan temukan tetap milik aturan. Nama isian yang disebut kini dihitung terbaca (`LooseExtraction.rest`), juga untuk fase 2.
- **Konfirmasi:** tidak ada tombol "Ya" tambahan. Ringkasan itu sendiri konfirmasinya: bot menyebut yang diubah ("Sudah saya ubah: Luas lahan *3 ha*."), lalu menampilkan ringkasan baru dengan **Kirim** dan **Ubah jawaban**. Tidak ada yang terkirim sebelum "Kirim".
- **Aturan dan batas:** berlaku untuk setiap isian yang berubah (`_evaluate_rules`, catatan di luar batas). Bila perubahan membuat isian lain wajib ("Terserang" meminta foto), bot menanyakannya dulu, lalu kembali ke ringkasan.
- **Tidak ada yang berubah:**
  - Nilai yang sama dengan yang tercatat → "Itu sudah sama dengan yang tercatat…".
  - Pertanyaan, kalimat tanpa nilai, dan sakelar mati → jawaban lama "Kirim dulu atau ubah".
  - Tombol **Ubah jawaban** tetap ada.
- **Belum:** perubahan di ringkasan tidak dicatat sebagai kejadian Aktivitas sendiri; ukuran "isian yang diubah di ringkasan" (lihat Ukuran keberhasilan) belum bisa dihitung dari kejadian.

## Perubahan kode

| Bagian | Perubahan |
|---|---|
| `ai/extraction.py` | `extract_loose(...)` → `LooseExtraction(values, leading, unclear_leading)`; `example_without_name(field)` untuk petunjuk |
| `engine/types.py` | `ConversationState.batch` dan `hinted`; `EngineContext.multi_answers`; efek `ReadTogether(fields, fixed)` |
| `engine/machine.py` | `_many` di `_asking` setelah obrolan dan sebelum `_read`; `_resolve_batch` untuk `batch:yes` / `batch:no` / `batch:fix:<key>`; `_commit_batch` (aturan + catatan di luar batas per isian); `_report_with_values` di `_after_voice` untuk "lapor langsung"; `_with_hint` di `_first_step` dan `_advance` |
| `engine/copy.py` | `batch_confirm(lines, style)`, `BATCH_YES`, `BATCH_FIX`, `BATCH_WHICH`, `BATCH_CONFIRM_FIRST`, `multi_hint(example)` |
| `agent/schemas.py` | Pengaturan agent `multi_answers: bool` (bawaan `false` selama pilot, lihat Peluncuran) |
| `conversations/reporting.py` | `_context` mengisi `EngineContext.multi_answers`; efek `ReadTogether` → kejadian `answers_read_together` |
| `activity/` + migrasi | Jenis kejadian `answers_read_together` |
| `agent/service.py` (`POST /agent/test`) | Tidak perlu perubahan untuk fase 1 (tanpa model bahasa). Fase 2 harus mengembalikan dan memutar ulang `ai_values`, yang sekarang belum dilakukan juga untuk Voice Lab |
| Frontend | Sakelar "Jawab sekaligus" di Pengaturan agent (juga di daftar perubahan sebelum diterapkan); baris kejadian "menjawab N isian sekaligus" di Aktivitas Agent. Label "Sebutan lain" (`voice_cues`) di wizard belum diubah |

`ConversationState` tetap JSON biasa; `from_json` mengabaikan kunci yang tidak dikenal, jadi draf lama tetap terbaca.

## Fase

| Fase | Isi |
|---|---|
| 1 | Pembaca sekaligus deterministik (penanda + tanpa penanda), konfirmasi gabungan, "Ada yang salah", petunjuk, sakelar, kejadian `answers_read_together` |
| 2 (dibangun) | Cadangan model bahasa untuk pesan panjang yang tidak terbaca utuh (`Step.unread_many`, satu `read_sentence` dengan `asked`); takarir foto (`Inbound.caption`, sebagai saran); "lapor langsung" dengan beberapa topik (`held_text`); `POST /agent/test` memutar ulang `ai_values`. Lihat "Yang dibangun di fase 2" |
| 3 (dibangun) | Ubah jawaban dengan kalimat di ringkasan ("luasnya 3 ha bukan 2"): `as_correction` + `extract_loose` dengan semua isian terbuka, ringkasan baru sebagai konfirmasi. Lihat "Yang dibangun di fase 3" |

## Tes

- **Tanpa regresi:** untuk setiap tes mesin yang ada, hasil `handle` sama persis dengan `multi_answers` hidup dan mati bila pesan hanya menjawab satu isian. Tes properti (hypothesis): jawaban satu isian yang dihasilkan acak tidak pernah memicu jalur baru.
- **Pembaca sekaligus**, tabel contoh (unit, tanpa jaringan): "Pak Slamet, 2 ha, terserang"; "terserang wereng, luasnya setengah hektar"; "2 ha … 3 ha" (bentrok → tidak diisi); "sehat" saat isian saat ini juga punya pilihan Sehat (pertanyaan saat ini menang); "15" tanpa satuan (tidak diambil); salah ketik "terserng" (fuzzy → tidak diambil tanpa penanda).
- **Mesin** (`Simulator`): konfirmasi gabungan → Ya → aturan `require` dari nilai tambahan berlaku; Ada yang salah → pilih isian → hanya isian itu ditanyakan; pesan lain di tengah konfirmasi; gaya `brief`; catatan di luar batas untuk nilai tambahan; "lapor langsung" dengan satu dan dua topik; jawaban yang sudah ada tidak berubah.
- **Kata:** `tests/wording.py` diperluas untuk konfirmasi gabungan; kata terlarang persona tidak muncul.

## Ukuran keberhasilan

Dihitung dari `messages` dan kejadian `answers_read_together`, dibanding sebelum fitur hidup di organisasi yang sama:

| Ukuran | Target pilot |
|---|---|
| Pesan bot per laporan terkirim | Turun ≥ 30% |
| Waktu median dari pesan pertama sampai laporan terkirim | Turun |
| Laporan dengan ≥ 1 pembacaan sekaligus | Naik dari minggu ke minggu (penyuluh menemukan fiturnya) |
| Tingkat "Ada yang salah" per konfirmasi gabungan | < 5% |
| Isian dari pembacaan sekaligus yang diubah di ringkasan atau dikoreksi penyelia | < 3% |

Tingkat "Ada yang salah" yang tinggi untuk satu isian menunjukkan aturan tanpa penanda yang terlalu longgar untuk struktur itu.

## Peluncuran

1. Fase 1 di belakang sakelar `multi_answers`, bawaan `false`.
2. Pilot di satu organisasi (2–3 penyuluh, sesuai alur pilot di [product-overview.md](../01-product-and-scope/product-overview.md)); pantau ukuran di atas selama 2 minggu.
3. Bila target tercapai, bawaan menjadi `true` untuk organisasi baru; catat keputusannya di [decision log](../11-decisions/decision-log.md).

## Pertanyaan terbuka

1. **Asal nilai.** Perlukah laporan menyimpan isian mana yang terisi dari pembacaan sekaligus (mis. `reports.sources`), seperti `reports.voice` di Voice Lab? Berguna untuk peninjau dan ekspor, tetapi butuh kolom dan migrasi. Usulan: digabung dengan pekerjaan "asal nilai" untuk semua jawaban, bukan khusus fitur ini.
2. **Teks pendek di tengah kalimat.** Dijawab di fase 2: model bahasa membaca nama di tengah ("lahan pak slamet 2 ha" → *Pak Slamet*) bila pesannya ≥ 5 kata. Pesan lebih pendek tetap memakai kata di depan kalimat.
3. **Bawaan pilihan ganda.** Untuk `multi_choice` tanpa penanda, apakah semua pilihan yang cocok diambil, atau hanya bila isian saat ini adalah isian itu? Usulan fase 1: hanya dengan penanda.
