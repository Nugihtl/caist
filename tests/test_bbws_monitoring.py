"""Tests for the public SIH3 station feeds and CAIST's monitoring table."""

import json
import os

import pytest
from shapely.geometry import box

from src.data.bbws_monitoring import read_feed


SCOPE = {"32.04.12": ({"district_name": "Dayeuhkolot"}, box(107.6, -7, 107.7, -6.9))}


def payload(**changes):
    return {
        "name": "Pos contoh",
        "id": "test-1",
        "time": "2026-12-06 14:00:00",
        "coordinates": {"latitude": -6.95, "longitude": 107.65},
        "district": "Label API yang tidak dipakai",
    } | changes


def parse(kind, *rows):
    return read_feed(json.dumps({"data": rows}).encode(), kind, SCOPE)


def test_rainfall_zero_is_an_observation_when_timestamp_is_present():
    rain, = parse("pch", payload(rainvol=0))
    assert rain.rain_mm_per_day == 0
    assert rain.district == "Dayeuhkolot"
    assert rain.observed_at.isoformat() == "2026-12-06T14:00:00+07:00"
    assert rain.water_level_m is None


def test_river_level_and_flow_have_independent_missing_values():
    level, = parse("pda", payload(water_level=1.56, flow_rate=0))
    flow, = parse("pda", payload(water_level=0, flow_rate="2.7"))
    assert (level.water_level_m, level.discharge_m3_s) == (1.56, None)
    assert (flow.water_level_m, flow.discharge_m3_s) == (None, 2.7)


def test_observations_need_valid_location_timestamp_and_value():
    assert parse(
        "pch",
        payload(rainvol=1, coordinates={"latitude": -7.5, "longitude": 107.65}),
        payload(rainvol=3, time=None),
        payload(rainvol="NaN"),
    ) == []
    assert parse("pda", payload(water_level=0, flow_rate=0)) == []
    with pytest.raises(ValueError, match="Unexpected SIH3 station list"):
        read_feed(b'{"message":"unavailable"}', "pch", SCOPE)


def test_monitoring_displays_available_source_with_partial_error():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from app.pages.monitoring_page import MonitoringPage

    app = QApplication.instance() or QApplication([])
    page = MonitoringPage(data_snapshot={})
    page.station_readings = parse("pch", payload(rainvol=0))
    page.station_errors = {"pda"}
    page._show_station_observations()
    assert page.observations.rowCount() == 1
    assert page.observations.item(0, 3).text() == "0.00"
    assert page.observations.item(0, 4).text() == "—"
    assert "Gagal memuat pos duga air" == page.status_badge.text()
    assert page.card_rain.value_label.text() == "1"
    assert page.card_level.value_label.text() == "—"
    assert page.card_flow.value_label.text() == "—"
    assert page.refresh_stations.isEnabled()
    page.close()
    app.processEvents()


def test_monitoring_requests_first_visible_station_tab_once(monkeypatch, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget

    from app.pages import monitoring_page

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(monitoring_page, "BOUNDARIES_FILE", tmp_path / "missing.geojson")
    requests = []
    fetch = monitoring_page.MonitoringPage._fetch_station_observations

    def track_fetch(page):
        requests.append(page)
        fetch(page)

    monkeypatch.setattr(monitoring_page.MonitoringPage, "_fetch_station_observations", track_fetch)
    window = QStackedWidget()
    dashboard = QWidget()
    window.addWidget(dashboard)
    page = monitoring_page.MonitoringPage(data_snapshot={})
    window.addWidget(page)
    window.show()
    try:
        app.processEvents()
        assert requests == []

        page.tabs.setCurrentWidget(page.forecast)
        window.setCurrentWidget(page)
        app.processEvents()
        assert requests == []

        page.tabs.setCurrentWidget(page.station_tab)
        app.processEvents()
        assert requests == [page]
        assert page.refresh_stations.isVisible()

        window.setCurrentWidget(dashboard)
        window.setCurrentWidget(page)
        app.processEvents()
        assert requests == [page]

        page.refresh_stations.click()
        assert requests == [page, page]
    finally:
        window.close()
