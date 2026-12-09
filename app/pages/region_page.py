"""Inventory of the data sources used by CAIST."""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt, Signal, Slot
from PySide6.QtWidgets import QHeaderView, QPushButton, QVBoxLayout, QWidget

from app.widgets.archive_refresh import ArchiveRefresh
from app.widgets.data_table import DataTable, table_panel
from src.data.source_status import load_source_status
from src.database.ui_readers import load_ui_snapshot
from src.gis.village_boundaries import load_village_layer


_STAGE4_SOURCES = (
    ("CHIRPS", "Curah hujan harian CHIRPS", "Panel kecamatan"),
    ("BNPB", "Riwayat banjir BNPB", "Dashboard, Prediksi H+1"),
    ("BOUNDARIES", "Batas kecamatan BIG/RBI", "Peta, Monitoring"),
    ("SRTM", "Elevasi dan kemiringan SRTM", "Panel kecamatan"),
    ("WORLDCOVER", "Tutupan lahan ESA WorldCover", "Panel kecamatan"),
    ("RIVERS", "Jaringan sungai OpenStreetMap", "Peta, panel kecamatan"),
)
_ARCHIVE_SOURCES = (
    ("ecmwf", "Prakiraan hujan ECMWF 72 jam", "Monitoring"),
    ("ecmwf_h1", "Prakiraan hujan ECMWF H+1", "Dashboard, Prediksi H+1"),
    ("bmkg", "Prakiraan cuaca BMKG", "Dashboard, Monitoring"),
    ("ffws", "BBWS Citarum FFWS", "Dashboard, Prediksi H+1"),
    ("demnas", "Elevasi DEMNAS", "Dashboard, Prediksi H+1"),
    ("worldcover_h1", "Lahan terbangun ESA WorldCover", "Dashboard, Prediksi H+1"),
)


class RegionPage(QWidget):
    """Show source integration status and actual row/coverage details."""

    refresh_requested = Signal()

    def __init__(self, parent=None, data_snapshot=None) -> None:
        super().__init__(parent)
        self.data_snapshot = data_snapshot if data_snapshot is not None else load_ui_snapshot()
        self._archive_rows: dict[str, int] = {}
        self._refresh_issues: dict[str, str] = {}
        self._build_ui()
        self._refresh = ArchiveRefresh(
            self, self.reload_button, lambda: load_source_status(), "Memeriksa arsip sumber data…",
            on_reload=self.refresh_requested.emit,
        )
        self._refresh.loaded.connect(self._show_archive_status)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._refresh.start(show_progress=False)

    @Slot(str, str)
    def show_refresh_outcome(self, ecmwf_issue: str, ffws_issue: str) -> None:
        self._refresh_issues = {"ecmwf": ecmwf_issue, "ecmwf_h1": ecmwf_issue, "ffws": ffws_issue}
        if self.isVisible():
            self._refresh.start(show_progress=False, rescan_if_busy=True)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 16)
        root.setSpacing(10)

        self.reload_button = QPushButton("Muat ulang data")
        self.reload_button.setObjectName("dataReload")
        root.addWidget(self.reload_button, alignment=Qt.AlignmentFlag.AlignRight)

        self.table = DataTable(["Sumber data", "Ketersediaan", "Integrasi", "Cakupan / Pembaruan"])
        columns = self.table.horizontalHeader()
        for column in range(3):
            columns.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(table_panel(self.table), stretch=1)

        snapshot = self.data_snapshot
        if snapshot.get("connected"):
            database_status = "Terhubung"
            database_detail = f"{len(snapshot['regions'])} kecamatan · versi {snapshot['data_version']}"
        else:
            database_status = "Belum tersedia"
            database_detail = snapshot.get("error") or "Database lokal belum tersedia."
        entries = [("Database lokal (SQLite)", database_status, "Ringkasan data", database_detail)]
        for key, name, usage in _ARCHIVE_SOURCES:
            self._archive_rows[key] = len(entries)
            entries.append((name, "Belum diperiksa", usage, "—"))

        entries.extend((
            ("BBWS Citarum SIH3", "Sumber daring", "Monitoring", "Lihat status pembacaan di Pengamatan stasiun."),
            ("Peringatan dini BMKG", "Tautan daring", "Monitoring", "Portal peringatan cuaca Jawa Barat."),
        ))

        datasets = {entry["key"]: entry for entry in snapshot.get("datasets", [])}
        for key, name, usage in _STAGE4_SOURCES:
            source = datasets.get(key)
            if source:
                status = "Tersedia" if source["status"] == "Terintegrasi" else source["status"]
                detail = source["detail"]
            else:
                status, detail = "Belum diperiksa", "Ringkasan Tahap 4 belum tersedia di SQLite."
            entries.append((name, status, usage, detail))

        villages = load_village_layer()
        count = villages["count"]
        entries.append((
            "Batas desa/kelurahan BIG", "Tersedia" if count else "Belum tersedia", "Peta, Prediksi H+1",
            f"{count} poligon dengan kode ADM4 terverifikasi." if count else "Batas desa/kelurahan belum terbaca.",
        ))
        self.table.setRowCount(len(entries))
        for row, source in enumerate(entries):
            self.table.set_row(row, source)
            self.table.item(row, 3).setToolTip(source[3])

        columns.sectionResized.connect(self._fit_coverage_rows)
        self._fit_coverage_rows()

    @Slot(object, bool)
    def _show_archive_status(self, sources: dict | None, failed: bool) -> None:
        for key, row in self._archive_rows.items():
            if failed:
                status, detail = "Gagal dibaca", "Pemeriksaan sumber data gagal."
            else:
                status, detail = (sources or {}).get(key, ("Belum tersedia", "Data belum tersedia."))
            if issue := self._refresh_issues.get(key):
                detail = f"{detail} {issue}"
            self.table.item(row, 1).setText(status)
            self.table.item(row, 3).setText(detail)
            self.table.item(row, 3).setToolTip(detail)
        self._fit_coverage_rows()

    def _fit_coverage_rows(self) -> None:
        metrics = self.table.fontMetrics()
        row_height = self.table.verticalHeader().defaultSectionSize()
        # Include the cell padding and Qt's text margins when measuring wrapped lines.
        content_width = max(1, self.table.columnWidth(3) - 24)
        bounds = QRect(0, 0, content_width, 0)
        for row in range(self.table.rowCount()):
            text = self.table.item(row, 3).text()
            height = metrics.boundingRect(bounds, Qt.TextFlag.TextWordWrap, text).height()
            self.table.setRowHeight(row, max(row_height, height + 18))
