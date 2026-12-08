"""Kartu ringkasan statistik reusable."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)


class SummaryCard(QFrame):
    """Kartu ringkas dengan label dan nilai utama."""

    def __init__(self, value: str = "—", label: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("summaryCard")
        self._build_ui()
        self.set_value(value)
        self.set_label(label)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(4)

        label_row = QHBoxLayout()
        label_row.setSpacing(6)
        self.label_label = QLabel()
        self.label_label.setObjectName("summaryCardLabel")
        self.label_label.setWordWrap(True)
        label_row.addWidget(self.label_label, stretch=1)
        self.icon_label = QLabel()
        self.icon_label.hide()
        label_row.addWidget(self.icon_label)
        layout.addLayout(label_row)

        self.value_label = QLabel()
        self.value_label.setObjectName("summaryCardValue")
        layout.addWidget(self.value_label)

    def set_value(self, value: str) -> None:
        self.value_label.setText(value)

    def set_label(self, label: str) -> None:
        self.label_label.setText(label)

    def set_icon(self, icon: str) -> None:
        self.icon_label.setText(icon)
        self.icon_label.setVisible(bool(icon))
