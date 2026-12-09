"""Dashboard with a full-width map and tomorrow’s forecast cards."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
import logging

import requests

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QCompleter,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from app.widgets.leaflet_map import LeafletMapWidget
from app.widgets.loading_popup import LoadingPopup
from config.settings import APP_DIR, ROOT_DIR
from src.data.bmkg.ui_reader import load_village_weather
from src.data.ecmwf_forecast_archive import refresh_live_archive
from src.data.ecmwf_grid_acquisition import JAKARTA
from src.data.ecmwf_rainfall_reader import h1_start
from src.gis.map_data import group_h1_scores
from src.data import h1_village_ffws as ffws
from src.ml.h1_unified import load_model, read_h1


logger = logging.getLogger(__name__)
_SOURCE_ERRORS = (OSError, KeyError, TypeError, ValueError, requests.RequestException)


def _label(text: str, style_name: str, *, wrap: bool = False) -> QLabel:
    label = QLabel(text)
    label.setObjectName(style_name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    if wrap:
        size_policy = label.sizePolicy()
        size_policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
        label.setSizePolicy(size_policy)
    return label


def _weather_range(slots: list[dict], field: str) -> str:
    values = [float(value) for slot in slots if (value := slot.get(field)) not in ("", None)]
    if not values:
        return ""
    low, high = min(values), max(values)
    span = f"{low:g}" if low == high else f"{low:g}–{high:g}"
    return span.replace(".", ",")


def _h1_status(h1: dict) -> str:
    if not h1["rankings"]:
        return f"Prakiraan hujan lengkap untuk {h1['target']} WIB belum tersedia."
    return (
        f"H+1 {h1['target']} WIB · {len(h1['rankings'])}/{h1['scope']} wilayah berperingkat "
        f"· Pembacaan sungai {h1['river_count']}/{h1['river_scope']} wilayah berpos"
    )


class _VillageResult(QObject):
    loaded = Signal(object, str)
    river_requested = Signal(str)
    sources_refreshed = Signal(str, str)
    finished = Signal()


class _LoadVillageData(QRunnable):
    def __init__(self, codes: set[str], last_river_check: str, refresh_sources: bool) -> None:
        super().__init__()
        self.codes = codes
        self.last_river_check = last_river_check
        self.refresh_sources = refresh_sources
        self.result = _VillageResult()

    def run(self) -> None:
        try:
            self._load()
        finally:
            self.result.finished.emit()

    def _load(self) -> None:
        ecmwf_issue = ""
        if self.refresh_sources:
            try:
                refresh_live_archive(ROOT_DIR)
            except _SOURCE_ERRORS:
                logger.warning("Pembaruan ECMWF gagal", exc_info=True)
                ecmwf_issue = "Pembaruan ECMWF gagal."

        now = datetime.now(JAKARTA)
        try:
            weather = {code: rows for code, rows in load_village_weather(now).items() if code in self.codes}
        except (OSError, KeyError, TypeError, ValueError):
            weather = {}

        try:
            model = load_model()
            if model["villages"].keys() != self.codes:
                raise ValueError("Kode model H+1 berbeda dari batas desa")
        except (OSError, KeyError, TypeError, ValueError):
            self.result.loaded.emit({"weather": weather, "h1": {}}, "Data model H+1 gagal dibaca.")
            if self.refresh_sources:
                self.result.sources_refreshed.emit(ecmwf_issue, "")
            return

        if not self.refresh_sources:
            h1 = self._publish_prediction(weather, model)
            if not h1 or not h1["rankings"] or h1["river_count"] == h1["river_scope"]:
                return

        target = h1_start(now).date().isoformat()
        check_river = (
            bool(model["gauges"]) and now >= ffws.cutoff_wib(target)
            and (self.refresh_sources or target != self.last_river_check)
        )
        ffws_issue = ""
        if check_river:
            self.result.river_requested.emit(target)
            try:
                ffws.collect_live(ROOT_DIR, target, model["gauges"], now)
            except _SOURCE_ERRORS:
                logger.warning("Pembaruan FFWS gagal", exc_info=True)
                ffws_issue = "Pembaruan BBWS FFWS gagal."

        if self.refresh_sources or check_river:
            self._publish_prediction(weather, model, ecmwf_issue, ffws_issue)
        if self.refresh_sources:
            self.result.sources_refreshed.emit(ecmwf_issue, ffws_issue)

    def _publish_prediction(self, weather: dict, model: dict, *issues: str) -> dict:
        try:
            h1 = read_h1(datetime.now(JAKARTA), model)
            message = _h1_status(h1)
        except (OSError, KeyError, TypeError, ValueError):
            logger.warning("Prakiraan H+1 gagal dibaca", exc_info=True)
            h1, message = {}, "Prakiraan H+1 gagal dibaca."
        status = " ".join(part for part in (message, *issues) if part)
        self.result.loaded.emit({"weather": weather, "h1": h1}, status)
        return h1


class DashboardPage(QWidget):
    """Show the map and summarize the forecast data above it."""

    prediction_updated = Signal(object, str)
    loading_changed = Signal(bool)
    sources_refreshed = Signal(str, str)

    # Leave room for the KPI row and map heading on shorter displays.
    COMPACT_HEIGHT = 680

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._last_river_check = ""
        self._loading = False
        self._manual_refresh_pending = False
        self._reload_progress = LoadingPopup(self)
        self._build_ui()
        self._index_timer = QTimer(self)
        self._index_timer.setInterval(5 * 60 * 1000)
        self._index_timer.timeout.connect(self.request_h1)
        self.setStyleSheet((APP_DIR / "styles" / "dashboard.qss").read_text(encoding="utf-8"))

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("dashboardScroll")
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setWidgetResizable(True)
        root.addWidget(self.scroll_area)

        self.content = QWidget()
        self.content.setObjectName("dashboardContent")
        layout = QVBoxLayout(self.content)
        layout.setContentsMargins(20, 12, 20, 16)
        layout.setSpacing(12)

        self.map_widget = LeafletMapWidget()
        village_count = len(self.map_widget.village_codes)
        self.very_high_count = _label("—", "dashboardKpiValue", wrap=True)
        self.low_count = _label("—", "dashboardKpiValue", wrap=True)
        for value in (self.very_high_count, self.low_count):
            value.setToolTip("Jumlah wilayah dalam kelas indeks H+1 dengan ambang historis tetap.")
        self.weather_value = _label("—", "dashboardKpiValue", wrap=True)
        self.weather_detail = _label("", "dashboardKpiDetail", wrap=True)
        self.weather_detail.hide()
        self.retrieved_date = _label("—", "dashboardKpiValue", wrap=True)
        self.retrieved_time = _label("", "dashboardKpiDetail", wrap=True)
        self.retrieved_time.hide()
        values = (
            ("Indeks banjir sangat tinggi", (self.very_high_count,)),
            ("Indeks banjir rendah", (self.low_count,)),
            ("Prakiraan cuaca Bandung Raya", (self.weather_value, self.weather_detail)),
            ("Data prakiraan diambil", (self.retrieved_date, self.retrieved_time)),
        )
        self.kpi_row = QWidget()
        cards = QGridLayout(self.kpi_row)
        cards.setContentsMargins(0, 0, 0, 0)
        cards.setSpacing(10)
        for column, (title, labels) in enumerate(values):
            card = QFrame()
            card.setObjectName("dashboardCard")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(12, 8, 12, 8)
            card_layout.setSpacing(4)
            card_layout.addWidget(_label(title, "dashboardKpiLabel", wrap=True))
            for label in labels:
                card_layout.addWidget(label)
            card_layout.addStretch()
            cards.addWidget(card, 0, column)
            cards.setColumnStretch(column, 1)

        self.map_section = QWidget()
        map_layout = QVBoxLayout(self.map_section)
        map_layout.setContentsMargins(0, 0, 0, 0)
        map_layout.setSpacing(6)
        map_layout.addWidget(_label("Peta Bandung Raya", "dashboardMapTitle", wrap=True))
        tomorrow = h1_start(datetime.now(JAKARTA)).strftime("%d/%m/%Y")
        self.forecast_heading = _label(f"Prakiraan banjir ({tomorrow})", "dashboardForecastDate")
        map_layout.addWidget(self.forecast_heading)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        self.village_search = QLineEdit()
        self.village_search.setPlaceholderText("Cari kelurahan/desa")
        self.village_search.setAccessibleName("Nama atau kode kelurahan/desa")
        self.village_search.setClearButtonEnabled(True)
        self.village_search.setMaximumWidth(380)
        self.village_search.setEnabled(bool(village_count))
        labels = sorted(self.map_widget.village_search_labels.values(), key=str.casefold)
        completer = QCompleter(labels, self.village_search)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.village_search.setCompleter(completer)
        self.village_search.returnPressed.connect(self._search_village)
        self.search_button = QPushButton("Cari")
        self.search_button.setEnabled(bool(village_count))
        self.search_button.clicked.connect(self._search_village)
        controls.addWidget(self.village_search, stretch=1)
        controls.addWidget(self.search_button)
        controls.addStretch()

        self.reload_button = QPushButton("Muat ulang data")
        self.reload_button.setEnabled(bool(village_count))
        self.reload_button.clicked.connect(self.refresh_h1)
        controls.addWidget(self.reload_button)
        map_layout.addLayout(controls)
        map_layout.addWidget(self.kpi_row)
        map_layout.addWidget(self.map_widget, stretch=1)
        layout.addWidget(self.map_section, stretch=1)
        self.scroll_area.setWidget(self.content)

    @Slot()
    def _search_village(self) -> None:
        query = self.village_search.text().strip().casefold()
        if not query:
            return
        matches = [
            code for code, (village, _) in self.map_widget.village_labels.items()
            if query in (code, village.casefold(), self.map_widget.village_search_labels[code].casefold())
        ]
        if len(matches) == 1:
            self.map_widget.open_village(matches[0], self._show_search_result)
        else:
            self._show_search_message("Pilih nama lengkap dari daftar atau masukkan kode ADM4.")

    def _show_search_result(self, opened: bool) -> None:
        if opened is False:
            self._show_search_message("Peta belum siap. Coba lagi setelah dimuat.")

    def _show_search_message(self, message: str) -> None:
        field = self.village_search
        QToolTip.showText(field.mapToGlobal(field.rect().bottomLeft()), message, field)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._index_timer.start()
        QTimer.singleShot(0, self, self.request_h1)

    def hideEvent(self, event) -> None:
        self._index_timer.stop()
        super().hideEvent(event)

    @Slot()
    def refresh_h1(self) -> None:
        self.request_h1(refresh_sources=True, show_progress=True)

    def request_h1(self, *, refresh_sources: bool = False, show_progress: bool = False) -> None:
        if self._loading:
            self._manual_refresh_pending |= refresh_sources
            return
        if not (refresh_sources or self.map_widget.village_codes):
            return
        self._loading = True
        self.reload_button.setEnabled(False)
        self.loading_changed.emit(True)
        if show_progress:
            self._reload_progress.begin("Mengambil prakiraan hujan terbaru dari ECMWF…")
        work = _LoadVillageData(self.map_widget.village_codes, self._last_river_check, refresh_sources)
        work.result.loaded.connect(self._show_village_data)
        work.result.river_requested.connect(self._remember_river_check)
        work.result.sources_refreshed.connect(self.sources_refreshed)
        work.result.finished.connect(self._finish_loading)
        QThreadPool.globalInstance().start(work)

    @Slot(str)
    def _remember_river_check(self, target: str) -> None:
        self._last_river_check = target
        self._reload_progress.message.setText("Mengambil pembacaan tinggi muka air dan debit…")

    @Slot(object, str)
    def _show_village_data(self, data: dict, forecast_status: str) -> None:
        h1 = data["h1"]
        groups = group_h1_scores(h1.get("rankings", {}), h1.get("score_thresholds", []))
        self.map_widget.bridge.set_village_data(data | {"h1_groups": groups})
        for value, group in (
            (self.very_high_count, groups["levels"][-1]),
            (self.low_count, groups["levels"][0]),
        ):
            value.setText(f"{group['count']} wilayah" if groups["by_village"] else "—")

        target = h1.get("target") or h1_start(datetime.now(JAKARTA)).strftime("%d/%m/%Y")
        self.forecast_heading.setText(f"Prakiraan banjir ({target})")

        date, _, time = h1.get("retrieved", "").partition(" ")
        self.retrieved_date.setText(date or "—")
        self.retrieved_time.setText(f"Pukul {time}" if time else "")
        self.retrieved_time.setVisible(bool(time))
        self._show_weather_card(data["weather"], target)
        self.prediction_updated.emit(h1, forecast_status)

    def _show_weather_card(self, weather: dict, target: str) -> None:
        target_day = target.rsplit("/", 1)[0]
        noon = datetime.strptime("12:00", "%H:%M")

        def distance_from_noon(slot: dict):
            time = slot["valid"].split()[1]
            return abs(datetime.strptime(time, "%H:%M") - noon), time

        slots = []
        for forecast in weather.values():
            choices = [
                slot for slot in forecast["slots"]
                if slot["valid"].startswith(target_day + " ")
                and any(slot.get(field) not in ("", None) for field in ("weather", "temperature", "humidity"))
            ]
            closest = min(choices, key=distance_from_noon, default=None)
            if closest is not None:
                slots.append(closest)

        if not slots:
            self.weather_value.setText("—")
            self.weather_detail.clear()
            self.weather_detail.hide()
            return

        conditions = Counter((slot.get("weather") or "").strip().casefold() for slot in slots)
        conditions.pop("", None)
        common = conditions.most_common(2)
        if len(common) == 2 and common[0][1] == common[1][1]:
            headline = "Cuaca beragam"
        elif common:
            headline = common[0][0].capitalize()
        else:
            headline = "Kondisi belum tersedia"

        temperature = _weather_range(slots, "temperature")
        humidity = _weather_range(slots, "humidity")
        metrics = []
        if temperature:
            metrics.append(f"{temperature} °C")
        if humidity:
            metrics.append(f"Kelembapan {humidity}%")

        coverage = len(slots)
        scope = len(self.map_widget.village_codes)
        covered = str(coverage) if coverage == scope else f"{coverage}/{scope}"
        times = [slot["valid"].split()[1] for slot in slots]
        first, last = min(times), max(times)
        time_range = first if first == last else f"{first}–{last}"
        detail = f"{time_range} WIB · {covered} wilayah"
        if metrics:
            detail = " · ".join(metrics) + "\n" + detail
        self.weather_value.setText(headline)
        self.weather_detail.setText(detail)
        self.weather_detail.show()

    @Slot()
    def _finish_loading(self) -> None:
        self._loading = False
        self.reload_button.setEnabled(True)
        self._reload_progress.finish()
        if self._manual_refresh_pending:
            self._manual_refresh_pending = False
            self.refresh_h1()
            return
        self.loading_changed.emit(False)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.map_widget.set_compact(event.size().height() < self.COMPACT_HEIGHT)
