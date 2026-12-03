## Foto aman dan tolak foto buram (Langkah 5.1)

- Foto dari chat disimpan tanpa EXIF/XMP (lokasi dan perangkat) dan diputar tegak; berkas yang hanya berawalan seperti gambar ditolak.
- Thumbnail 192 px disimpan di samping foto; `GET /reports/{id}` mengembalikan `photos[].thumb_url` dan `photos[].blurry`. Kolom baru `report_photos.thumb_key` (migrasi `3b7e5d1a9c42`).
- Skor buram dihitung untuk setiap foto. Foto buram diminta ulang sekali; foto berikutnya disimpan dan ditandai buram.
- Aturan ambil alih "Foto buram berulang" kini berjalan, dan `kpis.completion.blurry_rejected` di dashboard menghitung foto buram hari ini.
- Env baru (opsional): `PHOTO_BLUR_THRESHOLD` (bawaan 20, 0 = mati). Dependency baru: Pillow.
