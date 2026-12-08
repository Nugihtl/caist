"""Freeze and retrieve initialized H+1 rainfall for village flood-report validation."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import date, timedelta
import json
import math
from pathlib import Path

import geopandas as gpd
import requests

from config.settings import ROOT_DIR
from src.data import ecmwf_archive_pilot as pilot
from src.data import ecmwf_backtest_metrics as metrics
from src.data import ecmwf_backtest_runs as runs
from src.data import ecmwf_forecast_archive as archive
from src.data import ecmwf_grid_acquisition as v3
from src.data import ecmwf_grid_crosswalk as grid
from src.data.bmkg.storage import collector_lock
from src.data.village_reports import EVENTS, report_days
from src.gis.village_boundaries import ROSTER, VILLAGE_BOUNDARIES, load_village_layer, read_roster
from src.ml.h1_village_pilot import STUDY, rain_support


OUTPUT = Path("experiments/h1_village_validation")
ACQUISITION = Path("data/CAIST_H1_VILLAGE_VALIDATION")
HISTORY = ("2015-01-01", "2023-12-31")
FIT = ("2024-03-15", "2025-12-28")
TEST = ("2026-01-04", "2026-10-31")
FEATURES = ("preceding_17h_mm", "target_24h_mm")
PROTOCOL = {
    "version": 1,
    "initialization": "D-1 00 UTC / 07 WIB, historical release time unverified",
    "history_period_wib": HISTORY,
    "fit_period_wib": FIT,
    "test_period_wib": TEST,
    "history_smoothing_count": 1,
    "ridge_strength": 0.1,
    "episode_gap_days": 3,
    "bootstrap_draws": 2000,
    "bootstrap_seed": 20261207,
    "primary": "episode-weighted mean test log score gain over history",
    "candidate": "log(count + 1) offset, nonnegative log1p of 17h and 24h forecast totals",
    "reference_heuristic": "(count + 1) times target rainfall in mm, floored at 0.01 mm",
    "minimum_test_episodes": metrics.MIN_BOOTSTRAP_GROUPS,
}


def forecast_windows(day):
    """ECMWF precipitation at timestep T covers the hour ending at T."""
    target = metrics.midnight(day) - timedelta(hours=7)
    init = target - timedelta(hours=17)
    return init, {
        FEATURES[0]: metrics.aligned_period(init, 17),
        FEATURES[1]: metrics.aligned_period(target, 24),
    }


def _cases(registry, events, period):
    cases = defaultdict(set)
    for (_, day), codes in report_days(registry, events, period).items():
        date.fromisoformat(day)
        cases[day].update(codes)
    return dict(sorted((day, sorted(codes)) for day, codes in cases.items()))


def prepare(root):
    """Fix residence codes, dated positive reports, time split and scope before retrieval."""
    source_hashes = {
        p.as_posix(): archive.digest((root / p).read_bytes())
        for p in (ROSTER, EVENTS, VILLAGE_BOUNDARIES)
    }
    registry = list(read_roster(root).values())
    events = archive.read_csv((root / EVENTS).read_bytes())
    layer = load_village_layer(root)
    if layer["status"] != "available":
        raise ValueError("The verified BIG village polygons are unavailable")
    frame = gpd.GeoDataFrame.from_features(layer["geojson"], crs=4326).set_index("adm4_code").sort_index()
    if frame.is_empty.any() or not frame.is_valid.all() or not frame.geom_type.isin(["Polygon", "MultiPolygon"]).all():
        raise ValueError("The verified BIG layer contains unusable village geometry")
    support = rain_support(frame)
    nodes, _ = grid.regional_grid(frame.total_bounds)
    required = set().union(*(weights.keys() for weights in support.values()))
    node_rows = [asdict(node) for node in nodes if node.node_id in required]
    if {row["node_id"] for row in node_rows} != required:
        raise ValueError("Village rainfall support does not match the native grid")

    prior = Counter(code for codes in _cases(registry, events, HISTORY).values() for code in codes)
    cases = {part: _cases(registry, events, period) for part, period in (("fit", FIT), ("test", TEST))}
    if not prior or not all(cases.values()) or max(cases["fit"]) >= min(cases["test"]):
        raise ValueError("Require BNPB history and separate chronological fit and test dates")
    matched = set(report_days(registry, events))
    named_rows = {}
    for part, (first, last) in (("fit", FIT), ("test", TEST)):
        rows = {(row["district_code"], row["date"]) for row in events if first <= row["date"] <= last}
        named_rows[part] = {"district_days_total": len(rows), "district_days_named": len(rows & matched)}

    old_path, _, _ = runs.load_study(root, STUDY)
    source_hashes[(old_path / "design/file_hashes.json").relative_to(root).as_posix()] = archive.digest(
        (old_path / "design/file_hashes.json").read_bytes()
    )
    if any(archive.digest((root / path).read_bytes()) != digest for path, digest in source_hashes.items()):
        raise ValueError("Input changed while freezing the validation design")
    name = archive.new_id("study")
    path = archive.publish(root / OUTPUT / name, "design", {
        "protocol.json": archive.json_bytes(PROTOCOL),
        "input_hashes.json": archive.json_bytes(source_hashes),
        "coverage.json": archive.json_bytes(named_rows),
        "reports.json": archive.json_bytes(cases),
        "villages.json": archive.json_bytes({
            row["adm4_code"]: {
                "district": row["adm3_code"], "parent": row["adm2_code"], "prior": prior[row["adm4_code"]],
                "name": row["desa_kelurahan_name"], "support": support[row["adm4_code"]],
            }
            for row in registry
        }),
        "grid_nodes.csv": archive.csv_bytes(list(node_rows[0]), node_rows),
    })
    print(f"{path.parent.name}: {len(frame)} villages, {len(node_rows)} IFS nodes, "
          f"{len(cases['fit'])} fit and {len(cases['test'])} test dates.", flush=True)
    return path.parent.name


def load_design(root, study_id):
    return archive.verified_files(root / OUTPUT / archive.safe_name(study_id) / "design")


def total_rainfall(values, node_ids, windows):
    """Return daily features only for nodes with every hour in both windows."""
    totals = {}
    for node in node_ids:
        windows_values = [[values.get((node, t)) for t in times] for times in windows.values()]
        if all(x is not None and math.isfinite(x) and x >= 0 for seq in windows_values for x in seq):
            totals[node] = dict(zip(windows, map(math.fsum, windows_values), strict=True))
    return totals


def _reuse(root, dates, nodes):
    old_path, _, old_plan = runs.load_study(root, STUDY)
    initializations = {forecast_windows(day)[0].date().isoformat() for day in dates}
    values, inventory = runs.load_results(
        root, old_path, {day: spec for day, spec in old_plan.items() if day in initializations},
    )
    origins = {row["initialization_utc"][:10]: row["acquisition_archive"] for row in inventory}
    result = {}
    for day in dates:
        init, windows = forecast_windows(day)
        source_day = init.date().isoformat()
        result[day] = {
            "nodes": total_rainfall(values.get(source_day, {}), nodes, windows),
            "source": origins.get(source_day),
        }
    return result


def _archive_root(root, study_id):
    return root / ACQUISITION / archive.safe_name(study_id)


def forecast_totals(root, study_id, files):
    """Replay verified old and new archives with the identical initialized-hour rule."""
    cases = json.loads(files["reports.json"])
    dates = sorted(day for part in cases.values() for day in part)
    nodes = runs.nodes_from(files)
    source_hashes = json.loads(files["input_hashes.json"])
    old_manifest = next(p for p in source_hashes if p.endswith("/design/file_hashes.json"))
    if archive.digest((root / old_manifest).read_bytes()) != source_hashes[old_manifest]:
        raise ValueError("Original ECMWF study design differs from frozen input")
    storage = _archive_root(root, study_id)
    if (storage / "reused").exists():
        old = archive.verified_files(storage / "reused")
        if json.loads(old["input_hash.json"]) != source_hashes[old_manifest]:
            raise ValueError("Reused forecasts do not match the frozen source")
        result = json.loads(old["totals.json"])
    else:
        result = _reuse(root, dates, nodes)
    if set(result) != set(dates):
        raise ValueError("Forecast dates do not match the frozen report dates")

    coverage = {}
    for day, reused in result.items():
        totals = dict(reused["nodes"])
        sources = [reused["source"]] if totals else []
        attempt_dir = storage / day
        failures = Counter()
        if attempt_dir.exists():
            for attempt in sorted(attempt_dir.glob("attempt_*")):
                available, missing = _read_new(attempt, day, nodes)
                for node, values in available.items():
                    if node in totals and totals[node] != values:
                        raise ValueError(f"Conflicting archived forecast for {node} on {day}")
                    totals[node] = values
                failures.update(missing)
                sources.append(attempt.relative_to(root).as_posix())
        coverage[day] = {"nodes": totals, "reused_nodes": len(reused["nodes"]),
                         "archives": sources, "unusable_batches": dict(failures)}
    return coverage


def _read_new(path, day, nodes):
    files = archive.verified_files(path)
    meta = json.loads(files["metadata.json"])
    start, end = (archive.stamp(meta[key]) for key in ("start", "end"))
    init, windows = forecast_windows(day)
    request = {
        "kind": "single_run", "source_endpoint": archive.SINGLE_RUNS, "variables": list(v3.UNITS),
        "run_parameter": init.strftime("%Y-%m-%dT%H:%M"),
    }
    coordinates = {node_id: (node.latitude, node.longitude) for node_id, node in nodes.items()}
    values, requested, failures = {}, set(), Counter()
    for batch in json.loads(files["batches.json"]):
        archive.validate_request(batch, request, coordinates)
        ids = batch["node_ids"]
        if requested.intersection(ids):
            raise ValueError("Duplicate node request in one forecast attempt")
        requested.update(ids)
        reply, _, _ = archive.response_body(batch, files, start, end)
        if reply is None:
            for attempt in batch["attempts"]:
                failures[str(attempt["http_status"] or attempt["error"])] += 1
            continue
        try:
            parsed = list(archive.parse_response(reply[0], ids, batch["parameters"], coordinates))
            if any(explicit is not None and explicit != init for _, _, _, explicit in parsed):
                raise ValueError("Returned initialization differs from requested run")
        except (KeyError, ValueError, TypeError):
            failures["invalid_payload"] += 1
            continue
        for node, axis, channels, _ in parsed:
            values.update({(node, v3.utc_text(t)): rain for t, rain in zip(axis, channels["precipitation"])})
    return total_rainfall(values, nodes, windows), failures


def collect(root, study_id):
    files = load_design(root, study_id)
    storage = _archive_root(root, study_id)
    with collector_lock(storage):
        _collect(root, study_id, files, storage)


def _collect(root, study_id, files, storage):
    forecasts = forecast_totals(root, study_id, files)
    if not (storage / "reused").exists():
        hashes = json.loads(files["input_hashes.json"])
        old_digest = next(v for p, v in hashes.items() if p.endswith("/design/file_hashes.json"))
        archive.publish(storage, "reused", {
            "input_hash.json": archive.json_bytes(old_digest),
            "totals.json": archive.json_bytes({
                day: {"nodes": row["nodes"], "source": row["archives"][0] if row["archives"] else None}
                for day, row in forecasts.items()
            }),
        })
    nodes = runs.nodes_from(files)
    pending = {day: sorted(nodes.keys() - row["nodes"].keys()) for day, row in forecasts.items()}
    requested = sum(map(len, pending.values()))
    if requested > runs.MAX_LOCATIONS_PER_STUDY:
        raise ValueError("Frozen plan exceeds the historical request budget")
    print(f"{requested} remaining node runs across {sum(bool(ids) for ids in pending.values())} dates.",
          flush=True)
    budget = runs.LocationBudget()

    def fetch(item):
        day, ids = item
        if budget.stop.is_set():
            return day, 0, {"deferred_after_429": 1}
        init, _ = forecast_windows(day)
        with requests.Session() as session:
            class LimitedSession:
                def get(self, url, **kwargs):
                    return budget.get(session, url, **kwargs)
            start, end, batches, raw, _ = pilot.retrieve(
                LimitedSession(), [nodes[node] for node in ids], init=init,
            )
        record = archive.publish(storage / day, archive.new_id("attempt"), raw | {
            "metadata.json": archive.json_bytes({"start": v3.utc_text(start), "end": v3.utc_text(end)}),
            "batches.json": archive.json_bytes(batches),
        })
        usable, failures = _read_new(record, day, nodes)
        return day, len(usable), dict(failures)

    with ThreadPoolExecutor(max_workers=runs.WORKERS) as pool:
        for day, count, errors in pool.map(fetch, ((d, ids) for d, ids in pending.items() if ids)):
            print(f"{day}: {count}/{len(pending[day])} added; failed batches {errors}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "collect"))
    parser.add_argument("study_id", nargs="?")
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(ROOT_DIR)
    elif args.study_id:
        collect(ROOT_DIR, args.study_id)
    else:
        parser.error("collect requires a frozen study ID")


if __name__ == "__main__":
    main()
