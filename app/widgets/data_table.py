"""Shared presentation for CAIST data tables and district controls."""

from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFrame, QHeaderView, QHBoxLayout, QLabel, QPushButton,
    QSizePolicy, QStyledItemDelegate, QTableView, QTableWidget, QTableWidgetItem, QVBoxLayout,
)


class _HighlightHeader(QHeaderView):
    def __init__(self, table: QTableView) -> None:
        super().__init__(Qt.Orientation.Horizontal, table)
        self._table = table
        self.highlighted_sections = ()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.clear_highlight)

    def highlight(self, column: int | None) -> None:
        self.highlighted_sections = range(self.count()) if column is None else (column,)
        self._update_highlight()
        self._timer.start(4000)

    def clear_highlight(self) -> None:
        self.highlighted_sections = ()
        self._update_highlight()

    def _update_highlight(self) -> None:
        self.viewport().update()
        self._table.viewport().update()

    def paintSection(self, painter, rect, index) -> None:
        super().paintSection(painter, rect, index)
        if index in self.highlighted_sections:
            painter.fillRect(rect.adjusted(0, 0, -1, 0), QColor(19, 117, 105, 30))
            painter.fillRect(rect.adjusted(0, rect.height() - 3, -1, 0), QColor("#137569"))


class _HighlightCells(QStyledItemDelegate):
    def __init__(self, header: _HighlightHeader, table: QTableView) -> None:
        super().__init__(table)
        self._header = header

    def paint(self, painter, option, index) -> None:
        super().paint(painter, option, index)
        if index.column() in self._header.highlighted_sections:
            painter.fillRect(option.rect, QColor(19, 117, 105, 18))


def highlight_table(table: QTableView, column: int | None = None) -> None:
    """Guide the eye without selecting data or changing the current row."""
    header = table.horizontalHeader()
    if isinstance(header, _HighlightHeader):
        header.highlight(column)


def configure_data_table(table: QTableView, *, highlightable: bool = False) -> None:
    table.setObjectName("panelTable")
    table.setAlternatingRowColors(True)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(33)
    if highlightable:
        highlight_header = _HighlightHeader(table)
        table.setHorizontalHeader(highlight_header)
        table.setItemDelegate(_HighlightCells(highlight_header, table))
    header = table.horizontalHeader()
    header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)


class DataTable(QTableWidget):
    def __init__(
        self, headers: list[str], *, numeric_columns: tuple[int, ...] = (),
        visible_rows: int | None = None, highlightable: bool = False,
    ) -> None:
        super().__init__(0, len(headers))
        self._numeric_columns = numeric_columns
        self._visible_rows = visible_rows
        self.setHorizontalHeaderLabels(headers)
        configure_data_table(self, highlightable=highlightable)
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
