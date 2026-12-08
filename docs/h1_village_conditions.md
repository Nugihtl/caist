# Uji data wilayah dan sungai untuk prediksi H+1 desa

Empat jenis data berhasil diperoleh. Elevasi dan tutupan lahan mencakup 611 desa dan kelurahan. Pengukuran tinggi muka air dan debit dapat dipasangkan untuk 16 desa dan kelurahan yang memiliki pos di dalam batasnya. Model percobaan dapat menerima semuanya untuk wilayah dan tanggal yang didukung pengukuran.

## Data yang tersedia

| Masukan | Cakupan yang diperiksa | Sumber |
| --- | --- | --- |
| Elevasi | 611 dari 611 wilayah. Dipakai persentil ke-10 elevasi dalam batas tiap wilayah, dalam meter. | [BIG DEMNAS](https://big.go.id/content/produk/demnas) |
| Tutupan lahan | 611 dari 611 wilayah. Dipakai proporsi kelas lahan terbangun dari citra tahun 2021. | [ESA WorldCover 2021 v200](https://esa-worldcover.org/en/data-access) |
| Tinggi muka air | 206 pembacaan pos pada 12 tanggal permintaan. Lokasi 18 pos cocok dengan 16 wilayah. | [FFWS BBWS Citarum](https://ffws-bbwscitarum.id/page/waterlevel/waterlevel) |
| Debit sungai | 178 pembacaan berpasangan dengan tinggi muka air pada 10 dari 12 tanggal permintaan, pada 18 pos tersebut. | [FFWS BBWS Citarum](https://ffws-bbwscitarum.id/page/waterlevel/waterlevel) |

DEMNAS lokal diolah pada grid sekitar 30 meter. Untuk ubin lokal yang CRS-nya kosong, ekstraksi mengikuti CRS geografis layanan DEMNAS. WorldCover memakai grid aslinya. Luas poligon yang terwakili piksel sah dihitung untuk setiap fitur, dengan batas cakupan 95% untuk pemakaian. Semua desa dan kelurahan lolos pemeriksaan ini. [Rekaman fitur per desa dan asal data](../experiments/h1_village_conditions/terrain_20261207T083340470607Z_b0beba6ab618.json)

Riwayat pos diambil dari layanan FFWS yang dipakai antarmuka publik BBWS. Endpoint SIH3 yang digunakan Monitoring sempat mengembalikan HTTP 502 saat pemeriksaan. Setiap pasangan tinggi muka air dan debit harus berasal dari pos yang sama pada **07.00 WIB sehari sebelum tanggal target**. Tanggal target dipilih dari rencana uji sebelumnya yang menyebut lokasi banjir terlapor pada desa berpos. Dua tanggal 2024 memiliki tinggi muka air yang cocok dan debit yang belum ditemukan. Waktu publikasi historis pengukuran belum terverifikasi.

Pos ditetapkan ke satu wilayah berdasarkan koordinat dan poligon BIG. Apabila terdapat lebih dari satu pos di satu wilayah, pos dipilih berdasarkan kelengkapan tanggal latih. Skala tinggi muka air dan debit juga dihitung dari pengamatan latih setiap pos karena acuan tinggi dan besar debitnya dapat berbeda antarpos. Nilai pos tidak diteruskan ke desa lain melalui perkiraan jarak.

## Hasil percobaan

Pada **611 wilayah**, evaluasi mengulang 10 tanggal 2026 yang sudah pernah diuji, dengan 22 pasangan desa–tanggal terlapor. Elevasi dan tutupan lahan menaikkan persentil peringkat dari **85,86** menjadi **90,15**, sementara porsi lokasi terlapor di 10 besar tetap **46,53%**. Persentil lebih besar berarti lokasi terlapor cenderung lebih dekat ke posisi teratas. Bobot hujan pada model gabungan regional kembali nol.

Pada **16 wilayah berpos**, data lengkap untuk 5 tanggal latih (6 pasangan desa–tanggal terlapor) dan 5 tanggal uji (6 pasangan desa–tanggal, 3 wilayah terlapor). Kedua model memakai lokasi dan tanggal yang sama.

| Masukan model | Persentil peringkat rata-rata lokasi terlapor |
| --- | ---: |
| Riwayat BNPB | 80,67 |
| Riwayat, elevasi, tutupan lahan, dan prakiraan hujan | 86,67 |
| Seluruh masukan di atas dan tinggi muka air serta debit | 86,67 |

Bobot tinggi muka air dan debit hasil pelatihan sama-sama nol. Tidak ada perubahan pada 80 baris peringkat desa–tanggal setelah kedua masukan sungai ditambahkan, dibandingkan model dengan riwayat, elevasi, tutupan lahan, dan hujan. Contohnya untuk target 10 April 2026, pos Dayeuhkolot yang terpetakan ke Andir mencatat **6,10 m** dan **188,12 m³/s** sehari sebelumnya. Andir berada di urutan 1 di ketiga model. [Laporan, koefisien, dan peringkat per tanggal](../experiments/h1_village_conditions/combined_test_20261207T084543530124Z_df0d079918f8.json)

Hasilnya masih bersifat eksploratif karena tanggal evaluasi 2026 digunakan ulang, dan jumlah tanggal dengan pengukuran pos yang bisa dibandingkan terbatas. Wilayah tanpa laporan berstatus belum diketahui. Penilaian ini menunjukkan urutan lokasi terlapor pada hari kejadian. Untuk penerapan sebagai prediksi besok di seluruh Dashboard, model masih perlu menunjukkan peningkatan pada tanggal uji baru dengan cakupan pengukuran yang memadai.


Peta aplikasi memakai [peringkat model H+1 gabungan](h1_unified.md). Rekaman uji di atas tersedia untuk audit historis.

## Menjalankan ulang

Perintah pengambilan data mengarsipkan respons FFWS dari tanggal yang belum tersimpan. Perintah evaluasi membaca arsip tersebut dan menyimpan laporan baru. Untuk menghasilkan ulang fitur raster, jalankan `python -m src.data.h1_village_land` dengan Python dari lingkungan proyek.

```powershell
$CaistVillageStudy = "study_20261207T075732908037Z_bf9787d9dfc3"
$CaistTerrain = "experiments/h1_village_conditions/terrain_20261207T083340470607Z_b0beba6ab618.json"
.\.venv\Scripts\python.exe -B -m src.data.h1_village_ffws $CaistVillageStudy
.\.venv\Scripts\python.exe -B -m src.ml.h1_village_conditions $CaistVillageStudy $CaistTerrain --include-ffws
```
