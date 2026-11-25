# Stage 6A — Kandidat target banjir H+1

Stage 6A membentuk kandidat label retrospektif, bukan prediksi atau estimasi probabilitas. Dari root proyek dengan Python 3.12.5:

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.target_engineering
```

CLI membaca `data/processed/fitur_harian_kecamatan.csv` dan mencetak JSON ke stdout. CLI tidak menulis CSV, mengakses SQLite, menjalankan pipeline Stage 4, atau melatih model. Ringkasan `by_target_year`, `by_parent`, dan `by_target_year_and_parent` menggunakan tahun `target_date` dan kode/nama kabupaten/kota pada baris asal. Setiap kelompok yang direpresentasikan tetap menampilkan kelas yang jumlahnya nol. `proxy_binary_rows` hanya menghitung `1` dan `0`; angka itu bukan persetujuan untuk training.

## Kontrak input dan output

`src.ml.target_engineering.build_next_day_targets(panel)` menerima `pandas.DataFrame` dari **panel lengkap** sebelum penyaringan label. Jangan gunakan `dataset_latih_kecamatan.csv`: hari *unknown* sudah dihapus dari sana. Setiap baris harus memiliki `district_code`, `district_name`, `parent_code`, `parent_name`, `date` (`YYYY-MM-DD`), `flood_label` (`1`, `0`, `-1`), serta `label_status` yang sesuai. Baca kode wilayah sebagai string. Panel kosong, kunci duplikat, tanggal tidak valid, identitas kosong, dan label yang tidak konsisten ditolak. `boundary_version` opsional; jika kolom itu diberikan, setiap baris wajib memiliki nilainya.

Keluaran dalam memori memuat satu baris per baris asal: empat kolom identitas wilayah, `boundary_version` jika ada, `feature_date=t`, `target_date=t+1`, `flood_next_day` (`Int8` nullable), dan `target_status`. Modul memakai join eksplisit dengan kunci `(district_code, tanggal kalender t+1)`. Ia tidak menggeser baris, mengisi tanggal yang hilang, atau menyertakan kolom masukan sebagai fitur model.

| `flood_next_day` | `target_status` | Makna |
|---|---|---|
| `1` | `reported_event` | Laporan BNPB berhasil dipetakan ke kecamatan pada tanggal target. |
| `0` | `pseudo_absence_hydro` | Seleksi hari kering Stage 4, bukan kejadian tidak banjir yang terverifikasi. |
| `-1` | `unknown_no_report` | Ada baris tanggal target, tetapi status kejadian tidak diketahui. |
| `<NA>` | `missing_target_date` | Tidak ada baris tepat pada tanggal target, meski seri kecamatan masih berlanjut. |
| `<NA>` | `end_of_series` | Tanggal target berada setelah baris terakhir kecamatan. |
| `<NA>` | `boundary_change` | Kode sama, tetapi nama kecamatan, kode wilayah induk, atau `boundary_version` berbeda. |

Nama dan kode induk hanya sinyal konservatif: koreksi nama pun dapat memblokir pasangan. Kode yang berganti tidak dicocokkan lewat nama atau wilayah tetangga. CSV Stage 4 memakai satu snapshot RBI dan tidak mempunyai `boundary_version`. Karena itu, perubahan geometri yang tidak tercermin pada kolom identitas tidak bisa dideteksi. Bangun *crosswalk* terverifikasi sebelum menggabungkan snapshot berbeda; jangan menganggap nilai `boundary_change=0` sebagai bukti tidak ada perubahan historis.

## Waktu prediksi dan audit kebocoran

- **Cutoff rancangan:** prediksi diterbitkan pukul **00.00 WIB (`Asia/Jakarta`) pada awal `t+1`** untuk kejadian selama hari kalender `t+1`. `feature_date=t` adalah hari referensi, bukan bukti bahwa nilai hari itu sudah tersedia saat cutoff.
- **CHIRPS:** `precipitation_mm_day` dan `rain_3day_mm` paling jauh mencakup hari `t` pada baris asal. CSV tidak memuat waktu publikasi atau revisi dan tidak membuktikan keselarasan interval agregasi CHIRPS dengan hari WIB. Perlakukan observasi CHIRPS hari `t` sebagai **belum terbukti tersedia** saat cutoff. Untuk penggunaan mendatang, verifikasi versi, interval, dan latensi publikasi; gunakan hanya pengamatan yang terbukti tersedia saat penerbitan. CHIRPS bukan sensor real-time atau prakiraan.
- **Kolom terlarang:** `flood_event_rows`, `flood_reported`, `flood_label`, `label_status`, target, status target, serta hujan aktual `t+1` atau lebih baru tidak masuk sebagai fitur. Identitas, tanggal, dan kolom QC (`chirps_pixel_count`, `landcover_share_sum`) bukan prediktor yang disetujui. Kolom baru dikecualikan sampai ditinjau. Fitur statis hanya kandidat retrospektif sampai vintage RBI, WorldCover 2021, dan jaringan OSM diperiksa.
- **Kebocoran antarperiode:** label proksi pada `t+1` memakai curah hujan hari `t+1`, akumulasi `t−1…t+1`, dan jendela laporan `(t+1)±3` yang dapat melihat hingga `t+4`. Pemakaian tersebut untuk pelabelan retrospektif, bukan untuk inferensi. Stage 6B harus memakai split kronologis dan memastikan jendela pembentukan label latih tidak mengambil laporan dari periode evaluasi berikutnya. Episode lintas hari atau kecamatan juga perlu diperhitungkan. Stage 6A tidak membuat split atau memvalidasi kelengkapan jendela laporan di tepi periode BNPB.

## Distribusi pada panel JAKOY

Audit menemukan **345.760** kandidat: **429 positif**, **125.942 pseudo-absence**, **219.309 unknown**, dan **80 akhir seri**. Tidak ditemukan tanggal `t+1` hilang di tengah seri atau indikasi perubahan identitas. Tanggal target pertama adalah `2015-01-02`; 80 baris `2015-01-01` tidak punya hari fitur sebelumnya. Tanggal kandidat terakhir (`2026-11-01`) berada di luar panel untuk semua kecamatan.

| Tahun target | Positif | Pseudo-absence | Unknown | Akhir seri |
|---|---:|---:|---:|---:|
| 2015 | 0 | 15.374 | 13.746 | 0 |
| 2016 | 0 | 4.466 | 24.814 | 0 |
| 2017 | 0 | 9.906 | 19.294 | 0 |
| 2018 | 0 | 13.469 | 15.731 | 0 |
| 2019 | 40 | 14.138 | 15.022 | 0 |
| 2020 | 75 | 9.393 | 19.812 | 0 |
| 2021 | 91 | 8.343 | 20.766 | 0 |
| 2022 | 42 | 5.600 | 23.558 | 0 |
| 2023 | 41 | 13.963 | 15.196 | 0 |
| 2024 | 54 | 11.781 | 17.445 | 0 |
| 2025 | 64 | 6.401 | 22.735 | 0 |
| 2026 (s.d. Oktober; akhir seri 1 Nov.) | 22 | 13.108 | 11.190 | 80 |

| Kabupaten/kota | Positif | Pseudo-absence | Unknown | Akhir seri |
|---|---:|---:|---:|---:|
| 32.04 — Kabupaten Bandung | 324 | 47.700 | 85.927 | 31 |
| 32.17 — Kabupaten Bandung Barat | 43 | 23.358 | 45.735 | 16 |
| 32.73 — Kota Bandung | 29 | 50.077 | 79.524 | 30 |
| 32.77 — Kota Cimahi | 33 | 4.807 | 8.123 | 3 |

Tahun 2015–2018 tidak punya positif **terpetakan**, bukan berarti bebas banjir. Positif hanya **0,34%** dari 126.371 baris `0/1`; ini bukan prevalensi banjir.

**Bias terukur:** `target_date_rain_audit` membandingkan komponen cuaca kering Stage 4 (`<5 mm` harian dan `<10 mm` trailing tiga hari) pada `t+1`, tanpa memasukkan hujan target ke keluaran kandidat. Komponen itu dipenuhi oleh **125.942/125.942** pseudo-absence, **10/429** positif, dan **439/219.309** unknown. Dari seluruh baris unknown, 80 tidak memiliki akumulasi lengkap. Perbandingan ini tidak menguji jendela laporan, tidak menunjukkan bahwa hari kering pasti bebas banjir, dan tidak memberi dasar untuk menetapkan ambang risiko. Evaluasi pada kelas proksi dapat melebihkan kemampuan membedakan banjir dari non-banjir, khususnya pada hari hujan tanpa laporan.

**Gate Stage 6B:** siap untuk menyusun dan memvalidasi split serta mengevaluasi desain pembanding; belum siap untuk training atau klaim probabilitas operasional. Tetapkan interval cakupan BNPB, pilih pembanding yang defensibel (atau batasi klaim pada proksi), dan verifikasi ketersediaan fitur saat cutoff sebelum menjalankan baseline.
