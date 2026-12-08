"""Read completed district forecast snapshots without making network requests."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path

from config.settings import ROOT_DIR

from .storage import PROCESSED, read_bundle, read_csv
from .weather import WIB


def _latest_bundle(root: Path) -> tuple[dict, dict] | None:
    archive = root / PROCESSED / "weather"
    completed = sorted(path for path in archive.glob("weather_*") if path.is_dir())
    if not completed:
        return None

    files = read_bundle(completed[-1])
    quality = json.loads(files["weather_quality_report.json"])
    if quality["kind"] != "weather" or quality["registry_scope"] != "verified_2025":
        raise ValueError("Arsip prakiraan tidak memakai daftar wilayah terverifikasi.")
    return files, quality


def load_latest_weather(root: Path = ROOT_DIR) -> dict | None:
    bundle = _latest_bundle(root)
    if bundle is None:
        return None
    files, quality = bundle
    rows_by_district = defaultdict(list)
    for row in read_csv(files["weather_district_timestamps.csv"]):
        rows_by_district[row["adm3"]].append(row)
    requested = {
        row["adm3"]: int(row["expected_villages"])
        for row in read_csv(files["weather_coverage_by_district.csv"])
    }
    districts = {}
    for code, expected in requested.items():
        rows = rows_by_district[code]
        cycle = max((row["analysis_utc"] for row in rows), default=None)
        districts[code] = {
            "expected": expected,
            "cycle": datetime.fromisoformat(cycle).astimezone(WIB) if cycle else None,
            "rows": sorted(
                (row for row in rows if row["analysis_utc"] == cycle),
                key=lambda row: row["valid_utc"],
            ),
        }
    return {"districts": districts, "quality": quality}


def load_village_weather(as_of: datetime, root: Path = ROOT_DIR) -> dict:
    """Read up to eight upcoming BMKG slots per ADM4 from the latest verified bundle."""
    if as_of.utcoffset() is None:
        raise ValueError("Waktu baca prakiraan harus memiliki zona waktu.")
    bundle = _latest_bundle(root)
    if bundle is None:
        return {}
    files, _ = bundle
    by_location = defaultdict(list)
    for row in read_csv(files["weather_forecast.csv"]):
        code = row["adm4"]
        if not code or code.rsplit(".", 1)[0] != row["adm3"]:
            continue
        valid = datetime.fromisoformat(row["valid_utc"])
        cycle = datetime.fromisoformat(row["analysis_utc"])
        received = datetime.fromisoformat(row["retrieved_at_utc"])
        if cycle <= received <= as_of <= valid:
            by_location[code].append((cycle, valid, row))

    output = {}
    for code, forecasts in by_location.items():
        cycle = max(item[0] for item in forecasts)
        rows = sorted((item for item in forecasts if item[0] == cycle), key=lambda item: item[1])
        output[code] = {
            "cycle": cycle.astimezone(WIB).strftime("%d/%m/%Y %H:%M WIB"),
            "slots": [{
                "valid": valid.astimezone(WIB).strftime("%d/%m %H:%M"),
                "weather": row["weather_desc"], "temperature": row["t"],
                "humidity": row["hu"], "wind": row["ws"],
            } for _, valid, row in rows[:8]],
        }
    return output
