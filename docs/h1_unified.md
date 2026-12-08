# Model banjir H+1 gabungan

**Dashboard** mewarnai wilayah berdasarkan kelas indeks banjir H+1. Kartu di bawah pencarian menghitung wilayah dalam kelas sangat tinggi dan rendah. Klik wilayah untuk melihat skor serta masukan yang tersedia pada tanggal target. **Prediksi H+1** mengurutkan skor dalam bentuk daftar.

## Ambang indeks tetap

Kelas memakai skor gabungan sebelum diurutkan. Batasnya berasal dari kuartil skor **81 pasangan kelurahan/desa dan tanggal dengan laporan banjir** pada 27 tanggal tahun 2024–2025. Ambang berlaku sama untuk setiap tanggal dan wilayah. Angka di tabel dibulatkan untuk dibaca.

| Skor indeks | Kelas |
| --- | --- |
| Di bawah 1,12982 | Rendah |
| Mulai 1,12982 hingga di bawah 2,12356 | Sedang |
| Mulai 2,12356 hingga di bawah 3,28188 | Tinggi |
| Mulai 3,28188 | Sangat tinggi |

Pada 10 tanggal uji 2026 yang telah dipakai untuk studi peringkat, 6 laporan masuk kelas rendah, 5 sedang, 4 tinggi, dan 7 sangat tinggi. Jumlah seluruh wilayah dengan kelas sangat tinggi berubah dari 1 hingga 7 per tanggal uji. Pemilihan batas memakai periode 2024–2025. Kasus di luar laporan dipertahankan sebagai belum diketahui. Penilaian probabilitas banjir atau alarm keliru memerlukan periode pengamatan bebas banjir yang terverifikasi.

[Ambang dan hasil per tanggal](../experiments/h1_unified/score_bands.json) · [Panduan verifikasi WMO](https://public.wmo.int/resources/meteoworld/meteoworld-june-2025/guidelines-streamflow-forecast-verification)

Untuk mereproduksi ambang dan hasil uji dengan keluaran terpisah, jalankan perintah berikut.

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.build_h1_score_bands --output "$env:TEMP\caist-score-bands-rebuild.json"
```

## Masukan dan perhitungan

1. Bobot awal memakai jumlah hari banjir terlapor BNPB sampai akhir 2023, ditambah satu. Laporan dicocokkan berdasarkan nama dan kode wilayah. Wilayah yang belum memiliki laporan cocok berstatus belum diketahui dari arsip.
2. Elevasi DEMNAS persentil ke-10 dan proporsi lahan terbangun ESA WorldCover dihitung dari poligon BIG untuk 611 desa dan kelurahan. Koefisien kedua fitur dipelajari pada 27 tanggal laporan 2024–2025.
3. Prakiraan ECMWF dijumlahkan dari pukul 00.00 sampai 24.00 WIB pada hari berikutnya, dengan pembobotan luas sel untuk setiap poligon. Peta hanya memberi peringkat jika 24 interval yang mendukung wilayah itu lengkap.
4. Tinggi muka air dan debit FFWS diambil dari pos yang dipasangkan ke poligon desa pada pukul 07.00 WIB sehari sebelum tanggal target. Kedua pembacaan dipusatkan terhadap riwayat masing-masing pos. Penyesuaian sungai dihitung jika kedua angka pada pos dan waktu yang sama tersedia.

Pada skala log, model menjumlahkan log bobot riwayat, dua term karakteristik wilayah, penyesuaian hujan, dan penyesuaian sungai. Acuan hujan diambil dari median prakiraan harian positif pada data latih. Term hujan adalah log(1 + hujan prakiraan / acuan). Tinggi muka air dan log(1 + debit) dinormalisasi per pos. Masing-masing memberi penyesuaian halus berdasarkan posisi relatif terhadap pengamatan latih. Bersama-sama, kedua term sungai mengalikan skor dengan faktor antara 0,5 dan 2. Penyesuaian bernilai netral ketika pembacaan belum tersedia. Bobot dinamis mengikuti rumus indeks yang ditetapkan untuk eksperimen. Rangkaian hujan dan sungai di Dashboard dapat berubah saat arsip untuk target baru tersedia.

BMKG memberikan prakiraan cuaca untuk popup, Monitoring, dan ringkasan Bandung Raya. Ringkasan mengambil prakiraan terdekat pukul 12.00 WIB untuk setiap kelurahan atau desa pada tanggal target. Kartu menampilkan rentang jam yang dipakai jika jadwalnya berbeda antarwilayah. Garis OpenStreetMap membantu melihat lokasi sungai. CHIRPS menyediakan konteks hujan historis. Batas BIG dipakai untuk mengaitkan data wilayah dan posisi pos.

## Cakupan dan temuan

- Hasil dapat dihitung untuk **611** wilayah ketika arsip ECMWF lengkap. Pengukuran sungai dapat ditambahkan untuk **16** wilayah berpos. Popup dan daftar menandai keterbatasan pembacaan untuk wilayah lain.
- Pasangan pengamatan sungai dapat dibaca pada **26 dari 37** tanggal studi. Harinya ditentukan dari rencana uji regional dan mencakup tanggal dengan laporan di luar lokasi pos.
- Evaluasi mengulang **10 tanggal 2026** dengan **22 pasangan desa–tanggal terlapor**. Persentil peringkat naik dari **85,86** dengan riwayat saja menjadi **89,53** dengan indeks gabungan. Fraksi terlapor di 10 besar tetap **46,53%**. Nilai ini menunjukkan posisi laporan dalam peringkat percobaan. Uji belum mengukur ketepatan alarm pada hari yang status banjirnya belum diketahui.

Arsip ECMWF diperbarui oleh kolektor yang juga dipakai Monitoring. CAIST membaca arsip itu dan mencoba mengambil pembacaan FFWS untuk tanggal acuan melalui jalur prediksi. Tombol **Muat ulang data** membaca kembali arsip dan bisa mencoba lagi jika pembacaan pos belum lengkap. [Parameter dan hasil evaluasi](../experiments/h1_unified/model.json) · [Panduan arsip](monitoring_data_refresh.md)
