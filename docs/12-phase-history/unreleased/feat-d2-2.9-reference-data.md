## Kelola data rujukan dan impor CSV (Langkah 2.9)

- `POST /reference-data`, `PATCH`/`DELETE /reference-data/{id}`: komoditas, kelompok tani, dan satuan milik workspace (Editor Struktur ke atas). Data platform dan wilayah hanya-baca.
- `POST /reference-data/import`: impor CSV (teks dalam JSON), semua atau tidak sama sekali, dengan galat per baris.
- `GET /reference-data/summary`: jumlah per jenis.
- Satuan dan aliasnya (platform dan milik workspace) kini dipakai mesin percakapan, misalnya "3 bt" untuk isian bersatuan Bata.
