# CAIST

CAIST adalah aplikasi desktop untuk pemantauan hidrometeorologi dan pemeringkatan indeks banjir esok hari (H+1) di Bandung Raya. Cakupannya meliputi Kota Bandung, Kabupaten Bandung, Kabupaten Bandung Barat, dan Kota Cimahi. Dashboard memakai **611 desa dan kelurahan**. Panel historis untuk audit data dan eksperimen memakai **80 kecamatan**.

- [Menjalankan aplikasi](#menjalankan-aplikasi)
- [Halaman dan sumber data](#halaman-dan-sumber-data)
- [Pembaruan data](#pembaruan-data)
- [Indeks banjir H+1](#indeks-banjir-h1)
- [Panel historis kecamatan](#panel-historis-kecamatan)
- [Eksperimen dan reproduksi](#eksperimen-dan-reproduksi)

## Menjalankan aplikasi

Dari root repositori di Windows, siapkan Python 3.12.5 dan Git LFS. Perintah Git LFS di bawah mengambil panel harian yang diperlukan untuk inisialisasi SQLite dan audit kecamatan. Aset LFS lain dapat diambil sesuai kebutuhan eksperimen.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
git lfs pull --include="data/processed/fitur_harian_kecamatan.csv"
.\.venv\Scripts\python.exe -B run.py --check
.\.venv\Scripts\python.exe -B -m src.database
.\.venv\Scripts\python.exe -B run.py
```

Inisialisasi SQLite memasukkan keluaran Tahap 4 ke `data/caist.sqlite` dengan skema versi 2. Impor untuk versi data yang sama bersifat idempoten. Antarmuka membaca ringkasan SQLite dalam mode baca saja. Kode H+1 membaca parameter JSON dan arsip prakiraan. [Impor SQLite](src/database/ingest.py) · [Pembaca H+1](src/ml/h1_unified.py)

Untuk menjalankan tes, instal dependensi pengembangan dari lingkungan proyek.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -B -m pytest -q
```

| Lokasi | Isi |
| --- | --- |
| `run.py`, `app/`, `map/` | Aplikasi PySide6 dan peta Leaflet dalam Qt WebEngine. |
| `src/data/`, `src/gis/` | Pengambilan data, preprocessing, dan validasi geometri. |
| `src/database/`, `src/ml/` | SQLite, audit target, dan perhitungan indeks H+1. |
| `scripts/`, `tests/` | Kolektor, audit, dan pengujian. |
| `data/`, `experiments/` | Data sumber dan olahan, arsip prakiraan, parameter model, dan hasil evaluasi. |

[Aturan kerja repositori](AGENTS.md) · [Dependensi aplikasi](requirements.txt)

## Halaman dan sumber data

- **Dashboard** membuka peta desa, ringkasan cuaca BMKG, riwayat laporan BNPB, dan kelas indeks H+1. Cari nama desa atau kode ADM4 untuk membuka popup wilayah.
- **Monitoring** menampilkan pembacaan pos BBWS Citarum melalui SIH3, prakiraan cuaca BMKG, dan prakiraan hujan ECMWF dalam tiga periode 24 jam.
- **Prediksi H+1** menampilkan daftar wilayah dari skor tertinggi. **Evaluasi Model** menampilkan hasil uji historis yang tersimpan. **Sumber Data** menampilkan ketersediaan, cakupan, dan pemakaian sumber data, termasuk arsip prakiraan ECMWF dan BMKG.

| Sumber | Pemakaian di CAIST |
| --- | --- |
| BIG dan registri ADM4 Kemendagri | Poligon desa BIG edisi Juni 2026 dicocokkan dengan registri 611 kode. Analisis kecamatan memakai batas RBI tersendiri yang diolah dari GDB dengan metadata 2022. [Pembaca batas desa](src/gis/village_boundaries.py) · [Laporan batas kecamatan](data/processed/laporan_stage3_stage4.md) |
| BNPB | Laporan olahan per kecamatan dan tanggal. Nama desa dipakai jika cocok secara unik dalam kecamatannya. [Tabel kejadian](data/processed/kejadian_banjir_kecamatan_harian.csv) · [Pencocokan desa](src/data/village_reports.py) |
| ECMWF IFS melalui Open-Meteo | Hujan per jam pada grid O1280 untuk indeks H+1 dan tab prakiraan hujan. [Kolektor ECMWF](src/data/ecmwf_grid_acquisition.py) |
| BMKG | Prakiraan cuaca per desa untuk suhu, kelembapan, angin, dan kondisi cuaca. [Pembaca arsip BMKG](src/data/bmkg/ui_reader.py) |
| BBWS Citarum | SIH3 menyediakan pembacaan pos untuk Monitoring. FFWS menyediakan pasangan tinggi muka air dan debit untuk desa berpos di indeks H+1. [SIH3](src/data/bbws_monitoring.py) · [FFWS](src/data/h1_village_ffws.py) |
| BIG DEMNAS dan ESA WorldCover 2021 | Persentil ke-10 elevasi dan proporsi piksel lahan terbangun pada poligon desa. [Ekstraksi fitur desa](src/data/h1_village_land.py) |
| CHIRPS, SRTM, WorldCover, dan OpenStreetMap | Hujan historis, elevasi dan kemiringan, tutupan lahan, serta statistik sungai untuk panel kecamatan. OpenStreetMap juga memasok peta dasar daring. [Preprocessing kecamatan](src/data/spatial_preprocessing.py) · [Penyajian peta](src/gis/map_data.py) |

## Pembaruan data

Dashboard menghitung ulang H+1 dari arsip saat halaman dibuka dan setiap lima menit selama terlihat. **Muat ulang data** di Dashboard, Prediksi H+1, atau Sumber Data mengambil prakiraan ECMWF terbaru, memeriksa pasangan FFWS setelah pukul 07.00 WIB, lalu membaca arsip yang valid untuk menampilkan hasil. Tab prakiraan Monitoring membaca arsip lokal. Untuk pembacaan langsung SIH3, buka **Monitoring → Pengamatan stasiun → Ambil data stasiun**. Tabel menampilkan waktu WIB, curah hujan, tinggi muka air, dan debit sesuai ketersediaan tiap pos. [Alur Dashboard](app/pages/dashboard_page.py) · [Alur Monitoring](app/pages/monitoring_page.py)

### Kolektor ECMWF

Perintah berikut meminta 74 titik waktu agar tersedia hingga 72 interval hujan penuh setelah pengambilan. Kolektor memvalidasi respons sebelum mengarsipkannya untuk aplikasi.

```powershell
.\.venv\Scripts\python.exe -B scripts/acquire_ecmwf_grid.py --live --forecast-hours 74 --archive
```

Jika pengambilan berhasil dan publikasi perlu diulang, gunakan `scripts/archive_ecmwf_forecasts.py ingest-v3 '<ID-snapshot>'` dengan interpreter proyek. Arsip menyimpan waktu pengambilan, waktu valid, waktu inisialisasi bila tersedia, dan SHA-256. Waktu pengambilan arsip historis hanya membuktikan ketersediaan pada saat data tersebut diambil. [Pembentuk arsip ECMWF](src/data/ecmwf_forecast_archive.py)

### Kolektor BMKG

Gunakan ID audit ADM4 terverifikasi dan ID uji koneksi yang lulus. Perintah pertama di bawah menghasilkan ID uji. Untuk melanjutkan pengambilan yang terputus, jalankan `scripts/collect_bmkg.py --collect-weather --run-id '<ID-run>'` dengan interpreter proyek.

```powershell
.\.venv\Scripts\python.exe -B scripts/collect_bmkg.py --smoke-test --admin-id '<ID-audit>'
.\.venv\Scripts\python.exe -B scripts/collect_bmkg.py --collect-weather --admin-id '<ID-audit>' --smoke-id '<ID-uji>'
```

### Jadwal Windows

Konfigurasi yang digunakan di komputer proyek menjalankan ECMWF pada **08.00 dan 20.00 WIB** serta BMKG pada **08.15 dan 20.15 WIB**. Pada konfigurasi ini, komputer perlu aktif dan pengguna perlu masuk ke Windows. Tugas dikonfigurasi per komputer. Keduanya memakai `scripts/refresh_forecasts.ps1`, yang membatasi satu proses per sumber dan mencatat status di `logs/forecasts/`. Opsi `-Plan` menampilkan perintah kolektor yang akan dipakai.

```powershell
.\scripts\refresh_forecasts.ps1 -Provider ECMWF -Plan
.\scripts\refresh_forecasts.ps1 -Provider BMKG -AdminId '<ID-audit>' -SmokeId '<ID-uji>' -Plan
Get-ScheduledTask -TaskName 'CAIST Forecast *' | Get-ScheduledTaskInfo
```

[Runner pembaruan prakiraan](scripts/refresh_forecasts.ps1)

## Indeks banjir H+1

Target H+1 adalah **hari kalender besok, pukul 00.00–24.00 WIB**. Kode menggunakan arsip ECMWF yang diperoleh dalam 24 jam terakhir. Hujan per desa adalah jumlah hujan 24 jam tiap sel, dibobot berdasarkan luas irisan sel dengan poligon desa. Suatu desa memperoleh skor jika semua sel pendukung memiliki 24 interval lengkap. Jika hanya tersedia arsip parsial, Dashboard memberi skor pada desa yang memenuhi syarat. [Pemilihan arsip dan agregasi hujan](src/data/ecmwf_rainfall_reader.py)

```mermaid
flowchart LR
    A["Dashboard dibuka"] --> B["Tentukan tanggal esok dalam WIB"]
    B --> C["Hitung hujan desa dari arsip ECMWF"]
    C --> D["Gabungkan fitur dan hitung skor"]
    E["Riwayat BNPB dan fitur wilayah"] --> D
    F["Pembacaan FFWS jika tersedia"] --> D
    D --> G["Warna pada peta"]
    D --> H["Daftar peringkat"]
```

Skor dalam model tersimpan mengikuti rumus berikut. Koefisien di sini dibulatkan untuk dibaca.

```text
skor = ln(1 + jumlah_hari_terlapor)
     + 0,137503 × z_elevasi + 0,085519 × z_lahan_terbangun
     + ln(1 + hujan_esok_mm / 10,644500)
     + 0,346574 × (tanh(z_tinggi_muka_air) + tanh(z_log_debit))
```

- Riwayat menghitung hari terlapor per desa dari **2015–2023**. Elevasi dan lahan terbangun distandardisasi antarwilayah. Koefisien kedua fitur tersebut dipelajari dari **81 pasangan desa–tanggal pada 27 tanggal** tahun 2024–2025.
- Acuan hujan **10,644500 mm** adalah median total prakiraan positif pada data latih. Bobot hujan dan sungai mengikuti rumus indeks.
- Untuk **16 wilayah berpos**, penyesuaian FFWS memakai pembacaan tinggi muka air dan debit dari pos yang sama tepat **07.00 WIB sehari sebelum target**. Normalisasi memakai riwayat setiap pos dan menerapkan `ln(1 + debit)` sebelum menghitung nilai baku debit. Kontribusi sungai nol saat pasangan pembacaan belum tersedia. Setelah pukul 07.00, Dashboard dapat mengambil atau mencoba ulang data pos untuk target aktif.

[Rumus dan parameter](src/ml/h1_unified.py) · [Pembentukan model](src/ml/train_h1_unified.py)

Peta mengelompokkan skor memakai tiga ambang tetap, yaitu kuartil dari 81 skor lokasi terlapor pada periode latih. Ambang sekitar **1,12982**, **2,12356**, dan **3,28188** membentuk empat kelas **Rendah**, **Sedang**, **Tinggi**, dan **Sangat tinggi**. Daftar Prediksi H+1 memakai urutan skor untuk tanggal yang sama. [Ambang dan hasil per tanggal](experiments/h1_unified/score_bands.json)

### Evaluasi historis

Uji mengulang **10 tanggal pada 2026** dengan **22 pasangan desa–tanggal terlapor** dalam sembilan kelompok kejadian. Setiap tanggal membandingkan 611 wilayah. Metrik dirata-ratakan per tanggal dan kelompok kejadian, dengan kredit pecahan untuk peringkat seri di batas 10 besar.

| Metode | Persentil peringkat rata-rata ↑ | Masuk 10 besar ↑ |
| --- | ---: | ---: |
| Riwayat BNPB | 85,86 | 46,53% |
| Indeks gabungan H+1 | 89,53 | 46,53% |

Sampel mengukur posisi laporan dalam peringkat. Penilaian probabilitas banjir dan alarm keliru memerlukan verifikasi kejadian serta periode bebas banjir. Pencocokan label juga perlu ditelaah. Pada 18 Januari 2026, CSV olahan memuat Kelurahan Cimahi meski teks lokasi sumber menyebut Kecamatan Cimahi Selatan, Kelurahan Leuwigajah, dan Kelurahan Cibeber. [Model dan metrik tersimpan](experiments/h1_unified/model.json) · [Daftar uji](experiments/h1_village_validation/2026/design/reports.json) · [Baris CSV untuk Cimahi](data/processed/kejadian_banjir_kecamatan_harian.csv#L426)

## Panel historis kecamatan

Tahap 4 membentuk **345.760 baris** untuk 80 kecamatan pada **1 Januari 2015–31 Oktober 2026**. Panel menggabungkan hujan harian CHIRPS, fitur spasial, dan kejadian BNPB yang berhasil ditempatkan. Proses penyusunan ulang dengan `src.data.spatial_preprocessing` memerlukan verifikasi GDB, raster, dan workbook sumber di `data/raw/` sebelum dijalankan. Sebagian sumber mentah berada di luar repositori. [Panel harian](data/processed/fitur_harian_kecamatan.csv) · [Manifest Tahap 4](data/processed/manifest_data_ingestion.json) · [Laporan validasi](data/processed/laporan_validasi_stage4.json)

| Label | Jumlah baris | Makna |
| --- | ---: | --- |
| `1` | 429 | Kejadian BNPB terlapor yang berhasil dipetakan. |
| `0` | 125.942 | *Pseudo-absence* kering. Hujan harian di bawah 5 mm, akumulasi tiga hari sampai tanggal tersebut di bawah 10 mm, dan jendela ±3 hari bebas dari laporan yang cocok di kecamatan atau laporan induk yang belum terpetakan. |
| `-1` | 219.389 | Status kejadian belum diketahui. |

Keluaran biner `dataset_latih_kecamatan.csv` dibuat dari 126.371 baris berlabel `0` dan `1`. Keluaran ini dapat dibangun dari panel lengkap dan disimpan lokal. Pelatihan dengan label proksi hanya mendukung kesimpulan tentang pemisahan laporan dan pembanding kering. [Aturan label](src/data/spatial_preprocessing.py) · [Audit pencocokan BNPB](data/processed/audit_bnpb_tidak_tercocok.csv)

### Target dan split Tahap 6A–6B

`flood_next_day` dibentuk dengan mencocokkan kecamatan pada tanggal kalender `t+1` di panel lengkap. Status `unknown_no_report`, `missing_target_date`, `end_of_series`, dan `boundary_change` tetap terpisah. Audit snapshot menghasilkan 429 positif, 125.942 *pseudo-absence*, 219.309 *unknown*, dan 80 akhir seri.

| Partisi | Tanggal target inklusif | Positif | Pseudo-absence | Unknown |
| --- | --- | ---: | ---: | ---: |
| Train | 2019-01-04 hingga 2022-12-28 | 248 | 37.408 | 78.744 |
| Validasi | 2023-01-04 hingga 2024-12-28 | 94 | 25.622 | 32.284 |
| Test terkunci | 2025-01-04 hingga 2026-10-27 | 85 | 19.432 | 33.443 |

Enam hari di antara partisi dikeluarkan agar jendela label ±3 hari terpisah. Audit memeriksa SHA-256 snapshot dan keanggotaan test. Dua fitur kalender tahunan yaitu `calendar_season_sin` dan `calendar_season_cos` tersedia secara default untuk cutoff 00.00 WIB. Fitur kondisional memerlukan bukti sumber, versi, waktu tersedia, serta batas atau interval observasi yang sesuai. Audit episode, ketersediaan fitur saat prediksi, ketidakseimbangan kelas, dan kalibrasi diperlukan sebelum model operasional. [Kontrak target](src/ml/target_engineering.py) · [Split](src/ml/evaluation_split.py) · [Kontrak fitur](src/ml/feature_contract.py)

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.target_engineering
.\.venv\Scripts\python.exe -B -m src.ml.evaluation_split
```

## Eksperimen dan reproduksi

### Pembanding kalender dan hujan CHIRPS

Pada 25.716 pasangan validasi label proksi, regresi logistik kalender menghasilkan *average precision* **0,04445**, dibandingkan **0,00366** untuk skor konstan. Brier masing-masing **0,003758** dan **0,003651**. Bootstrap berpasangan mendukung kenaikan AP pada sampel proksi, dengan interval selisih Brier yang mencakup nol. Hasil test tetap terkunci. [Baseline kalender](experiments/stage6b_phase3/validation_report.json) · [Analisis ketidakpastian](experiments/stage6b_phase35/validation_uncertainty.json)

Ekstraksi CHIRPS DAILY_RNL terpisah membandingkan pembobotan luas irisan dengan rerata piksel `all_touched` memakai 12 TIFF tahunan. Keduanya tercakup dalam 345.760 baris kandidat tanpa label. Pemakaian kandidat sebagai fitur memerlukan bukti interval, publikasi, dan revisi pada cutoff prediksi. [Metadata ekstraksi](data/processed/chirps/chirps_processing_metadata.json) · [Kandidat harian](data/processed/chirps/chirps_kecamatan_harian_candidate.csv)

Kedua modul kalender memerlukan branch `JAKOY`, Python 3.12.5, dan snapshot panel yang disetujui. Setelah audit target dan split, opsi `--preview` pada baseline kalender menghitung ulang hasil pembanding proksi. Pada modul ketidakpastian, opsi yang sama memakai parameter yang sudah tersimpan. Preflight CHIRPS dapat dijalankan untuk memeriksa masukan.

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.calendar_baseline --preview
.\.venv\Scripts\python.exe -B -m src.ml.calendar_uncertainty --preview
.\.venv\Scripts\python.exe -B -m src.data.chirps_extraction --preflight
```

### Arsip dan backtest hujan ECMWF

V3 membangun crosswalk grid O1280 ke 80 kecamatan dan memeriksa respons. V4 merekonstruksi snapshot dari respons mentah beserta hash, cakupan, dan waktu pengambilan. V5 membekukan rancangan sampel sebelum mengumpulkan run historis dan membandingkan total hujan dengan CHIRPS pada tiga lead 24 jam. MIR menjadi pembobotan utama dan Voronoi menjadi pembanding sensitivitas. Sampel V5 diperkaya hari banjir dan hari basah. [Protokol V5 yang dibaca skrip persiapan](docs/ecmwf_backtesting_v5.md) · [Verifikasi arsip](src/data/ecmwf_forecast_archive.py)

Audit penakar hujan 5 Desember 2026 menemukan **44 stasiun di 27 kecamatan** dan **427 kecamatan–hari unik** dari katalog kejadian yang cocok dengan geometri. Dari 156 kecamatan–hari V5, tersedia 41 pasangan penakar per lead. Galat hujan peka terhadap apakah tanggal sumber menandai awal atau akhir jendela 07.00–07.00 WIB. Audit memakai workbook hujan dan stasiun versi 3, katalog kejadian versi 4, dan tabel verifikasi V5. [Dataset hujan dan stasiun](https://doi.org/10.17632/d7j3s64vvr.3) · [Katalog kejadian](https://doi.org/10.17632/d7j3s64vvr.4) · [Skrip audit](scripts/audit_bandung_flood_evidence.py)

### Percobaan peringkat desa

Pilot mencakup **20 desa di Baleendah, Dayeuhkolot, dan Bojongsoang**. Riwayat BNPB memberi persentil **91,1** pada validasi dalam kecamatan. Uji regional berikutnya mencakup 611 wilayah dan 37 tanggal studi. Pada uji 2026, model dengan koefisien hujan yang dipelajari memberi bobot nol pada kedua fitur hujan. Percobaan topografi menghasilkan persentil **90,15**, sedangkan percobaan pada wilayah berpos belum menunjukkan kenaikan peringkat setelah menambahkan pembacaan sungai. Tanggal uji yang dipakai kembali dan cakupan pengamatan membatasi generalisasi hasil ini. [Pilot 20 desa](experiments/h1_village/report.json) · [Uji regional](experiments/h1_village_validation/2026/results/report.json) · [Uji fitur wilayah dan sungai](experiments/h1_village_conditions/combined_test_20261207T084543530124Z_df0d079918f8.json)

Arsip mentah untuk studi desa tertentu disimpan lokal. Jika arsip lengkap, perintah berikut mereproduksi ambang indeks dengan keluaran terpisah.

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.build_h1_score_bands --output "$env:TEMP\caist-score-bands-rebuild.json"
```

### Riset label banjir 72 jam

Evaluasi banjir 72 jam memerlukan bukti waktu onset dan cakupan bebas banjir selama seluruh jendela. Pilot publik memuat enam catatan di lima kecamatan dan belum mengidentifikasi interval bebas banjir terverifikasi. Audit membedakan onset, kejadian teramati tanpa onset yang memadai, dan cakupan bebas banjir. Waktu keputusan harus dapat ditelusuri ke arsip prakiraan. Split eksperimen memisahkan fase berdasarkan waktu, menahan kecamatan tertentu, dan memeriksa episode yang melintasi fase sebelum kalibrasi atau pengujian. [Bukti pilot](data/processed/flood_evidence/bnpb_public_pilot_2026-12-06.csv) · [Audit label](src/ml/flood_window_labels.py) · [Audit arsip saat keputusan](src/ml/flood_72h_evaluation_inputs.py) · [Rancangan eksperimen](src/ml/flood_72h_experiment.py)

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.flood_window_labels
.\.venv\Scripts\python.exe -B -m src.ml.flood_72h_evaluation_inputs
```

## Lisensi

Repositori belum mencantumkan lisensi proyek. Leaflet menyertakan lisensinya sendiri di [map/vendor/LICENSE](map/vendor/LICENSE).
