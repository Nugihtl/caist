"""Village map coverage and valid-time checks."""

from datetime import datetime, timedelta, timezone
import json

from src.data.bmkg.storage import PROCESSED, csv_bytes, json_bytes, publish
from src.data.bmkg.ui_reader import load_village_weather
from src.data.ecmwf_forecast_archive import csv_bytes as forecast_csv
from src.gis.village_boundaries import EXPECTED_CODES, load_village_layer
from src.data.ecmwf_rainfall_reader import village_day_totals


def test_village_coverage_matches_verified_roster():
    result = load_village_layer()
    assert result["count"] == EXPECTED_CODES == 611
    assert sum(result["counts"].values()) == 611
    assert len({item["properties"]["district_code"] for item in result["geojson"]["features"]}) == 80


def test_village_weather_groups_adm4_and_ignores_past_forecasts(tmp_path):
    now = datetime(2026, 12, 6, 0, tzinfo=timezone.utc)
    base = {
        "adm4": "32.04.12.2002", "adm3": "32.04.12", "analysis_utc": "2026-12-05T12:00:00Z",
        "retrieved_at_utc": "2026-12-05T14:00:00Z", "valid_utc": "2026-12-06T02:00:00Z",
        "weather_desc": "Hujan ringan", "t": 20, "hu": 85, "ws": 4,
    }
    rows = [
        base, base | {"valid_utc": "2026-12-05T23:00:00Z"},
        base | {"adm4": "32.04.07.2001"},  # The ADM3 entry disagrees with the village.
        base | {"adm4": "32.04.12.2003", "retrieved_at_utc": "2026-12-06T00:30:00Z"},
    ]
    publish(tmp_path / PROCESSED / "weather", "weather_test", {
        "weather_quality_report.json": json_bytes({"kind": "weather", "registry_scope": "verified_2025"}),
        "weather_forecast.csv": csv_bytes(rows, list(base)),
    })
    result = load_village_weather(now, tmp_path)
    assert set(result) == {"32.04.12.2002"}
    assert result["32.04.12.2002"]["slots"] == [
        {"valid": "06/12 09:00", "weather": "Hujan ringan", "temperature": "20", "humidity": "85", "wind": "4"}
    ]


def test_village_rainfall_requires_complete_grid_hours():
    start = datetime(2026, 12, 6, tzinfo=timezone.utc)
    rows = [{
        "node_id": "full", "variable": "precipitation", "fully_future_hour_index": index + 1,
        "interval_start_utc": (start + timedelta(hours=index)).isoformat(),
        "valid_time_utc": (start + timedelta(hours=index + 1)).isoformat(),
        "value": 0.25, "unit": "mm",
    } for index in range(24)]
    files = {
        "quality.json": json.dumps({"issues": [], "fully_future_precipitation_periods": 24}).encode(),
        "grid_hourly.csv": forecast_csv(list(rows[0]), rows + [r | {"node_id": "partial"} for r in rows[:-1]]),
    }
    support = {"village-a": {"full": 1}, "village-b": {"full": .4, "partial": .6}}
    assert village_day_totals(files, start, start, support) == {"village-a": 6.0}

