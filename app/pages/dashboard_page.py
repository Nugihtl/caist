"""Dashboard with a full-width map and read-only historical summaries."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.widgets.leaflet_map import LeafletMapWidget
from config.settings import APP_DIR
from src.data.ecmwf_grid_acquisition import JAKARTA
from src.database.ui_readers import load_ui_snapshot
from src.ml.h1_spatial import load_h1_index


def _label(text: str, style_name: str, *, wrap: bool = False) -> QLabel:
    label = QLabel(text)
    label.setObjectName(style_name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    return label


def _date_range(data: dict) -> str:
    start, end = data.get("date_start"), data.get("date_end")
    return f"{start} – {end}" if start and end else "—"


def _count(value: int) -> str:
    return f"{value:,}".replace(",", ".")


class _IndexResult(QObject):
    loaded = Signal(object, str)


class _LoadIndex(QRunnable):
    def __init__(self, data_version: str) -> None:
        super().__init__()
        self.data_version = data_version
        self.result = _IndexResult()

    def run(self) -> None:
        try:
            forecast = load_h1_index(datetime.now(JAKARTA), self.data_version)
        except FileNotFoundError:
            self.result.loaded.emit(None, "Berkas model, batas kecamatan, atau arsip ECMWF belum tersedia.")
        except (OSError, KeyError, TypeError, ValueError):
            self.result.loaded.emit(None, "Model atau arsip ECMWF gagal diverifikasi.")
        else:
            self.result.loaded.emit(forecast, "")


class DashboardPage(QWidget):
    """Show the map first, with the database and monitoring context around it."""

    # Leave room for the KPI row and map heading on shorter displays.
    COMPACT_HEIGHT = 680

    def __init__(self, parent=None, data_snapshot=None) -> None:
        super().__init__(parent)
        self.data_snapshot = data_snapshot if data_snapshot is not None else load_ui_snapshot()
        self._build_ui()
        self._index_timer = QTimer(self)
        self._index_timer.setInterval(5 * 60 * 1000)
        self._index_timer.timeout.connect(self._refresh_h1_index)
        self.setStyleSheet((APP_DIR / "styles" / "dashboard.qss").read_text(encoding="utf-8"))

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("dashboardScroll")
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setWidgetResizable(True)
        root.addWidget(self.scroll_area)

        self.content = QWidget()
        self.content.setObjectName("dashboardContent")
        layout = QVBoxLayout(self.content)
        layout.setContentsMargins(20, 12, 20, 16)
        layout.setSpacing(12)

        snapshot = self.data_snapshot
        connected = snapshot.get("connected", False)
        history = snapshot.get("history", {})
        daily = snapshot.get("daily", {})
        date_range = _date_range(daily) if connected else "—"
        values = (
            ("Kecamatan terhubung", _count(len(snapshot.get("regions", []))), False),
            ("Kecamatan-hari banjir BNPB", _count(history.get("district_days", 0)), False),
            ("Baris sumber BNPB", _count(history.get("source_rows", 0)), False),
            ("Rentang CHIRPS", date_range, True),
        )
        self.kpi_row = QWidget()
        cards = QGridLayout(self.kpi_row)
        cards.setContentsMargins(0, 0, 0, 0)
        cards.setSpacing(10)
        for column, (title, value, is_date) in enumerate(values):
            card = QFrame()
            card.setObjectName("dashboardCard")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(12, 8, 12, 8)
            card_layout.setSpacing(4)
            card_layout.addWidget(_label(title, "dashboardKpiLabel", wrap=True))
            value_name = "dashboardKpiDate" if is_date else "dashboardKpiValue"
            card_layout.addWidget(_label(value if connected else "—", value_name, wrap=is_date))
            card_layout.addStretch()
            cards.addWidget(card, 0, column)
            cards.setColumnStretch(column, 1)
        layout.addWidget(self.kpi_row)

        self.map_section = QWidget()
        map_layout = QVBoxLayout(self.map_section)
        map_layout.setContentsMargins(0, 0, 0, 0)
        map_layout.setSpacing(6)
        map_header = QHBoxLayout()
        map_header.addWidget(_label("Peta Interaktif Bandung Raya", "dashboardMapTitle", wrap=True), stretch=1)
        self.refresh_index = QPushButton("Muat ulang H+1")
        self.refresh_index.setEnabled(connected and bool(snapshot.get("data_version")))
        self.refresh_index.clicked.connect(self._refresh_h1_index)
        map_header.addWidget(self.refresh_index)
        map_layout.addLayout(map_header)

        self.index_status = _label(
            "Menyiapkan indeks potensi banjir H+1." if self.refresh_index.isEnabled()
            else "Indeks H+1 menunggu database lokal.",
            "dashboardSummaryText", wrap=True,
        )
        map_layout.addWidget(self.index_status)
        self.map_widget = LeafletMapWidget()
        map_layout.addWidget(self.map_widget, stretch=1)
        layout.addWidget(self.map_section, stretch=1)

        self.risk_section = self._summary(
            "Indeks Potensi Banjir H+1",
            "Gradasi membandingkan indeks eksperimen dari hujan ECMWF dan karakteristik wilayah. "
            "Klik kecamatan untuk melihat prakiraan hujan dan skor. Peta ditujukan untuk demonstrasi akademik.",
            "Buka Prediksi H+1 untuk mencoba skor kalender dan melihat riwayat pada periode validasi.",
        )
        layout.addWidget(self.risk_section)

        rainfall = (
            f"CHIRPS: {_count(daily['rows'])} baris curah hujan harian per kecamatan "
            f"({date_range})."
            if connected and daily.get("rows") and date_range != "—"
            else "Data historis CHIRPS belum tersedia dari database lokal."
        )
        self.monitoring_section = self._summary(
            "Ringkasan Monitoring Historis",
            rainfall,
            "Untuk pembacaan pos hujan, tinggi muka air, dan debit terbaru dari BBWS Citarum, "
            "buka Monitoring → Pengamatan stasiun.",
        )
        layout.addWidget(self.monitoring_section)

        self.scroll_area.setWidget(self.content)

    @staticmethod
    def _summary(title: str, *lines: str) -> QFrame:
        panel = QFrame()
        panel.setObjectName("dashboardCard")
        panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(3)
        layout.addWidget(_label(title, "dashboardSummaryTitle", wrap=True))
        for line in lines:
            layout.addWidget(_label(line, "dashboardSummaryText", wrap=True))
        return panel

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._index_timer.start()
        QTimer.singleShot(0, self, self._refresh_h1_index)

    def hideEvent(self, event) -> None:
        self._index_timer.stop()
        super().hideEvent(event)

    @Slot()
    def _refresh_h1_index(self) -> None:
        if not self.isVisible() or not self.refresh_index.isEnabled():
            return
        self.refresh_index.setEnabled(False)
        self.index_status.setText("Memuat prakiraan ECMWF dan indeks H+1.")
        work = _LoadIndex(self.data_snapshot["data_version"])
        work.result.loaded.connect(self._show_h1_index)
        QThreadPool.globalInstance().start(work)

    @Slot(object, str)
    def _show_h1_index(self, forecast: dict | None, error: str) -> None:
        self.refresh_index.setEnabled(True)
        if forecast is None:
            self.map_widget.bridge.set_h1_index({})
            self.index_status.setText(
                error or "Arsip ECMWF terbaru belum mencakup satu hari penuh untuk H+1."
            )
            return
        districts = forecast["districts"]
        self.map_widget.bridge.set_h1_index(districts)
        self.index_status.setText(
            f"Indeks H+1 untuk {forecast['target_date']:%d/%m/%Y} WIB • {len(districts)} kecamatan "
            f"• arsip ECMWF {forecast['retrieved_at']:%d/%m/%Y %H:%M} WIB."
        )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.map_widget.set_compact(event.size().height() < self.COMPACT_HEIGHT)
