"""Evaluate a 72-hour rainfall baseline after verified labels pass the split audit."""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
from statistics import fmean

from config.settings import ROOT_DIR
from src.ml.flood_72h_evaluation_inputs import assemble
from src.ml.flood_window_labels import DEFAULT_EVIDENCE, parse_timestamp


FEATURES = ("rain_0_24_mm", "rain_24_48_mm", "rain_48_72_mm")
PARTITIONS = ("train", "calibration", "test_seen", "test_unseen")


def partition(rows: list[dict], calibration_start: datetime, test_start: datetime,
              held_out_codes: set[str]) -> tuple[dict[str, list[dict]], dict]:
    if calibration_start >= test_start:
        raise ValueError("Calibration must start before the test period")
    if not held_out_codes:
        raise ValueError("Provide at least one spatial holdout district")
    unknown_codes = held_out_codes - {row["district_code"] for row in rows}
    if unknown_codes:
        raise ValueError(f"Holdout codes absent from forecast data: {', '.join(sorted(unknown_codes))}")

    groups = {name: [] for name in PARTITIONS}
    episodes = defaultdict(set)
    crossing_windows = 0
    for row in rows:
        if row["label"]["value"] not in (0, 1):
            continue
        start = parse_timestamp(row["issued_at_utc"])
        end = parse_timestamp(row["valid_until_utc"])
        if start >= end:
            raise ValueError("A target window has invalid time endpoints")
        holdout = row["district_code"] in held_out_codes
        if start >= test_start:
            name = "test_unseen" if holdout else "test_seen"
        elif end > test_start or (start < calibration_start < end):
            crossing_windows += 1
            continue
        elif holdout:
            continue
        elif start >= calibration_start:
            name = "calibration"
        else:
            name = "train"

        groups[name].append(row)
        for episode in row["label"]["episode_ids"]:
            episodes[episode].add("test" if name.startswith("test_") else name)

    conflicts = {episode: sorted(names) for episode, names in sorted(episodes.items()) if len(names) > 1}
    counts = {
        name: {
            "positives": sum(row["label"]["value"] == 1 for row in part),
            "negatives": sum(row["label"]["value"] == 0 for row in part),
            "positive_episodes": len({episode for row in part for episode in row["label"]["episode_ids"]}),
        }
        for name, part in groups.items()
    }
    missing_classes = [name for name, part in counts.items() if not (part["positives"] and part["negatives"])]
    audit = {
        "calibration_start_utc": calibration_start.isoformat(),
        "test_start_utc": test_start.isoformat(),
        "held_out_districts": sorted(held_out_codes),
        "excluded_crossing_windows": crossing_windows,
        "episodes_crossing_partitions": conflicts,
        "counts": counts,
        "partitions_missing_classes": missing_classes,
    }
    return groups, audit


def compare(groups: dict[str, list[dict]]) -> dict:
    """Fit on train, calibrate separately, and score the two held-out test sets."""
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import average_precision_score, brier_score_loss
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    def xy(name):
        return ([[row[field] for field in FEATURES] for row in groups[name]],
                [row["label"]["value"] for row in groups[name]])

    train_x, train_y = xy("train")
    rain_model = make_pipeline(StandardScaler(), LogisticRegression())
    rain_model.fit(train_x, train_y)
    climatology = fmean(train_y)

    calibration_x, calibration_y = xy("calibration")
    calibrator = LogisticRegression()
    calibrator.fit(rain_model.decision_function(calibration_x).reshape(-1, 1), calibration_y)

    results = {}
    for name in ("test_seen", "test_unseen"):
        features, labels = xy(name)
        scores = {
            "constant_train_prevalence": [climatology] * len(labels),
            "rainfall_logistic": rain_model.predict_proba(features)[:, 1],
            "rainfall_logistic_calibrated": calibrator.predict_proba(
                rain_model.decision_function(features).reshape(-1, 1)
            )[:, 1],
        }
        results[name] = {
            method: {
                "average_precision": average_precision_score(labels, predicted),
                "brier": brier_score_loss(labels, predicted),
            }
            for method, predicted in scores.items()
        }
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, default=DEFAULT_EVIDENCE)
    parser.add_argument("--calibration-start", type=parse_timestamp, required=True)
    parser.add_argument("--test-start", type=parse_timestamp, required=True)
    parser.add_argument("--holdout-district", action="append", required=True)
    parser.add_argument("--run-experiment", action="store_true")
    args = parser.parse_args(argv)
    try:
        summary, rows = assemble(ROOT_DIR, args.evidence.read_bytes())
        groups, checks = partition(rows, args.calibration_start, args.test_start, set(args.holdout_district))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    blocked = bool(
        summary["label_status_counts"].get("conflicting_evidence")
        or checks["episodes_crossing_partitions"]
        or checks["partitions_missing_classes"]
    )
    result = {"input_audit": summary, "partition_audit": checks}
    if blocked:
        result["status"] = "no_go"
    elif args.run_experiment:
        result["status"] = "experiment_complete"
        result["metrics"] = compare(groups)
    else:
        result["status"] = "review_partitions_before_experiment"
    print(json.dumps(result, indent=2))
    return 2 if blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
