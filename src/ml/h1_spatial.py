"""Experimental H+1 map index based on rainfall and spatial report intensity."""

from __future__ import annotations

import argparse
from datetime import datetime
from hashlib import sha256
import json
import math
from pathlib import Path

from config.settings import BOUNDARIES_FILE, DATABASE_PATH, ROOT_DIR
from src.data.ecmwf_rainfall_reader import load_h1_rainfall
from src.database.ui_readers import _connect_readonly


MODEL_PATH = ROOT_DIR / "experiments/h1_spatial/report.json"
METHOD = "h1_spatial_reports_weighted_rainfall_v1"
TRAIN = ("2019-01-04", "2022-12-28")
VALIDATION = ("2023-01-04", "2024-12-28")
STATIC_FEATURES = (
    "elevation_p10_m",
    "slope_mean_deg",
    "landcover_50_built_up_share",
    "river_density_km_per_km2",
    "representative_point_to_river_km",
)


def flood_index(rainfall_mm: float, report_factor: float, rain_reference_mm: float) -> float:
    """Map rainfall weighted by report intensity to a continuous 0–100 index."""
    weighted = rainfall_mm * report_factor
    return 100 * weighted / (weighted + rain_reference_mm)


def _boundary_identity(path: Path) -> tuple[str, set[str]]:
    raw = path.read_bytes()
    codes = [feature["properties"]["district_code"] for feature in json.loads(raw)["features"]]
    if len(codes) != 80 or len(set(codes)) != 80:
        raise ValueError("Batas kecamatan harus memuat 80 kode unik")
    return sha256(raw).hexdigest(), set(codes)


def load_h1_index(
    as_of: datetime, data_version: str, *, model_path: Path = MODEL_PATH,
    boundaries_path: Path = BOUNDARIES_FILE, root: Path = ROOT_DIR,
) -> dict | None:
    """Score tomorrow only when the model and the forecast share the active geography."""
    model = json.loads(model_path.read_bytes())
    boundary_digest, codes = _boundary_identity(boundaries_path)
    if (
        model["method"] != METHOD or model["data_version"] != data_version
        or model["boundary_sha256"] != boundary_digest or set(model["report_factors"]) != codes
    ):
        raise ValueError("Model H+1 tidak cocok dengan versi data atau batas kecamatan")
    factors = model["report_factors"]
    reference = model["rain_reference_mm"]
    if not all(math.isfinite(value) and value > 0 for value in (reference, *factors.values())):
        raise ValueError("Parameter indeks H+1 tidak valid")
    rainfall = load_h1_rainfall(as_of, boundary_digest, codes, root=root)
    if rainfall is None:
        return None
    return {
        "target_date": rainfall["target_date"],
        "retrieved_at": rainfall["retrieved_at"],
        "districts": {
            code: {"rain_mm": rain, "score": flood_index(rain, factors[code], reference)}
            for code, rain in rainfall["rainfall_mm"].items()
        },
    }


def build_report(database: Path = DATABASE_PATH, boundaries: Path = BOUNDARIES_FILE) -> dict:
    """Fit on documented report counts and assess their distribution on later reports."""
    from contextlib import closing
    from datetime import date

    import numpy as np
    from scipy.stats import rankdata
    from sklearn.linear_model import PoissonRegressor
    from sklearn.preprocessing import StandardScaler

    boundary_digest, codes = _boundary_identity(boundaries)
    with closing(_connect_readonly(database)) as db:
        db.execute("BEGIN")
        version = db.execute("SELECT MAX(data_version) FROM daily_features").fetchone()[0]
        rows = db.execute(
            f"SELECT region_id, {', '.join(STATIC_FEATURES)} FROM region_static_features "
            "WHERE data_version=? ORDER BY region_id", (version,),
        ).fetchall()
        roster = [row["region_id"] for row in rows]
        features = np.asarray([tuple(row)[1:] for row in rows], dtype=float)
        if set(roster) != codes or not np.isfinite(features).all():
            raise ValueError("Fitur wilayah harus lengkap untuk 80 kecamatan")

        def report_counts(period):
            counts = dict(db.execute(
                "SELECT region_id, COUNT(*) FROM flood_events "
                "WHERE data_version=? AND event_date BETWEEN ? AND ? GROUP BY region_id",
                (version, *period),
            ).fetchall())
            support = db.execute(
                "SELECT COUNT(*) FROM daily_features WHERE data_version=? AND feature_date BETWEEN ? AND ?",
                (version, *period),
            ).fetchone()[0]
            first, last = (date.fromisoformat(value) for value in period)
            if support != len(codes) * ((last - first).days + 1) or not set(counts) <= codes:
                raise ValueError("Cakupan panel historis berbeda dari cakupan fitur wilayah")
            return np.array([counts.get(code, 0) for code in roster])

        train, validation = report_counts(TRAIN), report_counts(VALIDATION)
        if not train.any() or not validation.any():
            raise ValueError("Periode latih dan validasi harus memuat laporan kejadian")
        wet = [row[0] for row in db.execute(
            "SELECT precipitation_mm_day FROM daily_features WHERE data_version=? "
            "AND feature_date BETWEEN ? AND ? AND precipitation_mm_day > 0",
            (version, *TRAIN),
        )]

    if not wet or not np.isfinite(wet).all():
        raise ValueError("Acuan hujan CHIRPS tidak tersedia")
    scaling = StandardScaler().fit(features)
    standardized = scaling.transform(features)
    estimator = PoissonRegressor(alpha=1.0, max_iter=1000).fit(standardized, train)
    fitted = estimator.predict(standardized)
    factors = fitted / fitted.mean()
    ranks = rankdata(-factors, method="average")
    report_shares = factors / factors.sum()
    return {
        "method": METHOD,
        "data_version": version,
        "boundary_sha256": boundary_digest,
        "static_features": list(STATIC_FEATURES),
        "train": {"start": TRAIN[0], "end": TRAIN[1], "district_day_reports": int(train.sum())},
        "validation": {
            "start": VALIDATION[0], "end": VALIDATION[1], "district_day_reports": int(validation.sum()),
            "mean_report_rank": float(np.average(ranks, weights=validation)),
            "uniform_mean_rank": (len(roster) + 1) / 2,
            "mean_report_log_loss": float(np.average(-np.log(report_shares), weights=validation)),
            "uniform_log_loss": math.log(len(roster)),
        },
        "rain_reference_mm": float(np.median(wet)),
        "report_factors": dict(zip(roster, factors.tolist(), strict=True)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Bangun parameter indeks peta H+1 dari SQLite lokal.")
    parser.add_argument("--output", type=Path, default=MODEL_PATH)
    args = parser.parse_args()
    report = build_report()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")
    print(json.dumps({key: report[key] for key in ("train", "validation", "rain_reference_mm")}, indent=2))


if __name__ == "__main__":
    main()
