## Batas spesifikasi, isian terhitung, isian khusus petugas (fitur umum Fase 1)

- Isian angka bisa punya batas spesifikasi (`spec_low`/`spec_high`, atau per pilihan lewat `spec_by`): nilai di luar batas tetap dicatat, bot memberi catatan, dan laporan masuk antrean tinjauan.
- Isian angka bisa dihitung dari isian sebelumnya (`formula`, mis. `berat * 0.1`); tidak ditanyakan bot dan dihitung ulang saat jawaban atau koreksi berubah.
- Isian bisa ditandai `human_only`: tidak ditanyakan bot dan tidak diisi AI; laporan tidak bisa diverifikasi (`409 human_fields_missing`) sebelum petugas mengisinya lewat koreksi.
- Detail laporan menandai tiap isian: `out_of_spec`, `spec`, `computed`, `human_only`.
- Menu "Ubah jawaban" di chat hanya menampilkan isian yang memang ditanyakan.
