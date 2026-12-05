"""Dashboard with a full-width map and read-only historical summaries."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.widgets.leaflet_map import LeafletMapWidget
from config.settings import APP_DIR
from src.database.ui_readers import load_ui_snapshot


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


class DashboardPage(QWidget):
    """Show the map first, with the database and monitoring context around it."""

    # Leave room for the KPI row and map heading on shorter displays.
    COMPACT_HEIGHT = 680

    def __init__(self, parent=None, data_snapshot=None) -> None:
        super().__init__(parent)
        self.data_snapshot = data_snapshot if data_snapshot is not None else load_ui_snapshot()
        self._build_ui()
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
        map_layout.addWidget(_label("Peta Interaktif Bandung Raya", "dashboardMapTitle"))
        self.map_widget = LeafletMapWidget()
        map_layout.addWidget(self.map_widget, stretch=1)
        layout.addWidget(self.map_section, stretch=1)

        self.risk_section = self._summary(
            "Ringkasan Tingkat Risiko",
            "Estimasi risiko banjir operasional belum tersedia. Peta menampilkan batas kecamatan "
            "dan jaringan sungai, bukan kategori risiko.",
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
            "CHIRPS bukan data real-time. Pemantauan tinggi muka air dan debit sungai "
            "dari BBWS Citarum FFWS belum terhubung.",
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

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.map_widget.set_compact(event.size().height() < self.COMPACT_HEIGHT)
