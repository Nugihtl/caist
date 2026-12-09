"""Acquire a single model-locked O1280 snapshot, isolated from CAIST production."""

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import fmean, median
import sys
import time
from uuid import uuid4

from pyproj import Geod
import requests

from . import ecmwf_grid_crosswalk as geo
from .bmkg.storage import collector_lock


ENDPOINT = "https://api.open-meteo.com/v1/ecmwf"
OUTPUT = Path("data/CAIST_ECMWF_GRID/runs")
HOURS = 72
BUFFERED_HOURS = 74
BATCH_SIZE = 10
TIMEZONE = "Asia/Jakarta"
JAKARTA = timezone(timedelta(hours=7), TIMEZONE)
CELL_SELECTION = "nearest"
ELEVATION = "nan"
UNITS = {"precipitation": "mm", "temperature_2m": "°C"}
MAX_CENTER_ERROR_M = 5
MAX_RETRIES = 2
MAX_RETRY_WAIT_S = 20
GEOD = Geod(ellps="WGS84")

PROVENANCE_FIELDS = (
    "snapshot_id", "model", "model_initialization_utc", "grid_version",
    "cell_selection", "elevation_configuration",
)
GRID_FIELDS = PROVENANCE_FIELDS + (
    "node_id", "batch", "requested_latitude", "requested_longitude", "returned_latitude",
    "returned_longitude", "returned_elevation_m", "center_error_m", "valid_time_utc",
    "valid_time_local", "precipitation_mm", "temperature_2m_c",
)
DISTRICT_FIELDS = PROVENANCE_FIELDS + (
    "district_code", "district_name", "valid_time_utc", "valid_time_local",
    "precipitation_mir_mm", "precipitation_voronoi_mm", "precipitation_mean_mm",
    "precipitation_median_mm", "precipitation_max_mm", "precipitation_min_mm",
    "temperature_mir_c", "mir_coverage_pct", "voronoi_coverage_pct",
    "mir_missing_weight", "voronoi_missing_weight", "mir_temperature_coverage_pct",
    "mir_temperature_missing_weight", "mir_available_nodes", "mir_required_nodes",
    "voronoi_available_nodes", "voronoi_required_nodes", "mir_temperature_available_nodes",
    "quality_status",
)


@dataclass(frozen=True)
class NodeSeries:
    node: geo.GridNode
    batch: int
    latitude: float
    longitude: float
    elevation: float | None
    center_error_m: float
    times: tuple[datetime, ...]
    values: dict
    initialization_utc: str | None

    @property
    def matched(self):
        return self.center_error_m <= MAX_CENTER_ERROR_M


def utc_now():
    return datetime.now(timezone.utc)


def utc_text(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parameters(nodes, *, forecast_hours=HOURS):
    if not 1 <= len(nodes) <= BATCH_SIZE:
        raise ValueError("A batch must contain 1 to 10 locations")
    return {
        "latitude": ",".join(f"{n.latitude:.8f}" for n in nodes),
        "longitude": ",".join(f"{n.longitude:.8f}" for n in nodes),
        "models": geo.MODEL,
        "cell_selection": CELL_SELECTION,
        "elevation": ",".join([ELEVATION] * len(nodes)),
        "hourly": ",".join(UNITS),
        "forecast_hours": forecast_hours,
        "timezone": TIMEZONE,
        "timeformat": "iso8601",
        "temperature_unit": "celsius",
        "precipitation_unit": "mm",
    }


def write_json(path, data):
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, indent=2, ensure_ascii=False, allow_nan=False)
        file.write("\n")


def write_csv(path, columns, rows):
    with path.open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def retry_delay(value, now):
    if value is None:
        return None
    try:
        seconds = float(value)
        return max(0, seconds) if math.isfinite(seconds) else None
    except ValueError:
        try:
            return max(0, (parsedate_to_datetime(value) - now).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return None


def fetch_batch(session, nodes, batch, out, *, forecast_hours=HOURS, clock=utc_now, sleep=time.sleep):
    """Persist every HTTP body before validation. Retry only transient failures."""
    params = parameters(nodes, forecast_hours=forecast_hours)
    entry = {
        "batch": batch, "endpoint": ENDPOINT, "parameters": params,
        "node_ids": [n.node_id for n in nodes], "attempts": [],
        "nodes": [], "status": "http_failed",
    }
    for attempt in range(1, MAX_RETRIES + 2):
        sent = clock()
        body, status, delay, error = None, None, None, None
        try:
            response = session.get(ENDPOINT, params=params, timeout=(10, 30), allow_redirects=False)
            received = clock()
            status, body = response.status_code, response.content
            delay = retry_delay(response.headers.get("Retry-After"), received)
            transient = status == 429 or 500 <= status <= 599
        except (requests.ConnectionError, requests.Timeout) as exc:
            received = clock()
            transient, error = True, type(exc).__name__
        except requests.RequestException as exc:
            received = clock()
            transient, error = False, type(exc).__name__
        raw_path = None
        if body is not None:
            suffix = "" if attempt == 1 else f"_attempt_{attempt:02d}"
            raw_path = f"raw/batch_{batch:03d}{suffix}.json"
            with (out / raw_path).open("xb") as file:
                file.write(body)
        entry["attempts"].append({
            "attempt": attempt, "requested_at_utc": utc_text(sent),
            "responded_at_utc": utc_text(received) if status is not None else None,
            "finished_at_utc": utc_text(received), "http_status": status, "error": error,
            "raw_file": raw_path, "raw_sha256": sha256(body).hexdigest() if body is not None else None,
            "retry_after_seconds": delay,
        })
        if status == 200:
            entry["status"] = "http_ok"
            return body, entry, False
        if not transient or attempt > MAX_RETRIES or (delay is not None and delay > MAX_RETRY_WAIT_S):
            return None, entry, status == 429 or (transient and delay is not None and delay > MAX_RETRY_WAIT_S)
        sleep(max(2 ** (attempt - 1), delay or 0))
    raise AssertionError("Retry loop did not terminate")


def number(value, field, *, nullable=False):
    if value is None and nullable:
        return None
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite number" + (" or null" if nullable else ""))
    return float(value)


def parse_axis(raw_times, *, forecast_hours=HOURS):
    if not isinstance(raw_times, list) or len(raw_times) != forecast_hours:
        raise ValueError(f"Expected {forecast_hours} hourly timestamps")
    axis = []
    for value in raw_times:
        if not isinstance(value, str) or "T" not in value:
            raise ValueError("Expected an ISO 8601 hourly timestamp")
        stamp = datetime.fromisoformat(value)
        if stamp.minute or stamp.second or stamp.microsecond:
            raise ValueError("Timestamp not on an hourly boundary")
        if stamp.tzinfo is not None and stamp.utcoffset() != JAKARTA.utcoffset(None):
            raise ValueError("Unexpected timestamp offset")
        axis.append((stamp if stamp.tzinfo else stamp.replace(tzinfo=JAKARTA)).astimezone(timezone.utc))
    if any(b - a != timedelta(hours=1) for a, b in zip(axis, axis[1:])):
        raise ValueError("Hourly timestamps must be unique and consecutive")
    return tuple(axis)


def explicit_initialization(payload):
    """Only accept a specifically named, timezone-bearing initialization timestamp."""
    keys = ("model_initialization_utc", "model_initialization_time", "model_initialisation_time")
    values = set()
    for key in keys:
        if payload.get(key) is not None:
            value = payload[key]
            if not isinstance(value, str) or "T" not in value:
                raise ValueError(f"Invalid explicit {key}")
            stamp = datetime.fromisoformat(value)
            if stamp.tzinfo is None:
                if key != "model_initialization_utc":
                    raise ValueError(f"Ambiguous explicit {key} (no UTC offset)")
                stamp = stamp.replace(tzinfo=timezone.utc)
            values.add(utc_text(stamp))
    if len(values) > 1:
        raise ValueError("Contradictory initialization fields")
    return next(iter(values), None)


def parse_location(payload, node, batch, *, forecast_hours=HOURS):
    if not isinstance(payload, dict) or payload.get("error"):
        raise ValueError("Location payload is not a successful object")
    if any(payload.get(k) not in (None, geo.MODEL) for k in ("model", "model_id")):
        raise ValueError("Returned model differs from the locked model")
    lat = number(payload.get("latitude"), "latitude")
    lon = number(payload.get("longitude"), "longitude")
    if abs(lat) > 90 or abs(lon) > 180:
        raise ValueError("Returned coordinates are outside geographic bounds")
    elevation = number(payload["elevation"], "elevation", nullable=True)
    _, _, distance = GEOD.inv(node.longitude, node.latitude, lon, lat)
    if payload.get("timezone") != TIMEZONE or payload.get("utc_offset_seconds") != 25200:
        raise ValueError("Expected Asia/Jakarta UTC+07:00")
    units = payload["hourly_units"]
    hourly = payload["hourly"]
    times = parse_axis(hourly["time"], forecast_hours=forecast_hours)
    values = {}
    for key, unit in UNITS.items():
        if units.get(key) != unit:
            raise ValueError(f"Unexpected {key} unit; expected {unit}")
        if not isinstance(hourly[key], list) or len(hourly[key]) != forecast_hours:
            raise ValueError(f"Expected {forecast_hours} values for {key}")
        values[key] = tuple(number(v, key, nullable=True) for v in hourly[key])
    if any(v is not None and v < 0 for v in values["precipitation"]):
        raise ValueError("Negative precipitation")
    return NodeSeries(node, batch, lat, lon, elevation, distance, times, values,
                      explicit_initialization(payload))


def parse_batch(body, nodes, batch, *, forecast_hours=HOURS):
    if body is None:
        return [], [{"node_id": n.node_id, "status": "http_failed"} for n in nodes]
    try:
        payload = json.loads(body)
        if isinstance(payload, dict) and len(nodes) == 1:
            payload = [payload]
        if not isinstance(payload, list) or len(payload) != len(nodes):
            raise ValueError(f"Expected {len(nodes)} location results")
    except (ValueError, UnicodeError) as exc:
        return [], [{"node_id": n.node_id, "status": "invalid_batch", "error": str(exc)} for n in nodes]
    series, audit = [], []
    for index, (node, value) in enumerate(zip(nodes, payload)):
        item = {"node_id": node.node_id}
        try:
            if not isinstance(value, dict):
                raise ValueError("Invalid location object")
            if "location_id" in value and value["location_id"] != index:
                raise ValueError("Unexpected location_id; not reordering by returned center")
            record = parse_location(value, node, batch, forecast_hours=forecast_hours)
            series.append(record)
            item.update(status="valid" if record.matched else "center_mismatch",
                        returned_latitude=record.latitude, returned_longitude=record.longitude,
                        returned_elevation_m=record.elevation, center_error_m=record.center_error_m,
                        explicit_initialization_utc=record.initialization_utc)
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
            item.update(status="invalid_location", error=str(exc))
        audit.append(item)
    return series, audit


def provenance(snapshot_id, initialization=None):
    return dict(snapshot_id=snapshot_id, model=geo.MODEL, model_initialization_utc=initialization,
                grid_version=geo.GRID, cell_selection=CELL_SELECTION, elevation_configuration=ELEVATION)


def deduplicate(series, snapshot_id):
    """Check actual center/time groups and deduplicate each variable independently."""
    centers, seen, conflicts = defaultdict(list), {}, set()
    center_groups = Counter()
    identity_duplicates = Counter()
    returned_centers = defaultdict(set)
    for record in series:
        center = (record.latitude, record.longitude)
        node = record.node.node_id
        returned_centers[center].add(node)
        for i, stamp in enumerate(record.times):
            center_groups[(*center, stamp)] += 1
            for var in UNITS:
                value = record.values[var][i]
                centers[(*center, stamp, var)].append((node, value))
                if not record.matched:
                    continue
                key = (geo.MODEL, geo.GRID, node, var, stamp, snapshot_id, CELL_SELECTION, ELEVATION)
                if key in seen:
                    identity_duplicates[var] += 1
                    if seen[key] != value:
                        conflicts.add((node, stamp, var))
                else:
                    seen[key] = value
    center_conflicts = Counter()
    examples = []
    for (lat, lon, stamp, var), group in centers.items():
        if len({value for _, value in group}) > 1:
            center_conflicts[var] += 1
            conflicts.update((node, stamp, var) for node, _ in group)
            if len(examples) < 20:
                examples.append({"latitude": lat, "longitude": lon, "valid_time_utc": utc_text(stamp),
                                 "variable": var, "node_values": group})
    observations = {
        (k[2], k[4], k[3]): val for k, val in seen.items() if (k[2], k[4], k[3]) not in conflicts
    }
    checks = {
        "duplicate_center_time_groups": sum(v > 1 for v in center_groups.values()),
        "centers_returned_for_multiple_node_ids": sum(len(v) > 1 for v in returned_centers.values()),
        "duplicate_identity_by_variable": dict.fromkeys(UNITS, 0) | dict(identity_duplicates),
        "contradictory_center_time_by_variable": dict.fromkeys(UNITS, 0) | dict(center_conflicts),
        "quarantined_variable_records": Counter(var for _, _, var in conflicts),
        "center_conflict_examples": examples,
    }
    return observations, checks


def grid_rows(series, observations, base):
    rows = []
    emitted = set()
    for record in series:
        if not record.matched:
            continue
        for stamp in record.times:
            node = record.node
            if (node.node_id, stamp) in emitted:
                continue
            emitted.add((node.node_id, stamp))
            rows.append(base | dict(node_id=node.node_id, batch=record.batch,
                                    requested_latitude=node.latitude, requested_longitude=node.longitude,
                                    returned_latitude=record.latitude, returned_longitude=record.longitude,
                                    returned_elevation_m=record.elevation, center_error_m=record.center_error_m,
                                    valid_time_utc=utc_text(stamp),
                                    valid_time_local=stamp.astimezone(JAKARTA).isoformat(),
                                    precipitation_mm=observations.get((node.node_id, stamp, "precipitation")),
                                    temperature_2m_c=observations.get((node.node_id, stamp, "temperature_2m"))))
    return rows


def support_stats(links, obs, stamp, variable):
    pairs = [(obs.get((link.node_id, stamp, variable)), link.coverage_weight) for link in links]
    valid = [(v, w) for v, w in pairs if v is not None]
    # Use relationship counts, not a weight tolerance, to decide completeness.
    fraction = math.fsum(w for _, w in valid) / math.fsum(w for _, w in pairs)
    weighted = math.fsum(v * w for v, w in valid) / math.fsum(w for _, w in valid) \
        if len(valid) == len(pairs) else None
    return [v for v, _ in valid], fraction, weighted


def aggregate(crosswalk, axis, observations, base, *, blocked=False):
    by_district = defaultdict(list)
    for link in (*crosswalk.mir, *crosswalk.voronoi):
        by_district[link.method, link.district_code].append(link)
    if blocked:
        observations = {}
    rows = []
    for code, name in crosswalk.districts.items():
        a, b = (by_district[method, code] for method in geo.METHODS)
        for stamp in axis:
            rain, cover, weighted = support_stats(a, observations, stamp, "precipitation")
            alt, alt_cover, alt_weighted = support_stats(b, observations, stamp, "precipitation")
            temps, temp_cover, temp_weighted = support_stats(a, observations, stamp, "temperature_2m")
            complete_mir = len(rain) == len(a)
            complete = complete_mir and len(alt) == len(b) and len(temps) == len(a)
            rows.append(base | dict(
                district_code=code, district_name=name, valid_time_utc=utc_text(stamp),
                valid_time_local=stamp.astimezone(JAKARTA).isoformat(),
                precipitation_mir_mm=weighted, precipitation_voronoi_mm=alt_weighted,
                precipitation_mean_mm=fmean(rain) if complete_mir else None,
                precipitation_median_mm=median(rain) if complete_mir else None,
                precipitation_max_mm=max(rain) if complete_mir else None,
                precipitation_min_mm=min(rain) if complete_mir else None,
                temperature_mir_c=temp_weighted, mir_coverage_pct=100 * cover,
                voronoi_coverage_pct=100 * alt_cover, mir_missing_weight=1 - cover,
                voronoi_missing_weight=1 - alt_cover, mir_temperature_coverage_pct=100 * temp_cover,
                mir_temperature_missing_weight=1 - temp_cover, mir_available_nodes=len(rain),
                mir_required_nodes=len(a), voronoi_available_nodes=len(alt), voronoi_required_nodes=len(b),
                mir_temperature_available_nodes=len(temps),
                quality_status="snapshot_inconsistent" if blocked else "complete" if complete else "incomplete",
            ))
    return rows


def assess(crosswalk, series, batch_log, snapshot_id, *, forecast_hours=HOURS):
    # Never merge values from differing valid-time axes into a district series.
    axis = next((r.times for r in series if r.matched), series[0].times if series else ())
    inconsistent_axes = bool(axis and any(r.times != axis for r in series))
    explicit_runs = {r.initialization_utc for r in series if r.initialization_utc is not None}
    inconsistent_runs = len(explicit_runs) > 1
    initialization = next(iter(explicit_runs)) if len(explicit_runs) == 1 and all(
        r.initialization_utc is not None for r in series) else None
    base = provenance(snapshot_id, initialization)
    obs, duplicate_checks = deduplicate(series, snapshot_id)
    grid = grid_rows(series, obs, base)
    districts = aggregate(crosswalk, axis, obs, base, blocked=inconsistent_axes or inconsistent_runs)
    classes = defaultdict(list)
    for row in districts:
        classes[row["district_code"]].append(row)
    coverage = {}
    for code in crosswalk.districts:
        records = classes[code]
        coverage[code] = {
            "complete_hours": sum(r["quality_status"] == "complete" for r in records),
            "minimum_mir_coverage_pct": min((r["mir_coverage_pct"] for r in records), default=None),
            "minimum_voronoi_coverage_pct": min((r["voronoi_coverage_pct"] for r in records), default=None),
            "minimum_temperature_coverage_pct": min((r["mir_temperature_coverage_pct"] for r in records),
                                                    default=None),
        }
    complete = sum(r["complete_hours"] == forecast_hours for r in coverage.values())
    statuses = Counter(item["status"] for batch in batch_log for item in batch["nodes"])
    successful_node_ids = {r.node.node_id for r in series if r.matched}
    requested_node_ids = {node for batch in batch_log if batch["attempts"] for node in batch["node_ids"]}
    nulls = {var: sum(v is None for r in series if r.matched for v in r.values[var]) for var in UNITS}
    expected_grid_rows = len(crosswalk.nodes) * forecast_hours
    expected_district_rows = len(crosswalk.districts) * forecast_hours
    http_ok = sum(b["status"] == "http_ok" for b in batch_log)
    problems = []
    if http_ok != len(batch_log) or statuses["valid"] != len(crosswalk.nodes):
        problems.append("HTTP or node validation incomplete")
    if inconsistent_axes or inconsistent_runs or not axis:
        problems.append("Unable to establish a consistent valid-time axis and run metadata")
    if (len(grid) != expected_grid_rows or len(districts) != expected_district_rows
            or len(successful_node_ids) != len(crosswalk.nodes) or complete != len(crosswalk.districts)):
        problems.append("Snapshot coverage is incomplete")
    if any(nulls.values()):
        problems.append("Validated source series contain null weather values")
    if duplicate_checks["duplicate_center_time_groups"] or duplicate_checks["quarantined_variable_records"]:
        problems.append("Duplicate or conflicting center/time observations")
    quality = {
        "status": "GO" if not problems else "NO-GO", "problems": problems,
        "planned_batches": len(batch_log), "successful_http_batches": http_ok,
        "http_status_counts_all_attempts": Counter(
            str(a["http_status"]) for b in batch_log for a in b["attempts"]
        ),
        "fully_validated_batches": sum(
            all(n["status"] == "valid" for n in b["nodes"]) for b in batch_log
        ),
        "expected_nodes": len(crosswalk.nodes), "requested_unique_nodes": len(requested_node_ids),
        "successful_unique_nodes": len(successful_node_ids), "node_status_counts": statuses,
        "maximum_center_error_m": max((r.center_error_m for r in series), default=None),
        "maximum_accepted_center_error_m": max((r.center_error_m for r in series if r.matched), default=None),
        "accepted_center_error_limit_m": MAX_CENTER_ERROR_M, "validated_hourly_units": UNITS if grid else {},
        "valid_time_axes_identical": bool(axis) and not inconsistent_axes,
        "first_valid_time_utc": utc_text(axis[0]) if axis else None,
        "last_valid_time_utc": utc_text(axis[-1]) if axis else None,
        "conflicting_explicit_initializations": sorted(explicit_runs) if inconsistent_runs else [],
        "null_source_values_by_variable": nulls,
        "null_elevation_count": sum(r.elevation is None for r in series),
        "grid_hour_rows": len(grid), "expected_grid_hour_rows": expected_grid_rows,
        "district_hour_rows": len(districts), "expected_district_hour_rows": expected_district_rows,
        "complete_districts": complete, "incomplete_districts": len(crosswalk.districts) - complete,
        "district_coverage_pct": {
            k: dict(min=min(values), mean=fmean(values), max=max(values)) if values else None
            for k in ("mir_coverage_pct", "voronoi_coverage_pct", "mir_temperature_coverage_pct")
            for values in ([r[k] for r in districts],)
        },
        "coverage_by_district": coverage,
        "duplicates": duplicate_checks,
    }
    return grid, districts, quality, base


def markdown_report(metadata, quality):
    mir, alt = (metadata["crosswalk"][m] for m in geo.METHODS)
    return "\n".join([
        f"# ECMWF grid snapshot — {quality['status']}", "",
        f"- Snapshot ID: `{metadata['snapshot_id']}`.",
        f"- Retrieval UTC: {metadata['retrieval_started_at_utc']} → {metadata['retrieval_ended_at_utc']}.",
        f"- Model initialization UTC: {metadata['model_initialization_utc'] or 'UNKNOWN'}.",
        f"- Locked model/grid: `{geo.MODEL}` / `{geo.GRID}`. MIR links: {mir['links']}; "
        f"Voronoi links: {alt['links']}.",
        f"- Batches: {quality['successful_http_batches']}/{quality['planned_batches']} HTTP 200; "
        f"{quality['fully_validated_batches']} fully validated.",
        f"- Matched nodes: {quality['successful_unique_nodes']}/{quality['expected_nodes']}. "
        f"Maximum center error: {quality['maximum_center_error_m']} m.",
        f"- Hourly rows: {quality['grid_hour_rows']} grid; {quality['district_hour_rows']} district.",
        f"- Districts: {quality['complete_districts']} complete; {quality['incomplete_districts']} incomplete.",
        f"- Identical valid-time axes: {quality['valid_time_axes_identical']}.",
        f"- Source null values: {quality['null_source_values_by_variable']}.",
        f"- Duplicate center/time groups: {quality['duplicates']['duplicate_center_time_groups']}.",
        "- Exact response-body files and per-attempt HTTP status are indexed in `batch_manifest.json`.",
        "", "## Quality issues", "",
        *(["- " + problem for problem in quality["problems"]] or ["- None detected."]),
        "", "## Scientific limits", "",
        "District values are model-derived estimates. MIR defines remapping boxes, not the API's exact "
        "selection boundaries or uniform rainfall inside a box. Shared nodes are not independent district "
        "forecasts. Incomplete estimates remain null. A single snapshot does not establish forecast skill "
        "or operational readiness; CHIRPS is not gauge truth, and precipitation is not flood probability.", "",
    ])


def acquire(root, crosswalk, input_hash, session, *, forecast_hours=HOURS, clock=utc_now, sleep=time.sleep):
    geometry = geo.validate_geometry(crosswalk)
    if sha256((root / geo.BOUNDARY).read_bytes()).hexdigest() != input_hash:
        raise ValueError("Boundary hash changed before acquisition")
    nodes = sorted(crosswalk.nodes, key=lambda n: (n.gaussian_row, n.longitude_index))
    groups = [nodes[i:i+BATCH_SIZE] for i in range(0, len(nodes), BATCH_SIZE)]
    snapshot_id = f"snapshot_{clock():%Y%m%dT%H%M%S%fZ}_{uuid4().hex[:12]}"
    out = root / OUTPUT / snapshot_id
    out.mkdir(parents=True, exist_ok=False)
    (out / "raw").mkdir()
    (out / "metadata").mkdir()
    for filename, kind, rows in (
        ("grid_nodes", geo.GridNode, nodes),
        ("crosswalk_mir", geo.Relationship, crosswalk.mir),
        ("crosswalk_voronoi", geo.Relationship, crosswalk.voronoi),
    ):
        write_csv(out / f"{filename}.csv", [f.name for f in fields(kind)], map(asdict, rows))
    write_json(out / "metadata/input_hashes.json", {
        geo.BOUNDARY.as_posix(): {"algorithm": "SHA-256", "digest": input_hash},
    })
    write_json(out / "metadata/request_manifest.json", [
        {"batch": i, "endpoint": ENDPOINT, "parameters": parameters(group, forecast_hours=forecast_hours),
         "node_ids": [node.node_id for node in group]}
        for i, group in enumerate(groups, 1)
    ])
    series, batch_log = [], []
    pause_remaining = False
    started = clock()
    for batch, group in enumerate(groups, 1):
        if pause_remaining:
            entry = {"batch": batch, "endpoint": ENDPOINT, "parameters": parameters(group, forecast_hours=forecast_hours),
                     "node_ids": [n.node_id for n in group], "attempts": [],
                     "nodes": [{"node_id": n.node_id, "status": "not_requested"} for n in group],
                     "status": "deferred_after_rate_limit_or_retry_after"}
        else:
            body, entry, pause_remaining = fetch_batch(
                session, group, batch, out, forecast_hours=forecast_hours, clock=clock, sleep=sleep,
            )
            parsed, entry["nodes"] = parse_batch(body, group, batch, forecast_hours=forecast_hours)
            series.extend(parsed)
        batch_log.append(entry)
        if batch < len(groups) and not pause_remaining:
            sleep(0.3)
    ended = clock()
    write_json(out / "batch_manifest.json", batch_log)
    grid, districts, quality, base = assess(crosswalk, series, batch_log, snapshot_id, forecast_hours=forecast_hours)
    metadata = base | {
        "pipeline_version": 3, "endpoint": ENDPOINT, "timezone": TIMEZONE,
        "forecast_hours": forecast_hours, "hourly_units": UNITS, "max_batch_size": BATCH_SIZE,
        "retrieval_started_at_utc": utc_text(started), "retrieval_ended_at_utc": utc_text(ended),
        "model_initialization_status": "explicit" if base["model_initialization_utc"] else "UNKNOWN",
        "boundary_source_version": geo.BOUNDARY_VERSION, "boundary_path": geo.BOUNDARY.as_posix(),
        "mir_source_revision": geo.MIR_VERSION, "metric_crs": geo.METRIC_CRS,
        "crosswalk": geometry,
    }
    write_csv(out / "grid_hourly.csv", GRID_FIELDS, grid)
    write_csv(out / "district_hourly.csv", DISTRICT_FIELDS, districts)
    write_json(out / "metadata/snapshot_metadata.json", metadata)
    write_json(out / "quality_report.json", quality)
    with (out / "quality_report.md").open("x", encoding="utf-8") as file:
        file.write(markdown_report(metadata, quality))
    return out, quality


def prepare_geometry(root):
    boundary = root / geo.BOUNDARY
    digest = sha256(boundary.read_bytes()).hexdigest()
    crosswalk = geo.build_crosswalk(geo.load_boundaries(boundary))
    return crosswalk, digest


def acquire_live(root, crosswalk, input_hash, *, forecast_hours=BUFFERED_HOURS):
    with collector_lock(root / OUTPUT, source="ECMWF"), requests.Session() as session:
        return acquire(root, crosswalk, input_hash, session, forecast_hours=forecast_hours)


def main(root, argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Acquire one snapshot after the geometry gate")
    parser.add_argument("--forecast-hours", type=int, choices=(HOURS, BUFFERED_HOURS), default=HOURS,
                        help="Use 74 timestamps to allow two boundary hours in a 72-hour rainfall window")
    parser.add_argument("--archive", action="store_true", help="Archive the validated live snapshot for Monitoring")
    args = parser.parse_args(argv)
    if args.archive and not args.live:
        parser.error("--archive requires --live")
    try:
        crosswalk, digest = prepare_geometry(root)
        print(json.dumps(geo.validate_geometry(crosswalk), indent=2))
        if not args.live:
            print("Geometry validated; no HTTP and no files written.")
            return 0
        out, quality = acquire_live(root, crosswalk, digest, forecast_hours=args.forecast_hours)
    except (ValueError, OSError) as exc:
        print(f"NO-GO: {exc}", file=sys.stderr)
        return 2
    print(f"{quality['status']}: {out}")
    if quality["status"] != "GO":
        return 1
    if args.archive:
        from .ecmwf_forecast_archive import import_v3

        try:
            archive, report = import_v3(root, out.name)
        except (ValueError, OSError, KeyError) as exc:
            print(f"Archive failed for {out.name}: {exc}", file=sys.stderr)
            return 2
        hours = report["fully_future_precipitation_periods"]
        print(f"Archived {archive.name}: {hours} complete future precipitation periods")
        if report["issues"] or hours < HOURS:
            print("The snapshot does not meet the 72-hour Monitoring criteria.", file=sys.stderr)
            return 1
    return 0
