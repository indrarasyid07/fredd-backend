## Pesan suara tetap terbaca saat penyimpanan berkas mati

- Pesan suara ditranskripsi dari berkas yang sudah diunduh dan lolos pemeriksaan, walaupun penyimpanannya gagal. Pesan lalu memakai referensi berkas Telegram, sama seperti foto. Sebelumnya kegagalan penyimpanan membuat Voice Lab menjawab "Suaranya belum kedengaran jelas" untuk setiap pesan suara. Hal ini terjadi di server development ketika domain penyimpanan `storage.keselyoleren.com` berhenti resolve.
- Alasan sebenarnya disimpan di payload pesan (`media_error`) dan dicatat di diagnostik AI: `voice_download` (endpoint `api.telegram.org`, pesan Telegram), `media_storage` (host bucket atau `local disk`, kelas dan pesan error) untuk berkas jenis apa pun, termasuk foto, serta penolakan pesan suara (bukan berkas Ogg, terlalu besar).
- `media.store_bytes` (halaman kamera) tidak berubah: berkas yang gagal disimpan tetap ditolak.
