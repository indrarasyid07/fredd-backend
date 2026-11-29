## Template membawa isian awal

- `form_templates` mendapat kolom `fields` (isian awal, divalidasi sebagai `FormDefinition` saat seed) dan `chip_field` (isian pilihan yang opsinya diganti chip sektor); `field_count` kini dihitung dari isian.
- `GET /form-templates` mengembalikan `fields` dan `chip_field` per template.
- Seed `templates`: isian nyata untuk 25 template lama + 7 template baru (Kunjungan Kelompok Tani, Inseminasi Buatan, Distribusi Benih Ikan, Patroli Hutan, Progres Proyek Desa, Pemantauan Gizi & Stunting, Kas & Iuran Kelompok) — 32 template.
