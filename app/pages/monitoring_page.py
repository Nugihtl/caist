"""Halaman Monitoring CAIST."""

from __future__ import annotations

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from app.widgets.bmkg_forecast import BmkgForecastWidget
from app.widgets.ecmwf_rainfall import EcmwfRainfallWidget
from app.widgets.empty_state import EmptyStateWidget
from app.widgets.section_header import SectionHeader
from app.widgets.status_badge import StatusBadge
from app.widgets.summary_card import SummaryCard
from config.settings import BOUNDARIES_FILE
from src.data.bbws_monitoring import FEEDS, read_feed
from src.data.bmkg.nowcast import districts


class MonitoringPage(QWidget):
    """Pengamatan BBWS dan arsip prakiraan untuk Bandung Raya."""

    def __init__(self, parent=None, data_snapshot=None) -> None:
        super().__init__(parent)
        self.station_network = QNetworkAccessManager(self)
        self._station_requested = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("monitoringTabs")
        layout.addWidget(self.tabs)

        self.station_tab = QScrollArea()
        self.station_tab.setWidgetResizable(True)
        observations = QWidget()
        observations.setObjectName("stationObservations")
        self._build_ui(observations)
        self.station_tab.setWidget(observations)
        self.tabs.addTab(self.station_tab, "Pengamatan stasiun")
        self.forecast = BmkgForecastWidget((data_snapshot or {}).get("regions", []))
        self.tabs.addTab(self.forecast, "Prakiraan cuaca BMKG")
        self.rainfall = EcmwfRainfallWidget()
        self.tabs.addTab(self.rainfall, "Prakiraan hujan ECMWF")
        self.tabs.currentChanged.connect(self._load_visible_station_tab)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self, self._load_visible_station_tab)

    def _load_visible_station_tab(self) -> None:
        if self.isVisible() and self.tabs.currentWidget() is self.station_tab and not self._station_requested:
            self._fetch_station_observations()

    def _build_ui(self, observations: QWidget) -> None:
        root = QVBoxLayout(observations)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(12)

        header = SectionHeader(
            title="Pengamatan Stasiun",
            description="Pengamatan pos hidrologi BBWS Citarum di Bandung Raya",
        )
        root.addWidget(header)

        # Status koneksi
        status_row = QHBoxLayout()
        status_row.setSpacing(12)

        status_label = QLabel("Status Koneksi Data:")
        status_label.setObjectName("sectionTitle")

        self.status_badge = StatusBadge(
            text="Belum dimuat",
            status="pending",
        )

        status_row.addWidget(status_label)
        status_row.addWidget(self.status_badge)
        status_row.addStretch()
        self.refresh_stations = QPushButton("Muat ulang data stasiun")
        self.refresh_stations.setObjectName("primaryButton")
        self.refresh_stations.clicked.connect(self._fetch_station_observations)
        status_row.addWidget(self.refresh_stations)

        status_frame = QFrame()
        status_frame.setObjectName("groupFrame")
        status_frame.setLayout(status_row)
        root.addWidget(status_frame)

        # Kartu ringkasan monitoring
        cards = QGridLayout()
        cards.setSpacing(16)

        self.card_rain = SummaryCard(value="—", label="Pos curah hujan")
        self.card_rain.set_icon("🌧️")

        self.card_level = SummaryCard(value="—", label="Pos tinggi muka air")
        self.card_level.set_icon("📏")

        self.card_flow = SummaryCard(value="—", label="Pos debit")
        self.card_flow.set_icon("🌊")

        for column, card in enumerate((self.card_rain, self.card_level, self.card_flow)):
            card.layout().setContentsMargins(12, 8, 12, 8)
            cards.addWidget(card, 0, column)

        root.addLayout(cards)

        # Daftar pengamatan terbaru
        table_section = QVBoxLayout()
        table_section.setSpacing(12)
        table_title = QLabel("Pengamatan Terbaru")
        table_title.setObjectName("sectionTitle")
        table_section.addWidget(table_title)

        self.table = QTableView()
        self.table.setMinimumHeight(180)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.observations = QStandardItemModel(self.table)
        self.observations.setHorizontalHeaderLabels(
            ["Pos", "Kecamatan", "Waktu (WIB)", "Hujan (mm/hari)", "Tinggi air (m)", "Debit (m³/s)"]
        )
        self.table.setModel(self.observations)
        self.table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.hide()
        table_section.addWidget(self.table, stretch=1)

        table_frame = QFrame()
        table_frame.setObjectName("groupFrame")
        table_frame.setLayout(table_section)
        self.empty_state = EmptyStateWidget(
            title="Belum ada pengamatan stasiun",
            subtitle="Aplikasi akan mengambil data dari BBWS Citarum saat tab ini dibuka.",
        )
        self.empty_state.layout().setContentsMargins(16, 16, 16, 16)
        table_section.addWidget(self.empty_state, stretch=1)
        root.addWidget(table_frame, stretch=1)

        # Waktu pembaruan terakhir
        update_row = QHBoxLayout()
        update_row.setSpacing(12)

        update_label = QLabel("Waktu pengamatan terbaru")
        update_label.setObjectName("sectionTitle")

        self.update_value = QLabel("Belum tersedia")
        self.update_value.setObjectName("sectionTitle")

        update_row.addWidget(update_label)
        update_row.addWidget(self.update_value)
        update_row.addStretch()

        update_frame = QFrame()
        update_frame.setObjectName("groupFrame")
        update_frame.setLayout(update_row)
        root.addWidget(update_frame)

        public_monitoring = QLabel('<a href="https://sih3.wscitarum.id/monitoring">Buka portal monitoring BBWS Citarum</a>')
        public_monitoring.setOpenExternalLinks(True)
        root.addWidget(public_monitoring)
        warnings = QLabel(
            '<a href="https://www.bmkg.go.id/peringatan-dini/curah-hujan/nowcasting/32">'
            'Peringatan cuaca resmi BMKG Jawa Barat</a>'
        )
        warnings.setOpenExternalLinks(True)
        root.addWidget(warnings)

    def _fetch_station_observations(self) -> None:
        self._station_requested = True
        try:
            self.station_scope = districts(BOUNDARIES_FILE.read_bytes())
        except (OSError, KeyError, ValueError):
            self.status_badge.set_text("Batas kecamatan tidak tersedia", "unavailable")
            self.empty_state.set_subtitle("Data batas lokal diperlukan untuk mencocokkan pos dengan kecamatan.")
            return
        self.station_pending = set(FEEDS)
        self.station_errors = set()
        self.station_readings = []
        self.refresh_stations.setEnabled(False)
        self.status_badge.set_text("Memuat data BBWS", "pending")
        self.empty_state.set_title("Memuat data stasiun")
        self.empty_state.set_subtitle("Menunggu respons dari BBWS Citarum.")
        for kind, url in FEEDS.items():
            request = QNetworkRequest(QUrl(url))
            request.setTransferTimeout(15000)
            reply = self.station_network.get(request)
            reply.finished.connect(
                lambda kind=kind, reply=reply: self._station_reply_finished(kind, reply)
            )

    def _station_reply_finished(self, kind, reply) -> None:
        try:
            if reply.error() != QNetworkReply.NetworkError.NoError:
                raise ValueError("SIH3 request failed")
            self.station_readings.extend(read_feed(bytes(reply.readAll()), kind, self.station_scope))
        except (KeyError, TypeError, ValueError):
            self.station_errors.add(kind)
        finally:
            reply.deleteLater()
        self.station_pending.remove(kind)
        if not self.station_pending:
            self._show_station_observations()

    def _show_station_observations(self) -> None:
        rows = sorted(self.station_readings, key=lambda row: (row.district, row.station))
        self.observations.removeRows(0, self.observations.rowCount())
        for row in rows:
            values = [
                row.station, row.district, row.observed_at.strftime("%d/%m/%Y %H:%M"),
                *("—" if value is None else f"{value:.2f}"
                  for value in (row.rain_mm_per_day, row.water_level_m, row.discharge_m3_s)),
            ]
            self.observations.appendRow([QStandardItem(value) for value in values])
        for card, field, feed in (
            (self.card_rain, "rain_mm_per_day", "pch"),
            (self.card_level, "water_level_m", "pda"),
            (self.card_flow, "discharge_m3_s", "pda"),
        ):
            count = sum(getattr(row, field) is not None for row in rows)
            card.set_value(str(count) if feed not in self.station_errors else "—")
        self.table.setVisible(bool(rows))
        self.empty_state.setVisible(not rows)
        self.empty_state.set_title("Belum ada pengamatan stasiun")
        self.refresh_stations.setEnabled(True)
        latest = max((row.observed_at for row in rows), default=None)
        self.update_value.setText(latest.strftime("%d/%m/%Y %H:%M WIB") if latest else "Belum tersedia")
        if self.station_errors:
            missing = ", ".join("pos hujan" if kind == "pch" else "pos duga air"
                                for kind in sorted(self.station_errors))
            self.status_badge.set_text(f"Gagal memuat {missing}", "pending" if rows else "unavailable")
            self.empty_state.set_subtitle("Coba Muat ulang data stasiun atau buka portal BBWS Citarum.")
        elif rows:
            self.status_badge.set_text("Data BBWS dimuat", "available")
        else:
            self.status_badge.set_text("Pengamatan belum tersedia", "unavailable")
            self.empty_state.set_subtitle("BBWS belum menyediakan pembacaan yang bisa dipetakan ke Bandung Raya.")
