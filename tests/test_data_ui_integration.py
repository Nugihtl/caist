"""Integration checks for the Stage 3-5 data-backed desktop UI."""

from __future__ import annotations

import os

import pytest

from config.settings import BOUNDARIES_FILE, DATABASE_PATH, MAP_FILE, RIVERS_FILE, ROOT_DIR
from src.database.ui_readers import load_ui_snapshot
from src.gis.map_data import load_map_payload

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_actual_database_and_dataset_inventory_are_connected():
    if not DATABASE_PATH.is_file():
        pytest.skip("Requires prepared local Stage 5 database data/caist.sqlite")
    snapshot = load_ui_snapshot()
    assert snapshot["connected"], snapshot.get("error")
    assert len(snapshot["regions"]) == 80
    assert snapshot["history"]["source_rows"] > 0
    assert snapshot["daily"]["rows"] > 0
    assert len(snapshot["datasets"]) == 6
    assert all(row["status"] == "Terintegrasi" for row in snapshot["datasets"])


def test_prediction_model_and_map_use_the_same_village_codes():
    from src.ml.h1_unified import load_model, load_score_bands

    villages = load_map_payload()["villages"]["geojson"]["features"]
    codes = {feature["properties"]["adm4_code"] for feature in villages}
    model = load_model()
    assert model["villages"].keys() == codes
    assert len(codes) == 611
    assert len(model["gauges"]) == 16
    bands = load_score_bands(model)
    assert bands is not None
    assert bands["fit"]["reported_case_count"] == model["evaluation"]["fit_reported_pairs"]
    assert sum(bands["test"]["reported_counts"]) == model["evaluation"]["test"]["village_days"]
    assert all(sum(day["classified_counts"]) == len(codes) for day in bands["test"]["dates"].values())


def test_map_payload_contains_local_boundary_and_river_layers():
    if not BOUNDARIES_FILE.is_file() or not RIVERS_FILE.is_file():
        pytest.skip("Requires prepared local Stage 3 boundary and river GeoJSON files")
    payload = load_map_payload()
    assert payload["boundaries"]["status"] == "available"
    assert payload["boundaries"]["count"] == 80
    assert payload["rivers"]["status"] == "available"
    assert payload["rivers"]["count"] > 0
    assert "80 kecamatan" in payload["coverage_note"]


def test_leaflet_assets_are_loaded_from_project_files():
    html = MAP_FILE.read_text(encoding="utf-8")
    assert 'vendor/leaflet.css' in html
    assert 'vendor/leaflet.js' in html
    assert 'https://unpkg.com/leaflet' not in html
    for asset in ("leaflet.css", "leaflet.js", "LICENSE"):
        assert (ROOT_DIR / "map" / "vendor" / asset).is_file()


def test_monitoring_shows_verified_bmkg_forecast_and_partial_coverage(monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication

    from app.pages.monitoring_page import MonitoringPage
    from app.widgets import bmkg_forecast
    from src.data.bmkg.storage import PROCESSED, csv_bytes, json_bytes, publish
    from src.data.bmkg.ui_reader import load_latest_weather

    archive = tmp_path / PROCESSED / "weather"
    publish(archive, "smoke_fixture", {})
    assert load_latest_weather(tmp_path) is None
    district = {"adm3": "32.73.01", "expected_villages": 2}
    no_forecast = {"adm3": "32.73.02", "expected_villages": 3}
    forecast = {
        **district, "analysis_utc": "2026-12-05T12:00:00Z", "valid_utc": "2026-12-05T20:00:00Z",
        "returned_villages": 1, "t_mean": 0, "hu_mean": 88, "ws_mean": None,
    }
    earlier = {**forecast, "analysis_utc": "2026-12-05T00:00:00Z"}
    bundle = publish(archive, "weather_fixture", {
        "weather_quality_report.json": json_bytes({
            "kind": "weather", "registry_scope": "verified_2025", "accepted_adm4": 1, "requested_adm4": 5,
        }),
        "weather_district_timestamps.csv": csv_bytes([earlier, forecast], list(forecast)),
        "weather_coverage_by_district.csv": csv_bytes([district, no_forecast], list(district)),
    })
    monkeypatch.setattr(bmkg_forecast, "load_latest_weather", lambda: load_latest_weather(tmp_path))

    app = QApplication.instance() or QApplication([])
    page = MonitoringPage(data_snapshot={"regions": [{"district_code": "32.73.01", "district_name": "Sukasari"}]})
    page.forecast.reload()
    widget = page.forecast
    assert "1/5" in widget.archive_status.text()
    widget.district.setCurrentIndex(widget.district.findData("32.73.01"))
    assert widget.district.currentText() == "Sukasari · 32.73.01"
    assert "05/12/2026 19:00 WIB" in widget.district_status.text()
    assert widget.table.rowCount() == 1
    assert [widget.table.item(0, i).text() for i in range(widget.table.columnCount())] == [
        "06/12/2026 03:00", "0.0", "88.0", "—", "1/2",
    ]

    widget.district.setCurrentIndex(widget.district.findData("32.73.02"))
    assert widget.table.rowCount() == 0
    assert "belum tersedia" in widget.district_status.text()

    (bundle / "weather_district_timestamps.csv").write_bytes(b"changed")
    widget.reload()
    assert "gagal diverifikasi" in widget.archive_status.text()
    assert not widget.district.isEnabled()
    page.close()
    app.processEvents()


def test_ecmwf_rainfall_keeps_complete_future_intervals_only(tmp_path):
    from datetime import datetime, timedelta, timezone

    from src.data import ecmwf_forecast_archive as archive
    from src.data.ecmwf_rainfall_reader import load_latest_rainfall

    collection = tmp_path / archive.ARCHIVE / archive.KINDS["live"]
    start = datetime(2026, 12, 5, 8, tzinfo=timezone.utc)
    code = "32.73.01"
    rows = [
        {
            "district_code": code, "aggregation_method": "mir", "variable": "precipitation",
            "unit": "mm", "coverage_fraction": 1, "fully_future_hour_index": index + 1,
            "interval_start_utc": (start + timedelta(hours=index)).isoformat(),
            "valid_time_utc": (start + timedelta(hours=index + 1)).isoformat(), "value": index // 24 + 1,
        }
        for index in range(72)
    ]
    elapsed = {**rows[0], "fully_future_hour_index": None, "value": 999}
    files = {
        "metadata.json": archive.json_bytes({"districts": {code: "Sukasari"},
                                             "retrieval_completed_at_utc": (start - timedelta(minutes=10)).isoformat()}),
        "quality.json": archive.json_bytes({"issues": [], "fully_future_precipitation_periods": 72}),
        "district_hourly.csv": archive.csv_bytes(list(rows[0]), [elapsed, *rows]),
    }
    archive.publish(collection, "snapshot_buffered", files)
    result = load_latest_rainfall(tmp_path)
    periods = result["districts"][code]["periods"]
    assert [period["rainfall_mm"] for period in periods] == [24, 48, 72]
    assert periods[0]["start"].hour == 15
    assert periods[-1]["end"] - periods[0]["start"] == timedelta(hours=72)

    files["district_hourly.csv"] = archive.csv_bytes(list(rows[0]), rows[:-1])
    archive.publish(collection, "snapshot_missing_interval", files)
    with pytest.raises(ValueError, match="Incomplete rainfall intervals"):
        load_latest_rainfall(tmp_path)
