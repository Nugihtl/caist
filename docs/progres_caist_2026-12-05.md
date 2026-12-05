# Progres pengerjaan CAIST — 5 Desember 2026

Pekerjaan terbaru terutama mencakup **P0 — pengambilan dan validasi data**, disertai integrasi arsip prakiraan ke halaman Monitoring. Kami juga memulai **P1 — audit label dan hidrologi** dengan memeriksa kejadian banjir dan data penakar hujan. Pekerjaan ini mendukung persiapan model banjir di Stage 6.

## P0 — Data dan Monitoring

| Pekerjaan | Hasil |
| --- | --- |
| Validasi wilayah BMKG | Mencocokkan kode 611 desa dan kelurahan dengan 80 kecamatan di Bandung Raya. |
| Arsip prakiraan BMKG | Mengarsipkan 11.650 catatan dari 611 desa dan kelurahan. Tab Monitoring menampilkan suhu, kelembapan, angin, waktu berlaku, dan cakupan desa per kecamatan. |
| Arsip prakiraan hujan ECMWF | Memverifikasi 72 interval hujan satu jam untuk seluruh 80 kecamatan. Tab Monitoring menampilkan total hujan dalam tiga periode berturut-turut, masing-masing 24 jam. |
| Halaman Monitoring | Menambahkan dua tab prakiraan dan tautan ke portal BBWS Citarum dari tab Pengamatan stasiun. Kedua tab prakiraan membaca arsip lokal saat dibuka atau saat pengguna memilih **Muat ulang**. |

Pengarsipan berkala dan pembacaan langsung tinggi muka air serta debit masih menjadi pekerjaan lanjutan. Integrasi pengamatan stasiun memerlukan feed BBWS yang bisa diakses aplikasi. [Panduan arsip prakiraan](../README.md#arsip-prakiraan-di-monitoring)

## P1 — Audit label banjir

- Data penakar hujan yang bisa dipasangkan dengan wilayah mencakup **44 stasiun di 27 kecamatan**.
- **605 laporan** cocok antara nama kecamatan dan poligon koordinat, menghasilkan **427 pasangan kecamatan–tanggal unik**.
- Katalog belum memverifikasi jam mulai banjir maupun periode bebas banjir. Hari tanpa laporan tetap berstatus belum diketahui jika tidak ada bukti pendukung. [Hasil audit Bandung Raya](bandung_flood_evidence.md)

## Posisi dalam tahapan proyek

| Tahap | Status |
| --- | --- |
| Stage 1–5 | Inisialisasi, antarmuka desktop, integrasi peta, pengolahan data, dan SQLite sudah diimplementasikan. |
| Stage 6A–6B Fase 3.5 | Kandidat label H+1, pembagian data kronologis, dan evaluasi ketidakpastian model pembanding kalender sudah dikerjakan sebelum pembaruan ini. [Laporan Stage 6B Fase 3.5](stage6b_calendar_uncertainty.md) |
| Model banjir 72 jam | Pelatihan menunggu verifikasi waktu mulai kejadian dan periode bebas banjir. Prakiraan hujan ECMWF tersedia sebagai salah satu sumber data untuk tahap ini. |
| Stage 7–10 | Status selesai belum terverifikasi. |

## Milestone berikutnya

1. Verifikasi lokasi dan waktu mulai banjir serta periode bebas banjir di wilayah studi.
2. Dokumentasikan kapan data prakiraan dan pengamatan tersedia, lalu definisikan target banjir 72 jam dan aturan labelnya.
3. Setelah data mencukupi, evaluasi model terhadap baseline dengan pemisahan berdasarkan waktu dan wilayah. Periksa kalibrasi sebelum menampilkan probabilitas di aplikasi.

Pembaruan kode, dokumentasi, tes, dan arsip Monitoring sudah masuk ke `main`. SQLite dan arsip pengambilan perantara disimpan lokal. Pemeriksaan aplikasi berhasil dan **220 tes lulus** sebelum push. [Commit `84fdb3d`](https://github.com/Nugihtl/caist/commit/84fdb3d23a491e3b8c209f2f504774ba4a014d8c)
