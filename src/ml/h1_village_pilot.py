"""Evaluate village-level flood-report rankings in three Bandung districts."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
import json
import math
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject
from scipy.stats import rankdata
from shapely import force_2d
from sklearn.linear_model import PoissonRegressor
from sklearn.preprocessing import StandardScaler

from config.settings import ROOT_DIR
from src.data import ecmwf_backtest_metrics as metrics
from src.data import ecmwf_backtest_runs as runs
from src.data import ecmwf_forecast_archive as archive
from src.data import ecmwf_grid_crosswalk as grid
from src.data.ecmwf_grid_acquisition import JAKARTA
from src.data.spatial_preprocessing import _river_features
from src.data.village_reports import EVENTS, report_days


EXPERIMENT = Path("experiments/h1_village")
REGISTRY = Path("data/processed/bmkg/admin/admin_20261205T075514315852Z_c0d3bf69dd/adm4_registry.csv")
RIVERS = Path("data/raw/osm/jaringan_sungai_bandung_raya.geojson")
DEM_TILES = (Path("data/DEMNAS_1208-63_v1.0.tif"), Path("data/DEMNAS_1209-31_v1.0.tif"))
TRAIN = ("2019-01-04", "2022-12-28")
VALIDATION = ("2023-01-04", "2024-12-28")
STUDY = "study_20261203T015258947154Z_711c9b04fb84"
FEATURES = (
    "elevation_p10_m", "slope_mean_deg", "river_density_km_per_km2", "representative_point_to_river_km",
)


def top_districts(cases: dict) -> tuple[str, ...]:
    counts = Counter(district for district, _ in cases)
    return tuple(sorted(counts, key=lambda district: (-counts[district], district))[:3])


def _geometry(path: Path, registry: list[dict], selected: tuple[str, ...]) -> gpd.GeoDataFrame:
    frame = gpd.read_file(path).rename(columns={
        "KDEPUM": "adm4_code", "KDCPUM": "adm3_code", "WADMKD": "village_name", "WADMKC": "district_name",
    }).set_index("adm4_code").sort_index()
    parent = {row["adm4_code"]: row["adm3_code"] for row in registry if row["adm3_code"] in selected}
    if (
        frame.crs is None or frame.crs.to_epsg() not in {4326, 4979}
        or not frame.index.is_unique or frame.adm3_code.to_dict() != parent
        or frame.is_empty.any() or not frame.is_valid.all()
        or not frame.geom_type.isin(["Polygon", "MultiPolygon"]).all()
    ):
        raise ValueError("Poligon BIG dan registri ADM4 pilot tidak cocok.")
    frame.geometry = force_2d(frame.geometry.array)
    return frame.set_crs(4326, allow_override=True)


def terrain_features(frame: gpd.GeoDataFrame, root: Path) -> dict:
    """Summarize elevation, slope and river geography inside every pilot village."""
    projected = frame.to_crs(grid.METRIC_CRS)
    west, south, east, north = projected.total_bounds
    resolution = 10
    transform = from_origin(west - 30, north + 30, resolution, resolution)
    shape = math.ceil((north - south + 60) / resolution), math.ceil((east - west + 60) / resolution)
    elevation = np.full(shape, np.nan, dtype="float32")
    for tile in DEM_TILES:
        with rasterio.open(root / tile) as source:
            values = np.full(shape, np.nan, dtype="float32")
            # BIG's DEMNAS service specifies geographic WGS84, omitted by these local tiles.
            reproject(
                source.read(1), values, src_transform=source.transform, src_crs=source.crs or "EPSG:4326",
                src_nodata=source.nodata, dst_transform=transform, dst_crs=grid.METRIC_CRS,
                dst_nodata=np.nan, resampling=Resampling.bilinear,
            )
            np.copyto(elevation, values, where=np.isfinite(values))
    dy, dx = np.gradient(elevation, resolution)
    slope = np.degrees(np.arctan(np.hypot(dx, dy)))

    river_input = frame.reset_index().rename(columns={"adm4_code": "district_code"})
    river = _river_features(root, river_input).set_index("district_code")
    result = {}
    for code, polygon in projected.geometry.items():
        inside = geometry_mask([polygon], out_shape=shape, transform=transform, invert=True)
        valid = inside & np.isfinite(elevation) & np.isfinite(slope) & (elevation > -500) & (elevation < 9000)
        pixels = int(valid.sum())
        if not pixels:
            raise ValueError(f"DEMNAS tidak mencakup desa {code}.")
        result[code] = {
            "elevation_p10_m": float(np.percentile(elevation[valid], 10)),
            "slope_mean_deg": float(np.mean(slope[valid])),
            **{name: float(river.at[code, name]) for name in FEATURES[2:]},
            "dem_pixel_coverage": pixels / int(inside.sum()),
        }
    return result


def rain_support(frame: gpd.GeoDataFrame) -> dict:
    nodes, cells = grid.regional_grid(frame.total_bounds)
    mir, _ = grid.projected_supports(nodes, cells)
    links = grid.intersect(frame.to_crs(grid.METRIC_CRS), nodes, mir, "mir")
    support = defaultdict(dict)
    for link in links:
        support[link.district_code][link.node_id] = link.coverage_weight
    if set(support) != set(frame.index) or any(
        abs(math.fsum(weights.values()) - 1) > grid.WEIGHT_TOLERANCE for weights in support.values()
    ):
        raise ValueError("Pemetaan grid hujan tidak mencakup semua desa.")
    return dict(support)


def case_percentile(scores: dict[str, float], positives: set[str]) -> float:
    """Mean within-district percentile of known positive locations, averaging ties."""
    if len(scores) < 2 or not positives or not positives <= scores.keys():
        raise ValueError("Dukungan peringkat desa tidak valid.")
    ranked = rankdata(np.round(list(scores.values()), 6), method="average")
    percentile = dict(zip(scores, (ranked - 1) / (len(scores) - 1), strict=True))
    return float(np.mean([percentile[code] for code in sorted(positives)]))


def _summarize(rows: list[dict]) -> dict:
    measures = rows[0]["percentiles"] if rows else {}
    return {
        "district_days": len(rows),
        "unique_dates": len({row["date"] for row in rows}),
        "village_day_reports": sum(len(row["reported_adm4"]) for row in rows),
        "mean_report_percentile": {
            measure: float(np.mean([row["percentiles"][measure] for row in rows])) for measure in measures
        },
    }


def evaluate(root: Path, study_id: str) -> dict:
    inputs = {
        "registry": root / REGISTRY, "events": root / EVENTS, "boundaries": root / EXPERIMENT / "big_boundaries.geojson",
        "rivers": root / RIVERS, **{tile.stem: root / tile for tile in DEM_TILES},
    }
    registry = archive.read_csv(inputs["registry"].read_bytes())
    events = archive.read_csv(inputs["events"].read_bytes())
    train = report_days(registry, events, TRAIN)
    selected = top_districts(train)
    frame = _geometry(inputs["boundaries"], registry, selected)
    roster = {district: frame.index[frame.adm3_code == district].tolist() for district in selected}
    train = {key: codes for key, codes in train.items() if key[0] in selected}
    validation = {
        key: codes for key, codes in report_days(registry, events, VALIDATION).items() if key[0] in selected
    }
    counts = Counter(code for codes in train.values() for code in codes)
    terrain = terrain_features(frame, root)
    support = rain_support(frame)
    feature_rows = np.array([[terrain[code][feature] for feature in FEATURES] for code in frame.index])
    scoped = np.column_stack([frame.adm3_code == district for district in selected])
    design = np.column_stack((StandardScaler().fit_transform(feature_rows), scoped))
    fitted = PoissonRegressor(alpha=1.0, max_iter=1000).fit(
        design, [counts[code] for code in frame.index],
    ).predict(design)
    factors = dict(zip(frame.index, fitted, strict=True))

    def comparators(codes):
        return {
            "uniform": dict.fromkeys(codes, 1.0),
            "report_frequency": {code: counts[code] + 1 for code in codes},
            "terrain_rivers": {code: factors[code] for code in codes},
        }

    static = []
    for (district, day), positives in sorted(validation.items()):
        static.append({
            "district": district, "date": day, "reported_adm4": sorted(positives),
            "percentiles": {
                name: case_percentile(scores, positives) for name, scores in comparators(roster[district]).items()
            },
        })

    path, frozen, plan = runs.load_study(root, study_id)
    reference_digest = json.loads(frozen["input_hashes.json"])[grid.BOUNDARY.as_posix()]
    if archive.digest((root / grid.BOUNDARY).read_bytes()) != reference_digest:
        raise ValueError("Batas kecamatan saat ini berbeda dari arsip ECMWF V5.")
    forecast_dates = {(date.fromisoformat(row["date"]) - timedelta(days=1)).isoformat() for row in static}
    forecasts, inventory = runs.load_results(root, path, {day: spec for day, spec in plan.items() if day in forecast_dates})
    backtest = []
    unpaired = Counter()
    for row in static:
        day = date.fromisoformat(row["date"])
        initialized = (day - timedelta(days=1)).isoformat()
        if initialized not in forecasts:
            unpaired["missing_archived_run"] += 1
            continue
        start = datetime.combine(day, time.min, tzinfo=JAKARTA).astimezone(timezone.utc)
        endpoints = metrics.aligned_period(start, 24)
        codes = roster[row["district"]]
        rain = {code: metrics.aggregate(forecasts[initialized], support[code], endpoints)["weighted_mm"]
                for code in codes}
        if any(total is None for total in rain.values()):
            unpaired["incomplete_24h_for_district"] += 1
            continue
        scores = comparators(codes)
        scores.update({
            "rain": rain,
            "rain_x_frequency": {code: rain[code] * scores["report_frequency"][code] for code in codes},
            "rain_x_terrain": {code: rain[code] * scores["terrain_rivers"][code] for code in codes},
        })
        backtest.append(row | {
            "rainfall_range_mm": [min(rain.values()), max(rain.values())],
            "percentiles": {
                name: case_percentile(values, set(row["reported_adm4"])) for name, values in scores.items()
            },
        })

    return {
        "method": "village_flood_report_ranking_pilot_v1",
        "train_period": TRAIN,
        "validation_period": VALIDATION,
        "districts": {district: frame.loc[roster[district][0], "district_name"] for district in selected},
        "selected_by": "largest training-only counts of district-days with matched village reports",
        "train_district_days": len(train),
        "train_village_day_reports": sum(counts.values()),
        "villages": {
            code: {"name": row.village_name, "district": row.adm3_code, "train_report_days": counts[code],
                   "rain_grid_nodes": sorted(support[code]), "terrain_report_intensity": float(factors[code]),
                   **terrain[code]}
            for code, row in frame.iterrows()
        },
        "static_validation": _summarize(static) | {
            "by_district": {
                district: _summarize([row for row in static if row["district"] == district]) for district in selected
            },
        },
        "archived_forecast_validation": _summarize(backtest) | {
            "equal_rainfall_district_days": sum(
                math.isclose(*row["rainfall_range_mm"], abs_tol=1e-6) for row in backtest
            ),
            "unpaired_district_days": dict(unpaired),
            "run_inventory": inventory,
            "results": backtest,
        },
        "source_hashes": {str(path.relative_to(root)).replace("\\", "/"): archive.digest(path.read_bytes())
                          for path in inputs.values()} | {
                              str((path / "design/file_hashes.json").relative_to(root).as_posix()):
                                  archive.digest((path / "design/file_hashes.json").read_bytes()),
                          },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study-id", default=STUDY)
    parser.add_argument("--output", type=Path, default=ROOT_DIR / EXPERIMENT / "report.json")
    args = parser.parse_args()
    result = evaluate(ROOT_DIR, args.study_id)
    with args.output.open("xb") as handle:
        handle.write(archive.json_bytes(result))
    print(json.dumps({
        "train_district_days": result["train_district_days"],
        "villages": len(result["villages"]),
        "static": result["static_validation"],
        "forecast": {key: value for key, value in result["archived_forecast_validation"].items()
                     if key not in {"run_inventory", "results"}},
    }, indent=2))


if __name__ == "__main__":
    main()
