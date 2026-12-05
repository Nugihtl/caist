"""Acquire immutable Open-Meteo snapshots; no database or model dependencies."""

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import time
import unicodedata

import geopandas as gpd
import pandas as pd
import requests
from pyproj import CRS, Geod
from shapely.geometry import Point


BOUNDARY = Path("data/processed/spatial/batas_kecamatan_bandung_raya.geojson")
BOUNDARY_VERSION = "TASWIL1000020221227_DATA_BATAS_DESAKELURAHAN"
COORDINATE_SOURCE = Path("data/koordinat_kecamatan_bandung_raya.csv")
RIVER_SOURCE = Path("data/raw/osm/jaringan_sungai_bandung_raya.geojson")
OUTPUT = Path("data/CAIST_OPEN_METEO")
BATCH_SIZE = 10
COORDINATE_REFERENCE = (
    "Latitude/longitude berlabel eksplisit dalam derajat. Untuk overlay, keduanya diperlakukan "
    "sebagai koordinat geografis yang kompatibel dengan CRS84 Stage 4, tanpa reproyeksi atau penggeseran."
)
JAKARTA = timezone(timedelta(hours=7), "Asia/Jakarta")
PARENTS = {
    "32.73": ("Kota Bandung", "Kota Bandung",
              "Andir|Antapani|Arcamanik|Astana Anyar|Babakan Ciparay|Bandung Kidul|Bandung Kulon|"
              "Bandung Wetan|Batununggal|Bojongloa Kaler|Bojongloa Kidul|Buahbatu|Cibeunying Kaler|"
              "Cibeunying Kidul|Cibiru|Cicendo|Cidadap|Cinambo|Coblong|Gedebage|Kiaracondong|"
              "Lengkong|Mandalajati|Panyileukan|Rancasari|Regol|Sukajadi|Sukasari|Sumur Bandung|Ujungberung"),
    "32.77": ("Kota Cimahi", "Kota Cimahi", "Cimahi Selatan|Cimahi Tengah|Cimahi Utara"),
    "32.04": ("Bandung", "Kabupaten Bandung",
              "Arjasari|Baleendah|Banjaran|Bojongsoang|Cangkuang|Cicalengka|Cikancung|Cilengkrang|"
              "Cileunyi|Cimaung|Cimenyan|Ciparay|Ciwidey|Dayeuhkolot|Ibun|Katapang|Kertasari|"
              "Kutawaringin|Majalaya|Margaasih|Margahayu|Nagreg|Pacet|Pameungpeuk|Pangalengan|"
              "Paseh|Pasirjambu|Rancabali|Rancaekek|Solokanjeruk|Soreang"),
    "32.17": ("Bandung Barat", "Kabupaten Bandung Barat",
              "Batujajar|Cihampelas|Cikalongwetan|Cililin|Cipatat|Cipeundeuy|Cipongkor|Cisarua|"
              "Gununghalu|Lembang|Ngamprah|Padalarang|Parongpong|Rongga|Saguling|Sindangkerta"),
}
WEATHER_UNITS = {
    "precipitation": "mm", "rain": "mm", "showers": "mm", "precipitation_probability": "%",
    "temperature_2m": "°C", "relative_humidity_2m": "%", "dew_point_2m": "°C",
    "cloud_cover": "%", "surface_pressure": "hPa", "wind_speed_10m": "km/h",
    "wind_direction_10m": "°", "soil_moisture_0_to_1cm": "m³/m³",
    "soil_moisture_1_to_3cm": "m³/m³", "soil_moisture_3_to_9cm": "m³/m³",
    "soil_moisture_9_to_27cm": "m³/m³", "soil_moisture_27_to_81cm": "m³/m³",
}
FLOOD_UNITS = {
    f"river_discharge{suffix}": "m³/s"
    for suffix in ("", "_mean", "_median", "_max", "_min", "_p25", "_p75")
}
COMMON_FIELDS = [
    "run_id", "fetched_at_utc", "district_code", "district_name", "administrative_region",
    "requested_latitude", "requested_longitude", "returned_latitude", "returned_longitude",
]
ERROR_FIELDS = ["endpoint", "batch", "district_code", "district_name", "attempts", "http_status", "error", "raw_file"]
ISSUE_FIELDS = ["csv_row", "district_code", "district_name", "original_latitude", "original_longitude",
                "issue", "actual_district_codes"]
RAIN_WINDOWS = (1, 3, 6, 12, 24)
RUN_FIELDS = (
    "model", "models", "model_id", "run", "run_id", "initialization_time",
    "initialisation_time", "model_run", "model_run_time",
)


@dataclass(frozen=True)
class Coordinate:
    district_code: str
    district_name: str
    administrative_region: str
    latitude: float
    longitude: float
    original_latitude: str = ""
    original_longitude: str = ""
    coordinate_source: str = COORDINATE_SOURCE.as_posix()
    coordinate_validation_status: str = "valid"


@dataclass(frozen=True)
class Product:
    key: str
    path: str
    url: str
    docs: str
    series: str
    units: dict
    slots: int
    params: dict
    filename: str
    fields: list


def products(hours, include_flood):
    weather, flood = (
        Product(
            "weather", "weather_forecast", "https://api.open-meteo.com/v1/forecast",
            "https://open-meteo.com/en/docs", "hourly", WEATHER_UNITS, hours,
            {"timezone": "Asia/Jakarta", "timeformat": "iso8601", "forecast_hours": hours,
             "temperature_unit": "celsius", "wind_speed_unit": "kmh", "precipitation_unit": "mm",
             "cell_selection": "land", "hourly": ",".join(WEATHER_UNITS)},
            "weather_hourly_80_kecamatan.csv",
            COMMON_FIELDS + ["returned_elevation", "forecast_valid_time_local", "forecast_valid_time_utc",
                             "forecast_hour_index", "lead_hour"] + list(WEATHER_UNITS)
            + [f"rainfall_accum_{h}h_mm" for h in RAIN_WINDOWS],
        ),
        Product(
            "flood_district", "flood_district_diagnostic", "https://flood-api.open-meteo.com/v1/flood",
            "https://open-meteo.com/en/docs/flood-api", "daily", FLOOD_UNITS, 4,
            {"timezone": "GMT", "forecast_days": 4, "daily": ",".join(FLOOD_UNITS)},
            "flood_daily_district_diagnostic.csv",
            COMMON_FIELDS + ["forecast_date"] + list(FLOOD_UNITS)
            + [f"{v}_unit" for v in FLOOD_UNITS] + [f"{v}_missing" for v in FLOOD_UNITS],
        ),
    )
    if not include_flood:
        return (weather,)
    river = Product("flood_river", "flood_river_samples", flood.url, flood.docs, flood.series,
                    flood.units, flood.slots, flood.params, "flood_daily_river_samples.csv", flood.fields)
    return weather, flood, river


def load_boundaries(root):
    if not (root / BOUNDARY).is_file():
        raise ValueError(f"File batas tidak ditemukan: {BOUNDARY.as_posix()}")
    boundaries = gpd.read_file(root / BOUNDARY)
    required = {"district_code", "district_name", "parent_code", "parent_name", "source_metadata"}
    if required - set(boundaries.columns):
        raise ValueError(f"Kolom batas tidak lengkap: {sorted(required - set(boundaries.columns))}")
    if boundaries.crs is None or not CRS(boundaries.crs).equals(CRS("EPSG:4326"), ignore_axis_order=True):
        raise ValueError("CRS batas Stage 4 harus WGS84 geografis")
    if (
        boundaries.geometry.isna().any() or boundaries.is_empty.any()
        or not boundaries.is_valid.all() or not boundaries.geom_type.isin(["Polygon", "MultiPolygon"]).all()
        or boundaries.geometry.duplicated().any()
    ):
        raise ValueError("Geometri batas null, kosong, tidak valid, bukan poligon, atau duplikat")
    if not boundaries.source_metadata.eq(BOUNDARY_VERSION).all():
        raise ValueError("Versi batas Stage 4 tidak sesuai")

    # Allow legitimate parts of one code only when all attributes agree.
    names_by_parent = defaultdict(dict)
    for code, group in boundaries.groupby("district_code", dropna=False):
        if not isinstance(code, str) or not re.fullmatch(r"32\.\d{2}\.\d{2}", code):
            raise ValueError(f"Kode kecamatan tidak valid: {code!r}")
        parent = code.rsplit(".", 1)[0]
        if (
            parent not in PARENTS or not group.parent_code.eq(parent).all()
            or not group.parent_name.eq(PARENTS[parent][0]).all()
            or group.district_name.isna().any() or group.district_name.nunique() != 1
        ):
            raise ValueError(f"Pemetaan kode/induk/nama tidak konsisten: {code}")
        name = group.district_name.iloc[0]
        if name in names_by_parent[parent]:
            raise ValueError(f"Dua kode untuk satu nama kecamatan: {parent} {name}")
        names_by_parent[parent][name] = code
    for parent, (_, _, roster) in PARENTS.items():
        expected = set(roster.split("|"))
        actual = set(names_by_parent[parent])
        if actual != expected:
            raise ValueError(f"Roster {parent}: kurang {sorted(expected - actual)}, tambahan {sorted(actual - expected)}")
    if sum(map(len, names_by_parent.values())) != 80:
        raise ValueError("Harus ada 80 kode kecamatan unik")

    original = boundaries.dissolve(by="district_code").to_crs(4326)
    if not original.is_valid.all():
        raise ValueError("Geometri hasil dissolve tidak valid")
    return original


def normalized(value):
    return " ".join(unicodedata.normalize("NFKC", str(value)).casefold().split())


def coordinate_columns(columns):
    aliases = {
        "name": {"kecamatan", "nama_kecamatan", "district_name"},
        "code": {"district_code", "kdcpum", "kode_kecamatan"},
        "parent": {"wilayah administratif", "administrative_region", "parent_name", "kabupaten/kota"},
        "lat": {"lintang (latitude)", "latitude", "lat", "lintang"},
        "lon": {"bujur (longitude)", "longitude", "lon", "lng", "bujur"},
        "crs": {"crs", "epsg", "coordinate_reference"},
    }
    result = {}
    for key, names in aliases.items():
        matches = [col for col in columns if normalized(col) in names]
        if len(matches) > 1:
            raise ValueError(f"Kolom CSV ambigu untuk {key}: {matches}")
        result[key] = matches[0] if matches else None
    if not result["lat"] or not result["lon"]:
        raise ValueError("Kolom latitude/longitude tidak ditemukan. X/Y tidak ditafsirkan tanpa kontrak CRS.")
    if not result["code"] and not (result["name"] and result["parent"]):
        raise ValueError("CSV membutuhkan kode atau pasangan nama kecamatan dan wilayah administratif")
    return result


def audit_coordinates(root, boundaries):
    path = root / COORDINATE_SOURCE
    # Read as text so source coordinate lexemes (including trailing zeros) survive in the output.
    frame = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    cols = coordinate_columns(frame.columns)
    if cols["crs"]:
        allowed = {"epsg:4326", "4326", "wgs84", "wgs 84", "ogc:crs84", "crs84", ""}
        declared = {normalized(v) for v in frame[cols["crs"]]}
        if declared - allowed:
            raise ValueError(f"CRS CSV tidak didukung/terverifikasi: {sorted(declared - allowed)}")
    else:
        declared = set()
    parent_aliases = {"kab. bandung barat": "kabupaten bandung barat",
                      "bandung barat": "kabupaten bandung barat", "bandung": "kabupaten bandung",
                      "kab. bandung": "kabupaten bandung"}
    district_aliases = {("kota bandung", "astanaanyar"): "astana anyar"}
    matching_table = {
        (normalized(PARENTS[row.parent_code][1]), normalized(row.district_name)): code
        for code, row in boundaries.iterrows()
    }
    parsed = []
    raw_missing = 0
    for idx, row in frame.iterrows():
        get = lambda key: row[cols[key]] if cols[key] else ""
        lat_text, lon_text = get("lat"), get("lon")
        raw_missing += not lat_text.strip() or not lon_text.strip()
        y, x = pd.to_numeric(pd.Series([lat_text, lon_text]), errors="coerce")
        key = normalized(get("parent"))
        parent = parent_aliases.get(key, key)
        key = normalized(get("name"))
        name = district_aliases.get((parent, key), key)
        lookup = matching_table.get((parent, name))
        supplied_code = get("code").strip()
        code = (supplied_code if supplied_code in boundaries.index else None) if supplied_code else lookup
        issues = []
        if supplied_code and supplied_code not in boundaries.index:
            issues.append(("unknown_district_code", ""))
        if not code:
            issues.append(("unmatched_district", ""))
        if code and supplied_code:
            row_admin = boundaries.loc[code]
            expected_parent = normalized(PARENTS[row_admin.parent_code][1])
            checked_name = district_aliases.get((expected_parent, key), key)
            if ((get("parent").strip() and parent != expected_parent)
                or (key and checked_name != normalized(row_admin.district_name))):
                issues.append(("district_code_name_parent_conflict", ""))
        if not (math.isfinite(y) and math.isfinite(x) and -90 <= y <= 90 and -180 <= x <= 180):
            issues.append(("missing_or_invalid_coordinate", ""))
            y, x = None, None
        elif code:
            # Strict containment: do not certify a boundary point as unambiguously inside.
            point = Point(x, y)
            if not boundaries.geometry.loc[code].contains(point):
                actual = "|".join(boundaries.index[boundaries.geometry.covers(point)])
                issues.append(("point_outside_expected_polygon", actual))
        parsed.append((idx + 2, code, get("name"), lat_text, lon_text, y, x, issues))
    code_counts = Counter(row[1] for row in parsed if row[1])
    pair_counts = Counter((row[5], row[6]) for row in parsed if row[5] is not None)
    coordinates, invalid, normalized_rows = [], [], []
    for idx, code, name, lat_text, lon_text, y, x, issues in parsed:
        if code and code_counts[code] > 1:
            issues.append(("duplicate_district", ""))
        if y is not None and pair_counts[y, x] > 1:
            issues.append(("duplicate_coordinate_pair", ""))
        for issue, actual in issues:
            invalid.append(dict(zip(ISSUE_FIELDS, (idx, code, name, lat_text, lon_text, issue, actual))))
        if code:
            row = boundaries.loc[code]
            coordinate = Coordinate(code, row.district_name, PARENTS[row.parent_code][1], y, x,
                                    lat_text, lon_text, coordinate_validation_status="invalid" if issues else "valid")
            normalized_rows.append(asdict(coordinate))
            if not issues:
                coordinates.append(coordinate)
    for code in sorted(set(boundaries.index) - set(code_counts)):
        invalid.append(dict(zip(ISSUE_FIELDS, (None, code, boundaries.district_name.loc[code],
                                                None, None, "missing_district_from_csv", ""))))
    detected = pd.read_csv(path, encoding="utf-8-sig").dtypes.astype(str).to_dict()
    report = {
        "source": COORDINATE_SOURCE.as_posix(), "sha256": sha256(path.read_bytes()).hexdigest(),
        "boundary": BOUNDARY.as_posix(), "boundary_version": BOUNDARY_VERSION,
        "boundary_sha256": sha256((root / BOUNDARY).read_bytes()).hexdigest(),
        "coordinate_reference": COORDINATE_REFERENCE, "columns": list(frame.columns),
        "csv_declared_crs": sorted(v for v in declared if v),
        "inferred_dtypes": detected, "detected_columns": cols,
        "csv_rows": len(frame), "unique_district_codes": len(code_counts),
        "matched_polygon_rows": sum(code_counts.values()), "unique_coordinate_pairs": len(pair_counts),
        "missing_coordinate_rows": raw_missing, "duplicate_district_groups": sum(v > 1 for v in code_counts.values()),
        "duplicate_coordinate_pairs": sum(v > 1 for v in pair_counts.values()),
        "points_inside_district": sum(code is not None and y is not None and
                                      not any(v[0] == "point_outside_expected_polygon" for v in issues)
                                      for _, code, _, _, _, y, _, issues in parsed),
        "valid_districts": len(coordinates),
        "issues": dict(Counter(v["issue"] for v in invalid)),
        "invalid_csv_rows": len({v["csv_row"] for v in invalid if v["csv_row"] is not None}),
        "parent_aliases": parent_aliases,
        "district_aliases": {"Kota Bandung / Astanaanyar": "Astana Anyar"},
        "name_to_code": {f"{region} / {name}": code for (region, name), code in matching_table.items()},
        "batch_size": BATCH_SIZE,
        "planned_batches": math.ceil(len(coordinates) / BATCH_SIZE) if len(coordinates) == 80 and not invalid else 0,
    }
    return sorted(coordinates, key=lambda c: c.district_code), normalized_rows, invalid, report


def line_parts(geometry):
    if geometry.geom_type == "LineString":
        if geometry.length > 0:
            yield geometry
    elif hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from line_parts(part)


def river_samples(root, boundaries, district_rows):
    """Prefer a mapped river to a stream, then the longest clipped interior part."""
    if not (root / RIVER_SOURCE).is_file():
        raise ValueError(f"File jaringan sungai tidak ditemukan: {RIVER_SOURCE.as_posix()}")
    rivers = gpd.read_file(root / RIVER_SOURCE)
    if (rivers.crs is None or not {"@id", "waterway"} <= set(rivers)
        or not rivers.geometry.is_valid.all() or rivers.geometry.is_empty.any()
        or rivers["@id"].isna().any() or rivers["@id"].duplicated().any()
        or not rivers.geom_type.isin(["LineString", "MultiLineString"]).all()):
        raise ValueError("Geometri/ID/CRS OSM tidak memenuhi kontrak")
    projected = boundaries.to_crs(32748)
    rivers = rivers.loc[rivers.waterway.isin(["river", "stream"])].to_crs(32748)
    refs = {r["district_code"]: r for r in district_rows
            if r["latitude"] is not None and r["longitude"] is not None}
    samples, rows = [], []
    for code, district in projected.iterrows():
        polygon = district.geometry
        info = {"district_code": code, "district_name": district.district_name, "status": "no_suitable_river"}
        matches = []
        for i in rivers.sindex.query(polygon, predicate="intersects"):
            feature = rivers.iloc[i]
            for part in line_parts(feature.geometry.intersection(polygon)):
                point = part.interpolate(0.5, normalized=True)
                if polygon.contains(point):
                    matches.append((feature.waterway != "river", -part.length, feature["@id"], feature.waterway, point))
        if matches:
            _, length, osm_id, kind, point = min(matches, key=lambda v: v[:3] + (v[4].x, v[4].y))
            geographic = gpd.GeoSeries([point], crs=32748).to_crs(4326).iloc[0]
            ref = refs.get(code)
            distance = None
            if ref:
                ref_point = gpd.GeoSeries([Point(ref["longitude"], ref["latitude"])], crs=4326).to_crs(32748).iloc[0]
                distance = point.distance(ref_point)
            samples.append(Coordinate(code, district.district_name, PARENTS[district.parent_code][1],
                                      geographic.y, geographic.x, coordinate_source=RIVER_SOURCE.as_posix()))
            info.update(status="sampled", osm_id=osm_id, waterway=kind, clipped_length_m=-length,
                        latitude=geographic.y, longitude=geographic.x, distance_from_supplied_m=distance,
                        supplied_coordinate_status=ref["coordinate_validation_status"] if ref else "missing")
        rows.append(info)
    return samples, rows


def utc_now():
    return datetime.now(timezone.utc)


def utc_text(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def api_reason(body):
    try:
        data = json.loads(body)
        if isinstance(data, dict) and data.get("reason"):
            return str(data["reason"])[:2000]
    except (ValueError, UnicodeError):
        pass
    return body.decode("utf-8", errors="replace")[:250]


def retry_after(value):
    if value:
        try:
            return max(0, int(value))
        except ValueError:
            try:
                return max(0, (parsedate_to_datetime(value) - utc_now()).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
    return 0


class Client:
    """One synchronous request at a time, with a shared start-to-start throttle."""

    def __init__(self, session, *, interval=0.3, max_retries=3, sleep=time.sleep, clock=time.monotonic):
        self.session = session
        self.interval = interval
        self.max_retries = max_retries
        self.sleep = sleep
        self.clock = clock
        self.next_request = 0.0
        self.cooldowns = {}

    def fetch(self, product, coordinates, raw_dir, root, stem):
        params = product.params | {
            "latitude": ",".join(c.original_latitude.strip() or str(c.latitude) for c in coordinates),
            "longitude": ",".join(c.original_longitude.strip() or str(c.longitude) for c in coordinates),
        }
        attempts = []
        if self.cooldowns.get(product.url, 0) > self.clock():
            return None, attempts, "Endpoint ditunda: Retry-After melebihi batas tunggu run (120 detik)"
        for i in range(1, self.max_retries + 2):
            self.sleep(max(0.0, self.next_request - self.clock()))
            self.next_request = self.clock() + self.interval
            attempt = {"attempt": i, "http_status": None, "raw_file": None}
            attempts.append(attempt)
            after = 0
            try:
                response = self.session.get(
                    product.url, params=params, timeout=30, headers={"Accept-Encoding": "identity"},
                    allow_redirects=False,
                )
            except requests.RequestException as exc:
                attempt["fetched_at_utc"] = utc_text(utc_now())
                attempt["error"] = f"{type(exc).__name__}: {exc}"
                retry = isinstance(exc, (requests.Timeout, requests.ConnectionError)) and not isinstance(
                    exc, (requests.exceptions.SSLError, requests.exceptions.ProxyError)
                )
            else:
                fetched = utc_now()
                attempt.update(fetched_at_utc=utc_text(fetched), http_status=response.status_code)
                good = response.status_code == 200
                raw_file = raw_dir / (f"{stem}.json" if good else f"{stem}.attempt-{i}.json")
                body = response.content
                with raw_file.open("xb") as fh:
                    fh.write(body)
                attempt.update(raw_file=raw_file.relative_to(root).as_posix(), sha256=sha256(body).hexdigest(),
                               content_type=response.headers.get("Content-Type"))
                if good:
                    return (body, fetched), attempts, None
                attempt["error"] = f"HTTP {response.status_code}: {api_reason(body)}"
                retry = response.status_code == 429 or 500 <= response.status_code <= 599
                if retry:
                    after = retry_after(response.headers.get("Retry-After"))
                    if after > 120:
                        self.cooldowns[product.url] = self.clock() + after
                        return None, attempts, attempt["error"] + " (Retry-After >120 detik; endpoint ditunda)"
                    self.next_request = max(self.next_request, self.clock() + after)
            if not retry or i > self.max_retries:
                return None, attempts, attempt["error"]
            self.next_request = max(self.next_request, self.clock() + 2 ** (i - 1))


def number(value, name, *, optional=False):
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"Nilai numerik tidak valid: {name}")
    return value


def datetime_utc(value):
    timestamp = datetime.fromisoformat(value)
    if timestamp.utcoffset() is None:
        raise ValueError("Timestamp inisialisasi tidak memiliki zona waktu")
    return timestamp.astimezone(timezone.utc)


def parse_response(product, payload, coordinate, fetched, run_id):
    if not isinstance(payload, dict):
        raise ValueError("Respons JSON bukan objek")
    if payload.get("error"):
        raise ValueError(f"API error: {payload.get('reason', 'tidak ada alasan')}")
    series = payload.get(product.series)
    units = payload.get(f"{product.series}_units", {})
    if not isinstance(series, dict) or not isinstance(units, dict):
        raise ValueError(f"Struktur {product.series} atau satuan tidak valid")
    times = series.get("time")
    if not isinstance(times, list) or not times or not all(isinstance(s, str) for s in times):
        raise ValueError("Deret waktu tidak valid")
    n = len(times)
    weather = product.key == "weather"
    if weather:
        if n != product.slots:
            raise ValueError(f"Diharapkan {product.slots} jam, diterima {n}")
        if payload.get("utc_offset_seconds") != 25200 or payload.get("timezone") != "Asia/Jakarta":
            raise ValueError("Timezone/offset waktu cuaca bukan Asia/Jakarta UTC+7")
        parsed = [datetime.fromisoformat(s) for s in times]
        if any(t.tzinfo is not None or t.minute or t.second or t.microsecond for t in parsed):
            raise ValueError("Waktu cuaca bukan jam ISO lokal tanpa offset")
        step = timedelta(hours=1)
    else:
        if payload.get("utc_offset_seconds") != 0 or payload.get("timezone") not in {"GMT", "UTC", "Etc/UTC", "Etc/GMT"}:
            raise ValueError("Zona waktu debit bukan GMT/UTC")
        parsed = [date.fromisoformat(s) for s in times]
        if any(s != t.isoformat() for s, t in zip(times, parsed)):
            raise ValueError("Tanggal debit bukan YYYY-MM-DD")
        step = timedelta(days=1)
    if any(b - a != step for a, b in zip(parsed, parsed[1:])):
        raise ValueError("Waktu berulang, kurang, atau interval tidak konsisten")

    lat = number(payload.get("latitude"), "latitude")
    lon = number(payload.get("longitude"), "longitude")
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError("Koordinat respons di luar rentang")
    base = {
        "run_id": run_id, "fetched_at_utc": utc_text(fetched),
        "district_code": coordinate.district_code, "district_name": coordinate.district_name,
        "administrative_region": coordinate.administrative_region,
        "requested_latitude": coordinate.latitude, "requested_longitude": coordinate.longitude,
        "returned_latitude": lat, "returned_longitude": lon,
    }
    variables = {}
    missing = []
    unit_issues = {}
    for variable, expected_unit in product.units.items():
        values = series.get(variable)
        if values is None:
            missing.append(variable)
            values = [None] * n
        if not isinstance(values, list) or len(values) != n:
            raise ValueError(f"Panjang/struktur {variable} tidak sesuai dengan deret waktu")
        variables[variable] = [number(v, variable, optional=True) for v in values]
        if variable not in missing and units.get(variable) != expected_unit:
            unit_issues[variable] = {"returned": units.get(variable), "expected": expected_unit}
    model_fields = {k: payload[k] for k in RUN_FIELDS if payload.get(k) is not None}
    initialization = None
    # Never infer an initialization timestamp from the first time or retrieval time.
    # A stitched / auto forecast may have more than one underlying run.
    if weather and product.params.get("models") not in {None, "auto", "best_match"}:
        for key in ("initialization_time", "initialisation_time"):
            if isinstance(model_fields.get(key), str):
                try:
                    initialization = datetime_utc(model_fields[key])
                except ValueError:
                    pass
                break
    rows = []
    for i, t in enumerate(parsed):
        vals = {v: seq[i] for v, seq in variables.items()}
        if weather:
            local = t.replace(tzinfo=JAKARTA)
            extra = {
                "returned_elevation": number(payload.get("elevation"), "elevation", optional=True),
                "forecast_valid_time_local": local.isoformat(), "forecast_valid_time_utc": utc_text(local),
                "forecast_hour_index": i,
                "lead_hour": (local - initialization).total_seconds() / 3600 if initialization else None,
            }
        else:
            extra = {"forecast_date": t.isoformat()} | {f"{v}_unit": units.get(v) for v in vals}
            extra |= {f"{v}_missing": value is None for v, value in vals.items()}
        rows.append(base | extra | vals)
    return rows, {
        "records": n, "first_valid": times[0], "last_valid": times[-1],
        "expected_slots_match": n == product.slots, "returned_grid": [lat, lon], "units": units,
        "unit_issues": unit_issues, "missing_variables": missing, "model_run_fields": model_fields,
        "returned_elevation": payload.get("elevation"), "returned_timezone": payload.get("timezone"),
        "null_counts": {v: sum(x is None for x in seq) for v, seq in variables.items()},
    }


def rainfall_features(rows, *, precipitation_in_mm):
    """Called per validated district series; full, contiguous windows only."""
    precipitation = pd.Series(
        [row["precipitation"] if precipitation_in_mm else None for row in rows], dtype="float64"
    )
    for hours in RAIN_WINDOWS:
        for row, value in zip(rows, precipitation.rolling(hours, min_periods=hours).sum()):
            row[f"rainfall_accum_{hours}h_mm"] = None if pd.isna(value) else value


def batches(coordinates):
    return [coordinates[i:i + BATCH_SIZE] for i in range(0, len(coordinates), BATCH_SIZE)]


GEOD = Geod(ellps="WGS84")


def distance_km(lat1, lon1, lat2, lon2):
    return GEOD.inv(lon1, lat1, lon2, lat2)[2] / 1000


def smoke_coordinates(coordinates):
    # Widely separated points make a reversed response detectable during smoke testing.
    return list(max(((a, b) for i, a in enumerate(coordinates) for b in coordinates[i + 1:]),
                    key=lambda pair: distance_km(pair[0].latitude, pair[0].longitude,
                                                 pair[1].latitude, pair[1].longitude)))


def parse_batch(product, body, coordinates, fetched, run_id, *, smoke=False):
    def reject_constant(value):
        raise ValueError(f"Konstanta JSON di luar spesifikasi: {value}")

    result = json.loads(body, parse_constant=reject_constant)
    if isinstance(result, dict) and result.get("error"):
        raise ValueError(f"API error: {result.get('reason', 'tidak ada alasan')}")
    if len(coordinates) == 1 and isinstance(result, dict):
        result = [result]
    if not isinstance(result, list) or len(result) != len(coordinates) or not all(isinstance(p, dict) for p in result):
        raise ValueError(f"Jumlah/struktur lokasi respons tidak sama dengan {len(coordinates)} permintaan")
    # The JSON response is positional. Returned coordinates may be snapped and
    # duplicated, so proximity is a sanity check, not an identifier.
    pairs = [(number(p.get("latitude"), "latitude"), number(p.get("longitude"), "longitude")) for p in result]
    distances = [[distance_km(c.latitude, c.longitude, lat, lon) for lat, lon in pairs] for c in coordinates]
    for i, row in enumerate(distances):
        if not math.isfinite(row[i]) or row[i] > 50:
            raise ValueError(f"Grid lokasi #{i + 1} lebih dari 50 km atau tidak valid")
        for j in range(i):
            if row[j] + distances[j][i] + 10 < row[i] + distances[j][j]:
                raise ValueError(f"Urutan respons mencurigakan: lokasi #{j + 1} dan #{i + 1}")
    if smoke and (len(set(pairs)) != len(pairs) or
                  any(any(d <= row[i] for j, d in enumerate(row) if j != i) for i, row in enumerate(distances))):
        raise ValueError("Urutan respons smoke tidak dapat dibedakan dengan pemeriksaan spasial")
    records = []
    for i, (coord, payload) in enumerate(zip(coordinates, result)):
        try:
            rows, validation = parse_response(product, payload, coord, fetched, run_id)
            validation["request_to_grid_distance_km"] = distances[i][i]
            if product.key == "weather":
                rainfall_features(rows, precipitation_in_mm=validation["units"].get("precipitation") == "mm")
        except (ValueError, OverflowError) as exc:
            records.append(([], None, f"Payload lokasi tidak valid: {exc}"))
        else:
            records.append((rows, validation, None))
    return records


def write_csv(path, fields, rows):
    with path.open("x", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def summarize(product, entries, rows, coords, batch_log):
    good = {k: v for k, v in entries.items() if "validation" in v}
    cells = defaultdict(list)
    windows = defaultdict(list)
    nulls = Counter()
    absent = defaultdict(list)
    units = defaultdict(set)
    for code, entry in good.items():
        v = entry["validation"]
        cells[tuple(v["returned_grid"])].append(code)
        windows[(v["first_valid"], v["last_valid"], v["records"])].append(code)
        nulls.update(v["null_counts"])
        for field, unit in v["units"].items():
            if isinstance(unit, str):
                units[field].add(unit)
        for field in v["missing_variables"]:
            absent[field].append(code)
    dupe_cells = [{"latitude": k[0], "longitude": k[1], "district_codes": codes}
                  for k, codes in sorted(cells.items()) if len(codes) > 1]
    return {
        "requested": bool(entries), "endpoint": product.url, "parameters": product.params,
        "documentation": product.docs, "successful_requests": len(good),
        "failed_requests": len(entries) - len(good),
        "locations_not_attempted": len(coords) - len(entries),
        "http_attempts": sum(len(v["attempts"]) for v in batch_log),
        "expected_records": product.slots * len(coords), "actual_records": len(rows),
        "expected_slot_count": product.slots,
        "all_successes_have_expected_slots": all(v["validation"]["expected_slots_match"] for v in good.values())
        if good else None,
        "missing_value_counts": {v: nulls[v] for v in product.units} if good else {},
        "missing_variables_by_district": dict(absent),
        "unit_issues_by_district": {k: v["validation"]["unit_issues"] for k, v in good.items()
                                    if v["validation"]["unit_issues"]},
        "returned_units": {v: sorted(values) for v, values in units.items()},
        "unique_returned_grid_cells": len(cells), "duplicate_returned_grid_cells": len(dupe_cells),
        "districts_sharing_grid_cells": dupe_cells,
        "valid_windows": [{"first": k[0], "last": k[1], "records": k[2], "district_codes": codes}
                          for k, codes in sorted(windows.items())],
        "api_returned_model_run_fields": sorted({field for v in good.values()
                                                 for field in v["validation"]["model_run_fields"]}),
        "batch_requests": batch_log,
        "duplicate_record_keys": len(rows) - len({(r["district_code"], r.get("forecast_valid_time_utc",
                                                                            r.get("forecast_date"))) for r in rows}),
        "district_requests": entries,
    }


def render_report(manifest, coordinates, errors):
    names = {c.district_code: f"{c.district_name} (`{c.district_code}`)" for c in coordinates}
    lines = [
        f"# Akuisisi Open-Meteo — {manifest['run_id']}", "",
        f"- Waktu mulai (UTC): `{manifest['acquisition_timestamp_utc']}`",
        f"- Kecamatan cocok: **{len(names)}/{manifest['expected_districts']}**; titik unik dan di dalam poligon: **{len(names)}**.",
        f"- CSV: `{manifest['coordinate_source']}`; batas: `{manifest['boundary']}` (`{manifest['boundary_version']}`).",
        "- Sukses berarti HTTP 200 **dan** payload lolos validasi struktur; null tetap dipertahankan.",
    ]
    smoke = manifest.get("smoke_test")
    if smoke:
        lines.append(f"- Smoke: **{smoke['status']}**. Detail respons dan kelayakan di manifest.")
    for key, info in manifest["products"].items():
        lines += ["", f"## {key}"]
        if not info["requested"]:
            lines.append(f"Tidak dikirim; {info['locations_not_attempted']} lokasi belum dicoba.")
            continue
        valid_slots = info["all_successes_have_expected_slots"]
        status = {True: "Ya", False: "Tidak", None: "Tidak ada respons valid"}[valid_slots]
        lines += [
            f"- Sukses/gagal: **{info['successful_requests']}/{info['failed_requests']}** "
            f"({info['http_attempts']} percobaan HTTP termasuk retry).",
            f"- Baris: **{info['actual_records']}/{info['expected_records']}**.",
            f"- Duplikat kunci lokasi–waktu: **{info['duplicate_record_keys']}**.",
            f"- Semua respons sukses memiliki {info['expected_slot_count']} slot: {status}.",
            f"- Sel unik: **{info['unique_returned_grid_cells']}**; sel bersama: **{info['duplicate_returned_grid_cells']}**.",
            f"- Field identitas model/run yang dikembalikan: {', '.join(info['api_returned_model_run_fields']) or 'tidak ada pada respons valid'}.",
        ]
        for cell in info["districts_sharing_grid_cells"]:
            lines.append(f"  - ({cell['latitude']}, {cell['longitude']}): "
                         + ", ".join(names[c] for c in cell["district_codes"]))
        nulls = {k: n for k, n in info["missing_value_counts"].items() if n}
        lines.append("- Null per variabel: " + (
            ", ".join(f"`{k}`={n}" for k, n in nulls.items()) if nulls
            else "tidak ada" if info["actual_records"] else "tidak dapat dinilai tanpa baris valid"
        ) + ".")
        absent = info["missing_variables_by_district"]
        if absent:
            lines.append("- Variabel tidak dikembalikan (jumlah kecamatan): "
                         + ", ".join(f"`{k}`={len(v)}" for k, v in absent.items()) + ".")
        lines.append("- Satuan yang dikembalikan: " + (
            ", ".join(f"`{k}`={', '.join(v)}" for k, v in info["returned_units"].items())
            or "tidak ada yang dapat diverifikasi"
        ) + ".")
        issues = Counter(k for v in info["unit_issues_by_district"].values() for k in v)
        if issues:
            lines.append("- Satuan kosong/berbeda dari ekspektasi: "
                         + ", ".join(f"`{k}` ({n} kecamatan)" for k, n in issues.items())
                         + ". Nilai tidak dikonversi; periksa manifest.")
        windows = info["valid_windows"]
        lines.append(f"- Jendela valid berbeda antar respons: {len(windows)}. "
                     "Setiap deret yang diterima terurut, unik, dan berinterval tetap.")
        for w in windows:
            lines.append(f"  - `{w['first']}`–`{w['last']}`: {w['records']} slot, "
                         f"{len(w['district_codes'])} kecamatan.")
    if errors:
        lines += ["", "## Kegagalan", ""]
        for (endpoint, error), count in Counter((e["endpoint"], e["error"]) for e in errors).most_common():
            lines.append(f"- {endpoint}, {count} kecamatan: {error.replace(chr(10), ' ')}")
        lines.append("- Rincian per kecamatan dan lokasi respons: `acquisition_errors.csv` dan manifest.")
    lines += [
        "", "## Batas interpretasi", "",
        "- Titik representatif bukan rerata areal. Koordinat grid yang sama bukan informasi spasial independen; "
        "grid berbeda juga tidak membuktikan model atau run berbeda.",
        "- `forecast_hour_index` mulai dari 0 dan bukan lead model. `lead_hour` kosong untuk Best Match/auto: "
        "waktu pengambilan dan awal deret bukan waktu inisialisasi.",
        "- `precipitation` sudah merupakan presipitasi total; jangan ditambah lagi dengan `rain` atau `showers`. "
        "`precipitation_probability` adalah peluang presipitasi, bukan peluang banjir.",
        "- Kelembapan tanah adalah keluaran model, bukan bukti kejenuhan seluruh kecamatan.",
        "- Akumulasi 1/3/6/12/24 jam hanya diisi untuk jendela lengkap dari `precipitation` dalam mm; "
        "nilai hilang dan bagian awal yang belum cukup tetap kosong.",
        "- Debit GloFAS adalah keluaran model harian untuk grid sungai terpilih, bukan pengukuran stasiun lokal, "
        "bukan curah hujan per jam, dan bukan probabilitas banjir.",
        "- Snapshot kini bukan arsip prakiraan historis. Pertahankan snapshot prospektif, verifikasi cakupan "
        "serta waktu ketersediaan, dan pasangkan dengan register insiden yang independen sebelum evaluasi 72 jam.",
    ]
    return "\n".join(lines) + "\n"


def run_batch(root, out, product, group, client, stem, *, smoke=False):
    raw = out / "raw" / product.path
    raw.mkdir(parents=True, exist_ok=True)
    response, attempts, error = client.fetch(product, group, raw, root, stem)
    log = {"batch": stem, "district_codes_in_order": [c.district_code for c in group], "attempts": attempts,
           "requested_coordinates_in_order": [[c.latitude, c.longitude] for c in group]}
    parsed = None
    if error is None:
        try:
            body, fetched = response
            parsed = parse_batch(product, body, group, fetched, out.name, smoke=smoke)
            if smoke and any(problem or info["unit_issues"] or not info["expected_slots_match"]
                             for _, info, problem in parsed):
                error = "Satu atau lebih lokasi smoke memiliki payload, jumlah slot, atau satuan tidak valid"
            if smoke and product.key == "weather" and any(
                    not problem and info["null_counts"]["precipitation"] == info["records"]
                    for _, info, problem in parsed):
                error = "Tidak ada nilai presipitasi untuk salah satu lokasi smoke"
        except (ValueError, OverflowError) as exc:
            error = f"Payload batch tidak valid: {exc}"
    if error:
        log["error"] = error
        if parsed is None:
            parsed = [([], None, error) for _ in group]
    log["locations"] = [{"district_code": c.district_code, "validation": info, "error": problem}
                        for c, (_, info, problem) in zip(group, parsed)]
    return parsed, log


def write_text(path, text):
    with path.open("x", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def new_run(root, start):
    out = root / OUTPUT / start.strftime("run_%Y%m%dT%H%M%S%fZ")
    out.mkdir(parents=True, exist_ok=False)
    for name in ("metadata", "processed", "reports"):
        (out / name).mkdir()
    return out


RIVER_FIELDS = ["district_code", "district_name", "status", "osm_id", "waterway", "clipped_length_m",
                "latitude", "longitude", "distance_from_supplied_m", "supplied_coordinate_status"]


def write_coordinate_audit(out, rows, issues, report, river_rows):
    fields = ["district_code", "district_name", "administrative_region", "original_latitude",
              "original_longitude", "latitude", "longitude", "coordinate_source", "coordinate_validation_status"]
    if report.get("valid_districts") == 80 and not issues:
        write_csv(out / "processed/district_coordinates_validated.csv", fields, rows)
    else:
        write_csv(out / "metadata/district_coordinates_audited.csv", fields, rows)
    write_csv(out / "metadata/coordinate_validation_issues.csv", ISSUE_FIELDS, issues)
    if river_rows:
        write_csv(out / "metadata/river_sampling_audit.csv", RIVER_FIELDS, river_rows)
    write_json(out / "metadata/coordinate_audit.json", report)
    counts = [
        ("Baris CSV", "csv_rows"), ("Kode kecamatan unik", "unique_district_codes"),
        ("Cocok dengan poligon", "matched_polygon_rows"), ("Pasangan koordinat unik", "unique_coordinate_pairs"),
        ("Koordinat kosong", "missing_coordinate_rows"), ("Pasangan duplikat", "duplicate_coordinate_pairs"),
        ("Di dalam poligon sendiri", "points_inside_district"), ("Koordinat valid", "valid_districts"),
        ("Baris CSV gagal", "invalid_csv_rows"), ("Batch layak dikirim", "planned_batches"),
        ("Kecamatan dengan kandidat sungai OSM", "districts_with_river_samples"),
    ]
    lines = ["# Validasi koordinat Open-Meteo", "", f"- Sumber: `{COORDINATE_SOURCE}`.",
             f"- Batas: `{BOUNDARY}` (`{BOUNDARY_VERSION}`).",
             f"- Referensi: {COORDINATE_REFERENCE}",
             f"- CRS yang dideklarasikan CSV: {', '.join(report.get('csv_declared_crs', [])) or 'tidak tercantum'}."]
    lines.extend(f"- {label}: **{report.get(key, 'tidak dapat dinilai')}**." for label, key in counts)
    if report.get("fatal_error"):
        lines.append(f"- Kesalahan input: {report['fatal_error']}")
    if report.get("river_sampling_error"):
        lines.append(f"- Audit sungai gagal: {report['river_sampling_error']}")
    unsampled = [r["district_name"] for r in river_rows if r["status"] != "sampled"]
    if unsampled:
        lines.append("- Tanpa segmen OSM `river`/`stream` yang sesuai: " + ", ".join(unsampled) + ".")
    if issues:
        lines += ["", "**BLOKIR API:** koreksi sumber perlu ditinjau; tidak ada titik yang dipindah.", "",
                  "| Kecamatan | Lat asli | Lon asli | Masalah | Kode poligon yang memuat |",
                  "|---|---:|---:|---|---|"]
        for row in issues:
            lines.append("| " + " | ".join(str(row[k] or "").replace("|", ", ") for k in
                                           ("district_name", "original_latitude", "original_longitude",
                                            "issue", "actual_district_codes")) + " |")
    lines += ["", "Kandidat sungai: titik tengah segmen interior OSM (utamakan `river`, lalu `stream`); "
              "bukan stasiun atau jaminan bahwa GloFAS memilih sungai itu. Kanal tidak dipakai. "
              "Sampel tidak pernah mengganti koordinat administratif."]
    write_text(out / "reports/coordinate_validation_report.md", "\n".join(lines) + "\n")


def acquire(root, out, start, coordinates, river_coordinates, audit, *, hours=72, include_flood=False, client):
    if (len(coordinates) != 80 or len({c.district_code for c in coordinates}) != 80
        or any(c.coordinate_validation_status != "valid" for c in coordinates) or audit["issues"]):
        raise ValueError("Akuisisi memerlukan tepat 80 koordinat CSV tervalidasi")
    selected = products(hours, include_flood)
    manifest = {
        "run_id": out.name, "acquisition_timestamp_utc": utc_text(start),
        "coordinate_source": COORDINATE_SOURCE.as_posix(), "boundary": BOUNDARY.as_posix(),
        "boundary_version": BOUNDARY_VERSION, "coordinate_sha256": audit["sha256"],
        "boundary_sha256": audit["boundary_sha256"], "coordinate_reference": COORDINATE_REFERENCE,
        "expected_districts": 80, "matched_districts": len(coordinates),
        "administrative_region_counts": dict(Counter(c.administrative_region for c in coordinates)),
        "model_selection": "provider default (Best Match); no model override", "batch_size": BATCH_SIZE,
        "river_source": RIVER_SOURCE.as_posix(), "river_sha256": audit.get("river_sha256"),
        "districts_with_river_samples": len(river_coordinates), "products": {},
    }
    smoke = smoke_coordinates(coordinates)
    smoke_logs = {}
    for product in selected:
        if product.key != "flood_river":
            _, result = run_batch(root, out, product, smoke, client, "smoke_batch_001", smoke=True)
            smoke_logs[product.key] = result
            print(f"Smoke {product.key}: {result.get('error', 'lulus')}", flush=True)
            if "error" in result:
                break
    ready = not any("error" in r for r in smoke_logs.values())
    manifest["smoke_test"] = {"status": "passed" if ready else "blocked_full_run", "products": smoke_logs}
    errors, grid_rows = [], []
    for product in selected:
        points = river_coordinates if product.key == "flood_river" else coordinates
        entries, rows, batch_log = {}, [], []
        if ready:
            for i, group in enumerate(batches(points), 1):
                stem = f"batch_{i:03d}"
                parsed, log = run_batch(root, out, product, group, client, stem)
                batch_log.append(log)
                print(f"{product.key} {stem}: {sum(not err for _, _, err in parsed)}/{len(group)} lokasi valid", flush=True)
                for point, (new_rows, info, error) in zip(group, parsed):
                    entry = {"batch": stem, "district_name": point.district_name}
                    entries[point.district_code] = entry
                    if error:
                        attempts = log["attempts"]
                        last = attempts[-1] if attempts else {}
                        entry["error"] = error
                        errors.append({
                            "endpoint": product.key, "batch": stem, "district_code": point.district_code,
                            "district_name": point.district_name, "attempts": len(attempts),
                            "http_status": last.get("http_status"), "error": error, "raw_file": last.get("raw_file"),
                        })
                    else:
                        rows.extend(new_rows)
                        entry["validation"] = info
            write_csv(out / "processed" / product.filename, product.fields, rows)
        summary = summarize(product, entries, rows, points, batch_log)
        manifest["products"][product.key] = summary
        shared = {tuple((x["latitude"], x["longitude"])): len(x["district_codes"])
                  for x in summary["districts_sharing_grid_cells"]}
        for code, entry in entries.items():
            if "validation" in entry:
                grid = tuple(entry["validation"]["returned_grid"])
                grid_rows.append({"product": product.key, "district_code": code, "district_name": entry["district_name"],
                                  "returned_latitude": grid[0], "returned_longitude": grid[1],
                                  "districts_on_grid": shared.get(grid, 1)})
    manifest["finished_at_utc"] = utc_text(utc_now())
    write_csv(out / "metadata/acquisition_errors.csv", ERROR_FIELDS, errors)
    write_csv(out / "metadata/grid_cell_audit.csv",
              ["product", "district_code", "district_name", "returned_latitude", "returned_longitude",
               "districts_on_grid"], grid_rows)
    write_json(out / "metadata/acquisition_manifest.json", manifest)
    write_text(out / "reports/acquisition_report.md", render_report(manifest, coordinates, errors))
    return manifest


def main(root, argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Tulis audit koordinat; tidak mengirim HTTP")
    parser.add_argument("--forecast-hours", type=int, default=72, choices=[72])
    parser.add_argument("--include-flood-api", action="store_true")
    args = parser.parse_args(argv)
    start = utc_now()
    rows, river_coordinates, river_rows = [], [], []
    try:
        boundaries = load_boundaries(root)
        coordinates, rows, issues, report = audit_coordinates(root, boundaries)
    except (ValueError, OSError, RuntimeError) as exc:
        coordinates = []
        report = {"fatal_error": str(exc), "planned_batches": 0}
        issues = [{"issue": "input_validation_failed"}]
    else:
        try:
            river_coordinates, river_rows = river_samples(root, boundaries, rows)
            report["river_sha256"] = sha256((root / RIVER_SOURCE).read_bytes()).hexdigest()
            report["districts_with_river_samples"] = len(river_coordinates)
        except (ValueError, OSError, RuntimeError) as exc:
            report["river_sampling_error"] = str(exc)
    out = new_run(root, start)
    write_coordinate_audit(out, rows, issues, report, river_rows)
    print(f"Audit: {out}", flush=True)
    print(f"Validasi: {len(coordinates)}/80 koordinat valid; {report['planned_batches']} batch siap dikirim.")
    if len(coordinates) != 80 or issues:
        print("BLOKIR: lihat coordinate_validation_report.md; tidak ada permintaan API.")
        return 2
    if args.dry_run:
        print("Dry run: audit disimpan; tidak ada permintaan API.")
        return 0
    with requests.Session() as session:
        manifest = acquire(root, out, start, coordinates, river_coordinates, report, hours=args.forecast_hours,
                           include_flood=args.include_flood_api, client=Client(session))
    failed = manifest["smoke_test"]["status"] != "passed"
    for key, info in manifest["products"].items():
        if info["requested"]:
            print(f"{key}: {info['successful_requests']} sukses, {info['failed_requests']} gagal; "
                  f"{info['actual_records']} baris; {info['unique_returned_grid_cells']} grid unik")
            failed |= bool(info["failed_requests"] or not info["all_successes_have_expected_slots"])
    return int(failed)
