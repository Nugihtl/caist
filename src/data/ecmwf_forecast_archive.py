"""Immutable ECMWF retrieval entries and raw-to-table verification for CAIST V4."""

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
from uuid import uuid4

import requests

from . import ecmwf_grid_acquisition as v3
from . import ecmwf_grid_crosswalk as geo


ARCHIVE = Path("data/CAIST_ECMWF_ARCHIVE")
BASELINE_ID = "snapshot_20261203T011720495663Z_60ad9488096f"
SINGLE_RUNS = "https://single-runs-api.open-meteo.com/v1/forecast"
KINDS = {"live": "snapshots", "single_run": "historical_runs", "probe": "probes"}
HOUR = timedelta(hours=1)
SCHEMA = 1
FIELDS = (
    "snapshot_id", "model", "model_grid_version", "model_initialization_utc",
    "retrieval_started_at_utc", "retrieval_completed_at_utc", "valid_time_utc",
    "interval_start_utc", "forecast_hour_index", "fully_future_hour_index", "model_lead_hours",
    "node_id", "district_code", "aggregation_method", "variable", "value", "unit",
    "coverage_fraction", "cell_selection", "elevation_configuration", "source_endpoint",
    "raw_response_hash", "source_response_hashes",
)


def digest(body):
    return sha256(body).hexdigest()


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False, sort_keys=True) + "\n").encode()


def csv_bytes(columns, rows):
    text = io.StringIO(newline="")
    writer = csv.DictWriter(text, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return text.getvalue().encode()


def read_csv(body):
    return list(csv.DictReader(io.StringIO(body.decode(), newline="")))


def stamp(value):
    value = datetime.fromisoformat(value)
    if value.tzinfo is None:
        raise ValueError("Timestamp has no UTC offset")
    return value.astimezone(timezone.utc)


def floor_hour(value):
    return value.replace(minute=0, second=0, microsecond=0)


def horizon(valid, completed, initialization, variable, kind):
    """Return clock index, strict future index, model lead and interval start."""
    anchor = initialization if kind == "single_run" else floor_hour(completed)
    index = int((valid - anchor) / HOUR)
    start = valid - HOUR if variable == "precipitation" else None
    future = None
    if kind != "single_run":
        if start is not None:
            ceil_completed = floor_hour(completed) + (HOUR if completed != floor_hour(completed) else timedelta())
            if start >= completed:
                future = int((valid - ceil_completed) / HOUR)
        elif valid > completed:
            future = int((valid - floor_hour(completed)) / HOUR)
    lead = (valid - initialization) / HOUR if initialization is not None else None
    return index, future, lead, v3.utc_text(start) if start is not None else None


def new_id(prefix, now=None):
    return f"{prefix}_{(now or v3.utc_now()):%Y%m%dT%H%M%S%fZ}_{uuid4().hex[:12]}"


def safe_name(name):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
        raise ValueError(f"Unsafe archive ID: {name!r}")
    return name


def relative_path(value):
    if not re.fullmatch(r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.[a-z]+", value):
        raise ValueError(f"Unsafe archive file path: {value!r}")
    return Path(value)


def write_new(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as file:
        file.write(body)
        file.flush()
        os.fsync(file.fileno())


@contextmanager
def atomic_directory(parent, name):
    """Stage on the same filesystem; publish with a single directory rename."""
    name = safe_name(name)
    parent.mkdir(parents=True, exist_ok=True)
    target = parent / name
    lock = parent / f".{name}.lock"
    with lock.open("xb"):
        pass
    try:
        if target.exists() or target.is_symlink():
            raise FileExistsError(f"Archive entry already exists: {target}")
        # Inherit the archive directory's Windows permissions so scheduled and desktop readers can share it.
        stage = parent.resolve() / f".{name}.staging-{uuid4().hex}"
        stage.mkdir()
        try:
            yield stage
            if target.exists() or target.is_symlink():
                raise FileExistsError(f"Archive entry already exists: {target}")
            os.rename(stage, target)
        finally:
            if stage.is_dir() and stage.resolve().parent == parent.resolve():
                shutil.rmtree(stage)
    finally:
        lock.unlink()


def publish(parent, name, files):
    if "file_hashes.json" in files:
        raise ValueError("file_hashes.json is reserved")
    with atomic_directory(parent, name) as stage:
        for key, body in sorted(files.items()):
            write_new(stage / relative_path(key), body)
        write_new(stage / "file_hashes.json", json_bytes({key: digest(body) for key, body in files.items()}))
    return parent / name


def verified_files(path):
    manifest = json.loads((path / "file_hashes.json").read_bytes())
    actual = {p.relative_to(path).as_posix() for p in path.rglob("*") if p.is_file()}
    if actual != set(manifest) | {"file_hashes.json"} or any(p.is_symlink() for p in path.rglob("*")):
        raise ValueError(f"{path.name}: manifest file inventory differs")
    files = {}
    for name, expected in manifest.items():
        body = (path / relative_path(name)).read_bytes()
        if digest(body) != expected:
            raise ValueError(f"{path.name}: SHA-256 mismatch for {name}")
        files[name] = body
    return files


def read_axis(raw, offset):
    if not isinstance(raw, list) or not raw:
        raise ValueError("Missing valid-time axis")
    times = []
    expected = timezone(timedelta(seconds=offset))
    for value in raw:
        if not isinstance(value, str) or "T" not in value:
            raise ValueError("Expected ISO hourly timestamp")
        t = datetime.fromisoformat(value)
        if t.tzinfo is not None and t.utcoffset() != expected.utcoffset(None):
            raise ValueError("Timestamp offset contradicts the requested timezone")
        t = t.replace(tzinfo=expected).astimezone(timezone.utc)
        if t != floor_hour(t):
            raise ValueError("Timestamp not on hourly boundary")
        times.append(t)
    if any(b - a != HOUR for a, b in zip(times, times[1:])):
        raise ValueError("Valid-time sequence has duplicates, gaps or reversed hours")
    return tuple(times)


def parse_response(body, node_ids, params, coordinates):
    values = json.loads(body)
    if isinstance(values, dict) and len(node_ids) == 1:
        values = [values]
    if not isinstance(values, list) or len(values) != len(node_ids):
        raise ValueError("Returned location count differs")
    offset = 0 if params["timezone"] == "GMT" else 25200
    for i, (node, payload) in enumerate(zip(node_ids, values)):
        if (payload.get("error") or payload.get("location_id", i) != i
                or any(payload.get(k) not in (None, geo.MODEL) for k in ("model", "model_id"))):
            raise ValueError("Invalid location identity or unexpected model")
        lat, lon = (v3.number(payload.get(k), k) for k in ("latitude", "longitude"))
        expected_lat, expected_lon = coordinates[node]
        if abs(lat) > 90 or abs(lon) > 180 or v3.GEOD.inv(expected_lon, expected_lat, lon, lat)[2] > 5:
            raise ValueError(f"Returned center does not match {node}")
        if payload["utc_offset_seconds"] != offset or payload["timezone"] not in (
                ("GMT", "UTC") if offset == 0 else (v3.TIMEZONE,)):
            raise ValueError("Unexpected response timezone")
        axis = read_axis(payload["hourly"]["time"], offset)
        data = {}
        for variable in params["hourly"].split(","):
            if payload["hourly_units"].get(variable) != v3.UNITS[variable]:
                raise ValueError(f"Unexpected {variable} unit")
            seq = payload["hourly"][variable]
            if not isinstance(seq, list) or len(seq) != len(axis):
                raise ValueError(f"{variable} does not share its location's valid-time axis")
            data[variable] = tuple(v3.number(x, variable, nullable=True) for x in seq)
            if variable == "precipitation" and any(x is not None and x < 0 for x in data[variable]):
                raise ValueError("Negative precipitation")
        yield node, axis, data, v3.explicit_initialization(payload)


def validate_request(batch, meta, coordinates):
    params = batch["parameters"]
    ids = batch["node_ids"]
    historical = meta["kind"] == "single_run"
    if (batch["endpoint"] != meta["source_endpoint"] or len(ids) != len(set(ids))
            or not 1 <= len(ids) <= v3.BATCH_SIZE or set(ids) - coordinates.keys()
            or params["models"] != geo.MODEL or params["cell_selection"] != "nearest"
            or params["elevation"] != ",".join(["nan"] * len(ids))
            or params["timezone"] != ("GMT" if historical else v3.TIMEZONE)
            or params["hourly"].split(",") != meta["variables"] or params["timeformat"] != "iso8601"
            or params["temperature_unit"] != "celsius" or params["precipitation_unit"] != "mm"):
        raise ValueError("Request is not model-locked or has unexpected dimensions")
    lats = [float(v) for v in params["latitude"].split(",")]
    lons = [float(v) for v in params["longitude"].split(",")]
    if len(lats) != len(ids) or len(lons) != len(ids):
        raise ValueError("Request coordinate length differs")
    for node, a, b in zip(ids, lats, lons):
        if any(not math.isfinite(v) or abs(v - e) > 1e-6 for v, e in zip((a, b), coordinates[node])):
            raise ValueError("Requested coordinates do not match frozen grid")
    if historical:
        if params.get("run") != meta["run_parameter"] or "forecast_hours" in params:
            raise ValueError("Single Runs request differs from declared initialization")
    elif ("run" in params or params.get("forecast_hours") != meta["expected_timestamps"]):
        raise ValueError("Live request range differs from declared range")


def response_body(batch, files, start, end):
    successful = None
    previous = start
    tracked = []
    for i, attempt in enumerate(batch["attempts"], 1):
        sent = stamp(attempt["requested_at_utc"])
        finished = stamp(attempt["finished_at_utc"])
        received = attempt["responded_at_utc"]
        if not previous <= sent <= finished <= end or attempt["attempt"] != i or successful is not None:
            raise ValueError("Invalid attempt retrieval ordering")
        previous = finished
        if received is not None and not sent <= stamp(received) <= finished:
            raise ValueError("Invalid HTTP response time")
        name, h = attempt["raw_file"], attempt["raw_sha256"]
        status = attempt["http_status"]
        if name is not None:
            if not name.startswith("raw/") or not received or status is None:
                raise ValueError("Response file is missing HTTP provenance")
            body = files[relative_path(name).as_posix()]
            if digest(body) != h:
                raise ValueError("Raw response SHA-256 mismatch")
            tracked.append(name)
            if status == 200:
                successful = (body, h)
        elif received is not None or status is not None or h is not None:
            raise ValueError("HTTP response missing its raw body")
    return successful, tracked, previous


def _crosswalk(files, coordinates, districts):
    result = defaultdict(list)
    for method in ("mir", "voronoi"):
        seen = set()
        sums = defaultdict(float)
        for row in read_csv(files[f"crosswalk_{method}.csv"]):
            node, district = row["node_id"], row["district_code"]
            weight = float(row["coverage_weight"])
            if (node not in coordinates or district not in districts or (node, district) in seen
                    or row["method"] != method or not math.isfinite(weight) or weight <= 0):
                raise ValueError(f"Invalid {method} crosswalk relationship")
            seen.add((node, district))
            result[district, method].append((node, weight))
            sums[district] += weight
        if set(sums) != set(districts) or any(abs(v - 1) > geo.WEIGHT_TOLERANCE for v in sums.values()):
            raise ValueError(f"Incomplete {method} crosswalk weights")
    return result


def derive(meta, batches, files):
    """Build nullable, long-format tables entirely from immutable input bytes."""
    kind = meta["kind"]
    endpoint = SINGLE_RUNS if kind == "single_run" else v3.ENDPOINT
    start, end = (stamp(meta[k]) for k in ("retrieval_started_at_utc", "retrieval_completed_at_utc"))
    declared = stamp(meta["model_initialization_utc"]) if meta["model_initialization_utc"] else None
    if (meta["schema_version"] != SCHEMA or kind not in KINDS or start > end
            or meta["source_endpoint"] != endpoint or meta["model"] != geo.MODEL
            or meta["model_grid_version"] != geo.GRID or meta["cell_selection"] != "nearest"
            or meta["elevation_configuration"] != "nan"
            or meta["variables"] not in (list(v3.UNITS), ["precipitation"])
            or not 1 <= meta["expected_timestamps"] <= 74
            or (declared is not None and declared > start)):
        raise ValueError("Invalid model, initialization, or retrieval metadata")
    if kind == "single_run" and (
        declared is None or declared.hour not in (0, 6, 12, 18) or declared != floor_hour(declared)
        or meta["run_parameter"] != declared.strftime("%Y-%m-%dT%H:%M")
    ):
        raise ValueError("Invalid UTC Single Runs initialization")
    node_rows = read_csv(files["grid_nodes.csv"])
    coordinates = {r["node_id"]: (float(r["latitude"]), float(r["longitude"])) for r in node_rows}
    districts = meta["districts"]
    if not coordinates or len(coordinates) != len(node_rows) or (kind == "probe" and districts):
        raise ValueError("Invalid grid inventory")
    support = _crosswalk(files, coordinates, districts)
    recorded, axes, sample_init, received_hashes = {}, [], [], {}
    issues, tracked_raw, requested = [], [], []
    previous = start
    for number, batch in enumerate(batches, 1):
        if batch["batch"] != number:
            raise ValueError("Batch numbers out of order")
        validate_request(batch, meta, coordinates)
        ids = batch["node_ids"]
        requested.extend(ids)
        successful, names, previous = response_body(batch, files, previous, end)
        tracked_raw.extend(names)
        if successful is None:
            issues.append(f"Batch {number}: no HTTP 200 response")
            continue
        body, h = successful
        # Materialize before committing any of a batch's results.
        try:
            parsed = list(parse_response(body, ids, batch["parameters"], coordinates))
            if kind == "single_run":
                if any(axis[0] != declared or len(axis) < meta["expected_timestamps"]
                       or (init is not None and stamp(init) != declared) for _, axis, _, init in parsed):
                    raise ValueError("Returned run axis or explicit initialization conflicts with requested run")
            elif any(len(axis) != meta["expected_timestamps"]
                     or not floor_hour(start) <= axis[0] <= floor_hour(end) for _, axis, _, _ in parsed):
                raise ValueError("Live axis does not match requested hours and retrieval clock")
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
            issues.append(f"Batch {number}: {exc}")
            continue
        for node, axis, data, init in parsed:
            axes.append(axis)
            sample_init.append(init)
            received_hashes[node] = h
            for variable, values in data.items():
                for t, value in zip(axis[:meta["expected_timestamps"]], values):
                    if (node, t, variable) in recorded:
                        raise ValueError("Duplicate grid-hour key")
                    recorded[node, t, variable] = value
    if (len(requested) != len(set(requested)) or set(requested) != set(coordinates)
            or len(tracked_raw) != len(set(tracked_raw))
            or set(tracked_raw) != {name for name in files if name.startswith("raw/")}):
        raise ValueError("Duplicate or missing request/raw file relationships")
    if axes and any(axis != axes[0] for axis in axes):
        issues.append("Returned valid-time axes are inconsistent; district estimates withheld")
        consistent = False
    else:
        consistent = bool(axes)
    if kind != "single_run":
        unique = {stamp(i) for i in sample_init if i is not None}
        if len(unique) > 1:
            issues.append("Conflicting explicit initialization; district estimates withheld")
            consistent = False
        jointly_explicit = next(iter(unique)) if len(unique) == 1 and all(sample_init) else None
        if jointly_explicit != declared:
            raise ValueError("Live model initialization is not supported by the raw responses")
    axis = axes[0][:meta["expected_timestamps"]] if axes else ()
    prefix = {key: meta[key] for key in (
        "snapshot_id", "model", "model_grid_version", "model_initialization_utc",
        "retrieval_started_at_utc", "retrieval_completed_at_utc", "cell_selection",
        "elevation_configuration", "source_endpoint",
    )}

    def common(t, variable):
        index, future, lead, interval = horizon(t, end, declared, variable, kind)
        return prefix | dict(valid_time_utc=v3.utc_text(t), forecast_hour_index=index,
                             fully_future_hour_index=future, model_lead_hours=lead,
                             interval_start_utc=interval, variable=variable, unit=v3.UNITS[variable])

    grid = []
    times_by_node = defaultdict(set)
    for node, t, _ in recorded:
        times_by_node[node].add(t)
    for node in coordinates:
        for t in sorted(times_by_node[node] if not consistent and times_by_node[node] else axis):
            for variable in meta["variables"]:
                h = received_hashes.get(node)
                value = recorded.get((node, t, variable))
                grid.append(common(t, variable) | dict(node_id=node, district_code=None,
                            aggregation_method="native", value=value, coverage_fraction=int(value is not None),
                            raw_response_hash=h, source_response_hashes=h))

    district_rows = []
    for code in sorted(districts):
        for method in ("mir", "voronoi"):
            pairs = support[code, method]
            response_hashes = sorted({received_hashes[n] for n, _ in pairs if n in received_hashes})
            lineage = digest(json_bytes(response_hashes)) if response_hashes else None
            total = math.fsum(w for _, w in pairs)
            for t in axis:
                for variable in meta["variables"]:
                    available = [(recorded[n, t, variable], w) for n, w in pairs
                                 if consistent and recorded.get((n, t, variable)) is not None]
                    weight = math.fsum(w for _, w in available)
                    value = (math.fsum(v * w for v, w in available) / weight
                             if len(available) == len(pairs) else None)
                    district_rows.append(common(t, variable) | dict(
                        node_id=None, district_code=code, aggregation_method=method, value=value,
                        coverage_fraction=weight / total, raw_response_hash=lineage,
                        source_response_hashes=";".join(response_hashes) or None,
                    ))
    quality = {
        "issues": issues, "time_axes_consistent": consistent, "requested_nodes": len(requested),
        "parsed_nodes": len(received_hashes), "grid_records": len(grid), "district_records": len(district_rows),
        "expected_grid_records": len(coordinates) * meta["expected_timestamps"] * len(meta["variables"]),
        "expected_district_records": len(districts) * 2 * meta["expected_timestamps"] * len(meta["variables"]),
        "valid_timestamps": len(axis), "first_valid_time_utc": v3.utc_text(axis[0]) if axis else None,
        "last_valid_time_utc": v3.utc_text(axis[-1]) if axis else None,
        "null_grid_values": dict(Counter(r["variable"] for r in grid if r["value"] is None)),
        "null_district_values": dict(Counter(r["variable"] for r in district_rows if r["value"] is None)),
        "fully_future_precipitation_periods": sum(
            horizon(t, end, declared, "precipitation", kind)[1] is not None for t in axis
        ),
        "snapshot_content_fingerprint": digest(json_bytes(sorted([
            (r["node_id"], r["valid_time_utc"], r["variable"], r["value"]) for r in grid
        ]))),
    }
    return grid, district_rows, quality


def archive_entry(root, meta, batches, input_files, *, reference=None):
    grid, districts, quality = derive(meta, batches, input_files)
    if reference is not None:
        reference(grid, districts)
    files = input_files | {
        "metadata.json": json_bytes(meta), "request_manifest.json": json_bytes(batches),
        "grid_hourly.csv": csv_bytes(FIELDS, grid), "district_hourly.csv": csv_bytes(FIELDS, districts),
        "quality.json": json_bytes(quality),
    }
    return publish(root / ARCHIVE / KINDS[meta["kind"]], meta["snapshot_id"], files), quality


def verify_entry(path):
    files = verified_files(path)
    meta = json.loads(files["metadata.json"])
    if meta["snapshot_id"] != path.name or KINDS[meta["kind"]] != path.parent.name:
        raise ValueError("Directory does not match snapshot identity")
    grid, districts, quality = derive(meta, json.loads(files["request_manifest.json"]), files)
    for name, content in (("grid_hourly.csv", csv_bytes(FIELDS, grid)),
                          ("district_hourly.csv", csv_bytes(FIELDS, districts)),
                          ("quality.json", json_bytes(quality))):
        if files[name] != content:
            raise ValueError(f"{path.name}: {name} is not reproducible from frozen inputs")
    return meta, districts, quality


def metadata(snapshot_id, kind, start, end, variables, count, districts, *, initialization=None, **extra):
    return dict(
        schema_version=SCHEMA, snapshot_id=snapshot_id, kind=kind, model=geo.MODEL, model_grid_version=geo.GRID,
        model_initialization_utc=initialization, retrieval_started_at_utc=v3.utc_text(start),
        retrieval_completed_at_utc=v3.utc_text(end), cell_selection="nearest", elevation_configuration="nan",
        source_endpoint=SINGLE_RUNS if kind == "single_run" else v3.ENDPOINT,
        variables=variables, expected_timestamps=count, districts=districts,
    ) | extra


def import_v3(root, snapshot_id):
    source = root / v3.OUTPUT / safe_name(snapshot_id)
    old = json.loads((source / "metadata/snapshot_metadata.json").read_bytes())
    batches = json.loads((source / "batch_manifest.json").read_bytes())
    if old["snapshot_id"] != snapshot_id or old["pipeline_version"] != 3 or old["endpoint"] != v3.ENDPOINT:
        raise ValueError("Not a compatible V3 snapshot")
    frozen = {name: (source / name).read_bytes() for name in (
        "grid_nodes.csv", "crosswalk_mir.csv", "crosswalk_voronoi.csv", "metadata/input_hashes.json",
    )}
    for batch in batches:
        for item in batch["attempts"]:
            if item["raw_file"]:
                name = item["raw_file"]
                frozen[name] = (source / relative_path(name)).read_bytes()
    grid_reference = (source / "grid_hourly.csv").read_bytes()
    district_reference = (source / "district_hourly.csv").read_bytes()
    frozen["v3_source_hashes.json"] = json_bytes({
        "grid_hourly.csv": digest(grid_reference), "district_hourly.csv": digest(district_reference),
        "metadata/snapshot_metadata.json": digest((source / "metadata/snapshot_metadata.json").read_bytes()),
        "batch_manifest.json": digest((source / "batch_manifest.json").read_bytes()),
    })
    districts = {r["district_code"]: r["district_name"] for r in read_csv(frozen["crosswalk_mir.csv"])}
    meta = metadata(snapshot_id, "live", stamp(old["retrieval_started_at_utc"]),
                    stamp(old["retrieval_ended_at_utc"]), list(v3.UNITS), old["forecast_hours"], districts,
                    initialization=old["model_initialization_utc"], imported_from=source.relative_to(root).as_posix(),
                    initialization_provenance="explicit_response" if old["model_initialization_utc"] else "unknown",
                    mir_source_revision=old["mir_source_revision"])
    return archive_entry(root, meta, batches, frozen,
                         reference=lambda g, d: check_v3_reference(g, d, grid_reference, district_reference))


def refresh_live_archive(root):
    """Collect and verify a new operational forecast without replacing earlier entries."""
    crosswalk, boundary_digest = v3.prepare_geometry(root)
    run, quality = v3.acquire_live(root, crosswalk, boundary_digest)
    if quality["status"] != "GO":
        raise ValueError(f"Pengambilan ECMWF tidak lolos pemeriksaan: {run.name}")
    _, report = import_v3(root, run.name)
    if report["issues"] or report["fully_future_precipitation_periods"] < v3.HOURS:
        raise ValueError(f"Jam prakiraan ECMWF belum lengkap: {run.name}")


def check_v3_reference(grid, districts, grid_reference, district_reference):
    def equal(left, right):
        if left.keys() != right.keys() or any(
            (v is None) != (right[key] is None)
            or (v is not None and not math.isclose(v, right[key], rel_tol=1e-12, abs_tol=1e-12))
            for key, v in left.items()
        ):
            raise ValueError("Reconstructed archive values differ from V3 tables")

    def original(raw, key, columns):
        result = {}
        for r in read_csv(raw):
            for subkey, field in columns.items():
                k = (r[key], r["valid_time_utc"], *subkey)
                if k in result:
                    raise ValueError("Duplicate key in V3 reference")
                result[k] = float(r[field]) if r[field] else None
        return result

    equal({(r["node_id"], r["valid_time_utc"], r["variable"]): r["value"] for r in grid
           if r["raw_response_hash"]},
          original(grid_reference, "node_id", {
              ("precipitation",): "precipitation_mm", ("temperature_2m",): "temperature_2m_c",
          }))
    equal({(r["district_code"], r["valid_time_utc"], r["aggregation_method"], r["variable"]): r["value"]
           for r in districts if (r["aggregation_method"], r["variable"]) != ("voronoi", "temperature_2m")},
          original(district_reference, "district_code", {
              ("mir", "precipitation"): "precipitation_mir_mm",
              ("voronoi", "precipitation"): "precipitation_voronoi_mm",
              ("mir", "temperature_2m"): "temperature_mir_c",
          }))


def entries(root, kinds=("live", "single_run", "probe")):
    for kind in kinds:
        base = root / ARCHIVE / KINDS[kind]
        yield from sorted(p for p in base.glob("*") if p.is_dir() and not p.name.startswith("."))


def main(root, argv=None):
    from . import ecmwf_archive_pilot as pilot
    from . import ecmwf_archive_analysis as analysis

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    ingest = sub.add_parser("ingest-v3", help="Read and independently reproduce an existing V3 snapshot")
    ingest.add_argument("snapshot_id", nargs="?", default=BASELINE_ID)
    sub.add_parser("probe", help="Three one-location live horizon probes (72, 73, 74)")
    sub.add_parser("historical-pilot", help="Retrieve three selected wet events at three model leads")
    sub.add_parser("verify", help="Verify archive hashes and rebuild forecast tables in memory")
    sub.add_parser("analyze", help="Publish immutable revision and crosswalk comparisons")
    args = parser.parse_args(argv)
    try:
        if args.operation == "ingest-v3":
            path, report = import_v3(root, args.snapshot_id)
            print(path, json.dumps(report))
            return int(bool(report["issues"] or report["null_grid_values"] or report["null_district_values"]))
        if args.operation == "verify":
            items = [verify_entry(path) for path in entries(root)]
            names = [meta["snapshot_id"] for meta, *_ in items]
            if not names or len(names) != len(set(names)):
                raise ValueError("Empty archive or duplicate snapshot IDs")
            print(f"Verified {len(names)} entries by SHA-256 and raw-to-table reproduction.")
            return 0
        if args.operation == "analyze":
            path, stats = analysis.analyze(root)
            print(path, json.dumps(stats))
            return 0
        with requests.Session() as session:
            result = (pilot.probe(root, session) if args.operation == "probe"
                      else pilot.historical_pilot(root, session))
        print(json.dumps(result, indent=2))
        return int(not result["complete"])
    except (ValueError, OSError, KeyError) as exc:
        parser.exit(2, f"NO-GO: {exc}\n")
