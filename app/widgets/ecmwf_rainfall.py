"""Show district rainfall forecasts from the local ECMWF archive."""

from datetime import datetime

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import QComboBox, QLabel, QVBoxLayout, QWidget

from app.widgets.archive_refresh import ArchiveRefresh
from app.widgets.data_table import DataTable, district_controls, table_panel
from src.data.ecmwf_grid_acquisition import JAKARTA
from src.data.ecmwf_rainfall_reader import load_latest_rainfall


class EcmwfRainfallWidget(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._archive = None
        self._loaded = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 12, 20, 16)
        layout.setSpacing(10)
        self.district = QComboBox()
        controls, self.reload_button = district_controls(self.district)
        layout.addLayout(controls)

        self.status = QLabel()
        self.status.setObjectName("pageDetail")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.table = DataTable(
            ["Mulai (WIB)", "Selesai (WIB)", "Akumulasi hujan (mm)"],
            numeric_columns=(2,), visible_rows=3,
        )
        layout.addWidget(table_panel(self.table))
        source = QLabel("Sumber data ECMWF IFS melalui Open-Meteo · Akumulasi per 24 jam")
        source.setObjectName("pageDetail")
        source.setWordWrap(True)
        layout.addWidget(source)
        layout.addStretch()
        self.district.currentIndexChanged.connect(self._show_district)
        self._refresh = ArchiveRefresh(
            self, self.reload_button, lambda: load_latest_rainfall(), "Membaca arsip prakiraan hujan ECMWF…",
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
            self.status.setText("Arsip prakiraan hujan gagal diverifikasi.")
        elif archive is None:
            self.status.setText("Belum ada arsip dengan 72 interval hujan lengkap.")

        self.district.blockSignals(True)
        self.district.clear()
        if self._archive:
            districts = self._archive["districts"]
            for code, district in sorted(districts.items(), key=lambda item: item[1]["name"]):
                self.district.addItem(f"{district['name']} · {code}", code)
            previous = self.district.findData(selected)
            if previous >= 0:
                self.district.setCurrentIndex(previous)
        self.district.blockSignals(False)
        self.district.setEnabled(self.district.count() > 0)
        self._show_district()

    def _show_district(self) -> None:
        code = self.district.currentData()
        self.table.setRowCount(0)
        if not self._archive or code is None:
            return
        periods = self._archive["districts"][code]["periods"]
        retrieved_at = self._archive["retrieved_at"]
        expiry = " · Masa berlaku berakhir" if periods[-1]["end"] < datetime.now(JAKARTA) else ""
        self.status.setText(f"Diambil {retrieved_at:%d/%m/%Y %H:%M} WIB{expiry}")
        self.table.setRowCount(len(periods))
        for index, period in enumerate(periods):
            values = (f"{period['start']:%d/%m/%Y %H:%M}", f"{period['end']:%d/%m/%Y %H:%M}",
                      f"{period['rainfall_mm']:.1f}")
            self.table.set_row(index, values)
