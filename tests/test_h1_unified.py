"""Regression checks for tomorrow’s forecast windows and combined scores."""

from datetime import datetime, timedelta, timezone

import pytest

from src.data import ecmwf_forecast_archive as archive
from src.data.ecmwf_grid_crosswalk import BOUNDARY
from src.data.ecmwf_rainfall_reader import load_village_h1_rainfall


def test_h1_reader_uses_tomorrows_wib_midnight_and_rejects_old_forecast(tmp_path, monkeypatch):
    collection = tmp_path / archive.ARCHIVE / archive.KINDS["live"]
    start = datetime(2026, 12, 5, 8, tzinfo=timezone.utc)
    retrieved = start - timedelta(minutes=10)
    code = "test-village"
    support = {code: {"grid-01": 1}}
    snapshot_id = "snapshot_calendar_test"
    rows = [{
        "node_id": "grid-01", "variable": "precipitation",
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
        "grid_hourly.csv": archive.csv_bytes(list(rows[0]), rows),
    }
    archive.publish(collection, snapshot_id, files)
    unreadable = collection / "snapshot_z_unreadable" / "metadata.json"
    unreadable.parent.mkdir()
    read_bytes = type(unreadable).read_bytes

    def reject_private_archive(path):
        if path == unreadable:
            raise PermissionError(path)
        return read_bytes(path)

    monkeypatch.setattr(type(unreadable), "read_bytes", reject_private_archive)

    result = load_village_h1_rainfall(start, "boundary", support, root=tmp_path)
    assert result["target_date"].isoformat() == "2026-12-06"
    assert result["retrieved_at"] == retrieved
    # 00:00 WIB to 24:00 WIB straddles the archive's first two rolling periods.
    assert result["rainfall_mm"] == {code: 15 * 1 + 9 * 2}
    assert load_village_h1_rainfall(retrieved - timedelta(seconds=1), "boundary", support, root=tmp_path) is None
    assert load_village_h1_rainfall(retrieved + timedelta(hours=25), "boundary", support, root=tmp_path) is None
    with pytest.raises(ValueError, match="cakupan batas"):
        load_village_h1_rainfall(start, "other-boundary", support, root=tmp_path)

    missing_id = "snapshot_missing_test"
    files["metadata.json"] = archive.json_bytes({
        "kind": "live", "snapshot_id": missing_id, "districts": {code: "Sukasari"},
        "retrieval_completed_at_utc": retrieved.isoformat(),
    })
    files["grid_hourly.csv"] = archive.csv_bytes(list(rows[0]), rows[:25] + rows[26:])
    missing_root = tmp_path / "missing"
    archive.publish(missing_root / archive.ARCHIVE / archive.KINDS["live"], missing_id, files)
    assert load_village_h1_rainfall(start, "boundary", support, root=missing_root) is None


def test_rankings_use_weather_and_river_of_the_same_model():
    from src.ml import h1_unified

    area = {"elevation_p10_m": 650, "built_up_share": 0.2, "report_days": 2}
    model = {
        "rain_reference_mm": 10.0,
        "villages": {key: area for key in ("a", "b")},
        "terrain_scale": {"elevation_center": 650, "elevation_spread": 10, "built_up_center": 0.2, "built_up_spread": 0.1},
        "gauges": {"b": {"station_code": "local", "name": "Fixture station", "level_center": 2,
                          "level_spread": 1, "flow_center": 2, "flow_spread": 1}},
        "coefficients": dict(zip(h1_unified.FEATURES, [0.2, 0.3, *h1_unified.WEATHER_COEFFICIENTS])),
    }
    before = h1_unified.rank_villages(model, {"a": 12, "b": 10}, {})
    assert before["a"]["rank"] == 1 and before["b"]["river"] is None
    after_rain = h1_unified.rank_villages(model, {"a": 12, "b": 20}, {})
    assert after_rain["b"]["rank"] == 1
    assert after_rain["b"]["score"] > before["b"]["score"]
    assert after_rain["a"]["score"] == before["a"]["score"]
    after_river = h1_unified.rank_villages(model, {"a": 12, "b": 10},
        {"local": {"water_level_m": 4, "discharge_m3_s": 30}})
    assert after_river["b"]["rank"] == 1 and after_river["b"]["river"]["water_level_m"] == 4
    assert after_river["a"]["river"] is None
    assert after_river["b"]["score"] > before["b"]["score"]
    assert set(h1_unified.rank_villages(model, {"a": 12}, {})) == {"a"}


def test_fixed_score_bands_require_the_matching_model(tmp_path):
    from src.ml import h1_unified

    model = {"study_id": "fixture", "parameter": 1}
    path = tmp_path / h1_unified.SCORE_BANDS
    assert h1_unified.load_score_bands(model, tmp_path) is None
    bands = {
        "study_id": model["study_id"], "thresholds": [1.0, 2.0, 3.0],
        "method": h1_unified.SCORE_BAND_METHOD,
        "model_sha256": archive.digest(archive.json_bytes(model)),
    }
    archive.write_new(path, archive.json_bytes(bands))
    assert h1_unified.load_score_bands(model, tmp_path) == bands
    with pytest.raises(ValueError, match="tidak cocok"):
        h1_unified.load_score_bands(model | {"parameter": 2}, tmp_path)


def test_ffws_snapshot_includes_only_data_retrieved_before_the_current_ranking(tmp_path):
    from src.data import h1_village_ffws as ffws

    tomorrow = "2026-12-06"
    observed = ffws.cutoff_wib(tomorrow)
    stamp = observed.strftime(ffws.STAMP)
    retrieved = observed + timedelta(minutes=30)
    gauge = {"test": {"station_code": "206036003"}}
    capture = {
        "requests.json": archive.json_bytes({"levels": {"retrieved_at_utc": retrieved.isoformat()}}),
        "raw/levels.json": archive.json_bytes({"resultData": [
            {"wlobscd": "206036003", "ymdhm": stamp, "wl": 5.2},
        ]}),
        "raw/flow_206036003.json": archive.json_bytes({"resultData": [
            {"fwobscd": "206035003", "ymdhm": stamp, "fw": 122},
        ]}),
    }
    archive.publish(ffws._live_storage(tmp_path, tomorrow), "capture_test", capture)
    assert ffws.read_live(tmp_path, tomorrow, gauge, observed) == {}
    assert ffws.read_live(tmp_path, tomorrow, gauge, retrieved) == {
        "206036003": {"water_level_m": 5.2, "discharge_m3_s": 122.0},
    }
    assert ffws.read_live(tmp_path, tomorrow, gauge, observed + timedelta(days=1)) == {}
