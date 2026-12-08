# Uji historis H+1 di 611 desa dan kelurahan

CAIST berhasil menghitung dan mengurutkan seluruh 611 desa dan kelurahan untuk 37 tanggal laporan. Hasil uji 2026 belum menunjukkan bahwa prakiraan hujan menambah kemampuan untuk menemukan desa yang dilaporkan banjir. Bukti untuk menampilkan peringatan H+1 pada seluruh peta masih belum cukup.

## Data dan cara uji

- Nama desa dalam arsip olahan BNPB dipasangkan dengan kode ADM4 jika namanya unik di kecamatan asal. Riwayat sampai **31 Desember 2023** dihitung sekali per desa dan tanggal, lalu ditambah satu untuk setiap wilayah. Sebelum periode uji, 90 dari 611 wilayah memiliki setidaknya satu laporan dalam riwayat tersebut. Hari atau lokasi tanpa laporan berstatus **belum diketahui**.
- Model belajar dari **27 tanggal pada 2024–2025** dengan 81 pasangan desa–tanggal terlapor dalam 21 kelompok kejadian. Sebanyak 81 dari 93 pasangan kecamatan–tanggal di periode latih dapat dipasangkan dengan nama desa. Hasil diuji pada **10 tanggal pada 2026** dengan 22 pasangan desa–tanggal terlapor di 16 wilayah dalam 9 kelompok kejadian. Tanggal yang berjarak paling banyak tiga hari masuk kelompok yang sama.
- Prakiraan ECMWF IFS diinisialisasi pukul 07.00 WIB sehari sebelum target. Dua masukan yang diuji ialah hujan prakiraan untuk sisa 17 jam hari acuan dan hujan prakiraan 24 jam hari target. Waktu publikasi historis run tersebut belum terverifikasi. Sebanyak 255 paket sel–run dipakai ulang dari arsip V5 dan 2.409 paket dilengkapi dari Open-Meteo. Semua 37 tanggal memiliki cakupan lengkap. [Open-Meteo Single Runs](https://open-meteo.com/en/docs/single-runs-api)
- Nilai hujan setiap wilayah memakai luas perpotongan batas desa dengan sel model. Ada 72 sel ECMWF beresolusi sekitar 9 km yang mencakup Bandung Raya. Sebanyak 244 wilayah memakai satu sel saja. Sejumlah desa mendapatkan nilai hujan identik karena berbagi sel. [Batas administrasi BIG](https://geoservices.big.go.id/rbi/rest/services/BATASWILAYAH/BATAS_DESAKEL_AR/MapServer)

## Hasil pada periode uji 2026

Setiap tanggal memiliki 611 wilayah pembanding. Ketiga metode diperiksa pada kejadian, tanggal, dan cakupan wilayah yang sama. Metrik dirata-ratakan per tanggal lalu per kelompok kejadian. Peringkat seri berbagi posisi dan kredit untuk masuk 10 besar.

| Metode | Persentil peringkat lokasi terlapor ↑ | Lokasi terlapor masuk 10 besar ↑ | Perubahan log score vs. riwayat ↑ |
| --- | ---: | ---: | ---: |
| Riwayat laporan | 85,86 | 46,53% | Pembanding |
| Riwayat × hujan hari target | 85,71 | 40,97% | −0,0183 |
| Riwayat dengan bobot hujan dari data latih | 85,86 | 46,53% | 0,0000 |

Model memberi bobot nol pada kedua masukan hujan. Peringkat hasil model sama dengan riwayat laporan pada seluruh tanggal uji. Aturan perkalian ditampilkan sebagai pembanding terhadap pendekatan pilot, memakai riwayat yang sama dengan dua metode lain dan batas bawah hujan 0,01 mm agar log score dapat dihitung. Log score mengukur seberapa besar bobot relatif yang diberikan kepada lokasi terlapor di antara wilayah pembanding. Sembilan kelompok uji berada di bawah batas sepuluh kelompok yang dipakai protokol untuk menghitung interval bootstrap.

Sebanyak 16 dari 22 pasangan desa–tanggal terlapor berada di luar pilot. Pada kelompok ini aturan perkalian menghasilkan log score sedikit lebih tinggi (+0,0754), dengan porsi lokasi di 10 besar yang sama (38,75%). Pada pembanding dalam kecamatan yang sama, bobot hujan hasil pelatihan juga nol. Hasil per kabupaten/kota dan per tanggal ada di [laporan audit](../experiments/h1_village_validation/2026/results/report.json).

| Wilayah | Pasangan desa–tanggal terlapor pada uji |
| --- | ---: |
| Kabupaten Bandung | 19 |
| Kabupaten Bandung Barat | 0 |
| Kota Bandung | 1 |
| Kota Cimahi | 2 |

Satu pemeriksaan tambahan memakai laporan banjir **Gudangkahuripan, Lembang, 23 Mei 2026** yang menyebut tanggal dan lokasi secara jelas. Tanggal itu sudah ada dalam arsip prakiraan uji. Wilayah ini berada di peringkat seri 351 dengan riwayat, peringkat 255 dengan aturan perkalian, serta peringkat seri 351 dengan model yang dilatih. Laporan tersebut diperiksa terpisah dari sampel BNPB yang sudah dibekukan. [Ayo Bandung, 23 Mei 2026](https://www.ayobandung.com/bandung-raya/7917163691/hujan-ekstrem-terjang-lembang-tiga-rw-di-gudangkahuripan-dilanda-banjir) · [Media Indonesia, 25 Mei 2026](https://mediaindonesia.com/nusantara/893663/cuaca-ekstrem-dua-desa-di-lembang-dikepung-longsor-dan-banjir)

Persentase di tabel mengukur posisi lokasi yang dilaporkan pada hari kejadian. Peluang banjir pada suatu tanggal dan tingkat alarm palsu memerlukan pengamatan yang mencakup hari kejadian serta hari yang terverifikasi bebas banjir. Cakupan laporan yang terkonsentrasi di Kabupaten Bandung dan resolusi hujan membatasi kesimpulan per desa.

## Hasil yang dapat dibuka

- [Peringkat 611 wilayah untuk 10 tanggal uji](../experiments/h1_village_validation/2026/results/rankings.csv). Kolom `reported_flood` memakai `reported` dan `unknown`. Semakin kecil nomor peringkat, semakin tinggi prioritas dalam perbandingan.
- [Protokol uji yang dibekukan sebelum pengambilan data](../experiments/h1_village_validation/2026/design/protocol.json).
- [Laporan audit dan metrik lengkap](../experiments/h1_village_validation/2026/results/report.json).

Rencana asli, arsip mentah API, dan percobaan pengambilan berada di folder studi lokal. Perintah berikut memeriksa ulang arsip yang sama dan membuat keluaran baru. Kolektor melanjutkan pengambilan hanya untuk sel yang masih dibutuhkan.

```powershell
$CaistVillageStudy = "study_20261207T075732908037Z_bf9787d9dfc3"
.\.venv\Scripts\python.exe -B -m src.data.h1_village_validation_runs collect $CaistVillageStudy
.\.venv\Scripts\python.exe -B -m src.ml.h1_village_validation $CaistVillageStudy
```
