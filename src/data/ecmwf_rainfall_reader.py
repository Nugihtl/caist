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
HOUR = timedelta(hours=1)


def _read_hourly(files: dict[str, bytes]) -> tuple[dict, datetime, dict] | None:
    quality = json.loads(files["quality.json"])
    if quality["issues"] or quality["fully_future_precipitation_periods"] < FORECAST_HOURS:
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
    unreadable = None
    for path in reversed(list(entries(root, kinds=("live",)))):
        try:
            snapshot = read_rainfall_snapshot(verified_files(path))
        except PermissionError as exc:
            unreadable = exc
            continue
        if snapshot is not None:
            return snapshot
    if unreadable is not None:
        raise unreadable
    return None


def h1_start(as_of: datetime) -> datetime:
    if as_of.utcoffset() is None:
        raise ValueError("Perhitungan H+1 memerlukan zona waktu")
    target = as_of.astimezone(JAKARTA).date() + timedelta(days=1)
    return datetime.combine(target, time.min, tzinfo=JAKARTA)


def recent_live_archives(as_of: datetime, boundary_digest: str, root: Path):
    """Yield verified archives collected in the preceding 24 hours."""
    for path in reversed(list(entries(root, kinds=("live",)))):
        try:
            header = (path / "metadata.json").read_bytes()
            meta = json.loads(header)
            retrieved_at = stamp(meta["retrieval_completed_at_utc"])
            if not as_of - timedelta(days=1) <= retrieved_at <= as_of:
                continue
            files = verified_files(path)
        except PermissionError:
            continue
        if files["metadata.json"] != header:
            raise ValueError(f"Metadata arsip ECMWF berubah: {path.name}")
        if meta["kind"] != "live" or meta["snapshot_id"] != path.name:
            raise ValueError(f"Identitas arsip ECMWF tidak cocok: {path.name}")
        source = json.loads(files["metadata/input_hashes.json"])
        if source[BOUNDARY.as_posix()]["digest"] != boundary_digest:
            raise ValueError("Arsip ECMWF memakai cakupan batas kecamatan yang berbeda")
        yield files, meta, retrieved_at


def village_day_totals(files: dict, obtained: datetime, start: datetime, support: dict) -> dict:
    quality = json.loads(files["quality.json"])
    if quality["issues"] or quality["fully_future_precipitation_periods"] < HOURS_PER_PERIOD:
        return {}
    nodes = {node for item in support.values() for node in item}
    endpoints = {start + HOUR * hour for hour in range(1, HOURS_PER_PERIOD + 1)}
    values = defaultdict(dict)
    for row in read_csv(files["grid_hourly.csv"]):
        node = row["node_id"]
        if node not in nodes or row["variable"] != "precipitation" or not row["fully_future_hour_index"]:
            continue
        instant = stamp(row["valid_time_utc"])
        if instant not in endpoints or not row["value"]:
            continue
        amount = float(row["value"])
        if (
            instant in values[node] or row["unit"] != "mm" or not math.isfinite(amount) or amount < 0
            or stamp(row["interval_start_utc"]) != instant - HOUR or instant - HOUR < obtained
        ):
            raise ValueError("Interval hujan ECMWF untuk desa tidak valid.")
        values[node][instant] = amount
    totals = {node: math.fsum(samples.values()) for node, samples in values.items() if samples.keys() == endpoints}
    return {
        code: math.fsum(totals[node] * weight for node, weight in item.items())
        for code, item in support.items() if item.keys() <= totals.keys()
    }


def load_village_h1_rainfall(as_of: datetime, boundary_digest: str, support: dict, *, root: Path = ROOT_DIR) -> dict | None:
    target = h1_start(as_of)
    partial = None
    for files, _, retrieved_at in recent_live_archives(as_of, boundary_digest, root):
        rainfall = village_day_totals(files, retrieved_at, target, support)
        candidate = {"target_date": target.date(), "retrieved_at": retrieved_at, "rainfall_mm": rainfall}
        if rainfall.keys() == support.keys():
            return candidate
        if rainfall and partial is None:
            partial = candidate
    return partial
