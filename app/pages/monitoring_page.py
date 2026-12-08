"""Halaman Monitoring CAIST."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, QUrl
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
from app.widgets.loading_popup import LoadingPopup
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
        self._station_progress = LoadingPopup(self)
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
        root.setContentsMargins(20, 12, 20, 16)
        root.setSpacing(12)

        title_row = QHBoxLayout()
        title = QLabel("Pos hidrologi BBWS Citarum")
        title.setObjectName("sectionTitle")
        title_row.addWidget(title, stretch=1)
        self.refresh_stations = QPushButton("Muat ulang data")
        self.refresh_stations.setObjectName("dataReload")
        self.refresh_stations.clicked.connect(self._refresh_station_observations)
        title_row.addWidget(self.refresh_stations)
        root.addLayout(title_row)

        status_row = QHBoxLayout()
        status_row.setSpacing(8)
        self.status_badge = StatusBadge(text="Belum dimuat", status="pending")
        status_row.addWidget(self.status_badge, alignment=Qt.AlignmentFlag.AlignVCenter)
        status_row.addSpacing(6)
        update_label = QLabel("Waktu pengamatan terakhir")
        update_label.setObjectName("stationDetail")
        status_row.addWidget(update_label)
        self.update_value = QLabel("—")
        self.update_value.setObjectName("stationTimestamp")
        status_row.addWidget(self.update_value)
        status_row.addStretch()
        root.addLayout(status_row)

        cards = QGridLayout()
        cards.setHorizontalSpacing(10)
        self.card_rain = SummaryCard(label="Pos curah hujan")
        self.card_level = SummaryCard(label="Pos tinggi muka air")
        self.card_flow = SummaryCard(label="Pos debit")
        for column, card in enumerate((self.card_rain, self.card_level, self.card_flow)):
            cards.addWidget(card, 0, column)
            cards.setColumnStretch(column, 1)
        root.addLayout(cards)

        table_frame = QFrame()
        table_frame.setObjectName("stationPanel")
        table_section = QVBoxLayout(table_frame)
        table_section.setContentsMargins(12, 10, 12, 12)
        table_section.setSpacing(8)
        table_title = QLabel("Pengamatan terbaru")
        table_title.setObjectName("stationTableTitle")
        table_section.addWidget(table_title)

        self.table = QTableView()
        self.table.setObjectName("stationTable")
        self.table.setMinimumHeight(160)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.observations = QStandardItemModel(self.table)
        self.observations.setHorizontalHeaderLabels(
            ["Pos", "Kecamatan", "Waktu (WIB)", "Hujan (mm/hari)", "Tinggi air (m)", "Debit (m³/s)"]
        )
        self.table.setModel(self.observations)
        self.table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(33)
        heading = self.table.horizontalHeader()
        heading.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        heading.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        for column in (0, 1, 2):
            heading.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.table.hide()
        table_section.addWidget(self.table, stretch=1)

        self.empty_state = EmptyStateWidget(
            title="Belum ada pengamatan stasiun",
            subtitle="Aplikasi mengambil data BBWS Citarum saat tab ini dibuka.",
        )
        self.empty_state.layout().setContentsMargins(16, 16, 16, 16)
        table_section.addWidget(self.empty_state, stretch=1)
        root.addWidget(table_frame, stretch=1)

        links = QHBoxLayout()
        links.setSpacing(16)
        for label, url in (
            ("Portal BBWS Citarum", "https://sih3.wscitarum.id/monitoring"),
            ("Peringatan cuaca BMKG Jawa Barat", "https://www.bmkg.go.id/peringatan-dini/curah-hujan/nowcasting/32"),
        ):
            link = QLabel(f'<a href="{url}">{label}</a>')
            link.setObjectName("stationDetail")
            link.setOpenExternalLinks(True)
            links.addWidget(link)
        links.addStretch()
        root.addLayout(links)

    def _refresh_station_observations(self) -> None:
        self._station_progress.begin("Mengambil pengamatan BBWS Citarum…", total=len(FEEDS))
        self._fetch_station_observations()

    def _fetch_station_observations(self) -> None:
        self._station_requested = True
        try:
            self.station_scope = districts(BOUNDARIES_FILE.read_bytes())
        except (OSError, KeyError, ValueError):
            self.status_badge.set_text("Batas kecamatan tidak tersedia", "unavailable")
            self.empty_state.set_subtitle("Data batas lokal diperlukan untuk mencocokkan pos dengan kecamatan.")
            self._station_progress.finish()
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
        self._station_progress.set_completed(len(FEEDS) - len(self.station_pending))
        if not self.station_pending:
            try:
                self._show_station_observations()
            finally:
                self.refresh_stations.setEnabled(True)
                self._station_progress.finish()

    def _show_station_observations(self) -> None:
        rows = sorted(self.station_readings, key=lambda row: (row.district, row.station))
        self.observations.removeRows(0, self.observations.rowCount())
        for row in rows:
            values = [
                row.station, row.district, row.observed_at.strftime("%d/%m/%Y %H:%M"),
                *("—" if value is None else f"{value:.2f}"
                  for value in (row.rain_mm_per_day, row.water_level_m, row.discharge_m3_s)),
            ]
            items = [QStandardItem(value) for value in values]
            items[0].setToolTip(row.station)
            for item in items[3:]:
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.observations.appendRow(items)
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
        latest = max((row.observed_at for row in rows), default=None)
        self.update_value.setText(latest.strftime("%d/%m/%Y %H:%M WIB") if latest else "—")
        if self.station_errors:
            missing = ", ".join("pos hujan" if kind == "pch" else "pos duga air"
                                for kind in sorted(self.station_errors))
            self.status_badge.set_text(f"Gagal memuat {missing}", "pending" if rows else "unavailable")
            self.empty_state.set_subtitle("Coba muat ulang data atau buka portal BBWS Citarum.")
        elif rows:
            self.status_badge.set_text("Data BBWS dimuat", "available")
        else:
            self.status_badge.set_text("Pengamatan belum tersedia", "unavailable")
            self.empty_state.set_subtitle("BBWS belum menyediakan pembacaan yang bisa dipetakan ke Bandung Raya.")
