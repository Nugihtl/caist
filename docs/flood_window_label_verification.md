# Verifikasi label banjir 72 jam

Riset pada halaman ini menjadi pengembangan lanjutan. Ruang lingkup tugas satu semester memakai [demo historis H+1](../README.md#demo-untuk-tugas-satu-semester).

Roadmap tim 3 Desember 2026 memasukkan verifikasi periode bebas banjir pada P1 poin 10. Laporan progres 5 Desember juga mencatat kebutuhan ini. Log Pusdalops dan Barata adalah calon sumber yang ditelusuri setelah audit awal. Format Pusdalops membedakan waktu kejadian, lokasi, dan interval pelaporan. Daftar kejadian publik BNPB dan Barata terutama membantu penelusuran kasus yang dilaporkan. [Pedoman Pusdalops BNPB](https://www.bnpb.go.id/storage/app/media/uploads/24/peraturan-kepala/2012/perka-15-tahun-2012-tentang-pedoman-pengendalian-operasi-penanggulangan-bencana-pusdalops-pb.pdf#page=46) · [Portal Barata BPBD Jawa Barat](https://barata.jabarprov.go.id/)

## Pilot bukti publik

Enam catatan BNPB diperiksa terhadap kode batas Stage 4. Tiga catatan menyebut waktu kejadian banjir di kecamatan tertentu. Tiga lainnya menetapkan adanya banjir dengan waktu pengamatan, tanggal saja, atau waktu kejadian gabungan banjir dan longsor. Bukti pilot ini mencakup lima kecamatan di empat kabupaten/kota. Per 6 Desember 2026, pilot belum memiliki interval bebas banjir yang terverifikasi. [Indeks bukti dan sumber per catatan](../data/processed/flood_evidence/bnpb_public_pilot_2026-12-06.csv)

## Bentuk data masukan

| Kolom | Isi |
| --- | --- |
| `evidence_id` | ID unik untuk satu catatan bukti. |
| `episode_id` | ID yang sama untuk semua catatan dari satu episode. Kosong untuk interval bebas banjir. |
| `district_code` | Kode kecamatan di GeoJSON Stage 4. |
| `kind` | `onset` untuk rentang waktu mulai yang didukung sumber, `observed_flood` untuk banjir yang teramati tanpa waktu mulai yang memadai, atau `verified_clear` untuk periode bebas banjir yang terdokumentasi di wilayah kecamatan. |
| `start_at`, `end_at` | Batas waktu ISO 8601 ber-offset dalam interval awal inklusif dan akhir eksklusif. Waktu yang dinyatakan sampai menit diindeks sebagai interval satu menit. |
| `source`, `note` | Rujukan dokumen yang dapat diperiksa dan catatan mengenai lokasi, waktu, dan dasar penilaian bukti. |

Untuk `verified_clear`, gunakan catatan pemantauan yang mendukung cakupan seluruh kecamatan sepanjang interval. Simpan batas pemantauan, sumber, titik atau area yang tercakup, dan celah pengamatan. Hari tanpa laporan, curah hujan rendah, dan satu pembacaan tinggi muka air yang normal tetap memerlukan bukti tambahan.

## Cakupan sumber alternatif

Dashboard TITATU Kabupaten Bandung menerima laporan kejadian. Katalog laporan dapat menambah bukti kejadian, tetapi verifikasi periode nihil tetap memerlukan keterangan cakupan pemantauan. Copernicus GFM dapat membantu memeriksa genangan saat lintasan Sentinel-1. Jeda lintasan dan area yang dikecualikan dari klasifikasi tetap belum teramati untuk label 72 jam. [Dashboard BPBD Kabupaten Bandung](https://dashboardbpbd.bandungkab.go.id/) · [Produk pemantauan Copernicus GFM](https://global-flood.emergency.copernicus.eu/news/214-global-flood-monitoring-annual-product-and-service-qa-report-2024/)

Untuk meminta data ke pengelola, lampirkan daftar kecamatan dan periode yang diteliti. Minta waktu mulai dan waktu pelaporan untuk kejadian, serta awal, akhir, area, dan celah pemantauan untuk catatan bebas banjir. Agregat tingkat kabupaten dan daftar hari kosong hanya dapat dipakai sebagai petunjuk penelusuran.

## Pilot Kabupaten Bandung

Pilot awal mencakup Dayeuhkolot, Baleendah, dan Bojongsoang. Ketiganya dapat diajukan dalam satu permintaan ke Kabupaten Bandung. Rentang 5 Desember 2026 pukul 15.00 WIB sampai 9 Desember 2026 pukul 15.00 WIB mencakup dua jendela prakiraan awal. Pilot ini menguji pencocokan bukti dengan prakiraan sebelum cakupan evaluasi diperluas.

### Draf permintaan informasi

**Perihal — Permintaan data kejadian dan pemantauan banjir Kabupaten Bandung**

Yth. PPID Kabupaten Bandung, u.p. BPBD/Pusdalops,

Kami sedang menguji CAIST, proyek pemantauan dan penelitian prediksi banjir di Bandung Raya. Untuk memeriksa prakiraan selama 72 jam, mohon informasi untuk Kecamatan Dayeuhkolot, Baleendah, dan Bojongsoang pada periode 5 Desember 2026 pukul 15.00 WIB hingga 9 Desember 2026 pukul 15.00 WIB.

1. Catatan kejadian banjir yang mencantumkan lokasi, waktu mulai, dan waktu laporan diterima. Jika waktu mulai hanya diketahui sebagai rentang atau tanggal, mohon pertahankan ketelitian yang tersedia.
2. Catatan pemantauan genangan yang mencantumkan area, waktu mulai dan berakhir, serta hasil pantauan. Mohon sertakan periode yang tercatat nihil banjir dan celah atau batas cakupan pemantauan, bila tersedia.

Kami menerima format elektronik yang tersedia. Jika periode tersebut masih berjalan atau datanya belum selesai direkap, mohon informasi kapan catatan dapat diminta atau bagian mana yang sudah tersedia.

Terima kasih atas bantuan Bapak/Ibu.

[PPID Kabupaten Bandung](https://ppid.bandungkab.go.id/)

## Menjalankan audit

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.flood_window_labels
.\.venv\Scripts\python.exe -B -m src.ml.flood_window_labels --evidence 'bukti.csv' --windows 'waktu_prakiraan.csv'
```

`waktu_prakiraan.csv` menggunakan header `district_code,issued_at`. Isi `issued_at` dengan waktu keputusan yang terdokumentasi atau waktu prakiraan tersedia untuk CAIST. Audit menampilkan hash setiap masukan, status label, dan ID sumber yang mendukung hasilnya. Program memeriksa struktur dan konflik. Penelaah memeriksa makna bukti pada dokumen sumber.

- Label `1` memerlukan interval onset yang seluruhnya berada setelah waktu keputusan dan di dalam 72 jam berikutnya.
- Label `0` memerlukan cakupan bebas banjir tanpa celah untuk seluruh 72 jam.
- Status `null` berlaku jika bukti belum cukup, interval onset melintasi batas prakiraan, atau sumber saling bertentangan.

## Kebutuhan untuk evaluasi

Pasangkan arsip prakiraan yang terbukti tersedia pada waktu keputusan dengan label yang ditelaah. Saat membagi data, pertahankan semua baris satu episode di bagian yang sama dan pisahkan jendela 72 jam yang bertumpang tindih di batas periode. Ukur kecukupan bukti positif dan negatif per wilayah dan musim sebelum pelatihan. [Audit penakar hujan dan katalog banjir](bandung_flood_evidence.md)

## Menguji data prakiraan yang tersedia saat keputusan

Jalankan audit berikut untuk memasangkan arsip ECMWF yang diperoleh langsung dengan bukti kejadian.

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.flood_72h_evaluation_inputs
.\.venv\Scripts\python.exe -B -m src.ml.flood_72h_evaluation_inputs --evidence 'bukti.csv' --rows
```

Titik keputusan adalah awal interval hujan satu jam pertama yang sepenuhnya berada setelah pengambilan. Fitur hujan dan label memakai jendela 72 jam yang sama. Waktu ketersediaan arsip dicatat terpisah. Jika beberapa arsip berisi kecamatan dan titik keputusan yang sama, audit memakai pengambilan terbaru yang sudah tersedia pada saat itu. Arsip historis yang diunduh ulang di luar waktu kejadian tetap di luar alur ini.

Status `missing_binary_label_classes` menunjukkan bahwa jendela yang tersedia belum memiliki kedua kelas terverifikasi. Jika kedua kelas tersedia, status `requires_split_validation` meminta penelaahan split waktu, wilayah, dan episode sebelum pelatihan. Skrip menghasilkan data kandidat dan ringkasan audit.

Jendela yang belum melewati akhir 72 jam tetap berstatus `window_pending`. Aturan ini mencegah kasus positif yang diketahui lebih awal ikut dinilai sebelum periode bebas banjir sempat diamati penuh. Waktu batas audit dicantumkan dalam laporan.

## Split dan baseline eksperimen

`src.ml.flood_72h_experiment` memakai batas kalibrasi, batas uji, dan daftar kecamatan yang ditahan sebelum menjalankan pelatihan. Jendela yang melintasi dua fase dikeluarkan. Kecamatan yang ditahan tidak masuk pelatihan maupun kalibrasi. Episode yang muncul di beberapa fase atau partisi yang kehilangan salah satu kelas membuat audit berhenti dengan status `no_go`.

```powershell
.\.venv\Scripts\python.exe -B -m src.ml.flood_72h_experiment --evidence 'bukti.csv' --calibration-start '<waktu ISO dengan offset>' --test-start '<waktu ISO dengan offset>' --holdout-district '<kode kecamatan>'
```

Setelah audit dan rancangan sampel ditelaah, `--run-experiment` membandingkan prevalensi konstan dari data latih dengan regresi logistik dari tiga total hujan 24 jam. Kalibrasi dilakukan pada partisi tersendiri. Laporan menyajikan *average precision* dan Brier pada data uji dalam wilayah yang pernah digunakan dan wilayah yang ditahan.

Jumlah jendela dan jumlah episode perlu dibaca bersama karena beberapa prakiraan dapat mengacu pada banjir yang sama. Hasil eksperimen perlu dievaluasi lebih lanjut sebelum dipakai untuk menetapkan ambang risiko atau menampilkan probabilitas di CAIST.
