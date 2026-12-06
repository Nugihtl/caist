"""Assemble decision-time rainfall features and independently reviewed flood labels."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

from config.settings import ROOT_DIR
from src.data.ecmwf_forecast_archive import entries, verified_files
from src.data.ecmwf_grid_crosswalk import BOUNDARY
from src.data.ecmwf_rainfall_reader import read_rainfall_snapshot
from src.ml.flood_window_labels import (
    DEFAULT_EVIDENCE, WINDOW, Label, assess_window, by_district, read_evidence,
)


def assemble(root: Path, evidence: bytes, *, as_of: datetime | None = None) -> tuple[dict, list[dict]]:
    as_of = datetime.now(timezone.utc) if as_of is None else as_of
    if as_of.utcoffset() is None:
        raise ValueError("Evaluation cutoff needs a timezone")
    as_of = as_of.astimezone(timezone.utc)
    boundary = (root / BOUNDARY).read_bytes()
    boundary_hash = sha256(boundary).hexdigest()
    codes = {feature["properties"]["district_code"] for feature in json.loads(boundary)["features"]}
    evidence_groups = by_district(read_evidence(evidence, codes))
    candidates = {}
    processed = []
    skipped = []
    total_rows = 0

    for path in entries(root, kinds=("live",)):
        files = verified_files(path)
        meta = json.loads(files["metadata.json"])
        if meta["kind"] != "live" or meta["snapshot_id"] != path.name:
            raise ValueError(f"Invalid live archive identity: {path.name}")
        snapshot = read_rainfall_snapshot(files)
        if snapshot is None:
            skipped.append(path.name)
            continue
        archived_hash = json.loads(files["metadata/input_hashes.json"])[BOUNDARY.as_posix()]["digest"]
        if archived_hash != boundary_hash or set(snapshot["districts"]) != codes:
            raise ValueError(f"District boundary mismatch: {path.name}")

        available = snapshot["retrieved_at"].astimezone(timezone.utc)
        for code, district in snapshot["districts"].items():
            periods = district["periods"]
            origin = periods[0]["start"].astimezone(timezone.utc)
            end = periods[-1]["end"].astimezone(timezone.utc)
            if available > origin or end - origin != WINDOW:
                raise ValueError(f"Forecast and target windows differ: {path.name}, {code}")
            total_rows += 1
            rainfall = tuple(period["rainfall_mm"] for period in periods)
            key = code, origin
            previous = candidates.get(key)
            if previous is not None:
                previous_time, _, previous_rainfall = previous
                if available == previous_time and rainfall != previous_rainfall:
                    raise ValueError(f"Conflicting forecasts at the same availability time: {path.name}, {code}")
                if available <= previous_time:
                    continue
            candidates[key] = available, path.name, rainfall
        processed.append(path.name)

    rows = []
    for (code, origin), (available, snapshot_id, rainfall) in sorted(
        candidates.items(), key=lambda item: (item[0][1], item[0][0])
    ):
        if origin + WINDOW > as_of:
            label = Label(None, "window_pending", (), ())
        else:
            label = assess_window(evidence_groups.get(code, []), origin)
        rows.append({
            "district_code": code,
            "forecast_snapshot_id": snapshot_id,
            "forecast_available_at_utc": available.isoformat(),
            "issued_at_utc": origin.isoformat(),
            "valid_until_utc": (origin + WINDOW).isoformat(),
            "rain_0_24_mm": rainfall[0],
            "rain_24_48_mm": rainfall[1],
            "rain_48_72_mm": rainfall[2],
            "label": asdict(label),
        })

    counts = Counter(row["label"]["status"] for row in rows)
    verified = {row["label"]["value"] for row in rows if row["label"]["value"] is not None}
    report = {
        "evaluation_as_of_utc": as_of.isoformat(),
        "boundary_sha256": boundary_hash,
        "evidence_sha256": sha256(evidence).hexdigest(),
        "included_live_archives": processed,
        "incomplete_live_archives": skipped,
        "collapsed_overlapping_origins": total_rows - len(rows),
        "candidate_windows": len(rows),
        "distinct_issue_times": len({row["issued_at_utc"] for row in rows}),
        "label_status_counts": dict(counts),
        "status": "requires_split_validation" if verified == {0, 1} else "missing_binary_label_classes",
    }
    return report, rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, default=DEFAULT_EVIDENCE)
    parser.add_argument("--rows", action="store_true", help="Include the per-district candidate windows")
    args = parser.parse_args(argv)
    try:
        report, rows = assemble(ROOT_DIR, args.evidence.read_bytes())
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    if args.rows:
        report["rows"] = rows
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
