"""Jendela utama aplikasi CAIST dengan navigasi QStackedWidget.

Menyatukan sidebar, header, dan halaman utama dalam satu
antarmuka desktop yang modular dan konsisten.
"""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from config.settings import APP_DIR, WINDOW_HEIGHT, WINDOW_TITLE, WINDOW_WIDTH
from app.widgets.header import HeaderWidget
from app.widgets.sidebar import SidebarWidget

from app.pages.credit_page import CREDIT_DESCRIPTION, CREDIT_TITLE, CreditPage
from app.pages.dashboard_page import DashboardPage
from app.pages.evaluation_page import EvaluationPage
from app.pages.monitoring_page import MonitoringPage
from app.pages.prediction_page import PredictionPage
from app.pages.region_page import RegionPage
from app.pages.statistics_page import StatisticsPage
from src.database.ui_readers import load_ui_snapshot


def configure_theme(app: QApplication) -> None:
    """Samakan palet widget dan popup Qt dengan tema terang CAIST."""
    app.setStyle("Fusion")
    palette = QPalette(QColor("#ffffff"), QColor("#f1f5f9"))
    role = QPalette.ColorRole
    for color_role, color in (
        (role.WindowText, "#1e293b"),
        (role.Text, "#1e293b"),
        (role.ButtonText, "#1e293b"),
        (role.Base, "#ffffff"),
        (role.AlternateBase, "#f8fafc"),
        (role.Highlight, "#e0f2f1"),
        (role.HighlightedText, "#1e3a5f"),
        (role.Link, "#075985"),
    ):
        palette.setColor(color_role, QColor(color))
    for color_role in (role.WindowText, role.Text, role.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, color_role, QColor("#64748b"))
    app.setPalette(palette)


class MainWindow(QMainWindow):
    """Jendela utama aplikasi CAIST.

    Struktur:
    - Sidebar kiri (navigasi utama, selalu terlihat)
    - Header atas (judul dan deskripsi)
    - Area konten (QStackedWidget)
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(WINDOW_TITLE)
        self.resize(WINDOW_WIDTH, WINDOW_HEIGHT)
        self.setMinimumSize(1024, 700)

        self.data_snapshot = load_ui_snapshot()
        self._build_ui()
        self._apply_stylesheet()
        self._connect_signals()

        self._on_page_changed("dashboard")

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("centralPanel")
        self.setCentralWidget(central)

        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Sidebar
        self.sidebar = SidebarWidget()
        root.addWidget(self.sidebar)

        # Konten kanan (header + stacked widget)
        right_column = QVBoxLayout()
        right_column.setContentsMargins(0, 0, 0, 0)
        right_column.setSpacing(0)

        # Header
        self.header = HeaderWidget()
        right_column.addWidget(self.header)

        # Stacked widget halaman
        self.stack = QStackedWidget()

        self.page_dashboard = DashboardPage()
        self.page_monitoring = MonitoringPage(data_snapshot=self.data_snapshot)
        self.page_prediction = PredictionPage(self.page_dashboard.map_widget.village_labels)
        self.page_region = RegionPage(data_snapshot=self.data_snapshot)
        self.page_evaluation = EvaluationPage()
        self.page_statistics = StatisticsPage()
        self.page_credit = CreditPage()

        self.stack.addWidget(self.page_dashboard)
        self.stack.addWidget(self.page_monitoring)
        self.stack.addWidget(self.page_prediction)
        self.stack.addWidget(self.page_region)
        self.stack.addWidget(self.page_evaluation)
        self.stack.addWidget(self.page_statistics)
        self.stack.addWidget(self.page_credit)

        right_column.addWidget(self.stack, stretch=1)
        root.addLayout(right_column, stretch=1)

    def _apply_stylesheet(self) -> None:
        qss_path = APP_DIR / "styles" / "theme.qss"
        if qss_path.exists():
            with open(qss_path, "r", encoding="utf-8") as f:
                self.setStyleSheet(f.read())

    def _connect_signals(self) -> None:
        self.sidebar.pageChanged.connect(self._on_page_changed)
        self.page_dashboard.prediction_updated.connect(self.page_prediction.show_prediction)
        self.page_dashboard.loading_changed.connect(self.page_prediction.set_loading)
        self.page_prediction.refresh_requested.connect(self.page_dashboard.refresh_h1)
        self.page_region.refresh_requested.connect(self.page_dashboard.refresh_h1)
        self.page_dashboard.sources_refreshed.connect(self.page_region.show_refresh_outcome)
        self.page_statistics.implementation_requested.connect(self._show_statistics_implementation)

    def _show_statistics_implementation(self, topic: str) -> None:
        if topic == "category":
            self.sidebar.set_active_page("prediction")
            self.page_prediction.reveal_categories()
        else:
            self.sidebar.set_active_page("evaluation")
            self.page_evaluation.reveal_statistic(topic)

    def _on_page_changed(self, page_key: str) -> None:
        """Handler navigasi sidebar: pindah halaman dan perbarui header."""
        page_map = {
            "dashboard": (self.page_dashboard, "", ""),
            "monitoring": (self.page_monitoring, "Monitoring", "Informasi curah hujan, tinggi muka air, dan debit sungai dari stasiun pemantauan"),
            "prediction": (
                self.page_prediction,
                "Prediksi H+1",
                "Model mempertimbangkan prakiraan hujan ECMWF untuk besok, riwayat laporan banjir BNPB, "
                "elevasi DEMNAS, dan proporsi lahan terbangun dari ESA WorldCover. Tinggi muka air dan debit "
                "sungai dari pos BBWS ikut dipakai jika keduanya tersedia.",
            ),
            "region": (
                self.page_region, "Sumber Data",
                "Ketersediaan, cakupan, dan integrasi sumber data CAIST untuk Bandung Raya",
            ),
            "evaluation": (
                self.page_evaluation, "Evaluasi Model", "Hasil uji historis peringkat banjir H+1 dan prakiraan hujan ECMWF",
            ),
            "statistics": (
                self.page_statistics, "Materi Statistik", "Penerapan statistika di CAIST dan cara membaca hasilnya",
            ),
            "credit": (self.page_credit, CREDIT_TITLE, CREDIT_DESCRIPTION),
        }

        if page_key in page_map:
            page, title, description = page_map[page_key]
            self.stack.setCurrentWidget(page)
            self.header.set_page_info(title, description)
            self.header.setVisible(bool(title))
            self.sidebar.set_active_page(page_key)
            if page_key == "prediction" and self.isVisible():
                self.page_dashboard.request_h1()
