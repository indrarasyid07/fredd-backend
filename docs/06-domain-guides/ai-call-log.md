# Log panggilan AI

**Status: dibangun (17 Desember 2026).** Setiap panggilan model (membaca jawaban, membaca kalimat, membaca foto, menjelaskan pertanyaan, memeriksa balasan, transkripsi, cek foto) disimpan satu baris di `ai_calls`: biaya, kecepatan, berhasil atau tidak, dan apa yang dilakukan penyuluh dengan nilai yang diberikan model. Dari sini didapat biaya per laporan, dan dasar pembanding sebelum pindah ke model open-weight (Gemma di OpenRouter, Whisper di Groq).

## Yang disimpan

Satu baris per panggilan (`app/modules/ai/calls.py`, `calls.record`):

| Kolom | Isi |
|---|---|
| `origin` | `chat` (pesan penyuluh), `test` (Uji coba chat admin), `job` (cek foto setelah laporan tersimpan) |
| `job` | `answer`, `sentence`, `photo_read`, `explain`, `reply_check`, `speech`, `photo_check` |
| `endpoint`, `model` | Host penyedia (`api.openai.com`, `api.groq.com`, `openrouter.ai`) dan nama model |
| `prompt_version` | 12 karakter pertama sha256 dari prompt sistem + nama job. Berubah bila prompt diubah, sehingga hasil sebelum dan sesudah bisa dibandingkan |
| `status`, `error` | `ok`, `refused` (model menolak atau terpotong), `invalid` (bukan JSON yang diminta), `failed` (jaringan, batas waktu, HTTP). `error` hanya kelas dan status HTTP, **tidak pernah** pesan penyedia |
| `latency_ms` | Lama panggilan |
| token, `audio_seconds` | `input_tokens`, `cached_tokens`, `output_tokens`, `audio_tokens` seperti dilaporkan penyedia. `audio_seconds` dari durasi pesan suara (Telegram) atau dari penyedia yang menagih per detik |
| `cost_usd` | Dihitung saat disimpan dari `app/modules/ai/prices.py`. Kosong bila panggilan gagal (tidak ditagih) atau model belum punya harga |
| `fields` | Kunci isian yang diminta, bukan isinya |
| `outcomes` | `{kunci isian: kept / changed / rejected / dropped}`, diisi kemudian (lihat di bawah) |

**Tidak ada isi** yang disimpan: tidak ada pesan penyuluh, transkrip, jawaban model, atau gambar. Isi tetap ada di tempat asalnya (`messages`, `reports`).

Baris ditulis dalam **transaksi yang sama** dengan pekerjaannya (chat, job cek foto). Transaksi chat yang gagal ikut menghapus barisnya; log server (`ai answer gpt-5.4-mini ok in 840 ms …`) tetap mencatat setiap panggilan. Uji coba chat tidak menyimpan apa pun selain baris ini, dan menyimpannya hanya bila ada panggilan.

## Apa yang dilakukan penyuluh

Nilai dari model yang menunggu "Ya" (`pending`, `batch`, `ai_suggested` di state percakapan) membawa daftar `calls`: id panggilan yang memberikannya (`reporting._tag`). Nilai dari pesan suara membawa id transkripsinya (disimpan di payload pesan sebagai `ai_call`), sehingga salah dengar tercatat pada panggilan STT, bukan hanya pada pembacaannya.

Setelah setiap pesan (`reporting.handle`), nilai yang tadinya menunggu dan kini tidak menunggu lagi diputuskan (`reporting._ai_outcomes`):

| Hasil | Artinya |
|---|---|
| `kept` | Tersimpan sebagai jawaban dengan nilai yang sama |
| `changed` | Isian itu dijawab dengan nilai lain (penyuluh mengetik jawaban lain) |
| `rejected` | "Ada yang salah" atau jawaban lain: isian masih terbuka |
| `dropped` | Draf dibatalkan, dimulai ulang, atau topik dihentikan sebelum diputuskan. Tidak berkata apa pun tentang mutu model |

Keputusan pertama untuk sebuah isian yang dipakai; isian yang ditanyakan ulang lalu dijawab tidak mengubahnya. Nilai yang langsung disimpan tanpa "Ya" (kalimat Voice Lab yang terbaca aturan, cek foto, penjelasan pertanyaan) tidak punya hasil.

## Harga

`PRICES` di `prices.py` berisi harga standar OpenAI per 1 juta token per 17 Desember 2026 (developers.openai.com/api/docs/pricing). Model lain diberi harga lewat `AI_PRICES` (JSON) tanpa rilis:

```
AI_PRICES={"google/gemma-4-31b-it": {"input": 0.10, "output": 0.30}, "whisper-large-v3-turbo": {"per_minute": 0.0006}}
```

Kunci yang dikenal: `input`, `cached_input`, `output`, `audio_input` (per 1 juta token), `per_minute` (per menit audio). Isi dari halaman harga penyedia; contoh di atas bukan harga resmi. Panggilan model tanpa harga tetap disimpan dengan tokennya, dihitung sebagai `unpriced_calls`, dan bisa dihitung ulang dari token bila harganya sudah diketahui.

## Membaca angkanya

`GET /api/v1/agent/ai-usage?days=30` (admin, 1–90 hari):

- `totals`: jumlah panggilan, gagal, biaya (chat + job; uji coba chat terpisah di `test_cost_usd`), token, detik audio, laporan yang dibuat lewat chat (bukan ditolak), `cost_per_report_usd`, `unpriced_calls`.
- `outcomes`: jumlah tiap hasil dan `accepted_pct` = kept / (kept + changed + rejected).
- `jobs[]`: per job (terbanyak dahulu): panggilan, gagal, median `latency_ms` panggilan yang dijawab, biaya, hasil.
- `models[]`: per model dan endpoint (termahal dahulu): panggilan, biaya, panggilan tanpa harga.

Untuk membandingkan model baru: jalankan topik yang sama dengan `LLM_MODEL`/`STT_MODEL` baru beberapa hari, lalu bandingkan `accepted_pct`, median latensi, dan biaya per laporan dengan periode sebelumnya. `prompt_version` memisahkan perubahan prompt dari perubahan model.

## Belum termasuk

- `GET /agent/ai-diagnostics` dengan `?check=` (panggilan uji server, bukan milik organisasi) tidak disimpan.
- Belum ada kartu di dashboard; angka baru tersedia lewat API.
- Belum ada retensi; satu baris ± 300 byte, puluhan ribu baris per bulan pada skala pilot.
