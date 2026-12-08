"""Fit a combined H+1 model on the frozen ADM4 report and forecast study."""

from __future__ import annotations

import argparse
from dataclasses import replace
import json
from hashlib import sha256
from pathlib import Path

import numpy as np

from config.settings import ROOT_DIR
from src.data import ecmwf_forecast_archive as archive
from src.data import h1_village_ffws as ffws
from src.data import h1_village_validation_runs as rainfall
from src.data.ecmwf_grid_crosswalk import BOUNDARY
from src.gis.village_boundaries import ROSTER, VILLAGE_BOUNDARIES
from src.ml import h1_unified as unified
from src.ml import h1_village_river as river
from src.ml import h1_village_validation as benchmark


MODEL_NAME = "combined_h1"


def _parameters(villages, land, stations, river_dates, training_dates, hashes, root):
    if land["version"] != 1 or (
        land["adm4_boundary_sha256"] != hashes[VILLAGE_BOUNDARIES.as_posix()]
        or land["adm4_registry_sha256"] != hashes[ROSTER.as_posix()]
        or set(land["villages"]) != set(villages)
    ):
        raise ValueError("Terrain and forecast study do not use the same village boundaries")
    terrain = land["villages"]
    elevations = np.array([row["elevation_p10_m"] for row in terrain.values()], dtype=float)
    built = np.array([row["built_up_share"] for row in terrain.values()], dtype=float)
    if (not np.isfinite(elevations).all() or not np.isfinite(built).all()
            or elevations.std() <= 0 or built.std() <= 0 or np.any((built < 0) | (built > 1))):
        raise ValueError("Complete village elevation and land cover are required")

    gauges, scales = river.select_gauges(stations, river_dates, training_dates)
    return {
        "method": unified.METHOD,
        "feature_names": list(unified.FEATURES),
        "adm4_boundary_sha256": land["adm4_boundary_sha256"],
        "district_boundary_sha256": sha256((root / BOUNDARY).read_bytes()).hexdigest(),
        "terrain_scale": {
            "elevation_center": float(elevations.mean()), "elevation_spread": float(elevations.std()),
            "built_up_center": float(built.mean()), "built_up_spread": float(built.std()),
        },
        "villages": {
            code: {key: terrain[code][key] for key in ("elevation_p10_m", "built_up_share")}
            | {"report_days": item["prior"], "support": item["support"]}
            for code, item in villages.items()
        },
        "gauges": {
            adm4: {
                "station_code": code, "name": stations[code]["name"],
                "level_center": float(scales[code][0][0]), "level_spread": float(scales[code][1][0]),
                "flow_center": float(scales[code][0][1]), "flow_spread": float(scales[code][1][1]),
            }
            for adm4, code in gauges.items()
        },
    }


def _design_matrix(model, choice, observations):
    gauges = model["gauges"]
    water = {code: observations.get(record["station_code"]) for code, record in gauges.items()}
    return np.array([
        unified.feature_values(model, code, float(choice.rain[i, 1]), water.get(code))
        for i, code in enumerate(choice.codes)
    ])


def train(root: Path, study_id: str, terrain_path: Path, output: Path) -> dict:
    design = rainfall.load_design(root, study_id)
    protocol = json.loads(design["protocol.json"])
    if design["protocol.json"] != archive.json_bytes(rainfall.PROTOCOL):
        raise ValueError("Rainfall study protocol has changed")
    report_days = json.loads(design["reports.json"])
    villages = json.loads(design["villages.json"])
    forecasts = rainfall.forecast_totals(root, study_id, design)
    stations, plan, observations, river_inventory = ffws.load_observations(root, study_id, design, all_dates=True)
    if set(observations) != {day for days in plan.values() for day in days}:
        raise ValueError("Finish checking all FFWS dates in the frozen study before training")
    terrain_bytes = terrain_path.read_bytes()
    params = _parameters(
        villages, json.loads(terrain_bytes), stations, observations, plan["fit"],
        json.loads(design["input_hashes.json"]), root,
    )
    groups = {part: benchmark.episode_ids(days, protocol["episode_gap_days"])
              for part, days in report_days.items()}
    rows = {part: benchmark.build_choices(days, villages, forecasts, protocol["history_smoothing_count"])[0]
            for part, days in report_days.items()}
    if any(len(rows[part]) != len(days) for part, days in report_days.items()):
        raise ValueError("The unified evaluation requires the same complete rainfall dates as the frozen study")
    fit, test = rows["fit"], rows["test"]
    rain_values = np.concatenate([choice.rain[:, 1] for choice in fit])
    wet_amounts = rain_values[rain_values > 0]
    if not wet_amounts.size:
        raise ValueError("A rainfall reference needs a positive total from the training forecasts")
    params["rain_reference_mm"] = float(np.median(wet_amounts))
    matrices = [_design_matrix(params, choice, observations[choice.day]) for choice in fit]
    fixed = np.array(unified.WEATHER_COEFFICIENTS)
    adjusted = [
        replace(choice, history=choice.history + features[:, 2:] @ fixed)
        for choice, features in zip(fit, matrices, strict=True)
    ]
    susceptibility = benchmark.fit_adjustments(
        adjusted, groups["fit"], [matrix[:, :2] for matrix in matrices],
        protocol["ridge_strength"], [(None, None), (None, None)],
    )
    coefficients = np.concatenate((susceptibility, fixed))
    params["coefficients"] = dict(zip(unified.FEATURES, coefficients.tolist(), strict=True))

    def predict(choice):
        return {
            benchmark.HISTORY: choice.history,
            MODEL_NAME: choice.history + _design_matrix(params, choice, observations[choice.day]) @ coefficients,
        }

    scored = benchmark.score_models(test, villages, predict)
    evaluated = benchmark.summarize(scored, groups["test"], protocol)
    params["evaluation"] = {
        "fit_dates": len(fit), "fit_reported_pairs": sum(len(choice.reported) for choice in fit),
        "test": evaluated, "reused_2026_dates": True,
        "test_parents": sorted({row["parent"] for row in scored}),
        "river_dates_with_pairs": {
            part: sum(river_inventory[day]["paired"] > 0 for day in days) for part, days in plan.items()
        },
        "river_observations": sum(row["paired"] for row in river_inventory.values()),
    }
    params["study_id"] = study_id
    params["terrain_sha256"] = archive.digest(terrain_bytes)
    archive.write_new(output, archive.json_bytes(params))
    return params


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study_id")
    parser.add_argument("terrain", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT_DIR / unified.MODEL)
    args = parser.parse_args()
    model = train(ROOT_DIR, args.study_id, args.terrain, args.output)
    print(args.output)
    print(json.dumps({"coefficients": model["coefficients"], "evaluation": model["evaluation"]}, indent=2))


if __name__ == "__main__":
    main()
