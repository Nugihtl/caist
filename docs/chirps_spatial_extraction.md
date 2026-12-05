# Ekstraksi spasial CHIRPS DAILY_RNL — kandidat retrospektif CAIST

Modul [`src/data/chirps_extraction.py`](../src/data/chirps_extraction.py) menghasilkan panel hujan **terpisah dari Stage 4**, tanpa label. Sumbernya adalah 12 ekspor `data/caist_chirps_v3_daily_rnl_YYYY.tif` (2015–2026), koleksi `UCSB-CHC/CHIRPS/V3/DAILY_RNL`, band `precipitation`, dalam mm/hari. Identitas koleksi mengikuti spesifikasi ekspor; deskripsi tanggal dan band diperiksa langsung di TIFF. Tanggal unduh dan riwayat rilis/revisi tidak direka.

## Kontrak dan metode

- **Identitas wilayah:** `kecamatan_id` adalah `district_code` RBI dalam bentuk string, bukan nama atau ID baru. `kecamatan_name` dan `kabupaten_kota` menyalin `district_name` dan `parent_name` persis dari batas Stage 4, termasuk ejaan `Bandung` dan `Bandung Barat` untuk kabupaten. Batas dan CSV statis harus sepakat pada kode, nama, dan induk secara satu-ke-satu. CSV harian Stage 4 hanya dibaca pada `district_code` dan `date` untuk mencocokkan seluruh kunci; label, hujan Stage 4, dan kolom lainnya tidak dimasukkan ke kandidat.
- **Validasi raster:** tiap tahun wajib memiliki jumlah dan urutan band `YYYYMMDD_precipitation` yang tepat, termasuk tahun kabisat dan seri 2026 yang berhenti pada 31 Oktober. Dimensi dan affine harus konsisten, dalam EPSG:4326 dengan resolusi sekitar 0,05°. Nilai negatif yang tidak termask ditolak di seluruh grid; mask raster/NoData serta nilai nonfinit dikeluarkan dari agregasi. Tidak ada imputasi.
- **Kandidat berbobot luas:** poligon sel dibangun dari empat sudut affine, bukan dari titik pusat. Sisi poligon sel dan batas geografis disegmenkan hingga paling panjang 0,001° sebelum diproyeksikan ke **EPSG:32748** untuk mengikuti kelengkungan proyeksi. Bobot adalah luas irisan geometri hasil proyeksi yang benar-benar positif; nilai harian adalah `Σ(hujan × luas irisan valid) / Σ(luas irisan valid)`. Contoh: 10 dan 20 mm/hari dengan irisan 1 dan 3 km² memberi **17,5 mm/hari**.
- **Diagnostik `all_touched`:** rerata aritmetika nilai valid dari mask `rasterio` dengan `all_touched=True` pada grid sumber, tanpa bobot luas. Contoh yang sama memberi **15 mm/hari**. Konsep pemilihan piksel mengikuti Stage 4; nilai diagnostik tidak diklaim identik dengan Stage 4 karena raster masukan berbeda. Diagnostik tidak mengganti kandidat utama maupun hujan Stage 4.
- **Cakupan:** `coverage_fraction` membagi luas irisan yang valid pada hari itu dengan **luas penuh** kecamatan. `raster_overlap_fraction` membagi luas irisan total grid dengan penyebut yang sama. `intersecting_pixel_count` dan `valid_pixel_count` menghitung sel dengan **luas irisan positif**, bukan sel yang hanya menyentuh tepi pada diagnostik. Penyebut nol menghasilkan nilai hujan kosong, bukan nol. Cakupan parsial dipertahankan; toleransi `1e-9` pada fraksi hanya untuk pembulatan numerik saat audit, bukan ambang seleksi observasi. Luas dan jumlah piksel hanya metadata QA.

## Menjalankan

Dari root proyek dengan `.venv` Python 3.12.5, tanpa dependensi baru:

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_chirps_extraction.py
.\.venv\Scripts\python.exe -B -m src.data.chirps_extraction --preflight
.\.venv\Scripts\python.exe -B -m src.data.chirps_extraction --run
```

`--preflight` membaca seluruh masukan tanpa menulis keluaran. `--run` memvalidasi ulang, memeriksa produk Kartesius kecamatan × tanggal, dan memublikasikan tiga file ke direktori baru. Bila `data/processed/chirps/` sudah ada, `--run` berhenti tanpa menimpa. Saat membaca CSV di aplikasi lain, tetapkan tipe `kecamatan_id` sebagai teks.

| Keluaran | Isi |
|---|---|
| [`chirps_kecamatan_harian_candidate.csv`](../data/processed/chirps/chirps_kecamatan_harian_candidate.csv) | Hujan kedua metode dan QA per kecamatan–tanggal, berurutan menurut kode dan tanggal. |
| [`chirps_spatial_coverage_audit.csv`](../data/processed/chirps/chirps_spatial_coverage_audit.csv) | Luas dan fraksi cakupan, statistik piksel valid, serta jumlah tanggal dengan cakupan tidak penuh atau hujan kosong untuk setiap kecamatan. |
| [`chirps_processing_metadata.json`](../data/processed/chirps/chirps_processing_metadata.json) | SHA-256 input dan batas, spesifikasi grid/CRS, timestamp proses UTC, metode, versi perangkat lunak, dan statistik ringkas. |

## Hasil eksekusi lokal di `JAKOY`

- **19 tes sintetis lulus.** Suite penuh dengan `QT_QPA_PLATFORM=offscreen`: **135 lulus, 2 skip** karena SQLite lokal tidak tersedia untuk dua tes integrasi UI.
- Preflight dan ekstraksi aktual lulus pada **12 TIFF**, grid **29 × 29**, dan **80 kecamatan × 4.322 tanggal** (`2015-01-01`–`2026-10-31`). Pembacaan ulang CSV menemukan **345.760 baris**, **0 kunci duplikat**, dan kecocokan tepat seluruh kunci dengan panel Stage 4.
- Cakupan raster dan cakupan valid harian **100% dalam toleransi numerik pada semua 80 kecamatan**. Tidak ada hujan kosong pada kedua metode dan tidak ada hari dengan cakupan parsial. Sel valid per kecamatan: **1–18**; **7 kecamatan** hanya ditopang satu sel.

  | Wilayah | Kecamatan | Kecamatan bercakupan penuh | Tanggal hujan kosong (kedua metode) |
  |---|---:|---:|---:|
  | Kabupaten Bandung | 31 | 31 | 0 |
  | Kabupaten Bandung Barat | 16 | 16 | 0 |
  | Kota Bandung | 30 | 30 | 0 |
  | Kota Cimahi | 3 | 3 | 0 |

- Pada 345.760 pasangan, rerata **berbobot − `all_touched`** adalah **−0,015 mm/hari** dan rerata selisih absolut **0,231 mm/hari** (persentil ke-95 **0,960 mm/hari**). Selisih absolut terbesar **9,471 mm/hari** muncul di **Coblong (`32.73.02`), 4 Agustus 2025**: **45,074** berbobot vs **35,603** tanpa bobot. Rerata selisih yang kecil tidak membuat kedua metode saling menggantikan pada setiap tanggal.
- Sidik jari gabungan dari 10 keluaran Stage 4 yang tercantum di manifest dan 12 TIFF sama sebelum dan sesudah pekerjaan. Tidak ada database SQLite yang dibuat atau diubah; kode Stage 4 serta target, split, kontrak fitur, dan model Stage 6 tidak diubah.

## Kelayakan ilmiah

**GO untuk inventaris dan analisis deskriptif retrospektif; NO-GO untuk integrasi ML/H+1.** Bobot luas memperbaiki cara merata-ratakan sel CHIRPS, bukan resolusi sumber (sekitar 5,6 km), validasi terhadap penakar hujan, atau kesetaraan batas historis. DAILY_RNL adalah reanalisis retrospektif, bukan pemantauan real-time dan bukan prakiraan. Tanggal band tidak membuktikan keselarasan interval hari WIB atau ketersediaan nilai dan versinya pada cutoff **00.00 WIB**. Selain itu, ambang hujan ikut menentukan pseudo-absence Stage 4; hubungan dengan label proksi tetap ada meskipun metode agregasi berubah. Status Phase 4 tidak berubah: tidak ada aktivasi CHIRPS, akses label locked-test, atau pelatihan dan evaluasi model.
