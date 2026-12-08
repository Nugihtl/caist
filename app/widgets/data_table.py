"""Shared presentation for CAIST data tables and district controls."""

from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFrame, QHeaderView, QHBoxLayout, QLabel, QPushButton,
    QSizePolicy, QTableView, QTableWidget, QTableWidgetItem, QVBoxLayout,
)


def configure_data_table(table: QTableView) -> None:
    table.setObjectName("panelTable")
    table.setAlternatingRowColors(True)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(33)
    header = table.horizontalHeader()
    header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)


class DataTable(QTableWidget):
    def __init__(
        self, headers: list[str], *, numeric_columns: tuple[int, ...] = (),
        visible_rows: int | None = None,
    ) -> None:
        super().__init__(0, len(headers))
        self._numeric_columns = numeric_columns
        self._visible_rows = visible_rows
        self.setHorizontalHeaderLabels(headers)
        configure_data_table(self)
        for column in numeric_columns:
            self.horizontalHeaderItem(column).setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )

        if visible_rows is not None:
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
            self.verticalHeader().sectionCountChanged.connect(self.updateGeometry)
            self.verticalHeader().sectionResized.connect(self.updateGeometry)

    def sizeHint(self) -> QSize:
        size = super().sizeHint()
        if self._visible_rows is not None:
            rows = min(self.rowCount(), self._visible_rows)
            height = self.horizontalHeader().sizeHint().height() + sum(
                self.rowHeight(row) for row in range(rows)
            )
            size.setHeight(height + self.frameWidth() * 2)
        return size

    def set_row(self, row: int, values: Iterable[str]) -> None:
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            if column in self._numeric_columns:
                item.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
            self.setItem(row, column, item)


def table_panel(table: QTableView) -> QFrame:
    panel = QFrame()
    panel.setObjectName("dataPanel")
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(12, 10, 12, 12)
    layout.addWidget(table)
    return panel


def district_controls(district: QComboBox) -> tuple[QHBoxLayout, QPushButton]:
    controls = QHBoxLayout()
    controls.setSpacing(8)
    label = QLabel("&Kecamatan")
    label.setObjectName("dataFieldLabel")
    label.setBuddy(district)
    district.setObjectName("districtPicker")
    district.setMaximumWidth(320)
    controls.addWidget(label)
    controls.addWidget(district, stretch=1)
    controls.addStretch()
    button = QPushButton("Muat ulang data")
    button.setObjectName("dataReload")
    controls.addWidget(button)
    return controls, button
