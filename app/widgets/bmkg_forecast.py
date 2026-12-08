"""Local BMKG weather forecast viewer for the Monitoring page."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import QComboBox, QLabel, QVBoxLayout, QWidget

from app.widgets.archive_refresh import ArchiveRefresh
from app.widgets.data_table import DataTable, district_controls, table_panel
from src.data.bmkg.storage import ATTRIBUTION
from src.data.bmkg.ui_reader import load_latest_weather
from src.data.bmkg.weather import WIB


class BmkgForecastWidget(QWidget):
    def __init__(self, regions: list[dict], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._region_names = {row["district_code"]: row["district_name"] for row in regions}
        self._archive: dict | None = None
        self._loaded = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 12, 20, 16)
        layout.setSpacing(10)
        self.district = QComboBox()
        controls, self.reload_button = district_controls(self.district)
        layout.addLayout(controls)

        self.archive_status = QLabel()
        self.district_status = QLabel()
        for status in (self.archive_status, self.district_status):
            status.setObjectName("pageDetail")
            status.setTextFormat(Qt.TextFormat.PlainText)
            status.setWordWrap(True)
            layout.addWidget(status)

        self.table = DataTable(
            ["Waktu berlaku (WIB)", "Suhu (°C)", "Kelembapan (%)", "Angin (km/jam)", "Cakupan wilayah"],
            numeric_columns=(1, 2, 3, 4),
        )
        layout.addWidget(table_panel(self.table), stretch=1)
        source = QLabel(f"Sumber data {ATTRIBUTION}")
        source.setObjectName("pageDetail")
        source.setWordWrap(True)
        layout.addWidget(source)
        self.district.currentIndexChanged.connect(self._show_district)
        self._refresh = ArchiveRefresh(
            self, self.reload_button, lambda: load_latest_weather(), "Membaca arsip prakiraan cuaca BMKG…",
        )
        self._refresh.loaded.connect(self._apply_archive)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._loaded:
            self.reload()

    def reload(self) -> None:
        if self.reload_button.isEnabled():
            self._refresh.read_now()

    @Slot(object, bool)
    def _apply_archive(self, archive: dict | None, failed: bool) -> None:
        self._loaded = True
        selected = self.district.currentData()
        self._archive = archive
        if failed:
            self.archive_status.setText("Arsip prakiraan gagal diverifikasi.")
        elif archive is None:
            self.archive_status.setText("Belum ada arsip prakiraan BMKG untuk Bandung Raya.")
        else:
            quality = archive["quality"]
            self.archive_status.setText(
                f"Cakupan pengambilan {quality['accepted_adm4']}/{quality['requested_adm4']} desa dan kelurahan."
            )

        self.district.blockSignals(True)
        self.district.clear()
        if self._archive:
            for code in sorted(self._archive["districts"], key=lambda code: self._region_names.get(code, code)):
                name = self._region_names.get(code)
                self.district.addItem(f"{name} · {code}" if name else code, code)
            previous = self.district.findData(selected)
            if previous >= 0:
                self.district.setCurrentIndex(previous)
        self.district.blockSignals(False)
        self.district.setEnabled(self.district.count() > 0)
        self._show_district()

    def _show_district(self) -> None:
        code = self.district.currentData()
        self.table.setRowCount(0)
        self.district_status.clear()
        if not self._archive or code is None:
            return

        district = self._archive["districts"][code]
        rows = district["rows"]
        if not rows:
            self.district_status.setText("Prakiraan kecamatan ini belum tersedia dalam arsip.")
            return

        cycle = district["cycle"]
        last_valid = datetime.fromisoformat(rows[-1]["valid_utc"]).astimezone(WIB)
        expiry = " · Masa berlaku berakhir" if last_valid < datetime.now(WIB) else ""
        self.district_status.setText(
            f"Siklus model {cycle:%d/%m/%Y %H:%M} WIB{expiry}. Nilai rata-rata dari desa dengan data."
        )
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            valid = datetime.fromisoformat(row["valid_utc"]).astimezone(WIB)
            values = [valid.strftime("%d/%m/%Y %H:%M")]
            values.extend(f"{float(row[field]):.1f}" if row[field] else "—" for field in ("t_mean", "hu_mean", "ws_mean"))
            values.append(f"{row['returned_villages']}/{district['expected']}")
            self.table.set_row(index, values)
