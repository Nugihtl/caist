"""Read three complete 24-hour rainfall periods from a verified live archive."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
import json
import math
from pathlib import Path

from config.settings import ROOT_DIR

from .ecmwf_forecast_archive import entries, read_csv, stamp, verified_files
from .ecmwf_grid_acquisition import JAKARTA


HOURS_PER_PERIOD = 24
FORECAST_HOURS = 72


def load_latest_rainfall(root: Path = ROOT_DIR) -> dict | None:
    for path in reversed(list(entries(root, kinds=("live",)))):
        files = verified_files(path)
        quality = json.loads(files["quality.json"])
        if quality["issues"] or quality["fully_future_precipitation_periods"] < FORECAST_HOURS:
            continue
        meta = json.loads(files["metadata.json"])
        retrieved_at = stamp(meta["retrieval_completed_at_utc"])
        intervals = defaultdict(dict)
        for row in read_csv(files["district_hourly.csv"]):
            if row["variable"] != "precipitation" or row["aggregation_method"] != "mir":
                continue
            if not row["fully_future_hour_index"]:
                continue
            index = int(row["fully_future_hour_index"])
            if not 1 <= index <= FORECAST_HOURS:
                continue
            code = row["district_code"]
            start = stamp(row["interval_start_utc"])
            end = stamp(row["valid_time_utc"])
            value = float(row["value"])
            if (index in intervals[code] or row["unit"] != "mm"
                    or start < retrieved_at or end - start != timedelta(hours=1)
                    or not math.isfinite(value) or value < 0
                    or not math.isclose(float(row["coverage_fraction"]), 1.0, abs_tol=1e-6)):
                raise ValueError("Invalid rainfall interval in verified forecast archive")
            intervals[code][index] = (start, end, value)

        districts = {}
        for code, name in meta["districts"].items():
            rows = [intervals[code][index] for index in sorted(intervals[code])]
            if len(rows) != FORECAST_HOURS or any(a[1] != b[0] for a, b in zip(rows, rows[1:])):
                raise ValueError(f"Incomplete rainfall intervals for {code}")
            periods = []
            for offset in range(0, FORECAST_HOURS, HOURS_PER_PERIOD):
                block = rows[offset:offset + HOURS_PER_PERIOD]
                periods.append({
                    "start": block[0][0].astimezone(JAKARTA), "end": block[-1][1].astimezone(JAKARTA),
                    "rainfall_mm": math.fsum(row[2] for row in block),
                })
            districts[code] = {"name": name, "periods": periods}
        return {
            "retrieved_at": retrieved_at.astimezone(JAKARTA),
            "districts": districts,
        }
    return None
