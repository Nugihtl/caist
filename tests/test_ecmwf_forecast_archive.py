"""Offline V4 tests. All HTTP behavior is mocked."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.data import ecmwf_archive_analysis as analysis
from src.data import ecmwf_archive_pilot as pilot
from src.data import ecmwf_forecast_archive as ar
from src.data import ecmwf_grid_acquisition as v3
from src.data import ecmwf_grid_crosswalk as geo


DAY = datetime(2025, 5, 16, tzinfo=timezone.utc)
NOW = datetime(2026, 12, 3, 1, 25, tzinfo=timezone.utc)
NODE = geo.GridNode("O1280:1181:1418", -6.924428689827662, 107.60539629005059, 1181, 1418, 4744)
DISTRICT = "32.73.10"


def make_payload(node=NODE, *, begin=DAY, count=73, local=False, rain=2, temp=23):
    zone = ar.v3.JAKARTA if local else timezone.utc
    return {
        "latitude": node.latitude, "longitude": node.longitude, "elevation": 690,
        "timezone": "Asia/Jakarta" if local else "GMT", "utc_offset_seconds": 25200 if local else 0,
        "hourly_units": v3.UNITS.copy(), "generationtime_ms": 0.1,
        "hourly": {"time": [(begin + i * ar.HOUR).astimezone(zone).replace(tzinfo=None).isoformat()
                            for i in range(count)], "precipitation": [rain] * count,
                   "temperature_2m": [temp] * count},
    }


def fixture(*, kind="single_run", payload=None, status=200, identity="entry_1"):
    count, local = (73, False) if kind == "single_run" else (74, True)
    payload = make_payload(begin=ar.floor_hour(NOW) if local else DAY, count=count, local=local) \
        if payload is None else payload
    response = ar.json_bytes(payload)
    params = v3.parameters([NODE])
    meta = ar.metadata(identity, kind, NOW, NOW + timedelta(seconds=10), list(v3.UNITS), count,
                       {DISTRICT: "Test"}, initialization=None if local else v3.utc_text(DAY),
                       event_date="2025-05-16", lead_window_start_hour=0, lead_window_end_hour=24)
    if local:
        params["forecast_hours"] = count
    else:
        del params["forecast_hours"]
        params.update(run="2025-05-16T00:00", timezone="GMT")
        meta["run_parameter"] = params["run"]
    batches = [dict(batch=1, endpoint=meta["source_endpoint"], node_ids=[NODE.node_id], parameters=params,
                    attempts=[
                        dict(attempt=1, raw_file="raw/batch_001.json", raw_sha256=ar.digest(response),
                             requested_at_utc=v3.utc_text(NOW), http_status=status,
                             finished_at_utc=v3.utc_text(NOW + timedelta(seconds=2)),
                             responded_at_utc=v3.utc_text(NOW + timedelta(seconds=2))),
                    ])]
    files = {"grid_nodes.csv": ar.csv_bytes(("node_id", "latitude", "longitude"), [
        dict(node_id=NODE.node_id, latitude=NODE.latitude, longitude=NODE.longitude)
    ]), "raw/batch_001.json": response}
    for method in geo.METHODS:
        files[f"crosswalk_{method}.csv"] = ar.csv_bytes(
            ("node_id", "district_code", "method", "coverage_weight"), [
                dict(node_id=NODE.node_id, district_code=DISTRICT, method=method, coverage_weight=1),
            ])
    return meta, batches, files


def test_horizon_excludes_current_and_straddling_precipitation_hour():
    base = ar.floor_hour(NOW)
    assert ar.horizon(base, NOW, None, "precipitation", "live") == (
        0, None, None, "2026-12-03T00:00:00Z",
    )
    assert ar.horizon(base + ar.HOUR, NOW, None, "precipitation", "live")[:3] == (1, None, None)
    assert ar.horizon(base + 2 * ar.HOUR, NOW, None, "precipitation", "live")[:3] == (2, 1, None)
    assert ar.horizon(base + 73 * ar.HOUR, NOW, None, "precipitation", "live")[1] == 72
    assert ar.horizon(base + ar.HOUR, base, None, "precipitation", "live")[1] == 1
    assert ar.horizon(base + ar.HOUR, NOW, None, "temperature_2m", "live") == (1, 1, None, None)
    assert ar.horizon(DAY + 48 * ar.HOUR, NOW, DAY, "precipitation", "single_run")[:3] == (48, None, 48)


def test_atomic_snapshot_failure_does_not_publish(tmp_path):
    with pytest.raises(RuntimeError), ar.atomic_directory(tmp_path, "entry") as stage:
        ar.write_new(stage / "some.csv", b"partial")
        assert not (tmp_path / "entry").exists()
        raise RuntimeError("simulate a partial write failure")
    assert not list(tmp_path.iterdir())
    path = ar.publish(tmp_path, "entry", {"some.csv": b"complete"})
    assert (path / "some.csv").read_bytes() == b"complete"


def test_same_id_is_immutable_but_distinct_retrieval_is_kept(tmp_path):
    meta, batches, files = fixture()
    path, quality = ar.archive_entry(tmp_path, meta, batches, files)
    with pytest.raises(FileExistsError):
        ar.archive_entry(tmp_path, meta, batches, files | {"extra.json": b"{}"})
    assert not (path / "extra.json").exists()
    assert ar.verify_entry(path)[2] == quality
    # Equal values and timestamps are not an instruction to discard a retrieval.
    again, quality2 = ar.archive_entry(tmp_path, meta | {"snapshot_id": "entry_2"}, batches, files)
    assert again != path and quality2["snapshot_content_fingerprint"] == quality["snapshot_content_fingerprint"]


def test_validate_raw_and_table_hashes_and_raw_to_table_reproduction(tmp_path):
    meta, batches, files = fixture()
    out, _ = ar.archive_entry(tmp_path, meta, batches, files)
    raw = out / "raw/batch_001.json"
    raw.write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256"):
        ar.verify_entry(out)
    raw.write_bytes(files["raw/batch_001.json"])
    table = out / "grid_hourly.csv"
    table.write_bytes(b"not the reconstructed forecast")
    manifest = out / "file_hashes.json"
    hashes = json.loads(manifest.read_bytes())
    hashes["grid_hourly.csv"] = ar.digest(table.read_bytes())
    manifest.write_bytes(ar.json_bytes(hashes))
    with pytest.raises(ValueError, match="not reproducible"):
        ar.verify_entry(out)


def test_timestamp_gaps_and_ordering_are_rejected(tmp_path):
    payload = make_payload()
    payload["hourly"]["time"][5] = payload["hourly"]["time"][4]
    meta, batches, files = fixture(payload=payload)
    _, q = ar.archive_entry(tmp_path, meta, batches, files)
    assert not q["time_axes_consistent"]
    assert q["grid_records"] == 0 and "gaps" in q["issues"][0]
    batches[0]["attempts"][0]["finished_at_utc"] = v3.utc_text(NOW - ar.HOUR)
    with pytest.raises(ValueError, match="retrieval ordering"):
        ar.derive(meta, batches, files)


def test_explicit_single_run_and_live_missing_initialization():
    m, b, f = fixture()
    g, d, q = ar.derive(m, b, f)
    assert not q["issues"] and g[0]["model_initialization_utc"] == v3.utc_text(DAY)
    assert g[-1]["model_lead_hours"] == 72 and g[0]["fully_future_hour_index"] is None
    assert d[0]["raw_response_hash"] == ar.digest(ar.json_bytes([g[0]["raw_response_hash"]]))
    m, b, f = fixture(kind="live")
    g, _, q = ar.derive(m, b, f)
    assert q["fully_future_precipitation_periods"] == 72
    assert all(r["model_initialization_utc"] is None and r["model_lead_hours"] is None for r in g)
    m["model_initialization_utc"] = v3.utc_text(DAY)
    with pytest.raises(ValueError, match="not supported"):
        ar.derive(m, b, f)


def test_inconsistent_explicit_initialization_in_historical_raw():
    p = make_payload()
    p["model_initialization_utc"] = v3.utc_text(DAY - ar.HOUR)
    m, b, f = fixture(payload=p)
    _, _, q = ar.derive(m, b, f)
    assert "conflicts" in q["issues"][0]


def test_missing_values_and_historical_day_require_full_24_hours():
    p = make_payload()
    p["hourly"]["precipitation"][1] = None
    p["hourly"]["precipitation"][2] = 0
    m, b, f = fixture(payload=p)
    g, d, q = ar.derive(m, b, f)
    assert q["null_grid_values"] == {"precipitation": 1}
    assert {r["value"] for r in g if r["variable"] == "precipitation" and r["model_lead_hours"] == 2} == {0}
    rows = analysis.daily_values(m, d, [{"district_code": DISTRICT, "chirps_mm": 54}])
    assert all(r["forecast_mm"] is None and r["complete_hour_count"] == 23 for r in rows)
    assert all(r["minimum_coverage_fraction"] == 0 for r in rows)


def test_units_cannot_be_silently_converted():
    p = make_payload()
    p["hourly_units"]["temperature_2m"] = "F"
    _, d, q = ar.derive(*fixture(payload=p))
    assert not d and "Unexpected temperature_2m unit" in q["issues"][0]


def test_duplicate_node_requests_are_rejected():
    m, b, f = fixture()
    b.append(b[0] | {"batch": 2, "attempts": []})
    with pytest.raises(ValueError, match="Duplicate"):
        ar.derive(m, b, f)


def test_retrieval_historical_request_and_http_failure_bytes(tmp_path):
    raw = b'{"error": true, "reason": "run missing"}'
    calls = []

    class Session:
        def get(self, url, *, params, timeout, allow_redirects):
            calls.append(url)
            assert url == ar.SINGLE_RUNS and params["run"] == "2025-05-16T00:00"
            assert params["models"] == "ecmwf_ifs" and params["elevation"] == "nan"
            assert "forecast_hours" not in params and not allow_redirects and timeout == (10, 45)
            return SimpleNamespace(content=raw, status_code=400)

    start, end, batches, captured, limited = pilot.retrieve(
        Session(), [NODE], init=DAY, clock=lambda: NOW, sleep=pytest.fail,
    )
    assert not limited and len(calls) == 1
    meta, _, files = fixture()
    meta["retrieval_started_at_utc"], meta["retrieval_completed_at_utc"] = map(v3.utc_text, (start, end))
    path, q = ar.archive_entry(tmp_path, meta, batches, files | captured)
    assert (path / "raw/batch_001.json").read_bytes() == raw
    assert q["issues"] == ["Batch 1: no HTTP 200 response"]


def row(code, measurement, method="mir", cover=1, lead=None):
    return dict(district_code=code, valid_time_utc="2025-05-16T01:00:00Z", variable="precipitation",
                aggregation_method=method, model_lead_hours=lead, value=measurement, coverage_fraction=cover)


def test_revisions_use_correct_clock_and_preserve_missing_and_zero():
    def entry(kind, ident, hours, init, rainfall, lead=None):
        meta = dict(kind=kind, snapshot_id=ident, retrieval_completed_at_utc=v3.utc_text(NOW + hours * ar.HOUR),
                    event_date="2025-05-16" if kind == "single_run" else None, model_initialization_utc=init)
        return meta, [row(DISTRICT, rainfall, lead=lead)], {}

    older, newer = v3.utc_text(DAY - ar.HOUR), v3.utc_text(DAY)
    items = [entry("single_run", "later_run", 0, newer, 6, 1),
             entry("single_run", "earlier_run", 2, older, 3, 2),
             entry("single_run", "repeat_earlier_run", 3, older, 30, 2),
             entry("live", "first", 0, None, 0),
             entry("live", "second", 1, None, 4),
             entry("live", "third", 2, None, None)]
    one, two, history = analysis.revisions(items)
    assert one["absolute_revision_mm"] == 4 and one["percent_revision"] is None
    assert one["previous_snapshot_age_hours"] == 1 and one["latest_snapshot_age_hours"] == 0
    assert two["latest_forecast"] is None and two["absolute_revision_mm"] is None
    assert history["previous_snapshot_id"] == "earlier_run" and history["percent_revision"] == 100
    assert history["previous_model_lead_hours"] == 2 and history["latest_model_lead_hours"] == 1


def test_crosswalk_rankings_use_common_covered_districts_with_ties():
    a, b, c = "A", "B", "C"
    rows = [row(a, 3), row(b, 2), row(c, None, cover=.5),
            row(a, 1 + 1e-12, "voronoi"), row(b, 1, "voronoi"), row(c, 20, "voronoi")]
    r, s, t = analysis.crosswalk_comparison({"kind": "live", "snapshot_id": "one"}, rows)
    assert (r["mir_rank"], r["voronoi_rank"], r["rank_delta"]) == (1, 1.5, -0.5)
    assert s["rank_delta"] == .5 and t["rank_delta"] is None
    assert t["coverage_difference_pp"] == -50 and t["absolute_difference_mm"] is None
    assert analysis.summary([r, s, t])["mean_absolute_difference_mm"] == pytest.approx(1.5)


def test_revisions_do_not_mix_changed_spatial_support():
    settings = dict(kind="live", retrieval_completed_at_utc=v3.utc_text(NOW),
                    model_initialization_utc=None)
    one = settings | dict(snapshot_id="one", revision_support_fingerprints={DISTRICT: "a"})
    two = settings | dict(snapshot_id="two", revision_support_fingerprints={DISTRICT: "b"})
    assert not analysis.revisions([(one, [row(DISTRICT, 4)], {}), (two, [row(DISTRICT, 7)], {})])
    # Ordering must use timestamps, not strings: *.123Z sorts before *Z.
    two["revision_support_fingerprints"] = one["revision_support_fingerprints"]
    two["retrieval_completed_at_utc"] = v3.utc_text(NOW + timedelta(microseconds=123000))
    [delta] = analysis.revisions([(two, [row(DISTRICT, 7)], {}), (one, [row(DISTRICT, 4)], {})])
    assert delta["revision_mm"] == 3 and delta["previous_snapshot_id"] == "one"


def test_real_baseline_import_matches_raw_and_preserves_input(tmp_path):
    import shutil
    repo = Path(__file__).resolve().parents[1]
    source = repo / v3.OUTPUT / ar.BASELINE_ID
    if not source.exists():
        pytest.skip("Requires the previously acquired V3 baseline")
    copied = tmp_path / v3.OUTPUT / ar.BASELINE_ID
    shutil.copytree(source, copied)
    before = {p.relative_to(copied): ar.digest(p.read_bytes()) for p in copied.rglob("*") if p.is_file()}
    path, q = ar.import_v3(tmp_path, ar.BASELINE_ID)
    assert q["grid_records"] == 10_368 and q["district_records"] == 23_040
    assert ar.verify_entry(path)[2]["fully_future_precipitation_periods"] == 70
    assert before == {p.relative_to(copied): ar.digest(p.read_bytes()) for p in copied.rglob("*") if p.is_file()}
