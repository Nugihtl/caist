# CAIST — Audit forensik dan rekonsiliasi koordinat kecamatan

**Putusan: NO-GO untuk akuisisi Open-Meteo.** CSV asli berisi 68 titik yang berada di kecamatan yang benar dan 12 yang berada di kecamatan lain. Tujuh kandidat BPS menaikkan hasil simulasi menjadi 75/80 pada kedua versi batas, tetapi belum disetujui sebagai pengganti. Lima kecamatan belum memiliki kandidat terverifikasi. Tidak ada koordinat yang digeser, diganti dalam file sumber, atau dikirim ke API.

## Sumber dan metode

- [CSV koordinat asli](../../koordinat_kecamatan_bandung_raya.csv) memiliki 80 baris dan kolom `No`, `Kecamatan`, `Wilayah Administratif`, `Lintang (Latitude)`, serta `Bujur (Longitude)`. `No` bukan kode kecamatan. Ejaan, wilayah administratif, nomor urut, dan teks lintang/bujur asli dipertahankan dalam hasil audit. Kolom lintang dan bujur dibaca sebagai derajat desimal; jika ditukar, seluruh nilai lintang berada di luar ±90°. CSV tidak mendeklarasikan datum atau asal titik.
- [Batas kanonis Stage 4](../../processed/spatial/batas_kecamatan_bandung_raya.geojson) mendeklarasikan OGC CRS84 dan berisi 80 MultiPolygon. [BIG 2026](../../big_kecamatan_bandung_raya_2026.geojson) berisi 79 Polygon dan satu MultiPolygon. Kedua layer terbaca sebagai EPSG:4326, memiliki himpunan 80 kode yang sama, dan seluruh geometri valid, tidak kosong, serta tidak null. BIG 2026 hanya dipakai sebagai pembanding.
- Pencocokan administratif menggunakan pasangan nama kecamatan dan induk, tanpa fuzzy matching. Alias eksplisit: `Astanaanyar` → `Astana Anyar`, `Kabupaten Bandung` → `Bandung`, dan `Kab. Bandung Barat` → `Bandung Barat`. Hasilnya 80 kode unik dan 80 pasangan koordinat unik, tanpa koordinat kosong.
- Uji spasial memakai `contains` untuk interior poligon dengan X=bujur dan Y=lintang, dengan asumsi bahwa koordinat CSV kompatibel dengan CRS84. Setiap titik asli berada di interior tepat satu poligon pada tiap layer. Jarak adalah jarak terpendek ke garis batas kecamatan yang diharapkan, dihitung dalam EPSG:32748 dan dibulatkan ke 0,1 m untuk pelaporan. Angka ini bukan ketelitian posisi atau survei.
- Uji pembulatan membuat kotak dengan lebar setengah satu langkah digit terakhir **per sumbu** (misalnya ±0.0005° untuk tiga desimal dan ±0.005° untuk dua desimal). Lintang asli memiliki 75 nilai dengan tiga desimal dan lima dengan dua; bujur memiliki 79 dan satu. Kotak ini menguji sensitivitas terhadap pembulatan, bukan membuktikan akurasi, proses pembulatan, atau datum sumber. Hilangnya nol akhir di CSV dapat membuat kotak konservatif.

## Temuan per titik yang gagal

Poligon aktual pada tabel sama menurut kode di kedua versi. `Dekat` berarti kotak pembulatan dapat mencapai poligon yang diharapkan, bukan sekadar bahwa jaraknya kecil.

| Kecamatan dan kode yang diharapkan | Lintang | Bujur | Poligon aktual | Jarak Stage 4 / BIG 2026 (m) | Dekat? | Interpretasi |
|---|---:|---:|---|---:|---|---|
| Bandung Kulon `32.73.15` | -6.925 | 107.562 | Cimahi Selatan `32.77.01` | 163,5 / 163,5 | Tidak | Lintas kota; pembulatan tidak cukup. |
| Batununggal `32.73.12` | -6.932 | 107.628 | Lengkong `32.73.13` | 791,7 / 791,8 | Tidak | Hampir 0,8 km di luar pada kedua versi. |
| Buahbatu `32.73.22` | -6.945 | 107.643 | Kiaracondong `32.73.16` | 3,5 / 6,0 | Ya | Pembulatan mungkin; perlu nilai sumber sebelum pembulatan. |
| Mandalajati `32.73.30` | -6.908 | 107.677 | Arcamanik `32.73.24` | 357,4 / 357,8 | Tidak | Titik di Arcamanik pada kedua versi; pembulatan tidak cukup. |
| Rancasari `32.73.23` | -6.949 | 107.662 | Buahbatu `32.73.22` | 54,8 / 41,3 | Ya | Jarak berubah antarversi, asosiasi tidak; pembulatan mungkin. |
| Regol `32.73.11` | -6.941 | 107.606 | Astana Anyar `32.73.10` | 96,7 / 95,9 | Tidak | Relatif dekat, tetapi kotak tiga desimal tidak mencapai Regol. |
| Ujungberung `32.73.26` | -6.917 | 107.697 | Cinambo `32.73.29` | 329,3 / 327,9 | Tidak | Kedua versi menempatkannya di Cinambo; pembulatan tidak cukup. |
| Cilengkrang `32.04.07` | -6.89 | 107.712 | Ujungberung `32.73.26` | 16,3 / 16,3 | Ya | Pembulatan mungkin, bahkan jika diuji dengan tiga desimal pada kedua sumbu. |
| Pameungpeuk `32.04.14` | -7.015 | 107.603 | Baleendah `32.04.32` | 241,5 / 241,5 | Tidak | Induk sesuai, tetapi titik di kecamatan tetangga. |
| Cipongkor `32.17.12` | -7.009 | 107.422 | Sindangkerta `32.17.14` | 4.295,9 / 4.086,6 | Tidak | Versi batas mengubah jarak, tetapi keduanya lebih dari 4 km di luar. |
| Parongpong `32.17.02` | -6.798 | 107.575 | Cisarua `32.17.03` | 257,0 / 257,0 | Tidak | Jarak dan asosiasi sama pada kedua versi. |
| Rongga `32.17.13` | -7.043 | 107.311 | Gununghalu `32.17.15` | 3.460,3 / 3.456,1 | Tidak | Selisih sekitar 3,46 km tidak konsisten dengan pembulatan biasa. |

Sembilan titik tidak dapat dijelaskan oleh pembulatan biasa. Penyebab asalnya—salah salin, geocoding, atau pemilihan objek yang berbeda—tidak dapat dipastikan karena CSV tidak memuat provenance. Tidak ada bukti bahwa kegagalan disebabkan geometri rusak atau sumbu terbalik. Datum sumber belum terkonfirmasi.

**Status titik asli:** `VERIFIED` 68 (asosiasi spasial saja, bukan konfirmasi kantor); `NEEDS_SOURCE_CONFIRMATION` 3 (Buahbatu, Rancasari, Cilengkrang); `NEEDS_COORDINATE_CORRECTION` 9; `GEOMETRY_OR_CRS_ISSUE` 0. Dari 68 yang cocok pada nilai tercatat, kotak pembulatan **Astanaanyar, Panyileukan, Bojongsoang, dan Katapang** juga menyentuh batas yang diharapkan pada kedua versi. Ini catatan sensitivitas tambahan, bukan kegagalan titik tercatat.

## Proposal BPS, bukan pengganti yang disetujui

Sumber: [BPS Kota Bandung — Koordinat dan Ketinggian Menurut Kecamatan](https://bandungkota.bps.go.id/id/statistics-table/2/NTcjMg==/koordinat-dan-ketinggian-menurut-kecamatan-di-kota-bandung.html), tahun 2024, bersumber dari Potensi Kelurahan. Lintang Selatan ditulis sebagai nilai negatif; pasangan tetap pada dua desimal yang dipublikasikan. Angka ini merupakan referensi wilayah, bukan koordinat gedung kantor yang terverifikasi. Penghitungan ini menggunakan nilai sumber yang dicatat pada audit sebelumnya, tanpa mengambil ulang data eksternal.

| Kecamatan | Usulan lintang | Usulan bujur | Jarak dari dalam ke batas Stage 4 / BIG 2026 (m) |
|---|---:|---:|---:|
| Bandung Kulon | -6.93 | 107.57 | 461,5 / 461,5 |
| Batununggal | -6.94 | 107.64 | 243,9 / 248,8 |
| Buahbatu | -6.96 | 107.67 | 194,0 / 196,7 |
| Mandalajati | -6.90 | 107.68 | 556,8 / 557,5 |
| Rancasari | -6.95 | 107.68 | 255,1 / 254,4 |
| Regol | -6.95 | 107.61 | **3,5 / 2,6** |
| Ujungberung | -6.91 | 107.70 | 188,9 / 188,9 |

Ketujuh titik lolos `contains` pada angka nominal, tetapi **tidak satu pun** memiliki kotak pembulatan dua desimal yang seluruhnya berada di kecamatan yang benar pada kedua layer. Prioritaskan konfirmasi titik **Regol**, yang hanya beberapa meter dari batas. Nilai presisi lebih tinggi tidak boleh dibuat dengan menambah digit buatan.

## Lima kecamatan belum terselesaikan

| Kecamatan | Rujukan untuk tindak lanjut | Yang masih diperlukan |
|---|---|---|
| Cilengkrang | [PPID Kabupaten Bandung — Cilengkrang](https://ppid.bandungkab.go.id/site/department/id/47) | Nilai sumber yang belum dibulatkan atau titik kantor dengan identitas objek terverifikasi. |
| Pameungpeuk | [PPID Kabupaten Bandung — Pameungpeuk](https://ppid.bandungkab.go.id/site/department/id/57) | Koordinat yang terkait dengan alamat resmi badan publik. |
| Cipongkor | [Direktori Pemkab Bandung Barat](https://bandungbaratkab.go.id/instansi/kecamatan), Jl. PLTA Saguling No. 1, Sarinagen | Koordinat kantor resmi. |
| Parongpong | [Direktori Pemkab Bandung Barat](https://bandungbaratkab.go.id/instansi/kecamatan), Jl. Kolonel Masturi No. 291, Cihanjuang Rahayu | Koordinat kantor resmi. |
| Rongga | [Direktori Pemkab Bandung Barat](https://bandungbaratkab.go.id/instansi/kecamatan), Jl. Lebaksaat, Cibedug, Rongga | Koordinat resmi dengan identitas gedung dan desa yang terkonfirmasi. |

Rujukan alamat tidak diperlakukan sebagai koordinat. Tidak ada titik usulan untuk lima kecamatan ini.

## Validasi terpisah dan keluaran

| Pengujian | Asosiasi Stage 4 | Asosiasi BIG 2026 | Gagal | Pasangan koordinat duplikat |
|---|---:|---:|---:|---:|
| CSV asli | 68/80 | 68/80 | 12 | 0 |
| Simulasi di memori: 7 kandidat BPS + 73 titik asli | 75/80 | 75/80 | 5 | 0 |

Identitas, nilai asli, dan kode poligon aktual untuk 12 kegagalan sama dengan [audit akuisisi sebelumnya](../run_20261202T175343128617Z/metadata/coordinate_validation_issues.csv). Tidak ada perubahan hasil pokok dari Plan mode. Audit ini menyimpan jarak dan sensitivitas pembulatan secara eksplisit untuk seluruh 80 titik pada kedua layer. Simulasi tidak diekspor sebagai input produksi.

- [`coordinate_audit_all_80.csv`](coordinate_audit_all_80.csv): 80 titik asli dan hasil kedua overlay.
- [`coordinate_issues_12.csv`](coordinate_issues_12.csv): 12 kegagalan, interpretasi penyebab dan status tindak lanjut.
- [`coordinate_correction_proposals.csv`](coordinate_correction_proposals.csv): 7 proposal BPS, masing-masing berstatus `PROPOSED_NOT_APPROVED`.

SHA-256 CSV asli, kedua GeoJSON, SQLite, dan CSV isu dari run sebelumnya sama sebelum dan sesudah penghitungan. Tidak ada perubahan pada pipeline akuisisi. Tinjau proposal dan kumpulkan bukti untuk lima titik yang belum selesai; setelah itu, validasi input yang disetujui sampai **80/80** sebelum mempertimbangkan akuisisi.
