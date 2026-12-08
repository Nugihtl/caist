# Pilot indeks H+1 desa dan kelurahan

Pilot menguji kemampuan mengurutkan desa yang tercatat banjir di dalam kecamatan yang sama. Cakupannya 20 desa dan kelurahan di tiga kecamatan. Pemilihan wilayah memakai jumlah kecamatan–hari dengan nama desa yang cocok pada periode latih.

| Kecamatan | Desa dan kelurahan | Kecamatan–hari latih | Kecamatan–hari validasi |
| --- | ---: | ---: | ---: |
| Baleendah | 8 | 33 | 5 |
| Dayeuhkolot | 6 | 29 | 11 |
| Bojongsoang | 6 | 25 | 9 |
| **Total** | **20** | **87** | **25** |

## Data dan metode

- Batas memakai data BIG edisi Juni 2026 yang dibekukan dalam [GeoJSON pilot](../experiments/h1_village/big_boundaries.geojson). Seluruh poligon dan kode cocok dengan registri ADM4 CAIST. Koordinat WGS84 3D diturunkan ke 2D untuk analisis area. [Layanan BIG](https://geoservices.big.go.id/rbi/rest/services/BATASWILAYAH/BATAS_DESAKEL_AR/MapServer)
- Nama lokasi dalam hasil olahan BNPB dipasangkan dengan nama unik dan kecamatan induk dalam registri ADM4. Satu desa–tanggal dihitung sekali. Periode latih 4 Januari 2019–28 Desember 2022 memuat 88 desa–hari terlapor. Validasi memakai 4 Januari 2023–28 Desember 2024. Periode 2025–2026 tidak dipakai sebagai hasil uji banjir.
- Pembanding riwayat memakai jumlah hari terlapor pada periode latih. Model kondisi wilayah memakai regresi Poisson atas jumlah laporan, dengan elevasi persentil ke-10, kemiringan rata-rata, kepadatan jaringan sungai, dan jarak titik perwakilan desa ke sungai. Dua raster DEMNAS lokal diproyeksikan ke grid analisis 10 m. Koordinat horizontal WGS84 mengikuti layanan BIG karena kedua GeoTIFF lokal tidak memiliki tag CRS. Jaringan sungai berasal dari OSM. [Layanan DEMNAS BIG](https://geoservices.big.go.id/raster/rest/services/DEMNAS/DEM_Indonesia/ImageServer)
- Hujan ECMWF dipetakan dengan bobot luas perpotongan grid MIR dan poligon desa. Uji historis memakai run pukul 00.00 UTC sehari sebelum tanggal target. Total dihitung untuk 00.00–24.00 WIB. Satu kecamatan–hari dipakai bila semua desa dan jamnya lengkap. Waktu publikasi historis tidak diketahui. [Protokol arsip V5](ecmwf_backtesting_v5.md)

## Hasil validasi

Angka menunjukkan persentil posisi rata-rata desa yang tercatat banjir dalam kecamatannya. Nilai 50 setara dengan peringkat seragam. Nilai lebih tinggi menempatkan desa terlapor lebih dekat ke urutan teratas.

| Metode | Seluruh validasi, 25 kecamatan–hari | Subset ECMWF, 7 kecamatan–hari |
| --- | ---: | ---: |
| Seragam | 50,0 | 50,0 |
| Frekuensi laporan BNPB | **91,1** | **86,5** |
| Topografi dan jaringan sungai | 79,7 | 68,2 |
| Prakiraan hujan | — | 36,7 |
| Prakiraan hujan × frekuensi laporan | — | 77,3 |
| Prakiraan hujan × topografi dan jaringan sungai | — | 48,8 |

Sebanyak 18 dari 25 kecamatan–hari validasi tidak memiliki run historis yang sesuai dalam arsip V5. Tujuh pasangan lengkap berasal dari empat tanggal. Pada dua pasang, semua desa dalam kecamatan mendapat estimasi hujan yang sama.

Uji teknis pada arsip ECMWF 6 Desember 2026 pukul 20.00 WIB berhasil menghitung hujan untuk seluruh 20 desa pada target 7 Desember 2026. Enam desa dan kelurahan Dayeuhkolot memakai satu sel grid dan semuanya mendapat 1,70 mm. Estimasi Baleendah berkisar 1,70–3,07 mm dan Bojongsoang 1,70–3,50 mm. [Peta pilot](../experiments/h1_village/pilot_map.png)

Pada sampel ini, pola laporan BNPB historis memberi peringkat tertinggi. Penambahan prakiraan hujan belum memperbaiki peringkat. Frekuensi laporan juga dipengaruhi cakupan pelaporan. Validasi ini menguji posisi lokasi positif terlapor dengan batas, topografi, dan jaringan sungai dari snapshot saat ini. Kurang lengkapnya tanggal prakiraan historis membatasi penilaian model H+1 per desa. Hari tanpa laporan berstatus belum diketahui. Hasil ini belum menetapkan akurasi peringatan, ambang kategori, atau probabilitas banjir per desa.

## Reproduksi

Parameter dan hasil audit tersedia di [laporan JSON](../experiments/h1_village/report.json). Gunakan nama keluaran baru untuk mempertahankan laporan yang telah diverifikasi.

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.h1_village_pilot --output experiments/h1_village/report-rebuild.json
```
