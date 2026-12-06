"""Offline checks for the isolated model-locked snapshot pipeline."""

import csv
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
from types import SimpleNamespace

import pytest
import requests

from src.data import ecmwf_grid_acquisition as acq
from src.data import ecmwf_grid_crosswalk as geo


NOW = datetime(2026, 12, 3, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]
NODE = geo.GridNode("O1280:1181:1418", -6.92442869, 107.60539629, 1181, 1418, 4744)
OTHER = replace(NODE, node_id="O1280:1181:1419", longitude=107.681, longitude_index=1419)


def payload(node=NODE, *, start=NOW, p=1.0, t=21.5, forecast_hours=acq.HOURS):
    return {
        "latitude": node.latitude, "longitude": node.longitude, "elevation": 700,
        "timezone": "Asia/Jakarta", "utc_offset_seconds": 25200, "generationtime_ms": 1.2,
        "hourly_units": acq.UNITS.copy(),
        "hourly": {
            "time": [(start + timedelta(hours=i)).astimezone(acq.JAKARTA)
                     .replace(tzinfo=None).isoformat() for i in range(forecast_hours)],
            "precipitation": [p] * forecast_hours,
            "temperature_2m": [t] * forecast_hours,
        },
    }


def encoded(value):
    return json.dumps(value).encode()


def response(code, body, headers=None):
    return SimpleNamespace(status_code=code, content=body, headers=headers or {})


class MockSession:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.calls = []

    def get(self, url, *, params, timeout, allow_redirects):
        self.calls.append((url, params))
        assert url == acq.ENDPOINT and timeout == (10, 30) and not allow_redirects
        reply = next(self.replies)
        if isinstance(reply, Exception):
            raise reply
        return reply


def record(value, node=NODE):
    [rec], _ = acq.parse_batch(encoded(value), [node], 1)
    return rec


def test_multi_location_parameters():
    params = acq.parameters([NODE] * 10)
    assert params["models"] == "ecmwf_ifs"
    assert params["elevation"] == ",".join(["nan"] * 10)
    assert params["hourly"] == "precipitation,temperature_2m"
    assert params["cell_selection"] == "nearest" and params["forecast_hours"] == 72
    assert params["timezone"] == "Asia/Jakarta"
    assert len(params["latitude"].split(",")) == len(params["longitude"].split(",")) == 10
    with pytest.raises(ValueError, match="1 to 10"):
        acq.parameters([NODE] * 11)


def test_400_not_retried_and_exact_body_preserved(tmp_path):
    (tmp_path / "raw").mkdir()
    original = b'{ "error": true, "reason": "bad request" }\r\n'
    session = MockSession(response(400, original))
    body, log, paused = acq.fetch_batch(session, [NODE], 1, tmp_path, clock=lambda: NOW)
    [attempt] = log["attempts"]
    assert body is None and not paused and len(session.calls) == 1
    assert attempt["http_status"] == 400
    assert attempt["raw_sha256"] == sha256(original).hexdigest()
    assert (tmp_path / attempt["raw_file"]).read_bytes() == original
    assert attempt["requested_at_utc"] == attempt["responded_at_utc"] == "2026-12-03T00:00:00Z"


def test_transient_failures_retry_and_keep_all_responses(tmp_path):
    (tmp_path / "raw").mkdir()
    success = encoded(payload())
    session = MockSession(requests.Timeout(), response(503, b"load", {"Retry-After": "4"}),
                          response(200, success))
    waits = []
    body, log, paused = acq.fetch_batch(session, [NODE], 1, tmp_path, clock=lambda: NOW, sleep=waits.append)
    assert body == success and not paused and waits == [1, 4]
    assert [a["http_status"] for a in log["attempts"]] == [None, 503, 200]
    assert (tmp_path / "raw/batch_001_attempt_02.json").read_bytes() == b"load"
    assert (tmp_path / "raw/batch_001_attempt_03.json").read_bytes() == success


def test_long_rate_limit_defers_remaining_batches(tmp_path):
    (tmp_path / "raw").mkdir()
    session = MockSession(response(429, b"rate limit", {"Retry-After": "100"}))
    body, log, paused = acq.fetch_batch(session, [NODE], 1, tmp_path, sleep=pytest.fail)
    assert body is None and paused and len(log["attempts"]) == 1


def test_single_and_multiple_location_parsing_and_nulls():
    value = payload(p=None)
    one = record(value)
    assert one.times[0] == NOW and len(one.times) == 72
    assert one.initialization_utc is None and one.values["precipitation"] == (None,) * 72
    records, audit = acq.parse_batch(encoded([payload(), payload(OTHER)]), [NODE, OTHER], 1)
    assert [r.node for r in records] == [NODE, OTHER]
    assert [r["status"] for r in audit] == ["valid", "valid"]
    initialized = record(payload() | {"model_initialization_time": "2026-12-02T18:00:00Z"})
    assert initialized.initialization_utc == "2026-12-02T18:00:00Z"


@pytest.mark.parametrize("flaw", ["timestamp", "units", "model", "location_id", "coordinates"])
def test_invalid_locations_do_not_enter_grid_rows(flaw):
    value = payload()
    if flaw == "timestamp":
        value["hourly"]["time"][1] = value["hourly"]["time"][0]
    elif flaw == "units":
        value["hourly_units"]["precipitation"] = "inch"
    elif flaw == "model":
        value["model"] = "best_match"
    elif flaw == "location_id":
        value["location_id"] = 42
    else:
        del value["latitude"]
    records, [audit] = acq.parse_batch(encoded(value), [NODE], 1)
    assert not records and audit["status"] == "invalid_location"


def test_mismatch_reported_not_reassigned():
    records, audit = acq.parse_batch(encoded([payload(OTHER), payload()]), [NODE, OTHER], 1)
    assert [r["status"] for r in audit] == ["center_mismatch", "center_mismatch"]
    assert all(r.center_error_m > 5 for r in records)
    assert not acq.deduplicate(records, "s")[0]
    assert not acq.grid_rows(records, {}, acq.provenance("s"))


@pytest.mark.parametrize("var,fields", [("precipitation", {"p": 8.0}), ("temperature_2m", {"t": 33.0})])
def test_conflicting_duplicates_quarantined_by_variable(var, fields):
    values, checks = acq.deduplicate([record(payload()), record(payload(**fields))], "s")
    preserved = next(v for v in acq.UNITS if v != var)
    assert (NODE.node_id, NOW, preserved) in values
    assert (NODE.node_id, NOW, var) not in values
    assert checks["duplicate_center_time_groups"] == 72
    assert checks["duplicate_identity_by_variable"] == dict.fromkeys(acq.UNITS, 72)
    assert checks["contradictory_center_time_by_variable"][var] == 72
    assert checks["contradictory_center_time_by_variable"][preserved] == 0


def tiny_crosswalk():
    def link(node, weight, method):
        return geo.Relationship(node.node_id, "32.73.10", "Test", node.latitude, node.longitude,
                                weight * 100, 100, weight, method)
    return geo.Crosswalk((NODE, OTHER), {"32.73.10": "Test"},
                         (link(NODE, 0.25, "mir"), link(OTHER, 0.75, "mir")),
                         (link(NODE, 0.5, "voronoi"), link(OTHER, 0.5, "voronoi")))


def test_aggregation_full_and_incomplete():
    series = [record(payload(p=2, t=22)), record(payload(OTHER, p=6, t=26), OTHER)]
    obs, _ = acq.deduplicate(series, "s")
    [row] = acq.aggregate(tiny_crosswalk(), [NOW], obs, acq.provenance("s"))
    assert row["quality_status"] == "complete"
    assert row["precipitation_mir_mm"] == 5
    assert row["precipitation_voronoi_mm"] == row["precipitation_mean_mm"] == row["precipitation_median_mm"] == 4
    assert row["precipitation_min_mm"] == 2 and row["precipitation_max_mm"] == 6
    assert row["temperature_mir_c"] == 25
    obs[(OTHER.node_id, NOW, "precipitation")] = None
    [row] = acq.aggregate(tiny_crosswalk(), [NOW], obs, acq.provenance("s"))
    assert row["quality_status"] == "incomplete"
    assert row["mir_coverage_pct"] == 25 and row["mir_missing_weight"] == 0.75
    assert row["voronoi_coverage_pct"] == 50 and row["temperature_mir_c"] == 25
    assert all(v is None for k, v in row.items() if k.startswith("precipitation_"))


def test_inconsistent_valid_time_axes_keep_grid_but_block_districts():
    series = [record(payload()), record(payload(OTHER, start=NOW + timedelta(hours=1)), OTHER)]
    log = [{"attempts": [{"http_status": 200}], "status": "http_ok", "nodes": [{"status": "valid"}] * 2,
            "node_ids": [NODE.node_id, OTHER.node_id]}]
    grid, districts, quality, _ = acq.assess(tiny_crosswalk(), series, log, "test")
    assert quality["status"] == "NO-GO" and not quality["valid_time_axes_identical"]
    assert len(grid) == 144 and len(districts) == 72
    assert {r["quality_status"] for r in districts} == {"snapshot_inconsistent"}
    assert all(r["precipitation_mir_mm"] is None for r in districts)


@pytest.mark.parametrize("forecast_hours", [acq.HOURS, acq.BUFFERED_HOURS])
def test_mocked_snapshot_outputs_metadata_and_does_not_access_database(tmp_path, monkeypatch, forecast_hours):
    boundary = tmp_path / geo.BOUNDARY
    boundary.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / geo.BOUNDARY, boundary)
    db = tmp_path / "data/caist.sqlite"
    db.write_bytes(b"must not be opened or modified")
    monkeypatch.setattr(sqlite3, "connect", lambda *_a, **_kw: pytest.fail("Unexpected SQLite connection"))
    before = db.read_bytes()
    crosswalk = geo.build_crosswalk(geo.load_boundaries(boundary))
    session = MockSession()
    calls = []
    raw = []

    def get(url, *, params, timeout, allow_redirects):
        assert url == acq.ENDPOINT and timeout == (10, 30) and allow_redirects is False
        group = crosswalk.nodes[sum(calls):sum(calls) + 10]
        assert params == acq.parameters(group, forecast_hours=forecast_hours)
        calls.append(len(group))
        content = [payload(n, forecast_hours=forecast_hours) for n in group]
        raw.append(encoded(content))
        return response(200, raw[-1])

    session.get = get
    digest = sha256(boundary.read_bytes()).hexdigest()
    out, quality = acq.acquire(tmp_path, crosswalk, digest, session, forecast_hours=forecast_hours,
                               clock=lambda: NOW, sleep=lambda _: None)
    assert calls == [10] * 7 + [2] and quality["status"] == "GO"
    assert quality["grid_hour_rows"] == 72 * forecast_hours
    assert quality["district_hour_rows"] == 80 * forecast_hours
    assert quality["complete_districts"] == 80 and quality["incomplete_districts"] == 0
    assert db.read_bytes() == before and list(db.parent.glob("caist.sqlite*")) == [db]
    with (out / "district_hourly.csv").open(encoding="utf-8") as file:
        assert {r["quality_status"] for r in csv.DictReader(file)} == {"complete"}
    metadata = json.loads((out / "metadata/snapshot_metadata.json").read_bytes())
    assert metadata["forecast_hours"] == forecast_hours
    assert metadata["model_initialization_utc"] is None and metadata["model_initialization_status"] == "UNKNOWN"
    assert metadata["retrieval_started_at_utc"] == metadata["retrieval_ended_at_utc"]
    assert metadata["snapshot_id"] == out.name and metadata["endpoint"] == acq.ENDPOINT
    assert [p.read_bytes() for p in sorted((out / "raw").glob("*.json"))] == raw
    assert json.loads((out / "metadata/input_hashes.json").read_bytes())[geo.BOUNDARY.as_posix()]["digest"] == digest


@pytest.mark.parametrize("grid_status,archive_hours,expected", [
    ("GO", 72, 0), ("GO", 70, 1), ("NO-GO", None, 1),
])
def test_live_archive_flag_publishes_only_valid_acquisition(
    monkeypatch, tmp_path, grid_status, archive_hours, expected
):
    from src.data import ecmwf_forecast_archive as archive

    boundary = tmp_path / geo.BOUNDARY
    boundary.parent.mkdir(parents=True)
    boundary.write_bytes(b"boundary fixture")
    monkeypatch.setattr(geo, "load_boundaries", lambda path: path)
    monkeypatch.setattr(geo, "build_crosswalk", lambda value: value)
    monkeypatch.setattr(geo, "validate_geometry", lambda _: {})
    published = []

    def acquire(root, crosswalk, digest, session, *, forecast_hours):
        assert forecast_hours == acq.BUFFERED_HOURS
        return root / acq.OUTPUT / "snapshot_fixture", {"status": grid_status}

    def archive_snapshot(root, snapshot):
        published.append(snapshot)
        return root / "archive" / snapshot, {
            "issues": [], "fully_future_precipitation_periods": archive_hours,
        }

    monkeypatch.setattr(acq, "acquire", acquire)
    monkeypatch.setattr(archive, "import_v3", archive_snapshot)
    assert acq.main(tmp_path, ["--live", "--forecast-hours", "74", "--archive"]) == expected
    assert published == (["snapshot_fixture"] if grid_status == "GO" else [])


def test_archive_flag_requires_explicit_live_mode(tmp_path):
    with pytest.raises(SystemExit) as error:
        acq.main(tmp_path, ["--archive"])
    assert error.value.code == 2
