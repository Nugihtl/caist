"""Read three complete 24-hour rainfall periods from a verified live archive."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time, timedelta
import json
import math
from pathlib import Path

from config.settings import ROOT_DIR

from .ecmwf_forecast_archive import entries, read_csv, stamp, verified_files
from .ecmwf_grid_acquisition import JAKARTA
from .ecmwf_grid_crosswalk import BOUNDARY


HOURS_PER_PERIOD = 24
FORECAST_HOURS = 72


def _read_hourly(
    files: dict[str, bytes], *, day_start: datetime | None = None,
) -> tuple[dict, datetime, dict] | None:
    quality = json.loads(files["quality.json"])
    required_hours = HOURS_PER_PERIOD if day_start is not None else FORECAST_HOURS
    if quality["issues"] or quality["fully_future_precipitation_periods"] < required_hours:
        return None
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
        if day_start is not None and not (day_start <= start and end <= day_start + timedelta(days=1)):
            continue
        value = float(row["value"])
        if (index in intervals[code] or row["unit"] != "mm"
                or start < retrieved_at or end - start != timedelta(hours=1)
                or not math.isfinite(value) or value < 0
                or not math.isclose(float(row["coverage_fraction"]), 1.0, abs_tol=1e-6)):
            raise ValueError("Invalid rainfall interval in verified forecast archive")
        intervals[code][index] = (start, end, value)

    return meta, retrieved_at, intervals


def _complete_hours(indexed: dict) -> list:
    rows = [indexed[index] for index in sorted(indexed)]
    if len(rows) != FORECAST_HOURS or any(a[1] != b[0] for a, b in zip(rows, rows[1:])):
        raise ValueError("Incomplete rainfall intervals in verified forecast archive")
    return rows


def read_rainfall_snapshot(files: dict[str, bytes]) -> dict | None:
    hourly = _read_hourly(files)
    if hourly is None:
        return None
    meta, retrieved_at, intervals = hourly
    districts = {}
    for code, name in meta["districts"].items():
        rows = _complete_hours(intervals[code])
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


def load_latest_rainfall(root: Path = ROOT_DIR) -> dict | None:
    for path in reversed(list(entries(root, kinds=("live",)))):
        snapshot = read_rainfall_snapshot(verified_files(path))
        if snapshot is not None:
            return snapshot
    return None


def calendar_day_total(hours: list, start: datetime) -> float | None:
    """Sum only 24 consecutive hourly intervals in one complete WIB day."""
    end = start + timedelta(days=1)
    selected = [(a, b, mm) for a, b, mm in hours if a >= start and b <= end]
    if (
        len(selected) != HOURS_PER_PERIOD or selected[0][0] != start or selected[-1][1] != end
        or any(a[1] != b[0] for a, b in zip(selected, selected[1:]))
    ):
        return None
    return math.fsum(mm for _, _, mm in selected)


def load_h1_rainfall(
    as_of: datetime, boundary_digest: str, district_codes: set[str], *, root: Path = ROOT_DIR,
) -> dict | None:
    """Read rainfall at 00:00–24:00 WIB tomorrow from a recent complete live run."""
    if as_of.utcoffset() is None:
        raise ValueError("Perhitungan H+1 memerlukan zona waktu")
    as_of = as_of.astimezone(JAKARTA)
    target = as_of.date() + timedelta(days=1)
    start = datetime.combine(target, time.min, tzinfo=JAKARTA)
    for path in reversed(list(entries(root, kinds=("live",)))):
        header = (path / "metadata.json").read_bytes()
        meta = json.loads(header)
        retrieved_at = stamp(meta["retrieval_completed_at_utc"])
        if not as_of - timedelta(days=1) <= retrieved_at <= as_of:
            continue
        files = verified_files(path)
        if files["metadata.json"] != header:
            raise ValueError(f"Metadata arsip ECMWF berubah: {path.name}")
        if meta["kind"] != "live" or meta["snapshot_id"] != path.name:
            raise ValueError(f"Identitas arsip ECMWF tidak cocok: {path.name}")
        source = json.loads(files["metadata/input_hashes.json"])
        if source[BOUNDARY.as_posix()]["digest"] != boundary_digest or set(meta["districts"]) != district_codes:
            raise ValueError("Arsip ECMWF memakai cakupan batas kecamatan yang berbeda")
        hourly = _read_hourly(files, day_start=start)
        if hourly is None:
            continue
        _, _, intervals = hourly
        totals = {
            code: calendar_day_total(sorted(intervals[code].values()), start)
            for code in sorted(district_codes)
        }
        if all(total is not None for total in totals.values()):
            return {"target_date": target, "retrieved_at": retrieved_at.astimezone(JAKARTA), "rainfall_mm": totals}
    return None
