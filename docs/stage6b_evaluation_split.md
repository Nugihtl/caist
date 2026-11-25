# Stage 6B — Phase 2: Split evaluasi dan kontrak fitur

Tidak ada fitting, tuning, kalibrasi, atau evaluasi model pada fase ini. Audit membaca panel Stage 4 lengkap dan membentuk ulang kandidat H+1 di memori lewat `build_next_day_targets`. Ia tidak membaca CSV biner sebagai sumber target, tidak menulis dataset, dan tidak mengakses SQLite.

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.evaluation_split
.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_stage4_labels.py tests/test_stage6a_target_engineering.py tests/test_stage6b_evaluation_split.py tests/test_stage6b_feature_contract.py
```

## Split dan integritas test

`src.ml.evaluation_split.EvaluationSplit(panel)` menerima `DataFrame` panel Stage 4 lengkap. Split menggunakan **tanggal target** `d=t+1`, berlaku serentak untuk seluruh kecamatan, dan memasukkan kedua ujung interval. Target dibentuk terlebih dahulu dengan join kecamatan dan tanggal kalender; kunci sumber duplikat ditolak. Urutan hasil stabil: `target_date`, lalu `district_code`.

| Split | Tanggal target inklusif | Positif | Pseudo-absence | Unknown | Total | Tanggal positif unik |
|---|---|---:|---:|---:|---:|---:|
| Train | 2019-01-04 – 2022-12-28 | 248 | 37.408 | 78.744 | 116.400 | 101 |
| Validasi | 2023-01-04 – 2024-12-28 | 94 | 25.622 | 32.284 | 58.000 | 36 |
| Test terkunci | 2025-01-04 – 2026-10-27 | 85 | 19.432 | 33.443 | 52.960 | 27 |

`SplitProtocol` menolak konfigurasi tidak kronologis atau jendela label `[d−3, d+3]` yang bersinggungan, termasuk jika keduanya berbagi satu tanggal. Jarak minimum antara batas target yang dipertahankan adalah **tujuh hari**, dengan **enam tanggal target dikeluarkan**. Embargo ini mengatasi penggunaan tanggal laporan sampai `t+4` pada aturan label; bukan bukti bahwa arsip BNPB lengkap atau laporan sudah tersedia saat prediksi.

| Alasan | Tanggal target yang dikecualikan | Total | Positif | Pseudo-absence | Unknown | Akhir seri |
|---|---|---:|---:|---:|---:|---:|
| Sebelum train: 2015–2018 tanpa positif terpetakan; 1–3 Jan. 2019 menjaga jendela awal periode | 2015-01-02 – 2019-01-03 | 117.040 | 0 | 43.281 | 73.759 | 0 |
| Embargo train–validasi | 2022-12-29 – 2023-01-03 | 480 | 1 | 58 | 421 | 0 |
| Embargo validasi–test | 2024-12-29 – 2025-01-03 | 480 | 0 | 141 | 339 | 0 |
| Selepas batas konservatif arsip BNPB dan akhir seri | 2026-10-28 – 2026-11-01 | 400 | 1 | 0 | 319 | 80 |

Jendela label test terakhir berakhir 30 Oktober 2026, tanggal terakhir tercatat pada sumber Bandung. Tanggal terakhir di sumber Cimahi lebih awal; audit cakupan sumber tetap diperlukan. Semua **345.760** baris masuk satu split atau satu alasan eksklusi. `-1` (*unknown*) tidak pernah diubah menjadi `0`; target yang tidak tersedia tetap `<NA>` dengan status Stage 6A (`missing_target_date`, `end_of_series`, atau `boundary_change`). Jumlah tanggal positif unik bukan jumlah episode independen.

API `development_partition("train")` dan `development_partition("validation")` memberikan salinan baris berlabel. `locked_test_keys()` hanya memberi salinan `(district_code, target_date)`; `audit()` hanya menyediakan agregat test dan sidik jari keanggotaannya. API pengembangan tidak menyediakan label test. Ini pengamanan alur kerja, bukan kontrol akses terhadap file Stage 4 yang berada di repositori.

- SHA-256 panel `data/processed/fitur_harian_kecamatan.csv`: `cea217f817d6b20650cf45af4656741a56ffb6c9d2d15925d8fe3626effaeae3`.
- SHA-256 kunci test (CSV UTF-8, header `district_code,target_date`, LF, tanggal ISO, urutan tanggal lalu kode): `1b015633de8465da971de06cafe87c9aa08a5c96c04ac9a42279a888a4b7f7fc`.
- CLI menghentikan audit bila hash panel, hitungan Phase 1, atau hash kunci test berubah. Selidiki perbedaan dan minta persetujuan sebelum mengubah nilai acuan. Pemisah generik bisa memakai `SplitProtocol` lain untuk fixture atau studi yang disetujui; itu bukan protokol produksi terkunci.

## Cakupan aktual

CLI menghasilkan `by_year`, `by_parent`, dan `by_year_and_parent` per split, termasuk hitungan status, jumlah kecamatan, dan jumlah tanggal target unik. Ringkasan berikut mencakup 80 kecamatan di setiap split.

| Split | Tahun target | Positif | Pseudo-absence | Unknown | Tanggal positif unik |
|---|---:|---:|---:|---:|---:|
| Train | 2019 | 40 | 14.072 | 14.848 | 12 |
| Train | 2020 | 75 | 9.393 | 19.812 | 28 |
| Train | 2021 | 91 | 8.343 | 20.766 | 44 |
| Train | 2022 | 42 | 5.600 | 23.318 | 17 |
| Validasi | 2023 | 40 | 13.905 | 15.015 | 16 |
| Validasi | 2024 | 54 | 11.717 | 17.269 | 20 |
| Test terkunci | 2025 | 64 | 6.324 | 22.572 | 18 |
| Test terkunci | 2026 (parsial) | 21 | 13.108 | 10.871 | 9 |

| Kabupaten/kota | Train (positif / pseudo / unknown) | Validasi (positif / pseudo / unknown) | Test terkunci (positif / pseudo / unknown) |
|---|---:|---:|---:|
| Kabupaten Bandung (`32.04`) | 188 / 14.382 / 30.535 | 74 / 9.751 / 12.650 | 61 / 7.219 / 13.242 |
| Kabupaten Bandung Barat (`32.17`) | 29 / 6.728 / 16.523 | 9 / 4.803 / 6.788 | 5 / 3.646 / 6.941 |
| Kota Bandung (`32.73`) | 10 / 14.923 / 28.717 | 3 / 10.088 / 11.659 | 15 / 7.791 / 12.054 |
| Kota Cimahi (`32.77`) | 21 / 1.375 / 2.969 | 8 / 980 / 1.187 | 4 / 776 / 1.206 |

## Kontrak prediktor

`src.ml.feature_contract.build_feature_frame(target_dates, ...)` membentuk matriks fitur terpisah dari label dan metadata. `target_dates` adalah seri `target_date` dari split dengan indeks baris unik; tanggal dipakai sebagai referensi penerbitan **00.00 WIB (`Asia/Jakarta`)**, bukan sebagai prediktor mentah. Secara default hanya ada dua fitur:

- `calendar_season_sin`
- `calendar_season_cos`

Keduanya dihitung internal dari fase tahunan `2π × (hari_ke_dalam_tahun − 1) / (365 atau 366)`. Pemanggil tidak dapat menyuplai nilainya. Fitur lain harus diminta eksplisit dan dibuktikan per baris; tidak ada yang aktif untuk data aktual pada fase ini.

| Kandidat kondisional | Bukti yang diperlukan |
|---|---|
| `elevation_mean_m`, `slope_mean_deg` | Sumber, versi/vintage, referensi bukti yang sudah ditinjau, versi batas kecamatan, serta `available_at` yang selaras dengan baris dan tidak melewati cutoff. Tinjauan eksternal harus memastikan versi batas sesuai dengan agregasi fitur. |
| `chirps_daily_mm_asof`, `chirps_trailing_3day_mm_asof` | Sumber, versi produk, referensi bukti publikasi/revisi, dan timestamp berzona waktu untuk awal/akhir observasi serta saat versi nilai itu tersedia. Durasi harus tepat 1 atau 3 hari sesuai fitur; harus berlaku `observation_end ≤ available_at ≤ cutoff`. Bukti harus menjelaskan hubungan interval observasi produk dengan WIB. |

Validator menolak nilai kondisional tanpa bukti, indeks yang berbeda, waktu yang melampaui cutoff, dan kolom baru. Validasi timestamp tidak dapat mengautentikasi bukti eksternal atau memastikan angka benar-benar berasal dari versi yang disebut; tanggung jawab tinjauan tersebut tetap ada. CSV Stage 4 tidak memuat bukti publikasi/revisi CHIRPS, sehingga `precipitation_mm_day` dan `rain_3day_mm` mentah **tidak diizinkan** atau boleh sekadar diganti nama.

`flood_label`, `label_status`, `flood_event_rows`, `flood_reported`, `flood_next_day`, `target_status`, turunan BNPB, indikator seleksi, dan hujan aktual pada tanggal target atau sesudahnya **bukan prediktor**. Kode/nama wilayah, tanggal, `boundary_version`, `chirps_pixel_count`, dan `landcover_share_sum` hanya metadata atau QC. WorldCover, fitur sungai, dan semua fitur tak terdaftar ditolak. Jalankan kontrak ini pada jalur pembentukan matriks fitur, bukan sekadar mengecek nama kolom setelah data lain terlanjur digabung.

## Gate menuju baseline

- Dapatkan persetujuan terpisah untuk baseline **klasifikasi proksi** dengan kalender saja. Bekukan protokol evaluasi, penggunaan validasi, sensitivitas, dan *test lock*; jangan gunakan agregat test untuk memilih fitur, model, atau ambang.
- Tinjau kelengkapan BNPB per wilayah–periode dan episode yang mungkin melintasi batas. Embargo tanggal bukan pengganti audit episode atau latensi pelaporan. Dokumentasikan eksklusi tambahan dan audit ulang hitungan bila diperlukan.
- Tetap nonaktifkan topografi/CHIRPS sampai bukti vintage, batas, interval, rilis, dan revisi tersedia sesuai fitur.
- **Performa atau kalibrasi pada label proksi tidak menetapkan probabilitas banjir populasi.** Kelas `0` adalah pembanding kering, bukan negatif terverifikasi; *unknown* tidak boleh diisi sebagai negatif. Klaim probabilitas operasional memerlukan sampel independen yang representatif, mencakup hari basah dan kering, serta verifikasi kejadian/nonkejadian.
