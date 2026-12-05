# Validasi koordinat Open-Meteo

- Sumber: `data\koordinat_kecamatan_bandung_raya.csv`.
- Batas: `data\processed\spatial\batas_kecamatan_bandung_raya.geojson` (`TASWIL1000020221227_DATA_BATAS_DESAKELURAHAN`).
- Referensi: Latitude/longitude berlabel eksplisit dalam derajat. Untuk overlay, keduanya diperlakukan sebagai koordinat geografis yang kompatibel dengan CRS84 Stage 4, tanpa reproyeksi atau penggeseran.
- CRS yang dideklarasikan CSV: tidak tercantum.
- Baris CSV: **80**.
- Kode kecamatan unik: **80**.
- Cocok dengan poligon: **80**.
- Pasangan koordinat unik: **80**.
- Koordinat kosong: **0**.
- Pasangan duplikat: **0**.
- Di dalam poligon sendiri: **68**.
- Koordinat valid: **68**.
- Baris CSV gagal: **12**.
- Batch layak dikirim: **0**.
- Kecamatan dengan kandidat sungai OSM: **69**.
- Tanpa segmen OSM `river`/`stream` yang sesuai: Nagreg, Cikancung, Paseh, Cisarua, Cikalongwetan, Cipeundeuy, Ngamprah, Cipatat, Padalarang, Rongga, Cimahi Tengah.

**BLOKIR API:** koreksi sumber perlu ditinjau; tidak ada titik yang dipindah.

| Kecamatan | Lat asli | Lon asli | Masalah | Kode poligon yang memuat |
|---|---:|---:|---|---|
| Bandung Kulon | -6.925 | 107.562 | point_outside_expected_polygon | 32.77.01 |
| Batununggal | -6.932 | 107.628 | point_outside_expected_polygon | 32.73.13 |
| Buahbatu | -6.945 | 107.643 | point_outside_expected_polygon | 32.73.16 |
| Mandalajati | -6.908 | 107.677 | point_outside_expected_polygon | 32.73.24 |
| Rancasari | -6.949 | 107.662 | point_outside_expected_polygon | 32.73.22 |
| Regol | -6.941 | 107.606 | point_outside_expected_polygon | 32.73.10 |
| Ujungberung | -6.917 | 107.697 | point_outside_expected_polygon | 32.73.29 |
| Cilengkrang | -6.89 | 107.712 | point_outside_expected_polygon | 32.73.26 |
| Pameungpeuk | -7.015 | 107.603 | point_outside_expected_polygon | 32.04.32 |
| Cipongkor | -7.009 | 107.422 | point_outside_expected_polygon | 32.17.14 |
| Parongpong | -6.798 | 107.575 | point_outside_expected_polygon | 32.17.03 |
| Rongga | -7.043 | 107.311 | point_outside_expected_polygon | 32.17.15 |

Kandidat sungai: titik tengah segmen interior OSM (utamakan `river`, lalu `stream`); bukan stasiun atau jaminan bahwa GloFAS memilih sungai itu. Kanal tidak dipakai. Sampel tidak pernah mengganti koordinat administratif.
