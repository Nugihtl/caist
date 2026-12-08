"""Header atau top navigation bar aplikasi CAIST."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


class HeaderWidget(QWidget):
    """Header bagian atas dengan judul dan deskripsi halaman."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("header")
        self.setMinimumHeight(64)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(24, 0, 24, 0)
        layout.setSpacing(0)

        # Kolom kiri: judul dan deskripsi
        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(2)

        self.title_label = QLabel("Dashboard")
        self.title_label.setObjectName("headerTitle")

        self.subtitle_label = QLabel("Ringkasan monitoring dan potensi banjir Bandung Raya")
        self.subtitle_label.setObjectName("headerSubtitle")
        self.subtitle_label.setWordWrap(True)

        text_column.addWidget(self.title_label)
        text_column.addWidget(self.subtitle_label)
        layout.addLayout(text_column)

    def set_page_info(self, title: str, description: str) -> None:
        """Perbarui judul dan deskripsi halaman aktif."""
        self.title_label.setText(title)
        self.subtitle_label.setText(description)
