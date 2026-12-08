# Penyegaran data Monitoring

## Pengamatan BBWS Citarum

Buka **Monitoring → Pengamatan stasiun** dan pilih **Ambil data stasiun**. CAIST membaca dua feed publik SIH3. Pemilihan wilayah memakai koordinat pos dan poligon kecamatan Stage 4. Pos di luar Bandung Raya atau dengan pencocokan ambigu dikeluarkan. [Portal Monitoring SIH3](https://sih3.wscitarum.id/monitoring)

Tabel menampilkan waktu pembacaan tiap pos dalam WIB, curah hujan dalam mm/hari, tinggi muka air dalam m, dan debit dalam m³/s. Waktu sumber tanpa offset ditafsirkan sebagai waktu lokal portal di WIB. Tanda `—` berarti pembacaan tidak tersedia. Cakupan bergantung pada pos yang mengirim data saat permintaan.

## Arsip prakiraan

Dari root CAIST, jalankan perintah ini untuk mengambil satu snapshot ECMWF dan menyalinnya ke arsip Monitoring setelah pemeriksaan V3.

```powershell
.\.venv\Scripts\python.exe -B scripts/acquire_ecmwf_grid.py --live --forecast-hours 74 --archive
```

Jika publikasi gagal setelah pengambilan berhasil, gunakan ID snapshot dari output untuk menjalankan kembali `scripts/archive_ecmwf_forecasts.py ingest-v3 <ID-snapshot>`. Untuk siklus BMKG, gunakan `scripts/collect_bmkg.py --collect-weather --admin-id <ID-audit> --smoke-id <ID-uji>`. Jika pengambilan terputus, lanjutkan run yang sama dengan `--collect-weather --run-id <ID-run>`. [Panduan kolektor BMKG](../README.md#arsip-prakiraan-di-monitoring)

Kedua perintah dapat dipanggil melalui Windows Task Scheduler dengan folder awal di root CAIST. Atur agar satu proses per sumber berjalan pada waktu yang sama, simpan keluaran dan status keluar, serta periksa frekuensi pengambilan terhadap batas layanan data. Jadwal perlu dikonfigurasi di komputer yang akan mengarsipkan data.

Data Online BMKG menyediakan hujan harian RR dengan waktu pengamatan 07.00 waktu setempat. Unduhan historis melalui portal memerlukan akses pengguna. Pembacaan pos SIH3 saat ini belum memberikan cakupan historis untuk membuktikan periode bebas banjir. [Data Online BMKG](https://dataonline.bmkg.go.id/faq)

Jadwal ini memperbarui arsip cuaca untuk Monitoring dan masukan hujan ECMWF untuk model H+1. Peringkat di Dashboard dan Prediksi H+1 juga membaca pembacaan FFWS pada hari acuan. [Cara kerja H+1](h1_unified.md)

## Peringatan cuaca BMKG

Jika sebagian tautan CAP tidak tersedia, halaman Monitoring menyediakan akses ke halaman peringatan resmi Jawa Barat. Peringatan cuaca memiliki periode berlaku sendiri dan dipakai sebagai konteks cuaca. [Peringatan BMKG Jawa Barat](https://www.bmkg.go.id/peringatan-dini/curah-hujan/nowcasting/32)

## Pengarsipan di Windows

`scripts/refresh_forecasts.ps1` memakai `.venv` dari lokasi repositori, mencegah dua runner untuk sumber yang sama berjalan serentak, dan menyimpan keluaran, pesan galat, serta kode keluar di `logs/forecasts`.

| Tugas Windows | Waktu setempat WIB |
| --- | --- |
| `CAIST Forecast ECMWF` | 08.00 dan 20.00 |
| `CAIST Forecast BMKG` | 08.15 dan 20.15 |

Konfigurasi 6 Desember 2026 memakai akun Windows pengguna yang sedang masuk. Pengambilan berjalan saat komputer tersedia dan akun tersebut masuk. Frekuensi BMKG mengikuti dua pembaruan per hari yang dipublikasikan sumber. Pantau ruang simpan karena setiap pengambilan menambah arsip lokal. [Spesifikasi prakiraan terbuka BMKG](https://data.bmkg.go.id/prakiraan-cuaca/)

```powershell
.\scripts\refresh_forecasts.ps1 -Provider ECMWF -Plan
.\scripts\refresh_forecasts.ps1 -Provider BMKG -AdminId '<ID-audit>' -SmokeId '<ID-uji>' -Plan
Get-ScheduledTask -TaskName 'CAIST Forecast *' | Get-ScheduledTaskInfo
```
