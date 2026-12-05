"""Audit published rain gauges and flood event evidence against the Stage 4 geography."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
from datetime import datetime
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from statistics import fmean
import sys

from openpyxl import load_workbook
from shapely.geometry import Point

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.data.bmkg.nowcast import districts
from src.data.bmkg.storage import BOUNDARY
from src.data.bmkg.weather import WIB


def read_sheet(path, sheet_name):
    with closing(load_workbook(path, read_only=True, data_only=True)) as workbook:
        source = workbook[sheet_name].values
        fields = next(source)
        yield from (dict(zip(fields, row)) for row in source)


def locate(lat, lon, scope):
    if not all(isinstance(value, (float, int)) and math.isfinite(value) for value in (lat, lon)):
        return None
    point = Point(lon, lat)
    matches = [code for code, (_, polygon) in scope.items() if polygon.covers(point)]
    return matches[0] if len(matches) == 1 else None


def station_coverage(rainfall, stations, scope):
    metadata = list(read_sheet(stations, "metadata"))
    counts = Counter(row["Rainfall_station"] for row in metadata)
    local = defaultdict(list)
    for row in metadata:
        code = locate(row["Latitude"], row["Longitude"], scope)
        if code:
            local[row["Rainfall_station"]].append(code)

    values = defaultdict(list)
    days = set()
    with closing(load_workbook(rainfall, read_only=True, data_only=True)) as workbook:
        raw = workbook["DATA"].values
        header = next(raw)
        columns = {
            index: local[name][0] for index, name in enumerate(header)
            if counts[name] == 1 and name in local and header.count(name) == 1
        }
        for row in raw:
            day = row[0].date()
            if day in days:
                raise ValueError(f"Duplicate rainfall date: {day}")
            days.add(day)
            for index, code in columns.items():
                value = row[index]
                if isinstance(value, (float, int)) and math.isfinite(value) and value >= 0 and value not in (8888, 9999):
                    values[code, day].append(value)
    result = {
        "start": min(days).isoformat(), "end": max(days).isoformat(), "days": len(days),
        "stations_in_scope": sum(map(len, local.values())), "matched_columns": len(columns),
        "districts_with_observations": len({code for code, _ in values}),
        "district_days_with_observations": len(values), "station_days": sum(map(len, values.values())),
    }
    return result, values


def event_coverage(path, scope):
    records = Counter()
    matched = set()

    def name(value):
        return re.sub(r"[^a-z0-9]+", "", str(value).casefold())

    for event in read_sheet(path, "flood_reports_raw"):
        code = locate(event["latitude"], event["longitude"], scope)
        if code is None:
            continue
        records["coordinates_in_scope"] += 1
        if name(event["sub_district"]) != name(scope[code][0]["district_name"]):
            records["missing_or_different_district_name"] += 1
            continue
        records["records_with_matching_district"] += 1
        timestamp = event["event_date"]
        if isinstance(timestamp, str):
            timestamp = datetime.fromisoformat(timestamp)
        if timestamp is None:
            continue
        if any((timestamp.hour, timestamp.minute, timestamp.second)):
            records["records_with_non_midnight_time"] += 1
        matched.add((code, timestamp.date()))
    return {
        **records, "records_with_non_midnight_time": records["records_with_non_midnight_time"],
        "unique_matching_district_days": len(matched), "verified_non_event_records": 0,
    }


def diagnostic_rainfall_pairs(path, gauges):
    """Report both date conventions because the workbook does not label its window endpoints."""
    comparisons = {"date_at_start": defaultdict(list), "date_at_end": defaultdict(list)}
    domain = set()
    matched = {name: set() for name in comparisons}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["method"] != "mir" or not row["weighted_mm"]:
                continue
            code = row["district_code"]
            key = code, row["date"]
            domain.add(key)
            for name, endpoint in (("date_at_start", "valid_window_start_utc"),
                                   ("date_at_end", "valid_window_end_utc")):
                date_label = datetime.fromisoformat(row[endpoint]).astimezone(WIB).date()
                observed = gauges.get((code, date_label))
                if observed:
                    matched[name].add(key)
                    comparisons[name][row["lead_end_hours"]].append(float(row["weighted_mm"]) - fmean(observed))

    return {
        "forecast_district_days": len(domain),
        "comparisons": {
            name: {
                "matched_district_days": len(matched[name]),
                "by_lead_end_h": {
                    lead: {"pairs": len(errors), "mae_mm": fmean(map(abs, errors)), "bias_mm": fmean(errors)}
                    for lead, errors in sorted(groups.items(), key=lambda item: int(item[0]))
                },
            } for name, groups in comparisons.items()
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("rainfall", "stations", "events", "verification"):
        parser.add_argument(f"--{argument}", type=Path, required=True)
    args = parser.parse_args()
    scope = districts((ROOT / BOUNDARY).read_bytes())
    rain_audit, gauge_values = station_coverage(args.rainfall, args.stations, scope)
    output = {
        "inputs": {name: {"file": path.name, "sha256": sha256(path.read_bytes()).hexdigest()}
                   for name, path in vars(args).items()},
        "stations": rain_audit,
        "events": event_coverage(args.events, scope),
        "rainfall_diagnostic": diagnostic_rainfall_pairs(args.verification, gauge_values),
    }
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
