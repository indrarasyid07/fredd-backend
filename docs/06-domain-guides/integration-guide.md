# Panduan integrasi untuk tim TI klien

Dokumen ini untuk tim TI organisasi yang ingin menyambungkan Fluctuz ke sistem mereka sendiri (ERP, dashboard internal, gudang data). Ada dua jalur: **webhook** (Fluctuz mengirim kejadian ke server Anda saat itu juga) dan **ekspor berkas** (Excel/CSV dengan susunan kolom Anda sendiri). Rincian teknis internal: [webhooks.md](webhooks.md) dan [dashboard.md § Ekspor](dashboard.md#ekspor).

Tidak ada API publik dengan kunci API untuk menarik data. Integrasi tersedia lewat dua jalur di atas.

## 1. Webhook

### Menyiapkan

1. Administrator workspace membuka **Pengaturan → Webhook** dan menambahkan alamat `https://…` milik Anda (maks. 5 per workspace), lalu memilih kejadian yang ingin diterima.
2. **Rahasia penandatangan** hanya tampil sekali saat dibuat. Simpan di brankas rahasia Anda.
3. Tekan **Kirim ping** untuk mengirim kejadian uji `ping`. Riwayat 20 kiriman terakhir terlihat di layar yang sama.

Alamat harus `https` dan mengarah ke alamat publik. Alamat jaringan internal ditolak.

### Kejadian

| `event` | Kapan | Isi utama |
|---|---|---|
| `report.verified` | Laporan diverifikasi (atau tanda tangan terakhir rantai pengesahan) | `report.id`, `code`, `form_id`, `received_at`, `verified_at`, `fields[]` (`key`, `label`, `value`, `display`, `unit`, `out_of_spec`) |
| `finding.opened` | Temuan dibuka | `finding.id`, `code`, `title`, `severity`, `report_id`, `form_id` |
| `ping` | Tombol **Kirim ping** | `webhook_id` |

Setiap body juga membawa `event` dan `occurred_at` (ISO 8601, UTC).

Contoh `report.verified`:

```json
{
  "event": "report.verified",
  "occurred_at": "2026-12-07T03:15:00+00:00",
  "report": {
    "id": "01a2…",
    "code": "LP-2612-0042",
    "form_id": "01a1…",
    "received_at": "2026-12-07T02:40:11+00:00",
    "verified_at": "2026-12-07T03:15:00+00:00",
    "fields": [
      { "key": "komoditas", "label": "Komoditas", "value": "padi", "display": "Padi", "unit": null, "out_of_spec": false },
      { "key": "luas_lahan", "label": "Luas lahan", "value": 1.5, "display": "1,5 ha", "unit": "ha", "out_of_spec": false }
    ]
  }
}
```

### Header

| Header | Isi |
|---|---|
| `X-Fluctuz-Event` | nama kejadian |
| `X-Fluctuz-Delivery` | id kiriman unik. Pakai untuk menolak duplikat (kiriman bisa diulang) |
| `X-Fluctuz-Timestamp` | detik Unix saat dikirim |
| `X-Fluctuz-Signature` | `sha256=<hex HMAC-SHA256(rahasia, "<timestamp>.<body mentah>")>` |

### Memeriksa tanda tangan

Hitung ulang HMAC dari **body mentah** (sebelum di-parse), bandingkan dengan perbandingan waktu-konstan, dan tolak bila timestamp lebih dari 5 menit dari jam server Anda.

Python:

```python
import hashlib, hmac, time

def valid(secret: str, timestamp: str, body: bytes, signature: str) -> bool:
    if abs(time.time() - int(timestamp)) > 300:
        return False
    expected = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={expected}", signature)
```

Node.js:

```js
import crypto from "node:crypto";

export function valid(secret, timestamp, rawBody, signature) {
  if (Math.abs(Date.now() / 1000 - Number(timestamp)) > 300) return false;
  const expected = "sha256=" + crypto.createHmac("sha256", secret).update(`${timestamp}.`).update(rawBody).digest("hex");
  return expected.length === signature.length && crypto.timingSafeEqual(Buffer.from(expected), Buffer.from(signature));
}
```

PHP:

```php
function valid(string $secret, string $timestamp, string $rawBody, string $signature): bool {
    if (abs(time() - (int) $timestamp) > 300) return false;
    $expected = 'sha256=' . hash_hmac('sha256', $timestamp . '.' . $rawBody, $secret);
    return hash_equals($expected, $signature);
}
```

### Membalas dan pengulangan

- Balas **2xx dalam 10 detik**. Kerjakan pemrosesan berat di antrean Anda sendiri.
- Selain 2xx (atau waktu habis), Fluctuz mencoba lagi setelah 1, 5, 30, 120, dan 720 menit, lalu menandai kiriman gagal. `ping` tidak diulang.
- Redirect tidak diikuti.
- Urutan kiriman tidak dijamin. Gunakan `occurred_at` dan `X-Fluctuz-Delivery`.

## 2. Ekspor dengan susunan kolom Anda

Untuk sistem yang mengimpor berkas (misalnya unggah CSV harian ke ERP):

1. Buka **Unduh laporan**, pilih satu **struktur data**, lalu nyalakan **Kolom sesuai format Anda**.
2. Pilih kolom, urutkan, dan ganti judulnya persis seperti template impor sistem Anda (misalnya `ID_LAPORAN`, `NAMA_PETANI`, `LUAS_HA`).
3. Unduh. Susunan terakhir diingat di peramban yang sama untuk struktur itu.

Catatan:

- Kolom yang bisa dipilih: nomor laporan, penyuluh, waktu diterima (zona waktu workspace, `YYYY-MM-DD HH:MM`), wilayah, lengkap, perlu ditinjau, lintang, bujur, akurasi GPS, jumlah foto, dan setiap isian struktur.
- CSV memakai UTF-8 dengan BOM dan pemisah koma. Angka tetap angka; pilihan ditulis sebagai labelnya.
- Isian yang belum ada di versi lama laporan menjadi sel kosong, jadi bentuk berkas tetap sama.
- Batas 50.000 laporan per berkas. Berkas tersimpan 7 hari. Nomor HP penyuluh tidak pernah ikut.
- Unduhan terjadwal otomatis belum tersedia.
