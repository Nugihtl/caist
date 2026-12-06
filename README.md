# CAIST

Aplikasi desktop untuk tugas satu semester yang memadukan Monitoring cuaca dan eksperimen banjir terlapor H+1 di 80 kecamatan Bandung Raya. Cakupannya meliputi Kota Bandung, Kabupaten Bandung, Kabupaten Bandung Barat, dan Kota Cimahi.

## Fungsi utama

- **Dashboard:** peta indeks potensi banjir H+1, batas kecamatan, jaringan sungai, serta ringkasan BNPB dan CHIRPS.
- **Monitoring:** pengamatan stasiun BBWS Citarum serta arsip prakiraan cuaca BMKG dan prakiraan hujan ECMWF.
- **Prediksi H+1:** demo skor kalender historis untuk target banjir terlapor pada hari berikutnya, disertai metrik validasi pada halaman Evaluasi Model.

## Tech stack

| Komponen | Teknologi |
|---|---|
| Bahasa | Python |
| Desktop GUI | PySide6 |
| Embedded browser | Qt WebEngine |
| Peta interaktif | Leaflet.js |
| Data processing | Pandas, NumPy |
| Machine learning | Scikit-learn |
| Geospatial | GeoPandas, Shapely, Pyogrio, PyProj, Rasterio |
| HTTP | Requests |
| Visualization | Matplotlib |
| Database | SQLite |
| Testing | Pytest |

## Struktur proyek

```
caist/
├── .gitignore
├── README.md
├── requirements.txt
├── requirements-dev.txt
├── run.py
├── config/
│   ├── __init__.py
│   └── settings.py
├── app/
│   ├── __init__.py
│   ├── pages/
│   │   └── __init__.py
│   └── widgets/
│       └── __init__.py
├── map/
│   ├── index.html
│   ├── css/
│   └── js/
└── src/
    ├── __init__.py
    ├── database/
    │   └── __init__.py
    ├── data/
    │   └── __init__.py
    └── gis/
        └── __init__.py
```

## Instalasi

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pip install -r requirements-dev.txt
```

## Menjalankan aplikasi

```bash
python run.py
```

## Pengujian

```bash
pytest
```

## Sumber data yang direncanakan

- CHIRPS: curah hujan.
- BNPB: riwayat kejadian banjir.
- Batas administrasi: batas kecamatan.
- NASA SRTM: elevasi dan kemiringan.
- ESA WorldCover: tutupan lahan.
- OpenStreetMap: jaringan sungai.
- BBWS Citarum SIH3: pembacaan publik pos hujan dan pos duga air di halaman Monitoring.

## GIS Map Integration (Stage 3)

Dashboard menampilkan Leaflet dalam Qt WebEngine. Batas kecamatan berasal dari data lokal RBI Skala 1:25.000 BIG dalam `data/raw/boundaries/`; jaringan sungai berasal dari `data/raw/osm/jaringan_sungai_bandung_raya.geojson`. Data raw tidak diubah.

### Audit batas administrasi

- Dua Shapefile `RBI25K_ADMINISTRASI_AR.shp` di `kota_bandung/` dan `kota_cimahi/` berisi masing-masing 7 dan 6 poligon area administrasi. Field `WADMKC` kosong, sehingga keduanya berada pada level kabupaten/kota, bukan kecamatan. Shapefile dibaca dan diaudit, tetapi tidak dipakai untuk geometri kecamatan.
- GDB Kabupaten Bandung memiliki layer `ADMINISTRASI_AR_KECAMATAN` dengan 129 fitur; GDB Kabupaten Bandung Barat memiliki layer yang sama dengan 79 fitur. Layer tersebut sudah berisi poligon kecamatan/multipoligon dengan kode kecamatan `KDCPUM`, kode induk `KDPKAB`, nama kecamatan `WADMKC`, dan nama induk `WADMKK`.
- GDB pertama mencakup 31 Kabupaten Bandung, 15 Bandung Barat, 30 Kota Bandung, dan 3 Kota Cimahi. GDB kedua mencakup 13 Kabupaten Bandung, 16 Bandung Barat, 18 Kota Bandung, dan 3 Kota Cimahi. Pemilihan berdasarkan kode induk menghindari salinan tumpang tindih dari dua GDB; geometri tidak perlu dissolve.
- Tanggal unduh/penempatan lokal yang diinformasikan adalah 19 November 2026. Namun nama GDB berakhiran 20221231 dan metadata fitur terpilih bernilai TASWIL1000020221227_DATA_BATAS_DESAKELURAHAN; Shapefile kota memuat TASWIL2500020210531_DATA_BATAS_KABKOTA. Jadi tanggal 2026 adalah tanggal akuisisi, bukan tahun pemutakhiran sumber. Field metadata GDB juga menyebut seri desa/kelurahan, sedangkan layer yang dipakai bernama ADMINISTRASI_AR_KECAMATAN dan memiliki kode/nama kecamatan; catatan asal-usul ini dipertahankan untuk ditelusuri bila vintage data menjadi syarat.
- Layer hasil berisi tepat 80 kode kecamatan unik: Kabupaten Bandung 31, Kabupaten Bandung Barat 16, Kota Bandung 30, dan Kota Cimahi 3. Tidak ada geometri null, kosong, atau invalid. Kode dan nama wilayah induk ikut disimpan untuk audit dan popup.
- CRS GDB terbaca sebagai compound WGS 84 + EGM2008 (EPSG:9518). Hasil ditransformasi ke EPSG:4326 dan koordinat Z dibuang untuk GeoJSON/Leaflet. Extent hasil: `[107.181935683, -7.309770642, 107.938432276, -6.688514904]`.
- Hasil olahan: `data/processed/spatial/batas_kecamatan_bandung_raya.geojson`. Jalankan `python -m src.gis.boundary_processing` untuk membangun ulang dari data raw; validasi jumlah wilayah dan geometri dijalankan sebelum output ditulis.

Layer sungai terbaca sebagai 1.676 LineString di EPSG:4326, dengan extent `[107.2469663, -7.3152211, 107.8718023, -6.81259]`. Nilai `waterway`: 1.264 stream, 256 river, 156 canal; 1.276 fitur tidak memiliki nama. Tidak ditemukan geometri null/kosong/invalid atau ID duplikat pada audit sebelumnya.

Peta menyediakan basemap OpenStreetMap, atribusi, zoom/pan, fit bounds, layer control, popup atribut sumber, legenda, dan status data. Leaflet.js 1.9.4 dan asetnya disimpan lokal di `map/vendor/` beserta lisensi. Basemap OpenStreetMap tetap online dan memerlukan internet; layer batas dan sungai tetap tampil dari data lokal saat basemap tidak tersedia. Belum ada prediksi atau choropleth risiko pada tahap ini. Tes memakai fixture sintetis berlabel test dan tidak meminta tile server.

## Data Ingestion & Spatial Preprocessing (Stage 4)

Jalankan pipeline dari root proyek setelah memasang `requirements.txt`:

```bash
python -m src.data.spatial_preprocessing
```

Pipeline membangun ulang batas 80 kecamatan dari GDB RBI lokal, memvalidasi layer sungai, mengekstrak elevasi/slope SRTM, proporsi kelas tutupan lahan WorldCover, curah hujan harian CHIRPS, serta statistik sungai OSM. Hasil tabel, manifest, kamus data, audit BNPB, dan laporan validasi ditulis di `data/processed/`; file dalam `data/raw/` hanya dibaca.

Panel `fitur_harian_kecamatan.csv` memiliki satu baris per `district_code` dan tanggal CHIRPS, total 345.760 baris untuk 80 kecamatan pada 2015-01-01 s.d. 2026-10-31. Dari 340 baris BNPB mentah, 69 catatan di luar Bandung Raya dikeluarkan; 62 catatan tanpa teks lokasi diberi `excluded_no_subdistrict` dan dikecualikan dari training. Lokasi yang cocok dengan desa RBI ditandai `verified_by_rbi_village`; konflik kode induk diselesaikan memakai kecocokan lokasi RBI. Rinciannya ada di `audit_bnpb_tidak_tercocok.csv` dan `laporan_stage3_stage4.md`.

Label harian: `1` untuk kejadian BNPB terverifikasi; `0` hanya untuk pseudo-absence ketika tidak ada kejadian dalam jendela inklusif +/-3 hari, hujan harian CHIRPS <5 mm dan akumulasi trailing tiga hari <10 mm; `-1` untuk hari tanpa laporan yang tidak memenuhi kondisi kering. Kejadian tingkat kabupaten/kota yang lokasinya tidak dapat ditempatkan juga memblokir pseudo-absence pada kecamatan induk selama jendela +/-3 hari. Hasil saat ini: 429 positif, 125.942 pseudo-absence, 219.389 unknown; dataset latih biner berisi 126.371 baris (`0` dan `1`), unknown dikecualikan. CHIRPS beresolusi sekitar 5,6 km, sehingga statistiknya tidak mewakili variasi hujan skala kecamatan kecil.

## SQLite Data Layer (Stage 5)

Inisialisasi schema dan impor idempotent keluaran Stage 4:

```bash
python -m src.database
```

SQLite menggunakan `data/caist.sqlite` (diabaikan Git). Schema version 2 dicatat di `schema_migrations`; akses database melalui transaction manager dan repository di `src/database/`. Tabel fitur memisahkan fitur statis per kecamatan dan fitur harian per kecamatan-tanggal; `flood_label` menyimpan `1`, `0`, atau `-1` beserta status label. Kejadian yang tidak dapat ditempatkan tidak dimasukkan sebagai event kecamatan. Import ulang untuk `data_version` yang sama bersifat idempotent. Pada database lokal yang diaudit: integritas SQLite `ok`, 0 pelanggaran foreign key, 80 kecamatan, 345.760 fitur harian, dan 429 kecamatan-hari kejadian.

UI Stage 5 membaca snapshot database dalam mode read-only. Dashboard menampilkan jumlah wilayah dan ringkasan BNPB. Data Wilayah menunjukkan cakupan enam dataset utama dan dropdown Prediksi menggunakan 80 kecamatan. Unduh dataset Git LFS sebelum membangun `data/caist.sqlite` dari CSV olahan.

## Arsip prakiraan di Monitoring

Tab **Prakiraan cuaca BMKG** menampilkan suhu, kelembapan, angin, waktu berlaku, dan cakupan desa untuk setiap kecamatan pada siklus terbaru di arsip. Kolektor menggunakan daftar ADM4 terverifikasi dan uji koneksi sebelum pengambilan penuh. Tab **Prakiraan hujan ECMWF** membaca arsip Open-Meteo dan merangkum 72 interval satu jam menjadi tiga periode 24 jam. Kedua tab membaca arsip lokal ketika dibuka atau ketika pengguna menekan **Muat ulang**.

```powershell
git lfs pull
.\.venv\Scripts\python.exe -B -m src.database
.\.venv\Scripts\python.exe -B scripts/collect_bmkg.py --smoke-test --admin-id '<ID-audit>'
.\.venv\Scripts\python.exe -B scripts/collect_bmkg.py --collect-weather --admin-id '<ID-audit>' --smoke-id '<ID-uji>'
.\.venv\Scripts\python.exe -B scripts/acquire_ecmwf_grid.py --live --forecast-hours 74
.\.venv\Scripts\python.exe -B scripts/archive_ecmwf_forecasts.py ingest-v3 '<ID-snapshot>'
```

Jika pengambilan BMKG terputus, jalankan `--collect-weather --run-id <ID-run>` untuk meneruskan arsip yang sama. Untuk mengaudit data kejadian, penakar hujan, dan kesiapan model banjir, lihat [audit bukti Bandung Raya](docs/bandung_flood_evidence.md).

Panduan pengambilan data stasiun dan pengarsipan berkala tersedia di [penyegaran data Monitoring](docs/monitoring_data_refresh.md).

## Demo untuk tugas satu semester

Jalankan aplikasi dengan `.\.venv\Scripts\python.exe run.py`. Di **Prediksi H+1**, pilih tanggal acuan. Aplikasi menampilkan tanggal target sehari setelahnya dan menghitung skor kalender dari parameter regresi logistik Stage 6B. Demo dibatasi pada target **4 Januari 2023 sampai 28 Desember 2024**, sesuai periode validasi. Pilihan kecamatan menampilkan riwayat lokal pada hari target jika SQLite tersedia.

Di **Evaluasi Model**, bandingkan *average precision* dan Brier untuk skor konstan dan model kalender. Validasi memakai laporan BNPB dan hari kering sebagai pembanding proksi. Sampel berstatus belum diketahui dikecualikan dari metrik. Skor kalender sama untuk semua kecamatan pada tanggal yang sama dan hanya untuk demonstrasi historis. [Laporan validasi](experiments/stage6b_phase3/validation_report.json)

Riset [model banjir 72 jam](docs/flood_window_label_verification.md) dicatat sebagai pengembangan lanjutan. Prakiraan **hujan** ECMWF 72 jam tetap tersedia di Monitoring.

## Peta indeks potensi banjir H+1

Dashboard menampilkan gradasi indeks **0–100** untuk tanggal berikutnya pukul **00.00–24.00 WIB**.
Klik kecamatan untuk membaca skor dan prakiraan total hujan ECMWF. Peta dibuka dengan data arsip
lokal, diperiksa ulang setiap lima menit saat Dashboard terlihat, dan bisa dimuat ulang dengan tombol **Muat ulang H+1**.
Arsip harus diambil dalam 24 jam terakhir, memuat 24 interval satu jam yang utuh untuk hari target,
serta cocok dengan batas 80 kecamatan. Jika data itu belum tersedia, status di atas peta menjelaskan
kondisinya dan layer indeks dikosongkan. Akuisisi ECMWF memakai kolektor yang sudah tersedia.

```powershell
.\.venv\Scripts\python.exe -B scripts/acquire_ecmwf_grid.py --live --forecast-hours 74 --archive
```

Indeks memakai prakiraan hujan, faktor spasial dari riwayat laporan BNPB, dan acuan hujan CHIRPS.
Faktor spasial diestimasi dengan regresi Poisson pada jumlah kecamatan-hari yang tercatat dilaporkan
pada 2019–2022. Masukannya meliputi elevasi persentil ke-10 dan kemiringan dari SRTM, proporsi area
terbangun dari WorldCover, serta kepadatan dan jarak ke sungai dari OSM. Jumlah laporan dapat
mencerminkan cakupan pelaporan. CHIRPS dipakai untuk acuan skala melalui median hujan harian
positif pada periode latih. Hujan tertimbang dihitung sebagai mm prakiraan dikali faktor spasial.
Skornya adalah `100 × hujan_tertimbang / (hujan_tertimbang + acuan_CHIRPS)`.
Pengamatan BBWS tersedia di Monitoring. Cakupan stasiun belum mendukung masukan yang seragam untuk indeks ini.

Pada 94 laporan periode validasi 2023–2024, komponen spasial memberi peringkat rata-rata **24,9
dari 80**, dibandingkan **40,5** pada acuan seragam. Uji deskriptif tambahan menggunakan arsip
ECMWF Single Runs 00 UTC sehari sebelum tanggal target pada subset studi V5 tahun 2024.
Pada jendela 24 jam WIB yang lengkap, median indeks adalah **75,3** pada 27 pasangan kecamatan-tanggal dengan laporan banjir,
**43,0** pada 7 hari biasa tanpa laporan, dan **60,5** pada 5 hari basah tanpa laporan.
Sampel V5 dipilih untuk studi hujan, dan waktu publikasi historis tidak diketahui. Data spasial memakai
vintage snapshot saat ini. Hasil ini belum memberi probabilitas banjir terkalibrasi atau ambang peringatan.
Hari tanpa laporan tetap berstatus belum diketahui. Musim kalender di halaman Prediksi H+1
tetap memakai eksperimen Stage 6B.

Parameter tersedia di [laporan model spasial](experiments/h1_spatial/report.json). Untuk menghasilkan
laporan baru dengan SQLite lokal, pilih nama keluaran yang belum ada.

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.h1_spatial --output experiments/h1_spatial/report-rebuild.json
```

## Target kandidat banjir H+1 (Stage 6A)

Stage 6A memvalidasi kandidat `flood_next_day` dari panel harian lengkap, bukan dari CSV biner Stage 4. Dari root proyek, jalankan audit read-only:

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.target_engineering
```

Audit mencetak distribusi target dan risiko kebocoran ke stdout tanpa menulis dataset atau melatih model. Lihat [kontrak target, distribusi, dan batasan ilmiah](docs/stage6a_target_engineering.md).

## Split evaluasi dan kontrak fitur (Stage 6B — Phase 2)

Jalankan audit read-only dari root proyek untuk memverifikasi tiga split kronologis berembargo, hash panel dan keanggotaan test terkunci, serta distribusi label per tahun dan kabupaten/kota:

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.evaluation_split
```

Audit tidak mengekspor label individual test atau menjalankan model. Lihat [protokol split, daftar fitur, dan batas penggunaan label proksi](docs/stage6b_evaluation_split.md).

## Baseline kalender eksperimental (Stage 6B — Phase 3)

Baseline membandingkan skor konstan berbasis train dengan regresi logistik kalender pada validasi label proksi BNPB. Test tetap terkunci. Lihat [laporan eksperimen dan batas interpretasi](docs/stage6b_calendar_baseline.md). Ini bukan model probabilitas banjir operasional.

## Lisensi

Tidak ada lisensi yang ditetapkan.
