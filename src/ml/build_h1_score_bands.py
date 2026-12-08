"""Fix H+1 index bands with training-case scores and audit the 2026 cases."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np

from config.settings import ROOT_DIR
from src.data import ecmwf_forecast_archive as archive
from src.data import h1_village_ffws as ffws
from src.data import h1_village_validation_runs as study
from src.gis.map_data import H1_INDEX_GROUPS, group_h1_scores
from src.ml import h1_unified as unified
from src.ml.h1_village_validation import village_rainfall


QUANTILES = (0.25, 0.50, 0.75)


def _score_dates(model, dates, villages, forecasts, river):
    results = {}
    for day in dates:
        rain = village_rainfall(villages, forecasts[day]["nodes"])
        if rain.keys() != model["villages"].keys() or day not in river:
            raise ValueError(f"Incomplete archived H+1 inputs for {day}")
        results[day] = unified.rank_villages(
            model, {code: values[1] for code, values in rain.items()}, river[day],
        )
    return results


def _summarize(scores, reports, thresholds):
    reported = Counter()
    by_date = {}
    for day, results in scores.items():
        groups = group_h1_scores(results, thresholds)
        classifications = groups["by_village"]
        case_counts = Counter(classifications[code] for code in reports[day])
        reported.update(case_counts)
        by_date[day] = {
            "classified_counts": [group["count"] for group in groups["levels"]],
            "reported_counts": [case_counts[i] for i in range(len(H1_INDEX_GROUPS))],
        }
    return {
        "date_count": len(scores),
        "reported_case_count": sum(reported.values()),
        "reported_counts": [reported[i] for i in range(len(H1_INDEX_GROUPS))],
        "dates": by_date,
    }


def build(root: Path) -> dict:
    model = unified.load_model(root)
    study_id = model["study_id"]
    frozen = study.load_design(root, study_id)
    if frozen["protocol.json"] != archive.json_bytes(study.PROTOCOL):
        raise ValueError("The archived study protocol has changed")
    reports = json.loads(frozen["reports.json"])
    if not reports["fit"] or not reports["test"] or max(reports["fit"]) >= min(reports["test"]):
        raise ValueError("Threshold reference and test must be chronological")
    villages = json.loads(frozen["villages.json"])
    forecasts = study.forecast_totals(root, study_id, frozen)
    _, _, river, _ = ffws.load_observations(root, study_id, frozen, all_dates=True)

    fit = _score_dates(model, reports["fit"], villages, forecasts, river)
    reference = [fit[day][code]["score"] for day, codes in reports["fit"].items() for code in codes]
    thresholds = np.quantile(reference, QUANTILES, method="linear").tolist()
    if not thresholds[0] < thresholds[1] < thresholds[2]:
        raise ValueError("Reference scores do not support four distinct bands")

    test = _score_dates(model, reports["test"], villages, forecasts, river)
    return {
        "method": unified.SCORE_BAND_METHOD,
        "model_sha256": archive.digest(archive.json_bytes(model)),
        "study_id": study_id,
        "level_labels": [label for label, _ in H1_INDEX_GROUPS],
        "reference_quantiles": list(QUANTILES),
        "thresholds": thresholds,
        "fit": _summarize(fit, reports["fit"], thresholds),
        "test": _summarize(test, reports["test"], thresholds),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT_DIR / unified.SCORE_BANDS)
    args = parser.parse_args()
    report = build(ROOT_DIR)
    archive.write_new(args.output, archive.json_bytes(report))
    print(args.output)
    print("Fixed thresholds:", report["thresholds"])
    for phase in ("fit", "test"):
        data = report[phase]
        print(phase, data["date_count"], "dates and", data["reported_case_count"], "reported pairs:", data["reported_counts"])
        print("Counts above the top threshold:", [row["classified_counts"][-1] for row in data["dates"].values()])


if __name__ == "__main__":
    main()
