## Impor struktur data dari Excel / CSV

- `POST /forms/import` (form_editor): `.xlsx`/`.csv` ≤ 2 MB (base64 di JSON) → isian awal; tidak menyimpan apa pun. Mengenali template Fluctuz (`Label, Tipe, Pertanyaan, Wajib, Satuan, Pilihan`) atau kolom rekap (jenis ditebak dari judul dan contoh nilai, Latitude+Longitude jadi Lokasi, peran kondisi/luas otomatis). Berkas tak terbaca → 422 `import_file_invalid`.
