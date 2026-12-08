"""Show progress for manual refreshes without running a nested Qt event loop."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QVBoxLayout, QWidget


class LoadingPopup(QDialog):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("reloadProgress")
        self.setWindowTitle("Muat ulang data")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setMinimumWidth(350)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        self.message = QLabel()
        self.message.setObjectName("reloadProgressMessage")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)

        self.bar = QProgressBar()
        self.bar.setObjectName("reloadProgressBar")
        self.bar.setAccessibleName("Progres pembaruan data")
        self.bar.setTextVisible(False)
        layout.addWidget(self.bar)

        self.count = QLabel()
        self.count.setObjectName("pageDetail")
        layout.addWidget(self.count)

    def begin(self, message: str, *, total: int = 0) -> None:
        self.message.setText(message)
        self.bar.setRange(0, total)
        self.count.setVisible(total > 0)
        if total > 0:
            self.set_completed(0)
        self.adjustSize()
        self.show()

    def set_completed(self, completed: int) -> None:
        total = self.bar.maximum()
        if total:
            self.bar.setValue(completed)
            self.count.setText(f"{completed}/{total} sumber diperiksa")

    def finish(self) -> None:
        self.hide()
