"""Local BMKG weather forecast viewer for the Monitoring page."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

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
        source = QLabel(f"Sumber data {ATTRIBUTION}")
        source.setWordWrap(True)
        layout.addWidget(source)

        controls = QHBoxLayout()
        label = QLabel("&Kecamatan")
        self.district = QComboBox()
        label.setBuddy(self.district)
        controls.addWidget(label)
        controls.addWidget(self.district, stretch=1)
        reload_button = QPushButton("Muat ulang")
        reload_button.clicked.connect(self.reload)
        controls.addWidget(reload_button)
        layout.addLayout(controls)

        self.archive_status = QLabel()
        self.district_status = QLabel()
        for status in (self.archive_status, self.district_status):
            status.setTextFormat(Qt.TextFormat.PlainText)
            status.setWordWrap(True)
            layout.addWidget(status)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([
            "Waktu berlaku (WIB)", "Suhu (°C)", "Kelembapan (%)", "Angin (km/jam)", "Cakupan desa",
        ])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        layout.addWidget(self.table, stretch=1)
        self.district.currentIndexChanged.connect(self._show_district)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._loaded:
            self.reload()

    def reload(self) -> None:
        self._loaded = True
        selected = self.district.currentData()
        try:
            self._archive = load_latest_weather()
        except (OSError, KeyError, TypeError, ValueError):
            self._archive = None
            self.archive_status.setText("Arsip prakiraan gagal diverifikasi.")
        else:
            if self._archive is None:
                self.archive_status.setText("Belum ada arsip prakiraan BMKG untuk Bandung Raya.")
            else:
                quality = self._archive["quality"]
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
            for column, value in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(value))
