"""Show district rainfall forecasts from the local ECMWF archive."""

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHeaderView, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from src.data.ecmwf_grid_acquisition import JAKARTA
from src.data.ecmwf_rainfall_reader import load_latest_rainfall


class EcmwfRainfallWidget(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._archive = None
        self._loaded = False
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Sumber data ECMWF IFS melalui Open-Meteo"))

        controls = QHBoxLayout()
        label = QLabel("&Kecamatan")
        self.district = QComboBox()
        label.setBuddy(self.district)
        reload_button = QPushButton("Muat ulang")
        reload_button.clicked.connect(self.reload)
        controls.addWidget(label)
        controls.addWidget(self.district, stretch=1)
        controls.addWidget(reload_button)
        layout.addLayout(controls)

        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Mulai (WIB)", "Selesai (WIB)", "Akumulasi hujan (mm)"])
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
            self._archive = load_latest_rainfall()
        except (OSError, KeyError, TypeError, ValueError):
            self._archive = None
            self.status.setText("Arsip prakiraan hujan gagal diverifikasi.")
        else:
            if self._archive is None:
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
            for column, value in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(value))
