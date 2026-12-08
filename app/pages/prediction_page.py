"""Display a table of the same H+1 rankings shown on the Dashboard map."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHeaderView, QHBoxLayout, QLabel,
    QPushButton, QTableView, QVBoxLayout, QWidget,
)

from app.widgets.data_table import DataTable, configure_data_table, highlight_table, table_panel
from app.widgets.header import HeaderWidget
from app.widgets.summary_card import SummaryCard
from src.gis.map_data import group_h1_scores


_HEADERS = ("Peringkat", "Kelurahan/desa", "Kecamatan", "Kategori indeks banjir", "Hujan besok (mm)")
_CATEGORY_COLUMN = 3
_NUMERIC_COLUMNS = (0, 4)
_NUMERIC_ALIGNMENT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


class _PredictionTableModel(QAbstractTableModel):
    """Publish the complete ranking in one model reset to the visible table."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[tuple[str, tuple[str, ...]]] = []

    def replace_rows(self, rows: list[tuple[str, tuple[str, ...]]]) -> None:
        if rows == self._rows:
            return
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(_HEADERS)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self._rows):
            return None
        code, values = self._rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return values[index.column()]
        if role == Qt.ItemDataRole.UserRole:
            return code
        if role == Qt.ItemDataRole.TextAlignmentRole and index.column() in _NUMERIC_COLUMNS:
            return _NUMERIC_ALIGNMENT
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return _HEADERS[section]
            if role == Qt.ItemDataRole.TextAlignmentRole and section in _NUMERIC_COLUMNS:
                return _NUMERIC_ALIGNMENT
        return super().headerData(section, orientation, role)


def _measurement(value: float | None, digits: int, suffix: str) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}{suffix}"


class _RegionDetails(QDialog):
    def __init__(
        self, village: str, district: str, category: str, forecast: dict, result: dict, parent: QWidget,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("predictionDetails")
        self.setWindowTitle("Rincian wilayah")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMinimumWidth(520)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        target = forecast.get("target")
        location = f"Kecamatan {district}"
        if target:
            location += f" · Prakiraan {target} WIB"
        header = HeaderWidget(self)
        header.title_label.setTextFormat(Qt.TextFormat.PlainText)
        header.title_label.setWordWrap(True)
        header.subtitle_label.setTextFormat(Qt.TextFormat.PlainText)
        header.set_page_info(village, location)
        root.addWidget(header)

        body = QVBoxLayout()
        body.setContentsMargins(20, 12, 20, 16)
        body.setSpacing(10)
        root.addLayout(body)

        summary = QHBoxLayout()
        summary.setSpacing(10)
        summary.addWidget(SummaryCard(f"{result['rank']:g}", "Peringkat"), stretch=1)
        summary.addWidget(SummaryCard(category, "Kategori indeks banjir"), stretch=1)
        summary.addWidget(SummaryCard(_measurement(result.get("score"), 3, ""), "Skor indeks"), stretch=1)
        body.addLayout(summary)

        river = result.get("river") or {}
        built_up = result.get("built_up_share")
        fields = (
            ("Hujan 24 jam (ECMWF)", _measurement(result.get("rain_mm"), 1, " mm")),
            ("Hari banjir terlapor BNPB (s.d. 2023)", _measurement(result.get("report_days"), 0, " hari")),
            ("Elevasi DEMNAS (persentil ke-10)", _measurement(result.get("elevation_p10_m"), 1, " m")),
            ("Lahan terbangun (ESA WorldCover)", _measurement(None if built_up is None else built_up * 100, 1, "%")),
            ("Tinggi muka air", _measurement(river.get("water_level_m"), 2, " m")),
            ("Debit sungai", _measurement(river.get("discharge_m3_s"), 2, " m³/s")),
        )
        table = DataTable(["Masukan model", "Nilai"], numeric_columns=(1,), visible_rows=len(fields))
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        table.setRowCount(len(fields))
        for row, values in enumerate(fields):
            table.set_row(row, values)
        body.addWidget(table_panel(table))

        station = result.get("station")
        if river:
            source = f"Pos BBWS {station}" if station else "Pembacaan BBWS"
            if forecast.get("river_time"):
                source += f" · {forecast['river_time']}"
        elif station:
            source = f"Pos BBWS {station} · Pembacaan tinggi muka air dan debit belum tersedia."
        else:
            source = "Wilayah ini belum memiliki pos BBWS yang dipasangkan ke model."
        footer = QHBoxLayout()
        source_label = QLabel(source)
        source_label.setObjectName("pageDetail")
        source_label.setTextFormat(Qt.TextFormat.PlainText)
        source_label.setWordWrap(True)
        footer.addWidget(source_label, stretch=1)
        close = QPushButton("Tutup")
        close.clicked.connect(self.accept)
        footer.addWidget(close, alignment=Qt.AlignmentFlag.AlignVCenter)
        body.addLayout(footer)
        close.setFocus()


class PredictionPage(QWidget):
    refresh_requested = Signal()

    def __init__(self, village_labels: dict, parent=None) -> None:
        super().__init__(parent)
        self.village_labels = village_labels
        self._forecast: dict = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 12, 20, 16)
        layout.setSpacing(10)

        header = QHBoxLayout()
        self.status = QLabel("Menyiapkan peringkat H+1.")
        self.status.setObjectName("pageDetail")
        self.status.setWordWrap(True)
        header.addWidget(self.status, stretch=1)
        self.reload_button = QPushButton("Muat ulang data")
        self.reload_button.setObjectName("dataReload")
        self.reload_button.clicked.connect(self.refresh_requested.emit)
        header.addWidget(self.reload_button)
        layout.addLayout(header)

        self.table = QTableView()
        self._table_model = _PredictionTableModel(self.table)
        self.table.setModel(self._table_model)
        configure_data_table(self.table, highlightable=True)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        columns = self.table.horizontalHeader()
        columns.setResizeContentsPrecision(0)
        for column in (*_NUMERIC_COLUMNS, _CATEGORY_COLUMN):
            columns.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(table_panel(self.table), stretch=1)

        footer = QHBoxLayout()
        note = QLabel("Pilih kelurahan/desa untuk melihat data yang dipakai model.")
        note.setObjectName("pageDetail")
        note.setWordWrap(True)
        footer.addWidget(note, stretch=1)
        self.details_button = QPushButton("Lihat rincian")
        self.details_button.setObjectName("predictionDetailsButton")
        self.details_button.setEnabled(False)
        self.details_button.clicked.connect(lambda: self._show_details(self.table.currentIndex()))
        footer.addWidget(self.details_button)
        layout.addLayout(footer)

        self.table.activated.connect(self._show_details)
        self.table.selectionModel().currentRowChanged.connect(self._update_details_button)
        self._table_model.modelReset.connect(self._update_details_button)

    @Slot(object, str)
    def show_prediction(self, h1: dict, status: str) -> None:
        self.status.setText(status)
        self._forecast = h1
        rankings = h1.get("rankings", {})
        groups = group_h1_scores(rankings, h1.get("score_thresholds", []))
        ranked = sorted(rankings.items(), key=lambda item: (item[1]["rank"], item[0]))
        rows = []
        for code, result in ranked:
            village, district = self.village_labels[code]
            level = groups["by_village"].get(code)
            category = groups["levels"][level]["label"] if level is not None else "Belum tersedia"
            rows.append((code, (
                f"{result['rank']:g}", village, district, category, f"{result['rain_mm']:.1f}",
            )))
        self._table_model.replace_rows(rows)

    def reveal_categories(self) -> None:
        highlight_table(self.table, _CATEGORY_COLUMN)

    @Slot()
    def _update_details_button(self) -> None:
        self.details_button.setEnabled(self.table.currentIndex().isValid())

    @Slot(QModelIndex)
    def _show_details(self, index: QModelIndex) -> None:
        code = index.data(Qt.ItemDataRole.UserRole)
        result = self._forecast.get("rankings", {}).get(code)
        if result is None:
            return
        village, district = self.village_labels[code]
        category = index.siblingAtColumn(_CATEGORY_COLUMN).data()
        dialog = _RegionDetails(village, district, category, self._forecast, result, self)
        dialog.open()

    @Slot(bool)
    def set_loading(self, loading: bool) -> None:
        self.reload_button.setDisabled(loading)
