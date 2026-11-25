# Stage 6B Phase 3 — Baseline kalender eksperimental

Eksperimen ini menguji apakah musim membantu membedakan **kejadian BNPB terlapor** dari **pseudo-absence kering**. Kelas `0` bukan negatif banjir yang terverifikasi. Tidak ada model yang diserialisasi atau dipakai oleh aplikasi. Tidak ada kalibrasi ulang, pemilihan ambang, atau evaluasi test.

## Cara menjalankan

Dari root repositori pada branch `JAKOY`, dengan `.venv` Python 3.12.5:

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.calendar_baseline
```

Perintah pertama membuat [`experiments/stage6b_phase3/validation_report.json`](../experiments/stage6b_phase3/validation_report.json) tanpa menimpa laporan lama. Untuk menjalankan ulang tanpa menulis file:

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.calendar_baseline --preview
```

Runner menghentikan eksperimen jika hash snapshot, hash kunci test, batas split, embargo, distribusi train/validasi, atau skema dan indeks fitur menyimpang. Hash panel memeriksa byte mentah seluruh snapshot. Untuk keanggotaan test, runner hanya memakai kode kecamatan dan tanggal asal; nilai label test tidak diekstrak, diteruskan ke splitter, atau dinilai. Runner memakai `APPROVED_PROTOCOL` dan `development_partition()` untuk train dan validasi. Semua status dalam rentang pengembangan ikut pembentukan target Stage 6A; hanya `0/1` dipakai saat fitting dan penilaian.

Train mencakup target `2019-01-04`–`2022-12-28`; validasi mencakup `2023-01-04`–`2024-12-28`, inklusif. `X` dibentuk langsung dari tanggal target dengan `calendar_season_sin` dan `calendar_season_cos` (`float64`), tanpa join kembali ke panel. Nilai kalender tersedia pada 00.00 WIB awal tanggal target; semua kecamatan pada tanggal yang sama mendapat fitur yang sama.

| Partisi | Kandidat | Positif terlapor | Pseudo-absence | Unknown | Target tidak tersedia |
|---|---:|---:|---:|---:|---:|
| Train | 116.400 | 248 | 37.408 | 78.744 | 0 |
| Validasi | 58.000 | 94 | 25.622 | 32.284 | 0 |

**Model A** mengeluarkan skor konstan `248 / 37.656` dari train `0/1`. **Model B** adalah `sklearn.linear_model.LogisticRegression` dengan intersep, penalti L2, `C=1.0`, solver `lbfgs`, `max_iter=1000`, `class_weight=None`, dan toleransi `1e-4`. Tidak ada pencarian hiperparameter, bobot, oversampling, atau fitur lain. Kedua model dinilai pada **25.716 pasangan kecamatan–tanggal validasi yang sama**.

JSON menyimpan metrik, kurva precision–recall tanpa ambang, ringkasan skor keseluruhan dan per kelas proksi, parameter model, status konvergensi, serta SHA-256 snapshot dan keanggotaan sampel. Metadata mencatat Git HEAD dan status working tree saat eksekusi, hash kode yang dipakai, serta versi Python dan dependensi. Git HEAD saja tidak mencakup modul ML yang masih lokal.

## Hasil pada validasi

Fraksi positif referensi AP adalah `94 / 25.716 = 0,003655312` (**0,3655%**). Tidak ada nilai fitur kalender hilang pada sampel yang digunakan.

| Model | Average precision ↑ | Brier score ↓ | Rerata skor | Median skor | Rentang skor |
|---|---:|---:|---:|---:|---:|
| Skor konstan | 0,003655312 | **0,003650539** | 0,006585936 | 0,006585936 | 0,006585936–0,006585936 |
| Logistik kalender | **0,044451373** | 0,003758207 | 0,007969193 | 0,001649924 | 0,000708378–0,092255777 |

Regresi logistik konvergen dalam **10 iterasi**: koefisien sinus **1,275018311**, koefisien kosinus **2,130346405**, dan intersep **−4,769084521**. Skor konstan tidak memerlukan optimisasi. Peringatan dari scikit-learn 1.9.1 mengenai deprekasi argumen `penalty` disimpan dalam JSON; itu bukan kegagalan konvergensi. Sejalan dengan hasil utama, kurva precision–recall memuat 2 titik untuk konstanta dan 427 titik untuk model musiman; tidak ada titik operasi atau ambang yang dipilih.

Model musiman **meningkatkan peringkat pada sampel proksi** (AP naik sekitar **0,040796**), tetapi **tidak memperbaiki Brier score**. Itu bukan bukti bahwa salah satu model menghasilkan probabilitas banjir terkalibrasi. Perbedaan Brier bersifat deskriptif; tidak ada uji signifikansi, interval ketidakpastian, atau penilaian pada test.

## Verifikasi dan rekomendasi

- Preflight: **89 lulus, 2 skip**. Setelah implementasi: **75 lulus** untuk suite label/tahap ML; suite penuh **103 lulus, 2 skip**. Kedua skip adalah integrasi UI yang memerlukan SQLite lokal `data/caist.sqlite`; pengujian SQLite yang menggunakan fixture sementara tetap dijalankan. Tidak ada database aplikasi yang dibuat.
- Pengulangan `--preview` pada lingkungan yang sama menghasilkan metrik, kurva, parameter model, hash keanggotaan sampel, dan hash kode yang identik. Status working tree dapat berbeda setelah laporan ditulis dan memang direkam ulang.
- Positif validasi hanya mencakup **36 tanggal**. Kalender memberi skor yang sama ke semua kecamatan pada hari yang sama, dan dapat mengenali musim pemilihan pseudo-absence, bukan proses banjir. Hari basah tanpa laporan tetap *unknown*, bukan negatif. Jangan gunakan skor ini untuk peta risiko atau peringatan.
- Langkah berikut yang disarankan, **setelah persetujuan terpisah**: nilai sensitivitas selisih AP dan Brier pada prediksi validasi model yang sudah ditetapkan menggunakan blok tanggal/episode, serta periksa pengaruh cakupan BNPB dan aturan pembanding. Jangan buka test, menambah model, atau menyebut hasil sebagai probabilitas populasi tanpa validasi independen yang representatif.
