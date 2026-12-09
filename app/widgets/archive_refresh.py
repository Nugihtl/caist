"""Read forecast archives in a worker when the user presses reload."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot
from PySide6.QtWidgets import QPushButton, QWidget

from app.widgets.loading_popup import LoadingPopup


def _read_archive(reader: Callable[[], dict | None]) -> tuple[dict | None, bool]:
    try:
        return reader(), False
    except (OSError, KeyError, TypeError, ValueError):
        return None, True


class _ArchiveResult(QObject):
    ready = Signal(object, bool)


class _ReadArchive(QRunnable):
    def __init__(self, reader: Callable[[], dict | None]) -> None:
        super().__init__()
        self.reader = reader
        self.result = _ArchiveResult()

    def run(self) -> None:
        archive, failed = None, True
        try:
            archive, failed = _read_archive(self.reader)
        finally:
            self.result.ready.emit(archive, failed)


class ArchiveRefresh(QObject):
    loaded = Signal(object, bool)

    def __init__(
        self, owner: QWidget, button: QPushButton, reader: Callable[[], dict | None], message: str,
        *, on_reload: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(owner)
        self._button = button
        self._reader = reader
        self._message = message
        self._popup = LoadingPopup(owner)
        self._rescan_pending = False
        button.clicked.connect(on_reload if on_reload is not None else self.start)

    def read_now(self) -> None:
        self.loaded.emit(*_read_archive(self._reader))

    @Slot()
    def start(self, *, show_progress: bool = True, rescan_if_busy: bool = False) -> None:
        if not self._button.isEnabled():
            self._rescan_pending |= rescan_if_busy
            return
        self._button.setEnabled(False)
        if show_progress:
            self._popup.begin(self._message)
        work = _ReadArchive(self._reader)
        work.result.ready.connect(self._deliver)
        QThreadPool.globalInstance().start(work)

    @Slot(object, bool)
    def _deliver(self, archive: dict | None, failed: bool) -> None:
        try:
            self.loaded.emit(archive, failed)
        finally:
            self._popup.finish()
            self._button.setEnabled(True)
            if self._rescan_pending:
                self._rescan_pending = False
                self.start(show_progress=False)
