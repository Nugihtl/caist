"""Evaluate the same combined H+1 ranking in the app and historical tests."""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
import math
from pathlib import Path

from scipy.stats import rankdata

from config.settings import ROOT_DIR
from src.data import ecmwf_forecast_archive as archive
from src.data import h1_village_ffws as ffws
from src.data.ecmwf_grid_acquisition import JAKARTA
from src.data.ecmwf_rainfall_reader import h1_start, load_village_h1_rainfall
from src.gis.village_boundaries import EXPECTED_CODES, VILLAGE_BOUNDARIES


MODEL = Path("experiments/h1_unified/model.json")
SCORE_BANDS = Path("experiments/h1_unified/score_bands.json")
SCORE_BAND_METHOD = "quartiles_of_fitted_reported_case_scores_v1"
METHOD = "adm4_combined_h1_v1"
FEATURES = ("elevation_p10_m", "built_up_share", "rain_h1", "water_level_m", "discharge_m3_s")
# Rain scales susceptibility by the forecast total. Two related river readings share one
# bounded multiplier with a neutral value at the station's reference conditions.
WEATHER_COEFFICIENTS = (1.0, math.log(2) / 2, math.log(2) / 2)


def load_model(root: Path = ROOT_DIR) -> dict:
    model = json.loads((root / MODEL).read_bytes())
    if (
        model["method"] != METHOD or model["feature_names"] != list(FEATURES)
        or set(model["coefficients"]) != set(FEATURES) or len(model["villages"]) != EXPECTED_CODES
        or not math.isfinite(model["rain_reference_mm"]) or model["rain_reference_mm"] <= 0
        or model["adm4_boundary_sha256"] != sha256((root / VILLAGE_BOUNDARIES).read_bytes()).hexdigest()
    ):
        raise ValueError("Parameter H+1 tidak cocok dengan batas desa dan kelurahan")
    if not model["gauges"].keys() <= model["villages"].keys():
        raise ValueError("Wilayah pos sungai di luar cakupan model")
    return model


def load_score_bands(model: dict, root: Path = ROOT_DIR) -> dict | None:
    """Read fixed thresholds tied to this model and its frozen reference study."""
    try:
        bands = json.loads((root / SCORE_BANDS).read_bytes())
    except FileNotFoundError:
        return None

    thresholds = bands["thresholds"]
    if (
        bands["method"] != SCORE_BAND_METHOD
        or bands["model_sha256"] != archive.digest(archive.json_bytes(model))
        or bands["study_id"] != model["study_id"]
        or len(thresholds) != 3
        or any(type(value) not in (int, float) or not math.isfinite(value) for value in thresholds)
        or not thresholds[0] < thresholds[1] < thresholds[2]
    ):
        raise ValueError("Ambang indeks H+1 tidak cocok dengan model atau belum sah.")
    return bands


def feature_values(model: dict, code: str, rain_mm: float, water: dict | None) -> tuple:
    area = model["villages"][code]
    terrain = model["terrain_scale"]
    rainfall = math.log1p(rain_mm / model["rain_reference_mm"])
    water_columns = (0.0, 0.0)
    if water is not None:
        scale = model["gauges"][code]
        water_columns = (
            math.tanh((water["water_level_m"] - scale["level_center"]) / scale["level_spread"]),
            math.tanh((math.log1p(water["discharge_m3_s"]) - scale["flow_center"]) / scale["flow_spread"]),
        )
    return (
        (area["elevation_p10_m"] - terrain["elevation_center"]) / terrain["elevation_spread"],
        (area["built_up_share"] - terrain["built_up_center"]) / terrain["built_up_spread"],
        rainfall,
        *water_columns,
    )


def rank_villages(model: dict, rainfall: dict, observations: dict) -> dict:
    """Omit unavailable river terms without recording missing measurements as zero."""
    values, scores = {}, []
    coefficients = [model["coefficients"][name] for name in FEATURES]
    for code, rain_mm in sorted(rainfall.items()):
        area = model["villages"][code]
        gauge = model["gauges"].get(code)
        water = observations.get(gauge["station_code"]) if gauge else None
        terms = feature_values(model, code, rain_mm, water)
        score = math.log1p(area["report_days"]) + math.fsum(
            beta * term for beta, term in zip(coefficients, terms, strict=True)
        )
        if not math.isfinite(score):
            raise ValueError("Skor H+1 harus bernilai hingga")
        score = round(score, 10)
        scores.append(score)
        values[code] = {
            "score": score, "rain_mm": rain_mm, "elevation_p10_m": area["elevation_p10_m"],
            "built_up_share": area["built_up_share"], "report_days": area["report_days"],
            "station": gauge["name"] if gauge else None, "river": water,
        }

    ranks = rankdata([-score for score in scores], method="average")
    return {code: row | {"rank": float(rank)} for (code, row), rank in zip(values.items(), ranks, strict=True)}


def read_h1(as_of: datetime, model: dict, *, root: Path = ROOT_DIR) -> dict:
    target = h1_start(as_of).date()
    day = target.isoformat()
    forecast = load_village_h1_rainfall(
        as_of, model["district_boundary_sha256"],
        {code: area["support"] for code, area in model["villages"].items()}, root=root,
    )
    river = ffws.read_live(root, day, model["gauges"], as_of)
    rankings = rank_villages(model, forecast["rainfall_mm"] if forecast else {}, river)
    try:
        bands = load_score_bands(model, root) if rankings else None
    except (OSError, KeyError, TypeError, ValueError):
        bands = None
    return {
        "target_date": day, "target": target.strftime("%d/%m/%Y"),
        "retrieved": forecast["retrieved_at"].astimezone(JAKARTA).strftime("%d/%m/%Y %H:%M WIB") if forecast else "",
        "scope": len(model["villages"]), "river_scope": len(model["gauges"]),
        "river_count": sum(row["river"] is not None for row in rankings.values()),
        "river_time": ffws.cutoff_wib(day).strftime("%d/%m/%Y %H.%M WIB"),
        "rankings": rankings, "score_thresholds": bands["thresholds"] if bands else [],
    }
