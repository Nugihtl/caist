"""Prepare local geographic layers and H+1 display data."""

from __future__ import annotations

from bisect import bisect_right
import json
import math
from pathlib import Path
from typing import Any

import geopandas as gpd
from shapely import union_all
from shapely.errors import GEOSException
from shapely.geometry import box, mapping, shape

from config.settings import BOUNDARIES_FILE, RIVERS_FILE

_LAYER_TYPES = {
    "boundaries": {"Polygon", "MultiPolygon"},
    "rivers": {"LineString", "MultiLineString"},
}


H1_INDEX_GROUPS = (
    ("Rendah", "#d6eee7"),
    ("Sedang", "#9ed3c5"),
    ("Tinggi", "#55ad99"),
    ("Sangat tinggi", "#086856"),
)


def group_h1_scores(results: dict[str, dict], thresholds: list[float]) -> dict[str, Any]:
    """Compare each area's score with fixed bounds from the historical reference."""
    counts = [0] * len(H1_INDEX_GROUPS)
    by_village = {}
    if thresholds:
        for code, row in results.items():
            score = row.get("score")
            if score is not None and math.isfinite(score):
                group = bisect_right(thresholds, score)
                by_village[code] = group
                counts[group] += 1
    levels = [
        {"label": label, "color": color, "count": count}
        for (label, color), count in zip(H1_INDEX_GROUPS, counts, strict=True)
    ]
    return {"levels": levels, "by_village": by_village}


def _load_layer(path: Path, allowed_types: set[str]) -> dict[str, Any]:
    if not path.is_file():
        return {
            "status": "unavailable",
            "message": "File sumber layer tidak ditemukan.",
            "count": 0,
            "geojson": None,
        }

    try:
        frame = gpd.read_file(path)
    except Exception as exc:
        return {
            "status": "error",
            "message": f"Gagal membaca {path.name}: {exc}",
            "count": 0,
            "geojson": None,
        }

    if frame.crs is None:
        frame = frame.set_crs("EPSG:4326")
    elif frame.crs.to_epsg() != 4326:
        return {
            "status": "error",
            "message": (
                f"{path.name} is not EPSG:4326; reproject a derived copy under "
                "data/processed/spatial/ before display."
            ),
            "count": 0,
            "geojson": None,
        }

    geometry = frame.geometry
    keep = (
        geometry.notna() & ~geometry.is_empty & geometry.geom_type.isin(allowed_types)
    )
    frame = frame.loc[keep].copy()
    if frame.empty:
        return {
            "status": "unavailable",
            "message": (
                f"Tidak ada geometri {', '.join(sorted(allowed_types))} "
                "yang dapat ditampilkan."
            ),
            "count": 0,
            "geojson": None,
        }

    invalid_count = int((~frame.geometry.is_valid).sum())
    if invalid_count:
        return {
            "status": "error",
            "message": (
                f"{invalid_count} geometri invalid; perbaiki secara terkontrol "
                "dan simpan turunannya di data/processed/spatial/."
            ),
            "count": 0,
            "geojson": None,
        }

    return {
        "status": "available",
        "message": f"{len(frame)} fitur; EPSG:4326",
        "count": len(frame),
        "geojson": json.loads(frame.to_json(drop_id=False)),
    }


def _coverage_note(boundaries: dict[str, Any]) -> str:
    """Describe complete coverage only when the data itself proves it."""
    if boundaries.get("status") != "available":
        return "Cakupan batas kecamatan belum tersedia."

    features = (boundaries.get("geojson") or {}).get("features", [])
    expected = {"32.04": 31, "32.17": 16, "32.73": 30, "32.77": 3}
    parent_names = {
        "32.04": "Bandung",
        "32.17": "Bandung Barat",
        "32.73": "Kota Bandung",
        "32.77": "Kota Cimahi",
    }
    codes = []
    counts: dict[str, int] = {}
    names: dict[str, str] = {}
    for feature in features:
        properties = feature.get("properties") or {}
        district_code = properties.get("district_code")
        parent_code = str(properties.get("parent_code", ""))
        parent_name = properties.get("parent_name")
        if not district_code or not parent_code or not parent_name:
            return "Atribut kode/nama kecamatan dan wilayah induk tidak lengkap."
        codes.append(district_code)
        counts[parent_code] = counts.get(parent_code, 0) + 1
        names[parent_code] = parent_name

    if (
        len(features) == 80
        and len(set(codes)) == 80
        and counts == expected
        and names == parent_names
    ):
        return (
            "Cakupan tervalidasi: 80 kecamatan (Kabupaten Bandung 31, "
            "Kabupaten Bandung Barat 16, Kota Bandung 30, Kota Cimahi 3)."
        )
    return "Cakupan belum tervalidasi terhadap 80 kode kecamatan yang diharapkan."


def _outside_area_mask(layer: dict[str, Any]) -> dict[str, Any] | None:
    """Create a mask from the dissolved study-area polygons in WGS84."""
    features = (layer.get("geojson") or {}).get("features", [])
    if layer.get("status") != "available" or not features:
        return None

    # Leaflet's Web Mercator basemap ends at these latitudes.
    world = box(-180, -85.05112878, 180, 85.05112878)
    try:
        coverage = union_all([shape(feature["geometry"]) for feature in features])
        return mapping(world.difference(coverage)) if not coverage.is_empty else None
    except GEOSException:
        return None


def load_map_payload() -> dict[str, Any]:
    """Return validated layers; the bridge never exposes arbitrary file access."""
    from config.settings import ROOT_DIR
    from src.data.village_reports import load_village_history
    from src.gis.village_boundaries import load_village_layer

    boundaries = _load_layer(BOUNDARIES_FILE, _LAYER_TYPES["boundaries"])
    rivers = _load_layer(RIVERS_FILE, _LAYER_TYPES["rivers"])
    villages = load_village_layer()
    return {
        "boundaries": boundaries,
        "rivers": rivers,
        "villages": villages,
        "outside_mask": _outside_area_mask(villages) or _outside_area_mask(boundaries),
        "village_history": load_village_history(ROOT_DIR) if villages["count"] else None,
        "coverage_note": _coverage_note(boundaries),
    }
