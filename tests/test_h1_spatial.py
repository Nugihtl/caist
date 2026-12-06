"""Regression checks for calendar alignment and district scoring."""

from datetime import datetime, timedelta, timezone
import hashlib
import json

import pytest

from src.data import ecmwf_forecast_archive as archive
from src.data.ecmwf_grid_acquisition import JAKARTA
from src.data.ecmwf_grid_crosswalk import BOUNDARY
from src.data.ecmwf_rainfall_reader import load_h1_rainfall
from src.ml import h1_spatial


def test_h1_reader_uses_tomorrows_wib_midnight_and_rejects_old_forecast(tmp_path):
    collection = tmp_path / archive.ARCHIVE / archive.KINDS["live"]
    start = datetime(2026, 12, 5, 8, tzinfo=timezone.utc)
    retrieved = start - timedelta(minutes=10)
    code = "32.73.01"
    snapshot_id = "snapshot_calendar_test"
    rows = [{
        "district_code": code, "aggregation_method": "mir", "variable": "precipitation",
        "unit": "mm", "coverage_fraction": 1, "fully_future_hour_index": index + 1,
        "interval_start_utc": (start + timedelta(hours=index)).isoformat(),
        "valid_time_utc": (start + timedelta(hours=index + 1)).isoformat(),
        "value": index // 24 + 1,
    } for index in range(36)]
    files = {
        "metadata.json": archive.json_bytes({
            "kind": "live", "snapshot_id": snapshot_id, "districts": {code: "Sukasari"},
            "retrieval_completed_at_utc": retrieved.isoformat(),
        }),
        "quality.json": archive.json_bytes({"issues": [], "fully_future_precipitation_periods": 36}),
        "metadata/input_hashes.json": archive.json_bytes({BOUNDARY.as_posix(): {"digest": "boundary"}}),
        "district_hourly.csv": archive.csv_bytes(list(rows[0]), rows),
    }
    archive.publish(collection, snapshot_id, files)

    result = load_h1_rainfall(start, "boundary", {code}, root=tmp_path)
    assert result["target_date"].isoformat() == "2026-12-06"
    assert result["retrieved_at"] == retrieved.astimezone(JAKARTA)
    # 00:00 WIB to 24:00 WIB straddles the archive's first two rolling periods.
    assert result["rainfall_mm"] == {code: 15 * 1 + 9 * 2}
    assert load_h1_rainfall(retrieved - timedelta(seconds=1), "boundary", {code}, root=tmp_path) is None
    assert load_h1_rainfall(retrieved + timedelta(hours=25), "boundary", {code}, root=tmp_path) is None
    with pytest.raises(ValueError, match="cakupan batas"):
        load_h1_rainfall(start, "other-boundary", {code}, root=tmp_path)

    missing_id = "snapshot_missing_test"
    files["metadata.json"] = archive.json_bytes({
        "kind": "live", "snapshot_id": missing_id, "districts": {code: "Sukasari"},
        "retrieval_completed_at_utc": retrieved.isoformat(),
    })
    files["district_hourly.csv"] = archive.csv_bytes(list(rows[0]), rows[:25] + rows[26:])
    missing_root = tmp_path / "missing"
    archive.publish(missing_root / archive.ARCHIVE / archive.KINDS["live"], missing_id, files)
    assert load_h1_rainfall(start, "boundary", {code}, root=missing_root) is None


def test_h1_index_keeps_real_spatial_differences(monkeypatch, tmp_path):
    codes = [f"test-{index:02}" for index in range(80)]
    boundaries = tmp_path / "boundaries.json"
    boundaries.write_text(
        json.dumps({"features": [{"properties": {"district_code": code}} for code in codes]}),
        encoding="utf-8",
    )
    model_file = tmp_path / "model.json"
    factors = dict.fromkeys(codes, 1.0)
    factors[codes[1]] = 2.0
    model_file.write_text(json.dumps({
        "method": h1_spatial.METHOD,
        "data_version": "test",
        "boundary_sha256": hashlib.sha256(boundaries.read_bytes()).hexdigest(),
        "report_factors": factors,
        "rain_reference_mm": 10,
    }), encoding="utf-8")
    rain = dict.fromkeys(codes, 10.0)
    rain[codes[2]] = 20.0
    rain[codes[3]] = 0.0
    now = datetime(2026, 12, 5, 16, tzinfo=JAKARTA)

    def verified_rainfall(as_of, boundary_digest, district_codes, *, root):
        assert as_of == now
        assert district_codes == set(codes)
        return {
            "target_date": (as_of + timedelta(days=1)).date(),
            "retrieved_at": as_of, "rainfall_mm": rain,
        }

    monkeypatch.setattr(h1_spatial, "load_h1_rainfall", verified_rainfall)
    result = h1_spatial.load_h1_index(now, "test", model_path=model_file, boundaries_path=boundaries)
    rows = result["districts"]
    assert len(rows) == 80
    assert rows[codes[0]] == {"rain_mm": 10, "score": 50}
    assert rows[codes[1]]["score"] == rows[codes[2]]["score"] > rows[codes[0]]["score"]
    assert rows[codes[3]] == {"rain_mm": 0, "score": 0}
    with pytest.raises(ValueError, match="versi data"):
        h1_spatial.load_h1_index(now, "other", model_path=model_file, boundaries_path=boundaries)
