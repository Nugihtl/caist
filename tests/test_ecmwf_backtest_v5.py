"""Offline tests for the predeclared V5 design and retrospective verification."""

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import json

import numpy as np
import pandas as pd
import pytest

from src.data import chirps_extraction as ch
from src.data import ecmwf_backtest_design as design
from src.data import ecmwf_backtest_metrics as met
from src.data import ecmwf_backtest_runs as runs
from src.data import ecmwf_forecast_archive as ar
from src.data import ecmwf_grid_acquisition as v3
from src.data import ecmwf_grid_crosswalk as geo


ROOT = Path(__file__).resolve().parents[1]
CODE = "32.73.10"
NODE = "O1280:1181:1418"
DAY = "2025-05-16"


def test_exact_utc_endpoints_exclude_initialization():
    d = met.midnight(DAY)
    points = met.aligned_period(d, 24)
    assert len(set(points)) == 24
    assert points[0] == "2025-05-16T01:00:00Z"
    assert points[-1] == "2025-05-17T00:00:00Z"
    with pytest.raises(ValueError, match="whole UTC"):
        met.aligned_period(d.replace(minute=17), 24)
    with pytest.raises(ValueError, match="whole UTC"):
        met.aligned_period(datetime(2025, 5, 16, tzinfo=v3.JAKARTA), 24)


def test_weighted_mean_and_max_without_partial_renormalization():
    ts = met.aligned_period(met.midnight(DAY), 24)
    data = {("a", t): 1 for t in ts} | {("b", t): 3 for t in ts}
    a = met.aggregate(data, {"a": .25, "b": .75}, ts)
    assert a["weighted_mm"] == 60 and a["max_node_total_mm"] == 72 and a["unique_node_mean_mm"] == 48
    assert a["usable_hours"] == 24 and a["required_nodes"] == 2 and a["min_hourly_coverage_pct"] == 100
    data.pop(("b", ts[-1]))
    out = met.aggregate(data, {"a": .25, "b": .75}, ts)
    assert out["weighted_mm"] is None and out["max_node_total_mm"] is None
    assert out["available_nodes"] == 1 and out["nodes_complete_all_hours"] == 1
    assert out["missing_hours"] == 1 and out["missing_coverage_weight"] == .75
    assert out["partial_diagnostic_sum_available_support_mm"] == 58.5
    with pytest.raises(ValueError, match="unique"):
        met.aggregate({}, {"a": 1}, [ts[0]] * 2)


def test_immutable_three_lead_plan_and_revision_pairs():
    record = dict(event_id="a", date=DAY, district_code=CODE, cohort="flood_associated", event_group="g")
    support = {(CODE, "mir"): {"a": .25, "b": .75}, (CODE, "voronoi"): {"a": .5, "b": .5}}
    plan = design.build_plan([record | {"included": True}], support)
    assert list(plan) == ["2025-05-14", "2025-05-15", DAY]
    ts = met.aligned_period(met.midnight(DAY), 24)
    values = {day: {("a", t): i + 1 for t in ts} | {("b", t): i + 3 for t in ts}
              for i, day in enumerate(plan)}
    inv = [dict(initialization_utc=day + "T00:00:00Z", snapshot_id=day,
                status="valid", retrieval_completed_at_utc=None) for day in plan]
    rows = met.windows([record], support, values, inv)
    assert [(r["lead_start_hours"], r["weighted_mm"]) for r in rows if r["method"] == "mir"] == [
        (0, 108), (24, 84), (48, 60),
    ]
    assert all(r["date"] == DAY and r["valid_window_end_utc"] == "2025-05-17T00:00:00Z" for r in rows)
    assert [r["absolute_revision_mm"] for r in met.revisions(rows)] == [24, 24]
    assert [r["mir_minus_voronoi_mm"] for r in met.crosswalk(rows)] == [12, 12, 12]
    with pytest.raises(ValueError, match="Duplicate"):
        met.windows([record, record], support, values, inv)


def test_controls_are_reproducible_screened_and_geographically_stratified():
    dates = ["2025-06-01", "2025-06-09", "2025-06-20", "2025-07-04", "2025-07-17", "2025-08-20"]
    blocked = design.report_radius(["2025-06-09"])
    points = {(CODE, d): (2 if i < 3 else 24, 1)
              for i, d in enumerate(dates)}
    args = set(dates), blocked, {CODE: "32.73"}
    a, audit = design.pick_controls(points, *args)
    b, _ = design.pick_controls(dict(reversed(list(points.items()))), *args)
    assert a == b and len(a) == 2
    assert all(day not in blocked for _, _, day in a)
    assert any(r["reason"] == "no_eligible_spaced_control" for r in audit)


def test_event_group_handles_boundaries_without_leakage():
    groups = design.grouped_dates(["2026-01-01", "2025-12-31", "2025-12-28", "2026-01-08"])
    assert len(set(groups.values())) == 2
    assert groups["2025-12-28"] == groups["2026-01-01"]
    assert groups["2026-01-08"] != groups["2026-01-01"]


def test_chirps_area_extraction_masks_missing_not_zero():
    zone = ch._Zone(4, np.array([0, 1]), np.array([1, 3]), np.array([0, 1]))
    yy = ch._Year(pd.to_datetime(["2025-05-16", "2025-05-17", "2025-05-18"]),
                  np.array([[0, 12], [0, 10], [0, 2]]),
                  np.array([[True, True], [False, True], [False, False]]), {})
    r = ch._aggregate(zone, yy)
    assert r[ch.WEIGHTED][:2].tolist() == [9, 10]
    assert r["coverage_fraction"].tolist() == [1, .75, 0] and np.isnan(r[ch.WEIGHTED][-1])


def test_real_chirps_validation_and_documentary_levels():
    if not (ROOT / ch.OUTPUT / ch.DAILY_CSV).exists() or not (ROOT / design.DIBI).exists():
        pytest.skip("Requires provisioned CHIRPS and DIBI")
    admin = geo.load_boundaries(ROOT / geo.BOUNDARY)
    ref, baseline, dates, meta, error = design.extract_reference(ROOT, admin)
    assert error < 1e-8 and max(dates) == "2026-10-31" and len(meta) == 3
    assert ref[("32.04.34", DAY)][0] == pytest.approx(60.40354, abs=1e-5)
    assert baseline[("32.04.34", "05")] > 0
    events, evidence, corroboration, dates = design.documentary_inventory(ROOT, admin, max(dates))
    assert len([r for r in events if design.FIRST <= r["date"] <= "2026-10-31"]) == 115
    assert corroboration["32.04", DAY] and DAY in dates
    assert all(not r["district_codes"] for r in evidence if r["source"] == design.DIBI.name)


def test_continuous_metric_maths_and_small_samples():
    rows = [dict(weighted_mm=a, chirps_mm=b, climatology_mm=4, event_group="one")
            for a, b in [(2, 1), (5, 4), (3, 8)]]
    m = met.continuous(rows, uncertainty=True)
    assert m["mae_mm"] == pytest.approx(7 / 3) and m["rmse_mm"] == 3
    assert m["mean_bias_error_mm"] == -1 and m["relative_bias_pct"] == pytest.approx(-300 / 13)
    assert m["groups"] == 1 and m["mae_ci_low"] is None
    assert m["mae_skill"] == pytest.approx(0) and m["spearman"] == pytest.approx(.5)
    assert m["kendall"] == pytest.approx(1 / 3)


def test_kendall_handles_ties_and_undefined_correlations():
    assert met.correlation(np.array([1, 1, 2]), np.array([1, 2, 3]), kendall=True) == pytest.approx(2 / np.sqrt(6))
    assert met.correlation(np.array([1, 1, 1]), np.array([1, 2, 3]), kendall=True) is None
    assert met.correlation(np.array([1, 2]), np.array([1, 2]), kendall=True) is None


def test_wilcoxon_uses_one_comparison_per_group_on_matched_cases():
    rows = [dict(weighted_mm=1, chirps_mm=0, climatology_mm=5, event_group="long")] * 3
    rows += [
        dict(weighted_mm=3, chirps_mm=0, climatology_mm=1, event_group="short"),
        dict(weighted_mm=1, chirps_mm=0, climatology_mm=1, event_group="zero"),
        dict(weighted_mm=None, chirps_mm=0, climatology_mm=1, event_group="missing_forecast"),
        dict(weighted_mm=9, chirps_mm=0, climatology_mm=None, event_group="missing_climatology"),
        dict(weighted_mm=9, chirps_mm=0, climatology_mm=1, event_group=""),
    ]
    result = met.wilcoxon_against_climatology({0: rows})[0]
    assert (result["pairs"], result["groups"]) == (5, 3)
    assert result["median_difference_mm"] == 0
    assert result["statistic"] == 1
    assert result["p_holm"] == pytest.approx(1)


def test_wilcoxon_holm_uses_the_planned_leads_when_one_has_only_zero_differences():
    row = dict(weighted_mm=0, chirps_mm=0)
    results = met.wilcoxon_against_climatology({
        0: [dict(row, climatology_mm=n, event_group=str(n)) for n in range(1, 6)],
        24: [dict(row, climatology_mm=n, event_group=str(n)) for n in range(1, 5)],
        48: [dict(row, climatology_mm=0, event_group="zero")],
    })
    assert results[0]["median_difference_mm"] == -3
    assert results[0]["p_holm"] == pytest.approx(0.1875)
    assert results[24]["p_holm"] == pytest.approx(0.25)
    assert results[48]["median_difference_mm"] == 0
    assert results[48]["p_holm"] is None


def test_bootstrap_reproduces_whole_group_uncertainty():
    rows = [dict(weighted_mm=i, chirps_mm=2, climatology_mm=4, event_group=str(i))
            for i in range(12) for _ in range(i + 1)]
    a = met.continuous(rows, uncertainty=True)
    b = met.continuous(list(reversed(rows)), uncertainty=True)
    assert a["mae_ci_low"] == b["mae_ci_low"] < a["mae_mm"] < a["mae_ci_high"]
    assert a["groups"] == 12 and a["group_weight_effective_count_proxy"] < 12


def test_contingency_counts_undefined_and_sample_gate():
    rows = [dict(weighted_mm=p, chirps_mm=o, event_group=f"{p}-{o}-{i}")
            for p, o in [(0, 0), (0, 10), (10, 0), (10, 10)] for i in range(9)]
    s = met.contingency(rows, 10)
    assert [s[k] for k in ("hits", "false_alarms", "misses", "correct_negatives")] == [9] * 4
    assert s["pod"] == s["far"] == .5 and s["csi"] == pytest.approx(1 / 3) and s["frequency_bias"] == 1
    assert met.contingency(rows, 50)["pod"] is None
    assert met.contingency(rows[:6], 10)["csi"] is None


def test_association_pre_date_excludes_report_day():
    start = met.midnight(DAY)
    init = "2025-05-14"
    data = {(NODE, t): i for i, t in enumerate(met.aligned_period(met.midnight(init), 72), 1)}
    [r] = met.association([{"date": DAY, "district_code": CODE}], {(CODE, "mir"): {NODE: 1}}, {init: data})
    assert r["forecast_48h_strictly_pre_date_mm"] == sum(range(1, 49))
    assert r["forecast_24h_through_report_day_mm"] == sum(range(49, 73))
    assert r["max_hourly_within_72h_mm"] == 72 and met.aligned_period(start, 24)[-1].startswith("2025-05-17")


def test_mocked_single_run_v4_storage_and_hash_validation(tmp_path, monkeypatch):
    node_fields = ["node_id", "latitude", "longitude", "gaussian_row", "longitude_index", "number_of_longitudes"]
    node_data = dict(zip(node_fields, (NODE, -6.92442869, 107.60539629, 1181, 1418, 4744)))
    frozen = {"grid_nodes.csv": ar.csv_bytes(node_fields, [node_data])}
    for method in geo.METHODS:
        link = dict(node_id=NODE, district_code=CODE, coverage_weight=1, method=method)
        frozen[f"crosswalk_{method}.csv"] = ar.csv_bytes(list(link), [link])
    design_dir = tmp_path / design.OUTPUT / "study"
    ar.publish(design_dir, "design", frozen | {
        "request_plan.json": ar.json_bytes({DAY: {"districts": [CODE], "nodes": [NODE]}}),
        "district_roster.json": ar.json_bytes({CODE: "Astana Anyar"}),
    })
    monkeypatch.setattr(runs, "source_inventory", lambda root: {})
    raw_times = [met.midnight(DAY), *[ar.stamp(t) for t in met.aligned_period(met.midnight(DAY), 72)]]
    body = ar.json_bytes({
        "longitude": node_data["longitude"], "latitude": node_data["latitude"], "timezone": "GMT",
        "utc_offset_seconds": 0, "hourly_units": v3.UNITS,
        "hourly": {"time": [t.replace(tzinfo=None).isoformat() for t in raw_times],
                   "precipitation": [None] + [2] * 72, "temperature_2m": [24] * 73},
    })

    class Mock:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def get(self, url, *, params, **kwargs):
            assert url == ar.SINGLE_RUNS and params["run"] == DAY + "T00:00"
            assert params["models"] == "ecmwf_ifs" and params["elevation"] == "nan"
            return SimpleNamespace(status_code=200, content=body)

    result = runs.collect(tmp_path, "study", session_factory=Mock)
    assert result["retrieved"] == 1
    path, _, plan = runs.load_study(tmp_path, "study")
    forecast, [info] = runs.load_results(tmp_path, path, plan)
    assert info["initialization_utc"] == DAY + "T00:00:00Z" and info["http_200"] == 1
    assert forecast[DAY][NODE, DAY + "T00:00:00Z"] is None
    assert forecast[DAY][NODE, DAY + "T01:00:00Z"] == 2
    raw = path / "historical_runs" / f"run_{DAY}" / "raw/batch_001.json"
    assert raw.read_bytes() == body
    raw.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="SHA-256"):
        runs.load_results(tmp_path, path, plan)
