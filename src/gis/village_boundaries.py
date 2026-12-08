"""Acquire and verify the Bandung Raya village polygons served by BIG."""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

import requests
from shapely import force_2d, get_parts, make_valid, union_all
from shapely.geometry import mapping, shape

from config.settings import ROOT_DIR
from src.data.bmkg.storage import read_csv


ROSTER = Path("data/processed/bmkg/admin/admin_20261205T075514315852Z_c0d3bf69dd/adm4_registry.csv")
VILLAGE_BOUNDARIES = Path("data/processed/spatial/batas_desa_kelurahan_bandung_raya_2026.geojson")
BIG_SERVICE = "https://geoservices.big.go.id/rbi/rest/services/BATASWILAYAH/BATAS_DESAKEL_AR/MapServer"
PARENTS = ("32.04", "32.17", "32.73", "32.77")
EXPECTED_CODES = 611


def read_roster(root: Path) -> dict:
    rows = read_csv((root / ROSTER).read_bytes())
    roster = {row["adm4_code"]: row for row in rows}
    if (
        len(rows) != EXPECTED_CODES or len(roster) != len(rows)
        or len({row["adm3_code"] for row in rows}) != 80
        or set(row["adm2_code"] for row in rows) != set(PARENTS)
        or any(
            row["verification_status"] != "VERIFIED"
            or row["adm4_code"].rsplit(".", 1)[0] != row["adm3_code"]
            or row["adm3_code"].rsplit(".", 1)[0] != row["adm2_code"]
            for row in rows
        )
    ):
        raise ValueError("Registri desa/kelurahan Bandung Raya tidak lengkap.")
    return roster


def _fetch_parent(code: str) -> list[dict]:
    response = requests.get(f"{BIG_SERVICE}/0/query", params={
        "where": f"KDPKAB='{code}'",
        "outFields": "KDEPUM,KDCPUM,KDPKAB,WADMKD",
        "returnGeometry": "true", "returnZ": "false", "returnM": "false",
        "outSR": 4326, "geometryPrecision": 8, "f": "geojson", "resultRecordCount": 1000,
    }, timeout=50)
    response.raise_for_status()
    payload = response.json()
    if payload.get("type") != "FeatureCollection" or payload.get("exceededTransferLimit"):
        raise ValueError(f"Respons poligon BIG belum lengkap untuk {code}.")
    return payload["features"]


def acquire(root: Path) -> Path:
    roster = read_roster(root)
    with ThreadPoolExecutor(max_workers=4) as pool:
        collected = [feature for batch in pool.map(_fetch_parent, PARENTS) for feature in batch]
    by_code = {}
    repaired = []
    for feature in collected:
        fields = feature["properties"]
        code = fields["KDEPUM"]
        if code not in roster or code in by_code:
            raise ValueError(f"Kode wilayah BIG tidak dikenal atau ganda: {code}.")
        row = roster[code]
        polygon = force_2d(shape(feature["geometry"]))
        if not polygon.is_valid:
            fixed = union_all([
                part for part in get_parts(make_valid(polygon)) if part.geom_type in {"Polygon", "MultiPolygon"}
            ])
            if math.isclose(polygon.area, fixed.area, rel_tol=1e-4, abs_tol=1e-12):
                polygon = fixed
                repaired.append(code)
        if (
            fields["KDCPUM"] != row["adm3_code"] or fields["KDPKAB"] != row["adm2_code"]
            or polygon.is_empty or not polygon.is_valid or polygon.geom_type not in {"Polygon", "MultiPolygon"}
            or polygon.area <= 0
        ):
            raise ValueError(f"Poligon atau kecamatan induk tidak valid: {code}.")
        by_code[code] = {
            "type": "Feature",
            "properties": {
                "adm4_code": code, "village_name": row["desa_kelurahan_name"],
                "district_code": row["adm3_code"], "district_name": row["kecamatan_name"],
                "parent_code": row["adm2_code"], "parent_name": row["adm2_name"],
            },
            "geometry": mapping(polygon),
        }
    if set(by_code) != set(roster):
        raise ValueError("Kode dalam poligon BIG tidak mencakup seluruh registri.")
    destination = root / VILLAGE_BOUNDARIES
    if destination.exists():
        raise FileExistsError(destination)
    payload = {
        "type": "FeatureCollection", "source": BIG_SERVICE, "source_edition": "Juni 2026",
        "geometry_repairs": sorted(repaired),
        "features": [by_code[code] for code in sorted(by_code)],
    }
    with NamedTemporaryFile("w", encoding="utf-8", dir=destination.parent, delete=False) as handle:
        temporary = Path(handle.name)
        json.dump(payload, handle, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        handle.write("\n")
    try:
        temporary.rename(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


@lru_cache(maxsize=2)
def _read_validated(root: Path, modified_ns: int) -> dict:
    """Re-use the large validated polygon payload across desktop windows."""
    roster = read_roster(root)
    payload = json.loads((root / VILLAGE_BOUNDARIES).read_bytes())
    features = payload["features"]
    keys = {feature["properties"]["adm4_code"]: feature["properties"]["district_code"] for feature in features}
    expected = {code: row["adm3_code"] for code, row in roster.items()}
    if payload["type"] != "FeatureCollection" or len(features) != len(keys) or keys != expected:
        raise ValueError("Batas desa/kelurahan tidak cocok dengan registri.")
    return payload


def load_village_layer(root: Path = ROOT_DIR) -> dict:
    try:
        polygons = _read_validated(root, (root / VILLAGE_BOUNDARIES).stat().st_mtime_ns)
    except FileNotFoundError:
        return {"status": "unavailable", "count": 0, "geojson": None}
    except (OSError, KeyError, TypeError, ValueError):
        return {"status": "error", "count": 0, "geojson": None}
    features = polygons["features"]
    return {
        "status": "available", "count": len(features), "geojson": polygons,
        "counts": dict(Counter(feature["properties"]["parent_code"] for feature in features)),
    }


if __name__ == "__main__":
    print(acquire(ROOT_DIR))
