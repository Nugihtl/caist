"""Database-backed inventory of CAIST regional datasets."""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QHeaderView, QVBoxLayout, QWidget

from app.widgets.data_table import DataTable, table_panel
from src.database.ui_readers import load_ui_snapshot
from src.gis.village_boundaries import load_village_layer


class RegionPage(QWidget):
    """Show source integration status and actual row/coverage details."""

    def __init__(self, parent=None, data_snapshot=None) -> None:
        super().__init__(parent)
        self.data_snapshot = data_snapshot if data_snapshot is not None else load_ui_snapshot()
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 16)

        self.table = DataTable(["Dataset", "Status", "Jumlah / Cakupan"], visible_rows=10)
        columns = self.table.horizontalHeader()
        columns.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        columns.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(table_panel(self.table))
        root.addStretch()

        snapshot = self.data_snapshot
        if snapshot.get("connected"):
            database = {
                "name": "Database lokal (SQLite)",
                "status": "Terhubung",
                "detail": f"{len(snapshot['regions'])} kecamatan · versi {snapshot['data_version']}",
            }
            entries = [database, *snapshot.get("datasets", [])]
        else:
            entries = [{
                "name": "Database lokal (SQLite)", "status": "Belum tersedia",
                "detail": snapshot.get("error") or "Database lokal belum tersedia.",
            }]
        villages = load_village_layer()
        entries.append({
            "name": "Batas desa/kelurahan BIG", "status": "Terintegrasi" if villages["count"] else "Belum tersedia",
            "detail": f'{villages["count"]} poligon ADM4 di empat kabupaten/kota.' if villages["count"]
            else "Batas desa/kelurahan belum dapat dimuat.",
        })
        entries.append({"name": "BBWS Citarum SIH3", "status": "Sumber daring",
                        "detail": "Lihat pembacaan terbaru di Monitoring → Pengamatan stasiun."})
        self.table.setRowCount(len(entries))
        for row, source in enumerate(entries):
            self.table.set_row(row, (str(source[key]) for key in ("name", "status", "detail")))
            self.table.item(row, 2).setToolTip(str(source["detail"]))

        columns.sectionResized.connect(self._fit_coverage_rows)
        self._fit_coverage_rows()

    def _fit_coverage_rows(self) -> None:
        metrics = self.table.fontMetrics()
        row_height = self.table.verticalHeader().defaultSectionSize()
        # Include the cell padding and Qt's text margins when measuring wrapped lines.
        content_width = max(1, self.table.columnWidth(2) - 24)
        bounds = QRect(0, 0, content_width, 0)
        for row in range(self.table.rowCount()):
            text = self.table.item(row, 2).text()
            height = metrics.boundingRect(bounds, Qt.TextFlag.TextWordWrap, text).height()
            self.table.setRowHeight(row, max(row_height, height + 18))
