# Stage 6B Phase 3.5 — Ketidakpastian baseline kalender

**Kesimpulan:** logistik kalender meningkatkan AP secara konsisten terhadap skor konstan pada **validasi label proksi** di kelima desain bootstrap. Besar kenaikannya tidak diperkirakan dengan presisi tinggi. Selisih Brier teramati mengarah ke Brier yang lebih buruk untuk logistik, tetapi seluruh intervalnya mencakup nol; hasil ini tidak menunjukkan perbedaan Brier yang dapat dibedakan dari nol, dan juga tidak membuktikan kesetaraan.

## Hasil

Kedua model menggunakan **25.716 kecamatan–hari** yang sama: 94 kejadian terlapor pada 36 tanggal positif dan 25.622 pseudo-absence kering. Sebanyak 32.284 *unknown* tetap di luar metrik. Kalender validasi mencakup **725 hari** (`2023-01-04`–`2024-12-28`, inklusif), termasuk **299 hari tanpa observasi biner**.

| Metrik | Konstan | Logistik | Selisih logistik − konstan |
|---|---:|---:|---:|
| AP ↑ | 0,003655312 | 0,044451373 | +0,040796061 |
| Brier ↓ | 0,003650539 | 0,003758207 | +0,000107668 |

| Desain (10.000 replikasi per desain) | IK 95% ΔAP | IK 95% ΔBrier | AP tidak informatif | Brier kosong |
|---|---:|---:|---:|---:|
| **7 hari, strata tahun–triwulan (utama)** | **[0,008999; 0,119344]** | **[−0,000160; 0,000316]** | 0 (0%) | 0 (0%) |
| 1 hari, strata tahun–triwulan | [0,010150; 0,105578] | [−0,000053; 0,000257] | 0 (0%) | 0 (0%) |
| 14 hari, strata tahun–triwulan | [0,008520; 0,106695] | [−0,000112; 0,000327] | 0 (0%) | 0 (0%) |
| 28 hari, strata tahun–triwulan | [0,012412; 0,100964] | [−0,000025; 0,000234] | 0 (0%) | 0 (0%) |
| 7 hari, tanpa stratifikasi | [0,008041; 0,127115] | [−0,000166; 0,000318] | 0 (0%) | 0 (0%) |

Pada desain utama, IK 95% AP adalah `[0,002084; 0,006013]` (konstan) dan `[0,011665; 0,123837]` (logistik); IK 95% Brier adalah `[0,002100; 0,005978]` dan `[0,002300; 0,005930]`. Bukti perbedaan dibaca dari **interval selisih berpasangan**, bukan dari tumpang-tindih interval masing-masing model. Panjang blok dan stratifikasi memengaruhi lebar interval tetapi tidak mengubah kesimpulan untuk kedua metrik. [JSON hasil](../experiments/stage6b_phase35/validation_uncertainty.json) menyimpan keempat interval individual dan kedua interval selisih untuk setiap desain.

### Pengaruh penghapusan satu tanggal positif

Tiap tanggal positif dihapus bergantian bersama semua baris kecamatannya. ΔAP tetap positif pada **36 dari 36** penghapusan, dengan rentang **0,018332–0,043185**. Tanggal **1 Februari 2024** paling berpengaruh: menghapus dua positif pada tanggal itu menurunkan ΔAP sebesar **0,022464** (sekitar 55% dari selisih awal), menjadi **0,018332**. Pengaruh terbesar terhadap ΔBrier muncul saat **11 Januari 2024** dihapus: selisih naik sekitar **0,00004333**, menjadi **0,00015100**. JSON merekam seluruh 36 penghapusan, jumlah baris biner yang dihapus, metrik tiap model, perubahan selisih, dan lima tanggal paling berpengaruh untuk masing-masing metrik. Penghapusan ini adalah diagnostik, bukan interval kepercayaan atau uji independen.

## Metode dan verifikasi

1. **Rekonstruksi tanpa fitting.** Laporan Phase 3 memasok skor konstan, parameter logistik, skema dan konfigurasi, hash panel, serta hash keanggotaan biner validasi. Runner memverifikasi snapshot dan menggunakan API `development_partition("validation")` dengan `APPROVED_PROTOCOL`. Baris 3 Januari 2023 diproyeksikan hanya sebagai asal H+1 untuk target validasi pertama; tidak ada label train atau locked-test yang diambil. Skor logistik dihitung langsung dengan `expit(X @ beta + intercept)` memakai dua fitur kalender yang sama. Pemeriksaan jumlah baris, kelas, tanggal positif, dan keempat metrik awal berlaku sebelum bootstrap. Toleransi absolut metrik `1e-12`, tanpa toleransi relatif.
2. **Resampling tanggal berpasangan.** Untuk setiap strata, blok lengkap ditarik seragam dengan pengembalian dari semua awal yang muat, tanpa *wrap*. Bila jumlah hari strata bukan kelipatan panjang blok, hanya kontribusi blok terakhir yang dipotong pada batas hari agar panjang kalender strata tetap. Pada desain tanpa strata, prosedur yang sama diterapkan ke seluruh rentang validasi. Semua label biner di suatu tanggal mendapat bobot yang sama dengan frekuensi tanggal itu terambil, identik bagi kedua model. Pemilihan tujuh hari mengikuti jendela label inklusif `d−3` sampai `d+3`; desain 14/28 hari menguji ketergantungan lebih panjang tanpa menganggap laporan sebagai episode hidrologis terverifikasi.
3. **Metrik dan interval.** AP dihitung dengan definisi *average precision* Phase 3, mengelompokkan skor seri sebelum menghitung perubahan recall. AP konstan adalah fraksi positif pada masing-masing replikasi; **skor** konstan tetap. Brier adalah rerata kuadrat galat berbobot. Interval persentil memakai kuantil linear `0,025` dan `0,975`; selisih dihitung dalam setiap replikasi. **Interval AP bersyarat pada replikasi yang memuat kedua kelas.** Replikasi tanpa kedua kelas ditandai tidak informatif, bukan diberi AP nol; kategori kosong dilaporkan terpisah dari replikasi nonkosong yang kehilangan salah satu kelas. Brier membuang hanya replikasi kosong.
4. **Reproduksibilitas.** Seluruh desain memakai NumPy `PCG64(SeedSequence([20260305, panjang_blok, int(berstrata)]))` dengan 10.000 replikasi per desain. JSON menyimpan hash laporan beku, dataset, keanggotaan, kode analisis, versi dependensi, dan Git HEAD.

### Batas kesimpulan

- Hanya ada **dua tahun** validasi dengan **36 tanggal positif**. Beberapa tanggal dapat berasal dari episode yang sama; 94 baris positif bukan 94 kejadian independen. Pemotongan blok di batas strata dan jumlah potongan waktu yang terbatas, terutama pada blok panjang, membatasi bootstrap. Interval menunjukkan ketidakpastian atas deret validasi dengan model dan definisi label tetap, bukan ketidakpastian pelatihan ulang atau jaminan lintas tahun.
- Kalender dapat menangkap musim pemilihan pseudo-absence kering, bukan hanya musim banjir terlapor. Bootstrap tidak memperbaiki bias konstruksi label, pelaporan BNPB, atau cakupan observasi. Brier terhadap pembanding kering bukan bukti kalibrasi probabilitas banjir populasi.
- Fitur kalender memberi **skor yang sama untuk seluruh kecamatan pada tanggal yang sama**. Peningkatan AP menunjukkan pemeringkatan antartanggal dalam sampel proksi, bukan diskriminasi risiko spasial, kemampuan operasional, ataupun dasar ambang peringatan.

## Eksekusi

Dari root proyek di `JAKOY`, dengan `.venv` Python 3.12.5:

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.calendar_uncertainty
.\.venv\Scripts\python.exe -B -m src.ml.calendar_uncertainty --preview
```

Perintah pertama menyimpan JSON eksperimen dan menolak menimpa laporan yang sudah ada. `--preview` di sini adalah perintah **modul ketidakpastian**, bukan `calendar_baseline --preview` yang melakukan fitting; pengulangan menghasilkan JSON yang sama setelah normalisasi akhir baris Windows. Tes label dan ML: **88 lulus**. Suite penuh: **116 lulus, 2 skip** pada `test_data_ui_integration.py` karena `data/caist.sqlite` lokal tidak tersedia. Test tetap terkunci. Tidak ada artefak prediksi operasional atau perubahan data Stage 4.
