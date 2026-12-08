"""Leaflet map embedded in Qt WebEngine with a narrow data-only bridge."""

from __future__ import annotations

from collections.abc import Callable
import json

from PySide6.QtCore import QObject, QSize, Qt, QUrl, QTimer, Signal, Slot
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from config.settings import MAP_FILE
from src.gis.map_data import load_map_payload


MAP_MIN_HEIGHT = 420
MAP_PREFERRED_HEIGHT = 480


class _MapView(QWebEngineView):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._preferred_height = MAP_PREFERRED_HEIGHT
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(MAP_MIN_HEIGHT)

    def sizeHint(self) -> QSize:
        return QSize(super().sizeHint().width(), self._preferred_height)

    def set_compact(self, compact: bool) -> None:
        height = MAP_MIN_HEIGHT if compact else MAP_PREFERRED_HEIGHT
        if self._preferred_height != height or self.minimumHeight() != height:
            self._preferred_height = height
            self.setMinimumHeight(height)
            self.updateGeometry()


class _MapBridge(QObject):
    statusChanged = Signal(str)
    villageDataChanged = Signal(str)

    def __init__(self, payload: dict, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._payload = json.dumps(payload, ensure_ascii=False)
        self._village_data = "{}"

    @Slot(result=str)
    def getMapData(self) -> str:
        """Expose a fixed, prevalidated payload, not filesystem operations."""
        return self._payload

    @Slot(result=str)
    def getVillageData(self) -> str:
        return self._village_data

    def set_village_data(self, payload: dict) -> None:
        self._village_data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        self.villageDataChanged.emit(self._village_data)

    @Slot(str)
    def reportStatus(self, status: str) -> None:
        self.statusChanged.emit(status[:500])


class _MapPage(QWebEnginePage):
    consoleError = Signal(str)

    def javaScriptConsoleMessage(self, level, message, line_number, source_id):
        if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
            self.consoleError.emit(f"JavaScript peta: {message} ({source_id}:{line_number})")


class LeafletMapWidget(QWidget):
    """Desktop map view for local geographic layers and the H+1 index."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self._loading_message = "Memuat peta lokal..."
        self._map_reported = False
        self._page_loaded = False
        self.status_label = QLabel(self._loading_message)
        self.status_label.setObjectName("leafletStatus")
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        self.view = _MapView(self)
        self.map_page = _MapPage(self.view)
        self.view.setPage(self.map_page)
        self.map_page.consoleError.connect(self._on_map_status)
        self.view.settings().setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True
        )
        self.view.settings().setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True
        )
        self.channel = QWebChannel(self.map_page)
        payload = load_map_payload()
        features = ((payload.get("villages") or {}).get("geojson") or {}).get("features", [])
        self.village_labels = {
            row["adm4_code"]: (row["village_name"], row["district_name"])
            for row in (feature["properties"] for feature in features)
        }
        self.village_search_labels = {
            row["adm4_code"]: " · ".join(
                row[key] for key in ("village_name", "district_name", "parent_name") if row.get(key)
            )
            for row in (feature["properties"] for feature in features)
        }
        self.village_codes = set(self.village_labels)
        self.bridge = _MapBridge(payload, self.channel)
        self.bridge.statusChanged.connect(self._on_map_status)
        self.view.loadFinished.connect(self._on_load_finished)
        self.channel.registerObject("caistBridge", self.bridge)
        self.map_page.setWebChannel(self.channel)
        layout.addWidget(self.view, stretch=1)
        layout.addWidget(self.status_label)

        if MAP_FILE.is_file():
            self.view.setUrl(QUrl.fromLocalFile(str(MAP_FILE.resolve())))
            QTimer.singleShot(15000, self._report_if_still_loading)
        else:
            self.status_label.setText(f"Halaman peta tidak ditemukan: {MAP_FILE}")

    def open_village(self, code: str, result: Callable[[bool], None]) -> None:
        self.map_page.runJavaScript(f"Boolean(window.caistMap?.openVillage({json.dumps(code)}))", result)

    def set_compact(self, compact: bool) -> None:
        """Let the Dashboard use the 420 px floor on shorter displays."""
        self.view.set_compact(compact)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._page_loaded:
            # A stacked page can be shown again without a browser resize event.
            self.map_page.runJavaScript("window.caistMap?.scheduleSizeRefresh()")

    def _on_map_status(self, message: str) -> None:
        self._map_reported = True
        self.status_label.setText(message)

    def _on_load_finished(self, succeeded: bool) -> None:
        self._page_loaded = succeeded
        if not succeeded:
            self._on_map_status("Halaman peta gagal dimuat. Periksa file HTML dan resource lokal.")

    def _report_if_still_loading(self) -> None:
        if not self._map_reported and self.status_label.text() == self._loading_message:
            self.status_label.setText(
                "Peta belum memberi status dari JavaScript. Periksa QWebChannel dan console WebEngine."
            )
