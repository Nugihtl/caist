"""Compare H+1 rankings after adding local elevation and land cover."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from config.settings import ROOT_DIR
from src.data import ecmwf_forecast_archive as archive
from src.data import h1_village_land as land
from src.data import h1_village_validation_runs as rain
from src.gis.village_boundaries import ROSTER, VILLAGE_BOUNDARIES
from src.ml import h1_village_validation as benchmark
from src.ml import h1_village_river as river


TERRAIN = "history_and_terrain"
TERRAIN_RAIN = "history_terrain_and_forecast"


def standardize_terrain(villages, source):
    """Use the fixed roster's two static columns without fitting any event labels."""
    usable = [code for code in sorted(villages) if all(source[code][key] is not None for key in land.FEATURES)]
    if len(usable) < 2:
        raise ValueError("Too few villages have both elevation and land cover")
    columns = np.array([[source[code][key] for key in land.FEATURES] for code in usable], dtype=float)
    if (not np.isfinite(columns).all() or np.any(columns[:, 0] <= -500)
            or np.any(columns[:, 0] >= 9000) or np.any((columns[:, 1] < 0) | (columns[:, 1] > 1))):
        raise ValueError("Elevation or land cover is outside its physical range")
    center = columns.mean(axis=0)
    spread = columns.std(axis=0)
    spread[spread == 0] = 1
    return dict(zip(usable, (columns - center) / spread, strict=True))


def _features(row, values, include_rain):
    spatial = np.stack([values[code] for code in row.codes])
    if include_rain:
        return np.column_stack([spatial, np.log1p(row.rain)])
    return spatial


def _fit_terrain(rows, groups, values, penalty, include_rain):
    bounds = [(None, None)] * len(land.FEATURES)
    if include_rain:
        bounds.extend([(0, None)] * len(rain.FEATURES))
    return benchmark.fit_adjustments(
        rows, groups, [_features(row, values, include_rain) for row in rows], penalty, bounds,
    )


def evaluate(root, study_id, terrain_path, *, include_ffws=False):
    design = rain.load_design(root, study_id)
    protocol = json.loads(design["protocol.json"])
    if design["protocol.json"] != archive.json_bytes(rain.PROTOCOL):
        raise ValueError("The original H+1 dates and scoring protocol must match")
    terrain_bytes = terrain_path.read_bytes()
    terrain = json.loads(terrain_bytes)
    expected = json.loads(design["input_hashes.json"])
    if terrain["version"] != 1 or (
        terrain["adm4_boundary_sha256"] != expected[VILLAGE_BOUNDARIES.as_posix()]
        or terrain["adm4_registry_sha256"] != expected[ROSTER.as_posix()]
    ):
        raise ValueError("The raster features and the frozen H+1 design use different village boundaries")
    all_villages = json.loads(design["villages.json"])
    if terrain["villages"].keys() != all_villages.keys():
        raise ValueError("The raster and H+1 designs have different ADM4 codes")
    values = standardize_terrain(all_villages, terrain["villages"])
    villages = {code: all_villages[code] for code in values}
    reports = json.loads(design["reports.json"])
    forecasts = rain.forecast_totals(root, study_id, design)
    groups, choices, excluded = {}, {}, {}
    for part, part_reports in reports.items():
        groups[part] = benchmark.episode_ids(part_reports, protocol["episode_gap_days"])
        comparable = {day: sorted(set(codes) & villages.keys()) for day, codes in part_reports.items()}
        observed = {day: codes for day, codes in comparable.items() if codes}
        choices[part] = benchmark.build_choices(
            observed, villages, forecasts, protocol["history_smoothing_count"],
        )[0]
        excluded[part] = sum(map(len, part_reports.values())) - sum(len(row.reported) for row in choices[part])
    if not all(choices.values()):
        raise ValueError("Require complete comparable forecast dates in train and evaluation")

    fit, test = choices["fit"], choices["test"]
    penalty = protocol["ridge_strength"]
    weather = benchmark.fit_weather(fit, groups["fit"], penalty)
    spatial = _fit_terrain(fit, groups["fit"], values, penalty, False)
    combined = _fit_terrain(fit, groups["fit"], values, penalty, True)

    def predict(row):
        return {
            benchmark.HISTORY: row.history,
            benchmark.CANDIDATE: row.history + np.log1p(row.rain) @ weather,
            TERRAIN: row.history + _features(row, values, False) @ spatial,
            TERRAIN_RAIN: row.history + _features(row, values, True) @ combined,
        }

    details = benchmark.score_models(test, villages, predict)
    summary = benchmark.summarize(details, groups["test"], protocol)
    result = {
        "version": 1, "weather_study": study_id, "terrain_input": terrain_path.name,
        "terrain_sha256": archive.digest(terrain_bytes),
        "territory_features_available": {
            key: sum(row[key] is not None for row in terrain["villages"].values()) for key in land.FEATURES
        },
        "candidate_villages": len(villages),
        "excluded_reported_days": excluded,
        "fit_dates": len(fit),
        "metrics": summary,
        "fitted_standardized_terrain_coefficients": dict(zip(land.FEATURES, spatial.tolist(), strict=True)),
        "fitted_combined_coefficients": dict(zip(land.FEATURES + rain.FEATURES, combined.tolist(), strict=True)),
        "reused_2026_evaluation_dates": True,
        "outcome": "exploratory_reported_location_ranking",
    }
    if include_ffws:
        result["gauged_village_experiment"] = river.evaluate(
            root, study_id, design, protocol, reports, groups, villages, values, forecasts,
        )
    label = "combined_test" if include_ffws else "terrain_test"
    target = root / land.EXPERIMENT / (archive.new_id(label) + ".json")
    archive.write_new(target, archive.json_bytes(result))
    print(f"{target}\n{json.dumps(result, indent=2)}", flush=True)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study_id")
    parser.add_argument("terrain", type=Path)
    parser.add_argument("--include-ffws", action="store_true")
    args = parser.parse_args()
    evaluate(ROOT_DIR, args.study_id, args.terrain, include_ffws=args.include_ffws)


if __name__ == "__main__":
    main()
