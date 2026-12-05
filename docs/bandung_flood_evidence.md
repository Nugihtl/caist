# Audit bukti banjir Bandung Raya

Audit 5 Desember 2026 mencocokkan observasi penakar hujan dan katalog banjir dengan geometri Stage 4. Skrip audit membaca workbook dan hasil V5 tanpa mengubah dataset, SQLite, atau partisi tes Stage 6.

## Hasil

| Pemeriksaan | Hasil |
| --- | --- |
| Matriks hujan harian Jawa Barat, 2020–2025 | 2.192 tanggal sumber |
| Stasiun yang jatuh tepat di satu poligon Bandung Raya dan bisa dipasangkan dengan kolom hujan | 44 stasiun di 27 kecamatan |
| Observasi penakar hujan yang tersedia | 93.822 stasiun-hari dan 57.118 kecamatan-hari |
| Baris katalog banjir dengan koordinat di cakupan | 648 |
| Nama kecamatan cocok dengan poligon koordinat | 605 baris dan 427 kecamatan-hari unik |
| Nama kecamatan berbeda atau kosong | 43 baris |
| Baris cocok dengan waktu selain 00.00 | 0 |
| Hari bebas banjir yang terverifikasi di katalog kejadian | 0 |

Matriks hujan dan metadata berasal dari [dataset Saputra dkk. versi 3](https://doi.org/10.17632/d7j3s64vvr.3). Katalog kejadian berasal dari [versi 4](https://doi.org/10.17632/d7j3s64vvr.4). Keduanya berlisensi CC BY 4.0. Pencocokan stasiun memerlukan nama unik di metadata dan matriks serta satu poligon yang memuat titik. Audit mengabaikan sel kosong, nilai negatif, dan penanda 8888/9999. Tanggal katalog pada pukul 00.00 belum menetapkan waktu mulai banjir.

## Pembandingan prakiraan hujan

Data stasiun tersedia untuk 41 dari 156 kecamatan-hari pada pembandingan MIR V5. Lampiran dataset menyatakan jendela penakaran 07.00–07.00 WIB. Kolom tanggal matriks belum mendokumentasikan secara eksplisit apakah tanggal menandai awal atau akhir jendela untuk seluruh jaringan stasiun. Skrip menghitung kedua interpretasi tanpa memilih salah satunya berdasarkan skor. Nilai pembanding adalah rata-rata sederhana penakar yang tersedia di kecamatan, dengan dukungan spasial yang berbeda dari prakiraan area.

| Lead | MAE jika tanggal menandai awal | MAE jika tanggal menandai akhir |
| --- | ---: | ---: |
| 0–24 jam | 15,34 mm | 22,51 mm |
| 24–48 jam | 14,60 mm | 24,11 mm |
| 48–72 jam | 17,66 mm | 25,57 mm |

Masing-masing kolom memakai 41 pasangan per lead. Sampel V5 diperkaya hari banjir dan basah. Hasil ini menunjukkan sensitivitas terhadap penanggalan serta keterbatasan cakupan stasiun. Metode penakaran Hellman BMKG sendiri mencatat tanggal akhir pengamatan, sebagaimana dijelaskan pada [pedoman BMKG](https://jdih.bmkg.go.id/storage/common/dokumen/perbanno.4tahun2016.pdf#page=131).

## Snapshot prakiraan 5 Desember 2026

- Audit ADM4 `admin_20261205T075514315852Z_c0d3bf69dd` mencocokkan 611 desa dan kelurahan dengan 80 kecamatan. Perbandingan sumber 2022 dan 2025 menemukan tujuh perubahan nama dengan kode tetap.
- Arsip BMKG `weather_20261205T075611278561Z_57f63f839d` memvalidasi ulang 611 respons dari siklus pengambilan yang sama setelah nama Cisaranten Bina Harapan ditranskripsikan dari dua baris sel PDF. Tersedia 11.650 catatan prakiraan dan setiap kecamatan tercakup. Parameter `tp` belum dipakai sebagai curah hujan karena definisi dan satuannya belum terverifikasi.
- Arsip ECMWF `snapshot_20261205T074009583032Z_2dac47b10fe5` memuat 72 interval hujan penuh untuk semua 80 kecamatan. Tab Monitoring menampilkan tiga periode 24 jam sejak awal interval pertama yang seluruhnya berada setelah waktu pengambilan.
- Arsip peringatan cuaca `nowcast_20261205T075252127112Z_5ea8731e6c` berhasil membaca 24 dokumen CAP. Sebelas tautan RSS mengembalikan HTTP 404, sehingga hasilnya belum cukup untuk menyatakan seluruh peringatan saat itu telah tercakup.

## Menjalankan ulang audit

Gunakan `01_Data-Ch-Jabar-2020-2025.xlsx` dan `02_West_Java_Rainfall_Station_Metadata_Lengkap.xlsx` dari versi 3, serta `Flood_report_Raw_2020-2025.xlsx` dari versi 4. Argumen `--verification` menunjuk `forecast_verification.csv` dalam hasil evaluasi V5 `evaluation_20261203T020039020554Z_3c714f55ba29`. Output JSON memuat SHA-256 keempat input.

```powershell
.\.venv\Scripts\python.exe -B scripts/audit_bandung_flood_evidence.py `
  --rainfall '<workbook-hujan>' --stations '<workbook-stasiun>' `
  --events '<workbook-kejadian>' --verification '<tabel-verifikasi-V5>'
```

## Kesiapan model dan monitoring

Model banjir 72 jam masih memerlukan bukti kejadian dengan waktu mulai yang dapat diperiksa, periode bebas banjir yang terverifikasi, dan evaluasi kronologis dengan bukti kapan fitur tersedia saat prediksi diterbitkan. Regulasi waktu pengamatan dan tanggal katalog saja belum memenuhi persyaratan tersebut. Pemantauan langsung tinggi muka air dan debit masih memerlukan feed BBWS yang dapat diintegrasikan. [Portal monitoring BBWS Citarum](https://sih3.wscitarum.id/monitoring)
