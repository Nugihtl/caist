"""Explain the statistics used in CAIST and link to their results."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget


TOPICS = (
    (
        "ranking", "Statistik deskriptif", "Evaluasi Model · Perbandingan peringkat", "Lihat ringkasan peringkat",
        "Statistik deskriptif merangkum data agar pola utamanya mudah dibaca. CAIST menampilkan jumlah kasus, "
        "persentil peringkat, dan persentase masuk 10 besar untuk membandingkan indeks H+1 dengan riwayat BNPB saja.",
        "Pada uji yang ditampilkan, Gabungan H+1 punya persentil rata-rata 89,53 dari skala 0–100. "
        "Karena 100 berarti posisi teratas, nilai ini menunjukkan bahwa lokasi banjir terlapor cenderung "
        "berada dekat bagian atas daftar.",
    ),
    (
        "category", "Kategorisasi skor dengan kuartil", "Prediksi H+1 · Kategori indeks banjir", "Lihat kategori indeks",
        "Kuartil 25%, 50%, dan 75% diambil dari distribusi skor lokasi banjir terlapor pada periode latih. "
        "CAIST memakai tiga batas tersebut untuk mengelompokkan skor menjadi Rendah, Sedang, Tinggi, dan Sangat tinggi.",
        "Skor 3,837 masuk kategori Sangat tinggi karena melewati batas kuartil atas sekitar 3,28. "
        "Kategori menunjukkan posisi skor dalam acuan model dan membantu pengguna membaca daftar prioritas.",
    ),
    (
        "pearson", "Korelasi Pearson", "Evaluasi Model · kolom Pearson", "Lihat hasil Pearson",
        "Pearson mengukur hubungan linear antara dua nilai numerik. CAIST memasangkan total hujan 24 jam "
        "prakiraan ECMWF dengan estimasi CHIRPS untuk kecamatan dan tanggal yang sama.",
        "Pada evaluasi V5 untuk 0–24 jam, Pearson 0,26 menunjukkan hubungan linear positif pada sampel. "
        "Jumlah hujan yang lebih besar di satu sumber cenderung disertai jumlah yang lebih besar di sumber lain.",
    ),
    (
        "spearman", "Korelasi Spearman", "Evaluasi Model · kolom Spearman", "Lihat hasil Spearman",
        "Spearman mengurutkan catatan hujan dari paling kering ke paling basah pada masing-masing sumber, "
        "lalu mengukur apakah kedua urutan itu cenderung bergerak searah.",
        "Pada evaluasi V5 untuk 0–24 jam, Spearman 0,44 menunjukkan bahwa kecamatan–hari yang menempati "
        "peringkat lebih basah menurut ECMWF juga cenderung menempati peringkat lebih basah menurut CHIRPS.",
    ),
    (
        "kendall", "Korelasi Kendall tau-b", "Evaluasi Model · kolom Kendall τ-b", "Lihat hasil Kendall",
        "Kendall membandingkan dua catatan sekaligus. Satu perbandingan searah jika ECMWF dan CHIRPS "
        "sepakat catatan mana yang lebih basah. Varian tau-b memperhitungkan nilai hujan yang seri.",
        "Pada evaluasi V5, Kendall 0,32 untuk 0–24 jam diperoleh dari 156 catatan kecamatan–hari yang "
        "memiliki data di kedua sumber. Pada skala −1 sampai +1, nilai positif menunjukkan kecenderungan "
        "urutan yang searah di sampel tersebut.",
    ),
    (
        "histogram", "Histogram galat hujan", "Evaluasi Model · Histogram galat hujan", "Lihat histogram galat",
        "Histogram mengelompokkan selisih hujan ECMWF dan CHIRPS ke dalam rentang milimeter. "
        "Tinggi batang menunjukkan jumlah pasangan kecamatan–hari dalam tiap rentang.",
        "Batang di kiri garis 0 mm mewakili prakiraan yang lebih kering dari CHIRPS. Batang di kanan "
        "mewakili prakiraan yang lebih basah. Pilih lead lain untuk membandingkan pola galat dengan skala yang sama.",
    ),
    (
        "wilcoxon", "Uji Wilcoxon signed-rank", "Evaluasi Model · Uji Wilcoxon signed-rank", "Lihat hasil Wilcoxon",
        "Uji ini membandingkan galat absolut ECMWF dan rata-rata hujan historis terhadap CHIRPS pada kasus yang sama. "
        "CAIST merangkum satu selisih rata-rata per kelompok kejadian, lalu memberi peringkat pada besar selisih "
        "dan memperhitungkan tandanya.",
        "Median selisih negatif menunjukkan ECMWF cenderung lebih dekat ke CHIRPS. "
        "P-value menilai seberapa tidak lazim hasil peringkat tersebut bila distribusi selisih simetris di sekitar nol, "
        "dengan asumsi kelompok independen. CAIST menyesuaikan p-value untuk tiga lead yang diuji.",
    ),
)


class StatisticsPage(QWidget):
    implementation_requested = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("pageScrollArea")
        self.scroll_area.setWidgetResizable(True)
        root.addWidget(self.scroll_area)

        content = QWidget()
        content.setObjectName("pageContainer")
        self.scroll_area.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(20, 12, 20, 16)
        layout.setSpacing(10)

        for key, name, destination, action, explanation, example in TOPICS:
            card = QFrame()
            card.setObjectName("dataPanel")
            body = QVBoxLayout(card)
            body.setContentsMargins(16, 12, 16, 12)
            body.setSpacing(8)
            title = QLabel(name)
            title.setObjectName("sectionTitle")
            body.addWidget(title)

            for text in (explanation, example):
                detail = QLabel(text)
                detail.setObjectName("pageDetail")
                detail.setWordWrap(True)
                body.addWidget(detail)

            footer = QHBoxLayout()
            location = QLabel(destination)
            location.setObjectName("dataFieldLabel")
            location.setWordWrap(True)
            footer.addWidget(location, stretch=1)
            button = QPushButton(action)
            button.setObjectName(f"statisticsLink_{key}")
            button.clicked.connect(lambda checked=False, target=key: self.implementation_requested.emit(target))
            footer.addWidget(button, alignment=Qt.AlignmentFlag.AlignVCenter)
            body.addLayout(footer)
            layout.addWidget(card)
        layout.addStretch()
