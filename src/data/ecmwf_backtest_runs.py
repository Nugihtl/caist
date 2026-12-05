"""Retrieve only the predeclared initialized-run plan, reusing the immutable V4 format."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, time, timezone
import json
from threading import Event, Lock
import time as clock

import requests

from . import ecmwf_archive_pilot as pilot
from . import ecmwf_backtest_design as design
from . import ecmwf_forecast_archive as ar
from . import ecmwf_grid_acquisition as v3
from . import ecmwf_grid_crosswalk as geo


WORKERS = 5
WEIGHTED_LOCATIONS_PER_MINUTE = 440  # Conservative against provider's 600-call limit.
MAX_LOCATIONS_PER_STUDY = 4000


class LocationBudget:
    """Count locations conservatively; never retry or bypass provider limits."""

    def __init__(self):
        self.queue = deque()
        self.lock = Lock()
        self.stop = Event()

    def get(self, session, url, *, params, **kwargs):
        n = len(params["latitude"].split(","))
        while not self.stop.is_set():
            with self.lock:
                now = clock.monotonic()
                while self.queue and now - self.queue[0][0] >= 60:
                    self.queue.popleft()
                if sum(count for _, count in self.queue) + n <= WEIGHTED_LOCATIONS_PER_MINUTE:
                    self.queue.append((now, n))
                    break
                delay = max(0.01, 60 - (now - self.queue[0][0]))
            self.stop.wait(delay)
        if self.stop.is_set():
            raise requests.RequestException("Collection deferred after provider rate limit")
        reply = session.get(url, params=params, **kwargs)
        if reply.status_code == 429:
            self.stop.set()
        return reply


def nodes_from(files):
    return {r["node_id"]: geo.GridNode(r["node_id"], float(r["latitude"]), float(r["longitude"]),
                                      int(r["gaussian_row"]), int(r["longitude_index"]),
                                      int(r["number_of_longitudes"]))
            for r in ar.read_csv(files["grid_nodes.csv"])}


def subset(files, spec):
    result = {}
    for name in design.GEOMETRY:
        rows = ar.read_csv(files[name])
        field, wanted = ("node_id", spec["nodes"]) if name == "grid_nodes.csv" else (
            "district_code", spec["districts"])
        result[name] = ar.csv_bytes(list(rows[0]), [r for r in rows if r[field] in wanted])
    return result


def source_inventory(root):
    existing = {}
    for path in ar.entries(root, kinds=("single_run",)):
        meta, _, q = ar.verify_entry(path)
        if q["issues"] or not q["time_axes_consistent"]:
            continue
        init = meta["model_initialization_utc"]
        if init[11:] != "00:00:00Z":
            continue
        existing.setdefault(init[:10], []).append((path, meta["retrieval_completed_at_utc"],
                                                   set(nodes_from(ar.verified_files(path)))))
    return existing


def matching_archive(init, spec, existing):
    eligible = [(ar.stamp(t), path) for path, t, nodes in existing.get(init, ())
                if set(spec["nodes"]).issubset(nodes)]
    return min(eligible)[1] if eligible else None


def load_study(root, study_id):
    path = root / design.OUTPUT / ar.safe_name(study_id)
    files = ar.verified_files(path / "design")
    return path, files, json.loads(files["request_plan.json"])


def collect(root, study_id, *, session_factory=requests.Session):
    path, files, plan = load_study(root, study_id)
    existing = source_inventory(root)
    names = json.loads(files["district_roster.json"])
    budget = LocationBudget()
    pending = {}
    counters = {"archive_reused": 0, "existing_v5_preserved": 0, "retrieved": 0,
                "archived_with_issues": 0, "deferred": 0}
    for day, spec in plan.items():
        target = path / "historical_runs" / f"run_{day}"
        if target.exists():
            ar.verify_entry(target)
            counters["existing_v5_preserved"] += 1
        elif matching_archive(day, spec, existing):
            counters["archive_reused"] += 1
        else:
            pending[day] = spec
    if sum(len(s["nodes"]) for s in pending.values()) > MAX_LOCATIONS_PER_STUDY:
        raise ValueError("Frozen plan exceeds the conservative historical request budget")
    print(f"Pending initializations: {len(pending)}; {sum(len(s['nodes']) for s in pending.values())} "
          f"location requests; using at most {WORKERS} concurrent workers.", flush=True)

    def fetch(day, spec):
        if budget.stop.is_set():
            return "deferred"
        frozen = subset(files, spec)
        nodes = list(nodes_from(frozen).values())
        # Use the unchanged V4 retrieval routine, with a shared location budget.
        init = datetime.combine(datetime.strptime(day, "%Y-%m-%d").date(), time.min, timezone.utc)
        with session_factory() as session:
            class LimitedSession:
                def get(self, url, **kwargs):
                    return budget.get(session, url, **kwargs)
            start, end, batches, raw, limited = pilot.retrieve(LimitedSession(), nodes, init=init)
        if limited:
            budget.stop.set()
        meta = ar.metadata(
            f"run_{day}", "single_run", start, end, list(v3.UNITS), 73,
            {c: names[c] for c in spec["districts"]}, initialization=v3.utc_text(init),
            run_parameter=init.strftime("%Y-%m-%dT%H:%M"),
            initialization_provenance="official Single Runs API run parameter",
            study_id=study_id, design_manifest_sha256=ar.digest((path / "design/file_hashes.json").read_bytes()),
            mir_source_revision=geo.MIR_VERSION,
        )
        frozen |= raw
        g, d, q = ar.derive(meta, batches, frozen)
        ar.publish(path / "historical_runs", meta["snapshot_id"], frozen | {
            "metadata.json": ar.json_bytes(meta), "request_manifest.json": ar.json_bytes(batches),
            "quality.json": ar.json_bytes(q), "grid_hourly.csv": ar.csv_bytes(ar.FIELDS, g),
            "district_hourly.csv": ar.csv_bytes(ar.FIELDS, d),
        })
        return "archived_with_issues" if q["issues"] else "retrieved"

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(fetch, day, spec): day for day, spec in pending.items()}
        for done, future in enumerate(as_completed(futures), 1):
            counters[future.result()] += 1
            if done % 20 == 0:
                print(f"Processed {done}/{len(pending)} planned collections.", flush=True)
    return counters


def load_results(root, path, plan):
    existing = source_inventory(root)
    output, inventory = {}, []
    for day, spec in plan.items():
        source = path / "historical_runs" / f"run_{day}"
        if not source.exists():
            source = matching_archive(day, spec, existing)
        info = dict(initialization_utc=day + "T00:00:00Z", expected_nodes=len(spec["nodes"]),
                    planned_districts=len(spec["districts"]), status="not_retrieved", parsed_nodes=0,
                    http_200=0, http_other=0, http_statuses=None, hourly_axis_ok=False,
                    acquisition_archive=None, snapshot_id=None, retrieval_completed_at_utc=None, issues=None)
        if source is not None:
            meta, _, quality = ar.verify_entry(source)
            files = ar.verified_files(source)
            batches = json.loads(files["request_manifest.json"])
            axis_ok = quality["time_axes_consistent"]
            if day + "T00:00:00Z" != meta["model_initialization_utc"]:
                raise ValueError("Run inventory and archived initialization disagree")
            if meta.get("study_id") and meta["design_manifest_sha256"] != ar.digest(
                    (path / "design/file_hashes.json").read_bytes()):
                raise ValueError("Retrieval was not tied to this immutable design")
            parsed = {}
            for row in ar.read_csv(files["grid_hourly.csv"]):
                if row["variable"] != "precipitation":
                    continue
                k = row["node_id"], row["valid_time_utc"]
                if k in parsed:
                    raise ValueError("Duplicate native precipitation key")
                parsed[k] = float(row["value"]) if row["value"] and axis_ok else None
            output[day] = parsed
            http = [a["http_status"] for b in batches for a in b["attempts"]]
            info.update(status="retrieved_complete_axis" if not quality["issues"] else "retrieved_with_issues",
                        parsed_nodes=quality["parsed_nodes"], http_200=http.count(200),
                        http_other=len(http) - http.count(200), http_statuses=";".join(map(str, http)),
                        hourly_axis_ok=axis_ok, acquisition_archive=source.relative_to(root).as_posix(),
                        snapshot_id=meta["snapshot_id"], retrieval_completed_at_utc=meta["retrieval_completed_at_utc"],
                        issues="; ".join(quality["issues"]))
        inventory.append(info)
    return output, inventory
