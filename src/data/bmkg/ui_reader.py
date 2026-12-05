"""Read completed district forecast snapshots without making network requests."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path

from config.settings import ROOT_DIR

from .storage import PROCESSED, read_bundle, read_csv
from .weather import WIB


def load_latest_weather(root: Path = ROOT_DIR) -> dict | None:
    archive = root / PROCESSED / "weather"
    completed = sorted(path for path in archive.glob("weather_*") if path.is_dir())
    if not completed:
        return None

    files = read_bundle(completed[-1])
    quality = json.loads(files["weather_quality_report.json"])
    if quality["kind"] != "weather" or quality["registry_scope"] != "verified_2025":
        raise ValueError("Arsip prakiraan tidak memakai daftar wilayah terverifikasi.")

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
