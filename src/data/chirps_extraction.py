"""Extract a separate, retrospective CHIRPS DAILY_RNL rainfall-only panel."""

from __future__ import annotations

import argparse
import csv
import json
import platform
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import file_digest
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import shapely
from pyproj import Transformer
from rasterio.crs import CRS
from rasterio.features import geometry_mask
from shapely.geometry import Polygon

from config.settings import ROOT_DIR

COLLECTION = "UCSB-CHC/CHIRPS/V3/DAILY_RNL"
BAND = "precipitation"
UNITS = "mm/day"
START, END = "2015-01-01", "2026-10-31"
YEARS = range(2015, 2027)
EXPECTED_DATES, EXPECTED_ROWS = 4322, 345760
PARENTS = {"32.04": 31, "32.17": 16, "32.73": 30, "32.77": 3}
GEOGRAPHIC_CRS = CRS.from_epsg(4326)
AREA_CRS = "EPSG:32748"
MAX_EDGE_DEGREES = 0.001
AREA_ROUNDOFF = 1e-9  # Numerical comparison only; not an eligibility threshold.
BOUNDARY = Path("data/processed/spatial/batas_kecamatan_bandung_raya.geojson")
STATIC = Path("data/processed/fitur_spasial_kecamatan.csv")
PANEL = Path("data/processed/fitur_harian_kecamatan.csv")
OUTPUT = Path("data/processed/chirps")
DAILY_CSV = "chirps_kecamatan_harian_candidate.csv"
AUDIT_CSV = "chirps_spatial_coverage_audit.csv"
METADATA_JSON = "chirps_processing_metadata.json"
ADMIN = ("district_code", "district_name", "parent_code", "parent_name")
OUTPUT_ADMIN = ("kecamatan_id", "kecamatan_name", "kabupaten_kota")
WEIGHTED = "rainfall_area_weighted_mm_day"
TOUCHED = "rainfall_all_touched_mean_mm_day"
LIMITATIONS = [
    "Kandidat retrospektif DAILY_RNL; bukan pemantauan real-time atau prakiraan.",
    "Tanggal band tidak membuktikan interval hari WIB atau ketersediaan versi saat cutoff H+1.",
    "Pseudo-absence Stage 4 dipilih sebagian dengan ambang hujan; tidak ada persetujuan fitur ML.",
    "Resolusi ~0,05 derajat tidak mengungkap variasi hujan di dalam piksel.",
    "Satu snapshot batas Stage 4 dipakai untuk seluruh periode; kesetaraan historis belum diverifikasi.",
    "Cakupan dan jumlah piksel adalah QA, bukan prediktor. Nilai parsial tidak diimputasi.",
]


def _sha256(path: Path) -> str:
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def _check_columns(columns, required, source: str) -> None:
    fields = list(columns)
    if not set(required).issubset(fields) or len(set(fields)) != len(fields):
        raise ValueError(f"{source}: kolom administratif/tanggal hilang atau ambigu; tersedia {fields}.")


def _read_reference(path: Path, columns) -> pd.DataFrame:
    with path.open(encoding="utf-8-sig", newline="") as source:
        _check_columns(next(csv.reader(source), ()), columns, path.name)
        source.seek(0)
        return pd.read_csv(source, usecols=columns, dtype="string", keep_default_na=False)


def _admin_index(frame: pd.DataFrame, source: str) -> pd.DataFrame:
    _check_columns(frame.columns, ADMIN, source)
    values = frame.loc[:, list(ADMIN)]
    if not all(values[column].map(lambda v: isinstance(v, str) and bool(v.strip()) and v == v.strip()).all()
               for column in ADMIN):
        raise ValueError(f"{source}: atribut administratif wajib berupa string tidak kosong tanpa spasi tepi.")
    if values["district_code"].duplicated().any():
        raise ValueError(f"{source}: district_code duplikat; hubungan administratif ambigu.")
    if values.groupby("parent_code")["parent_name"].nunique().gt(1).any():
        raise ValueError(f"{source}: parent_code memiliki beberapa nama induk; hubungan administratif ambigu.")
    return values.astype("string").set_index("district_code").sort_index()


def _verify_admin(boundaries: gpd.GeoDataFrame, static: pd.DataFrame) -> gpd.GeoDataFrame:
    boundary_ids = _admin_index(boundaries, BOUNDARY.name)
    static_ids = _admin_index(static, STATIC.name)
    if not static_ids.equals(boundary_ids):
        delta = boundary_ids.index.symmetric_difference(static_ids.index).tolist()
        raise ValueError(f"Hubungan administratif ambigu/tidak cocok via district_code; "
                         f"selisih kode={delta}, field yang tersedia={list(static.columns)}.")
    return boundaries.sort_values("district_code", ignore_index=True)


def _verify_geometry(boundaries: gpd.GeoDataFrame) -> None:
    g = boundaries.geometry
    if g.isna().any() or g.is_empty.any() or not g.is_valid.all() or not g.geom_type.isin(
        ["Polygon", "MultiPolygon"]
    ).all():
        raise ValueError("Batas harus berupa poligon valid, tidak kosong, dan tidak null.")


def _validate_keys(frame: pd.DataFrame, code_column: str, ids, dates: pd.DatetimeIndex, source: str) -> None:
    if frame.duplicated([code_column, "date"]).any():
        raise ValueError(f"{source}: kunci kecamatan–tanggal duplikat.")
    if set(frame[code_column]) != set(ids) or set(frame["date"]) != set(dates):
        raise ValueError(f"{source}: kode kecamatan atau rentang/keanggotaan tanggal tidak cocok.")
    if len(frame) != len(ids) * len(dates):
        raise ValueError(f"{source}: panel bukan produk Kartesius lengkap kecamatan × tanggal ({len(frame)} baris).")


def _read_boundaries(root: Path, dates: pd.DatetimeIndex) -> gpd.GeoDataFrame:
    boundaries = gpd.read_file(root / BOUNDARY)
    if boundaries.crs is None or boundaries.crs.to_epsg() != 4326:
        raise ValueError("Batas kecamatan harus menggunakan EPSG:4326.")
    _verify_geometry(boundaries)
    boundaries = _verify_admin(boundaries, _read_reference(root / STATIC, ADMIN))
    counts = boundaries["parent_code"].value_counts().to_dict()
    if counts != PARENTS:
        raise ValueError(f"Pembagian kecamatan menurut kode induk tidak cocok: {counts}.")
    keys = _read_reference(root / PANEL, ("district_code", "date"))
    if not keys["date"].str.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}").all():
        raise ValueError("Stage 4: tanggal referensi wajib dalam format YYYY-MM-DD.")
    keys["date"] = pd.to_datetime(keys["date"], format="%Y-%m-%d")
    _validate_keys(keys, "district_code", boundaries["district_code"], dates, PANEL.name)
    return boundaries


@dataclass(frozen=True)
class _Grid:
    crs: CRS
    transform: rasterio.Affine
    height: int
    width: int


@dataclass(frozen=True)
class _Year:
    dates: pd.DatetimeIndex
    values: np.ndarray
    valid: np.ndarray
    metadata: dict


def _band_dates(descriptions, expected: pd.DatetimeIndex, filename: str) -> pd.DatetimeIndex:
    if len(descriptions) != len(expected):
        raise ValueError(f"{filename}: jumlah band {len(descriptions)}; seharusnya {len(expected)}.")
    parsed = []
    for i, desc in enumerate(descriptions, start=1):
        match = re.fullmatch(r"([0-9]{8})_precipitation", desc or "")
        if not match:
            raise ValueError(f"{filename}: deskripsi band {i} tidak valid: {desc!r}.")
        try:
            parsed.append(datetime.strptime(match[1], "%Y%m%d").date())
        except ValueError as exc:
            raise ValueError(f"{filename}: tanggal kalender band {i} tidak valid: {desc!r}.") from exc
    dates = pd.DatetimeIndex(parsed)
    if not dates.is_unique:
        raise ValueError(f"{filename}: tanggal band duplikat.")
    if not dates.equals(expected):
        raise ValueError(f"{filename}: tanggal hilang, di luar rentang, atau urutan band tidak harian.")
    return dates


def _read_year(path: Path, expected: pd.DatetimeIndex, reference: _Grid | None) -> tuple[_Grid, _Year]:
    with rasterio.open(path, "r") as source:
        grid = _Grid(source.crs, source.transform, source.height, source.width)
        if source.driver != "GTiff" or grid.crs != GEOGRAPHIC_CRS:
            raise ValueError(f"{path.name}: diperlukan GeoTIFF EPSG:4326, ditemukan {source.driver} {grid.crs}.")
        if reference is not None and grid != reference:
            raise ValueError(f"{path.name}: grid raster tidak konsisten dengan tahun pertama.")
        if not np.isfinite(tuple(grid.transform)).all() or not np.allclose(
            source.res, (0.05, 0.05), rtol=0, atol=1e-6
        ) or grid.transform.determinant == 0:
            raise ValueError(f"{path.name}: affine/resolusi raster bukan grid valid sekitar 0,05°.")
        if source.count != len(expected):
            raise ValueError(f"{path.name}: jumlah band {source.count}; seharusnya {len(expected)}.")
        dates = _band_dates(source.descriptions, expected, path.name)
        if set(source.scales) != {1.0} or set(source.offsets) != {0.0}:
            raise ValueError(f"{path.name}: skala/offset selain 1/0 belum didukung.")
        raw = source.read(masked=True)
        values = raw.data.reshape(source.count, -1)
        valid = ~np.ma.getmaskarray(raw).reshape(values.shape) & np.isfinite(values)
        if (negative := valid & (values < 0)).any():
            band, pixel = np.argwhere(negative)[0]
            row, col = divmod(int(pixel), grid.width)
            raise ValueError(f"{path.name}: hujan negatif pada {dates[band].date()}, piksel ({row}, {col}).")
        nodata = source.nodata
        if nodata is not None and not np.isfinite(nodata):
            nodata = str(nodata)
        metadata = {
            "bands": source.count,
            "first_band_date": dates[0].date().isoformat(),
            "last_band_date": dates[-1].date().isoformat(),
            "dtypes": sorted(set(source.dtypes)),
            "nodata": nodata,
            "invalid_pixel_days_entire_grid": int(valid.size - valid.sum()),
        }
    return grid, _Year(dates, values, valid, metadata | {"sha256": _sha256(path)})


@dataclass(frozen=True)
class _Zone:
    boundary_m2: float
    pixels: np.ndarray
    areas_m2: np.ndarray
    touched: np.ndarray


def _zones(boundaries: gpd.GeoDataFrame, grid: _Grid) -> list[_Zone]:
    a, b, c, d, e, f = tuple(grid.transform)[:6]

    def corner(col, row):
        return a * col + b * row + c, d * col + e * row + f

    cells = np.array([
        Polygon([corner(col + dx, row + dy) for dx, dy in ((0, 0), (1, 0), (1, 1), (0, 1))])
        for row in range(grid.height) for col in range(grid.width)
    ])
    transformer = Transformer.from_crs(grid.crs, AREA_CRS, always_xy=True)

    def project(geometries):
        if grid.crs == GEOGRAPHIC_CRS:
            geometries = shapely.segmentize(geometries, MAX_EDGE_DEGREES)
        return shapely.transform(
            geometries, lambda xy: np.column_stack(transformer.transform(xy[:, 0], xy[:, 1])),
        )

    cells = project(cells)
    tree = shapely.STRtree(cells)
    zones = []
    for original, metric in zip(boundaries.geometry, project(boundaries.geometry.to_numpy()), strict=True):
        area = metric.area
        if not metric.is_valid or not np.isfinite(area) or area <= 0:
            raise ValueError("Batas kecamatan tidak valid atau tidak memiliki luas positif pada EPSG:32748.")
        pixels = np.sort(tree.query(metric, predicate="intersects"))
        areas = shapely.area(shapely.intersection(cells[pixels], metric))
        positive = areas > 0
        if not np.isfinite(areas).all() or areas.sum() > area * (1 + AREA_ROUNDOFF):
            raise ValueError("Luas perpotongan raster tidak konsisten dengan luas batas.")
        touched = geometry_mask(
            [original], out_shape=(grid.height, grid.width), transform=grid.transform, all_touched=True, invert=True,
        )
        zones.append(_Zone(area, pixels[positive], areas[positive], np.flatnonzero(touched)))
    return zones


def _divide(values: np.ndarray, divisor: np.ndarray) -> np.ndarray:
    return np.divide(values, divisor, out=np.full(len(divisor), np.nan), where=divisor > 0)


def _aggregate(zone: _Zone, year: _Year) -> dict:
    valid = year.valid[:, zone.pixels]
    rain = np.where(valid, year.values[:, zone.pixels], 0)
    valid_area = np.sum(valid * zone.areas_m2, axis=1)
    touched_valid = year.valid[:, zone.touched]
    touched_rain = np.where(touched_valid, year.values[:, zone.touched], 0)
    return {
        WEIGHTED: _divide(np.sum(rain * zone.areas_m2, axis=1), valid_area),
        TOUCHED: _divide(touched_rain.sum(axis=1, dtype=np.float64), touched_valid.sum(axis=1)),
        "coverage_fraction": np.minimum(valid_area / zone.boundary_m2, 1.0),
        "raster_overlap_fraction": min(zone.areas_m2.sum() / zone.boundary_m2, 1.0),
        "boundary_area_km2": zone.boundary_m2 / 1e6,
        "valid_intersection_area_km2": valid_area / 1e6,
        "intersecting_pixel_count": len(zone.pixels),
        "valid_pixel_count": valid.sum(axis=1),
    }


def _preflight(root: Path) -> tuple[gpd.GeoDataFrame, list[_Zone], list[_Year], dict]:
    annual_paths = [Path(f"data/caist_chirps_v3_daily_rnl_{year}.tif") for year in YEARS]
    missing = [path.as_posix() for path in annual_paths if not (root / path).is_file()]
    if missing:
        raise FileNotFoundError(f"Raster tahunan wajib tidak tersedia: {', '.join(missing)}")
    dates = pd.date_range(START, END)
    if len(dates) != EXPECTED_DATES:
        raise ValueError("Konfigurasi periode tidak berisi 4.322 hari.")
    boundaries = _read_boundaries(root, dates)
    grid = None
    years = []
    inputs = []
    for year, path in zip(YEARS, annual_paths, strict=True):
        grid, annual = _read_year(root / path, dates[dates.year == year], grid)
        years.append(annual)
        inputs.append({"file": path.as_posix(), **annual.metadata})
    zones = _zones(boundaries, grid)
    overlap = np.array([zone.areas_m2.sum() / zone.boundary_m2 for zone in zones])
    weighted_support = np.unique(np.concatenate([zone.pixels for zone in zones]))
    touched_support = np.unique(np.concatenate([zone.touched for zone in zones]))

    def invalid_count(support):
        return sum(int(np.count_nonzero(~annual.valid[:, support])) for annual in years)

    transform = grid.transform
    summary = {
        "collection": COLLECTION, "variant": "DAILY_RNL", "source_band": BAND, "units": UNITS,
        "source_identity_evidence": "Collection/variant supplied for the local exports; band names verified in TIFF.",
        "inputs": inputs,
        "raster_grid": {
            "crs": str(grid.crs), "width": grid.width, "height": grid.height,
            "resolution_degrees": [float(np.hypot(transform.a, transform.d)), float(np.hypot(transform.b, transform.e))],
            "affine_a_b_c_d_e_f": list(transform)[:6],
        },
        "area_crs": AREA_CRS,
        "boundary": {"file": BOUNDARY.as_posix(), "sha256": _sha256(root / BOUNDARY)},
        "reference_columns": {STATIC.as_posix(): list(ADMIN), PANEL.as_posix(): ["district_code", "date"]},
        "date_coverage": {"start": START, "end": END, "dates": len(dates)},
        "districts": len(zones), "districts_by_parent_code": PARENTS, "expected_rows": EXPECTED_ROWS,
        "invalid_pixel_days_positive_area_union": invalid_count(weighted_support),
        "invalid_pixel_days_all_touched_union": invalid_count(touched_support),
        "districts_with_incomplete_raster_overlap": int(np.count_nonzero(overlap < 1 - AREA_ROUNDOFF)),
        "minimum_raster_overlap_fraction": float(min(overlap.min(), 1)),
    }
    return boundaries, zones, years, summary


def _daily_frame(boundaries: gpd.GeoDataFrame, zones: list[_Zone], years: list[_Year]) -> pd.DataFrame:
    records = []
    for district, zone in zip(boundaries.itertuples(index=False), zones, strict=True):
        for annual in years:
            records.append(pd.DataFrame({
                "kecamatan_id": district.district_code,
                "kecamatan_name": district.district_name,
                "kabupaten_kota": district.parent_name,
                "date": annual.dates,
                **_aggregate(zone, annual),
            }))
    return pd.concat(records, ignore_index=True)


def _coverage_audit(daily: pd.DataFrame, zones: list[_Zone]) -> pd.DataFrame:
    audit = daily.assign(
        missing_weighted=daily[WEIGHTED].isna(),
        missing_all_touched=daily[TOUCHED].isna(),
        incomplete_coverage=daily.coverage_fraction.lt(1 - AREA_ROUNDOFF),
    ).groupby(list(OUTPUT_ADMIN), sort=False, as_index=False).agg(
        boundary_area_km2=("boundary_area_km2", "first"),
        raster_overlap_fraction=("raster_overlap_fraction", "first"),
        min_daily_coverage_fraction=("coverage_fraction", "min"),
        mean_daily_coverage_fraction=("coverage_fraction", "mean"),
        max_daily_coverage_fraction=("coverage_fraction", "max"),
        intersecting_pixel_count=("intersecting_pixel_count", "first"),
        min_valid_pixel_count=("valid_pixel_count", "min"),
        mean_valid_pixel_count=("valid_pixel_count", "mean"),
        max_valid_pixel_count=("valid_pixel_count", "max"),
        missing_rainfall_dates=("missing_weighted", "sum"),
        missing_all_touched_dates=("missing_all_touched", "sum"),
        incomplete_coverage_dates=("incomplete_coverage", "sum"),
    )
    audit.insert(4, "raster_overlap_area_km2", [zone.areas_m2.sum() / 1e6 for zone in zones])
    return audit


def _publish(root: Path, daily: pd.DataFrame, audit: pd.DataFrame, metadata: dict) -> None:
    output = root / OUTPUT
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"Direktori {output} sudah ada; laporan tidak ditimpa.")
    # Stage all three files on the same filesystem, then publish as one directory.
    with TemporaryDirectory(prefix=".chirps-", dir=output.parent) as temp:
        staged = Path(temp) / output.name
        staged.mkdir()
        daily.to_csv(staged / DAILY_CSV, index=False, date_format="%Y-%m-%d", encoding="utf-8",
                     lineterminator="\n", float_format="%.15g")
        audit.to_csv(staged / AUDIT_CSV, index=False, encoding="utf-8", lineterminator="\n", float_format="%.15g")
        (staged / METADATA_JSON).write_text(json.dumps(metadata, ensure_ascii=False, indent=2, allow_nan=False)
                                           + "\n", encoding="utf-8", newline="\n")
        if output.exists() or output.is_symlink():
            raise FileExistsError(f"Direktori {output} sudah ada; laporan tidak ditimpa.")
        staged.rename(output)


def run_extraction(root: Path = ROOT_DIR, *, preflight_only: bool = False) -> dict:
    if not preflight_only and ((root / OUTPUT).exists() or (root / OUTPUT).is_symlink()):
        raise FileExistsError(f"Direktori {root / OUTPUT} sudah ada; laporan tidak ditimpa.")
    boundaries, zones, years, metadata = _preflight(root)
    if preflight_only:
        return metadata
    daily = _daily_frame(boundaries, zones, years)
    _validate_keys(daily, "kecamatan_id", boundaries.district_code, pd.date_range(START, END), DAILY_CSV)
    if len(daily) != EXPECTED_ROWS:
        raise ValueError(f"Jumlah output tidak sama dengan {EXPECTED_ROWS}: {len(daily)}.")
    audit = _coverage_audit(daily, zones)
    if len(audit) != len(boundaries) or set(audit.kecamatan_id) != set(boundaries.district_code):
        raise ValueError("Audit cakupan tidak memuat semua kecamatan.")
    delta = (daily[WEIGHTED] - daily[TOUCHED]).dropna()
    metadata.update(
        status="retrospective_rainfall_candidate_not_approved_for_ml",
        processed_at_utc=datetime.now(timezone.utc).isoformat(),
        rows=len(daily),
        outputs=[(OUTPUT / name).as_posix() for name in (DAILY_CSV, AUDIT_CSV, METADATA_JSON)],
        output_key=["kecamatan_id", "date"],
        software={"python": platform.python_version(), "gdal": rasterio.__gdal_version__,
                  "proj": rasterio.__proj_version__, "geos": shapely.geos_version_string,
                  **{p: version(p) for p in ("numpy", "pandas", "geopandas", "rasterio", "shapely", "pyproj", "pyogrio")}},
        methods={
            WEIGHTED: "Sum of rainfall × positive intersection area / sum of valid intersection area in UTM 48S.",
            TOUCHED: "Arithmetic mean of valid pixels in rasterio all_touched=True mask in the input CRS.",
            "geometry": "Cells from all affine corners; segmentize geographic edges then project and intersect.",
            "max_geographic_segment_degrees": MAX_EDGE_DEGREES,
            "coverage_fraction": "Valid positive intersection area / full boundary area.",
            "raster_overlap_fraction": "Total positive intersection area / full boundary area.",
            "pixel_counts": "Both counts refer to positive-area intersections, not edge-only all-touched pixels.",
            "invalid_values": "Raster mask, NoData and non-finite values are excluded per day; no imputation.",
            "area_roundoff_tolerance": AREA_ROUNDOFF,
        },
        coverage={
            "min_daily_fraction": float(daily.coverage_fraction.min()),
            "max_daily_fraction": float(daily.coverage_fraction.max()),
            "districts_with_incomplete_daily_coverage": int(audit.incomplete_coverage_dates.gt(0).sum()),
            "missing_weighted_district_days": int(audit.missing_rainfall_dates.sum()),
            "missing_all_touched_district_days": int(audit.missing_all_touched_dates.sum()),
        },
        method_comparison={
            "paired_rows": len(delta),
            "weighted_minus_all_touched_mean_mm_day": float(delta.mean()) if len(delta) else None,
            "mean_absolute_difference_mm_day": float(delta.abs().mean()) if len(delta) else None,
            "max_absolute_difference_mm_day": float(delta.abs().max()) if len(delta) else None,
        },
        limitations=LIMITATIONS,
    )
    _publish(root, daily, audit, metadata)
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preflight", action="store_true", help="Validasi semua input; tanpa menulis file.")
    mode.add_argument("--run", action="store_true", help="Validasi input dan simpan kandidat baru, tanpa menimpa.")
    args = parser.parse_args()
    try:
        result = run_extraction(preflight_only=args.preflight)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Ekstraksi CHIRPS gagal: {exc}\n")
    keys = ("districts", "date_coverage", "raster_grid", "invalid_pixel_days_positive_area_union",
            "invalid_pixel_days_all_touched_union", "districts_with_incomplete_raster_overlap",
            "minimum_raster_overlap_fraction", "rows", "coverage", "method_comparison", "outputs")
    print(json.dumps({"status": "passed", "files_validated": len(result["inputs"]),
                      **{key: result[key] for key in keys if key in result}}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
