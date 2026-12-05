"""Bounded live horizon probes and explicitly initialized historical pilots."""

from dataclasses import asdict, fields
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
import time as clock_sleep

import pandas as pd
import rasterio
import requests

from . import ecmwf_forecast_archive as ar
from . import ecmwf_grid_acquisition as v3
from . import ecmwf_grid_crosswalk as geo


CHIRPS = Path("data/processed/chirps/chirps_kecamatan_harian_candidate.csv")
DISTRICT_EVENTS = Path("data/processed/kejadian_banjir_kecamatan_harian.csv")
DIBI = Path("data/dibi_banjir_jawa_barat_2015_2026.csv")
FIRST_EVENT = "2024-03-17"  # Allows D-2 after the documented archive start.
MAX_DISTRICTS_PER_EVENT = 2


def freeze_grid(grid, districts, *, only_node=None):
    if only_node is None:
        links = {
            method: tuple(r for r in getattr(grid, method) if r.district_code in districts)
            for method in geo.METHODS
        }
        needed = {r.node_id for group in links.values() for r in group}
    else:
        links = dict.fromkeys(geo.METHODS, ())
        needed = {only_node}
    nodes = [n for n in grid.nodes if n.node_id in needed]
    def table(cls, rows):
        return ar.csv_bytes([f.name for f in fields(cls)], map(asdict, rows))
    return nodes, {
        "grid_nodes.csv": table(geo.GridNode, nodes),
        **{f"crosswalk_{m}.csv": table(geo.Relationship, group) for m, group in links.items()},
    }


def load_grid(root):
    path = root / geo.BOUNDARY
    sha = ar.digest(path.read_bytes())
    grid = geo.build_crosswalk(geo.load_boundaries(path))
    geo.validate_geometry(grid)
    if ar.digest(path.read_bytes()) != sha:
        raise ValueError("Boundary changed during crosswalk generation")
    return grid, {geo.BOUNDARY.as_posix(): sha}


def retrieve(session, nodes, *, hours=None, init=None, sleep=clock_sleep.sleep, clock=v3.utc_now):
    """Exactly one attempt per planned batch; do not retry or follow redirects."""
    if (hours is None) == (init is None):
        raise ValueError("Request either a live horizon or one initialized run")
    if not nodes:
        raise ValueError("No nodes requested")
    endpoint = v3.ENDPOINT if init is None else ar.SINGLE_RUNS
    batches, files = [], {}
    suspended = False
    start = clock()
    for i in range(0, len(nodes), v3.BATCH_SIZE):
        number = 1 + i // v3.BATCH_SIZE
        group = nodes[i:i+v3.BATCH_SIZE]
        params = v3.parameters(group)
        if init is not None:
            del params["forecast_hours"]
            params.update(timezone="GMT", run=init.strftime("%Y-%m-%dT%H:%M"))
        else:
            params["forecast_hours"] = hours
        batch = dict(batch=number, endpoint=endpoint, parameters=params,
                     node_ids=[n.node_id for n in group], attempts=[])
        batches.append(batch)
        if suspended:
            continue
        sent = clock()
        status, reason, received, raw, body = None, None, None, None, None
        try:
            response = session.get(endpoint, params=params, timeout=(10, 45), allow_redirects=False)
            body, status = response.content, response.status_code
            received = clock()
            raw = f"raw/batch_{number:03d}.json"
            files[raw] = body
            suspended = status == 429
        except requests.RequestException as exc:
            reason = type(exc).__name__
        finished = received or clock()
        batch["attempts"].append(dict(
            attempt=1, requested_at_utc=v3.utc_text(sent), finished_at_utc=v3.utc_text(finished),
            responded_at_utc=v3.utc_text(received) if received else None, http_status=status,
            error=reason, raw_file=raw, raw_sha256=ar.digest(body) if body is not None else None,
        ))
        if i + v3.BATCH_SIZE < len(nodes) and not suspended:
            sleep(0.3)
    return start, clock(), batches, files, suspended


def probe(root, session):
    grid, hashes = load_grid(root)
    node_id = next(r.node_id for r in grid.mir if r.district_code == "32.73.10")
    nodes, geometry = freeze_grid(grid, {}, only_node=node_id)
    trials = []
    for hours in (72, 73, 74):
        start, end, batches, raw, limited = retrieve(session, nodes, hours=hours)
        explicit = None
        attempt = batches[0]["attempts"][0]
        if attempt["http_status"] == 200:
            try:
                [[_, _, _, explicit]] = list(ar.parse_response(
                    raw[attempt["raw_file"]], [node_id], batches[0]["parameters"],
                    {node_id: (nodes[0].latitude, nodes[0].longitude)}))
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                pass  # Save raw and expose the error through derive().
        meta = ar.metadata(ar.new_id(f"probe_{hours}", start), "probe", start, end, list(v3.UNITS),
                           hours, {}, initialization=explicit,
                           initialization_provenance="explicit_response" if explicit else "unknown")
        path, quality = ar.archive_entry(root, meta, batches, geometry | raw | {
            "input_hashes.json": ar.json_bytes(hashes),
        })
        trials.append({"snapshot_id": path.name, "requested_hours": hours, "http_status": attempt["http_status"],
                       "retrieval_started_at_utc": meta["retrieval_started_at_utc"],
                       "retrieval_completed_at_utc": meta["retrieval_completed_at_utc"],
                       "model_initialization_utc": explicit, **quality})
        if limited:
            break
    return {"complete": len(trials) == 3 and all(not p["issues"] for p in trials), "probes": trials}


def select_events(root):
    """Select before seeing any IFS values. DIBI is a date/parent match only."""
    c = pd.read_csv(root / CHIRPS, usecols=[
        "kecamatan_id", "date", "rainfall_area_weighted_mm_day", "coverage_fraction",
    ])
    events = pd.read_csv(root / DISTRICT_EVENTS, dtype={"parent_code": str})
    dibi = pd.read_csv(root / DIBI, dtype={"Kode Kabupaten": str})
    dibi = dibi[dibi["Nama Kejadian"].eq("Banjir")].copy()
    dibi["date"] = dibi["Tanggal / Waktu Kejadian"].str[:10]
    dibi_by_date = dibi.groupby(["date", "Kode Kabupaten"]).id.agg(
        lambda ids: sorted(set(ids.dropna())))
    events = events.merge(c, left_on=["date", "district_code"], right_on=["date", "kecamatan_id"],
                          validate="one_to_one")
    events = events[(events.date >= FIRST_EVENT) & (events.coverage_fraction >= 1 - 1e-8)
                    & events.rainfall_area_weighted_mm_day.notna()]
    order = events.sort_values(["rainfall_area_weighted_mm_day", "date", "district_code"],
                               ascending=[False, True, True])
    selected = {}
    for row in order.itertuples():
        ids = dibi_by_date.get((row.date, row.parent_code), [])
        if not ids:
            continue
        if row.date not in selected:
            dates = [date.fromisoformat(d) for d in selected]
            if len(selected) >= 3 or any(abs(date.fromisoformat(row.date) - d).days < 7 for d in dates):
                continue
            selected[row.date] = []
        group = selected[row.date]
        if len(group) >= MAX_DISTRICTS_PER_EVENT:
            continue
        group.append(dict(event_date=row.date, district_code=row.district_code, district_name=row.district_name,
                          chirps_mm=float(row.rainfall_area_weighted_mm_day),
                          chirps_coverage=float(row.coverage_fraction),
                          district_flood_source=row.source_files, district_flood_source_rows=str(row.source_rows),
                          dibi_parent_code=row.parent_code, dibi_parent_date_ids=ids))
    if len(selected) != 3:
        raise ValueError("Fewer than three eligible historical dates in the local evidence")
    return selected


def historical_pilot(root, session):
    events = select_events(root)
    grid, hashes = load_grid(root)
    hashes |= {path.as_posix(): ar.digest((root / path).read_bytes()) for path in (
        CHIRPS, DISTRICT_EVENTS, DIBI,
    )}
    summaries = []
    stop = False
    for event_date, districts in events.items():
        if stop:
            break
        day = date.fromisoformat(event_date)
        raster = Path(f"data/caist_chirps_v3_daily_rnl_{day.year}.tif")
        band = day.strftime("%Y%m%d") + "_precipitation"
        with rasterio.open(root / raster) as src:
            band_index = src.descriptions.index(band) + 1
        evidence = {
            "event_date": event_date, "chirps_variant": "CHIRPS v3 DAILY_RNL",
            "chirps_source_tiff": raster.as_posix(), "chirps_band": band_index, "chirps_band_name": band,
            "comparison_day_convention": "UTC date (07:00–07:00 WIB); local TIFF does not certify cutoff",
            "flood_record_scope": "Processed district flood record plus parent-date DIBI corroboration; not onset",
            "districts": districts,
        }
        area = {r["district_code"]: grid.districts[r["district_code"]] for r in districts}
        nodes, geometry = freeze_grid(grid, area)
        input_files = geometry | {"observation_context.json": ar.json_bytes(evidence),
                                  "input_hashes.json": ar.json_bytes(hashes | {
                                      raster.as_posix(): ar.digest((root / raster).read_bytes()),
                                  })}
        midnight = datetime.combine(day, time.min, timezone.utc)
        # Request the earliest run first; historical comparison orders by initialization, not fetch time.
        for days in (2, 1, 0):
            initialization = midnight - timedelta(days=days)
            start, end, batches, raw, limited = retrieve(session, nodes, init=initialization)
            meta = ar.metadata(
                ar.new_id("run", start), "single_run", start, end, list(v3.UNITS), 73, area,
                initialization=v3.utc_text(initialization),
                initialization_provenance="official Single Runs API run parameter",
                run_parameter=initialization.strftime("%Y-%m-%dT%H:%M"), event_date=event_date,
                lead_window_start_hour=days * 24, lead_window_end_hour=(days + 1) * 24,
                mir_source_revision=geo.MIR_VERSION,
            )
            path, quality = ar.archive_entry(root, meta, batches, input_files | raw)
            summaries.append({"snapshot_id": path.name, "event_date": event_date,
                              "run": meta["run_parameter"], "districts": sorted(area), **quality})
            if limited:
                stop = True
                break
    return {"complete": len(summaries) == 9 and all(not r["issues"] for r in summaries),
            "historical_runs": summaries}
