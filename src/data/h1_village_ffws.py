"""Capture BBWS Citarum FFWS observations timestamped at the H+1 cutoff."""

from __future__ import annotations

import argparse
from datetime import date, datetime, time, timedelta, timezone
from html.parser import HTMLParser
import json
import re
from time import sleep
from urllib.parse import urljoin, urlsplit

import requests
from shapely.geometry import Point, shape
from shapely.strtree import STRtree

from config.settings import ROOT_DIR
from src.data import ecmwf_forecast_archive as archive
from src.data import h1_village_land as land
from src.data import h1_village_validation_runs as weather
from src.data.bbws_monitoring import WIB, number
from src.data.bmkg.storage import collector_lock
from src.gis.village_boundaries import VILLAGE_BOUNDARIES, load_village_layer


SITE = "https://ffws-bbwscitarum.id"
PORTAL = f"{SITE}/page/waterlevel/waterlevel"
STATIONS = f"{SITE}/waterlevel/WlIfList/agccd/bsncd"
LATEST_BY_TIME = f"{SITE}/waterlevel/Mst/ymdhm"
STATION_ID = re.compile(r"[0-9]{9}")
MIN_INTERVAL_SECONDS = 0.45
STAMP = "%Y%m%d%H%M"
FIELDS = ("water_level_m", "discharge_m3_s")


class _PublicAPI(HTMLParser):
    endpoint = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "input" and attributes.get("id") == "session_apiIp":
            self.endpoint = attributes.get("value")


def cutoff_wib(target):
    return datetime.combine(date.fromisoformat(target) - timedelta(days=1), time(7), WIB)


def discharge_code(code):
    if not STATION_ID.fullmatch(code):
        raise ValueError("Unexpected FFWS station code")
    return code[:5] + "5" + code[6:]


def map_stations(registry, layer):
    """Assign measurements only to the ADM4 polygon that covers the gauge point."""
    features = layer["features"]
    tree = STRtree([shape(item["geometry"]) for item in features])
    result = {}
    for row in registry:
        lat, lon = (number(row.get(field)) for field in ("lat", "lon"))
        code = row.get("wlobscd")
        if lat is None or lon is None or not isinstance(code, str) or not STATION_ID.fullmatch(code):
            continue
        hits = tree.query(Point(lon, lat), predicate="covered_by")
        if len(hits) != 1:
            continue
        if code in result:
            raise ValueError("Duplicate FFWS station in the regional registry")
        props = features[hits[0]]["properties"]
        result[code] = {
            "name": row["obsnm"], "latitude": lat, "longitude": lon,
            "adm4_code": props["adm4_code"], "village": props["village_name"],
            "district": props["district_name"],
        }
    return result


def _api(session):
    portal = session.get(PORTAL, timeout=(8, 25))
    portal.raise_for_status()
    config = _PublicAPI()
    config.feed(portal.text)
    url = urljoin(PORTAL, config.endpoint or "")
    address = urlsplit(url)
    if (address.scheme != "https" or address.netloc != "api.ffws-bbwscitarum.id"
            or address.query or address.fragment):
        raise ValueError("FFWS public API address could not be verified")
    return url.rstrip("/")


def _request(session, url, parameters=None):
    started = datetime.now(timezone.utc).isoformat()
    response = session.post(url, data=parameters, headers={"Content-Type": "application/x-www-form-urlencoded"},
                            timeout=(8, 30), allow_redirects=False)
    response.raise_for_status()
    finished = datetime.now(timezone.utc).isoformat()
    if response.status_code != 200:
        raise ValueError("Unexpected response from FFWS")
    document = json.loads(response.content)
    if not isinstance(document, dict):
        raise ValueError("Unexpected FFWS response document")
    rows = document.get("resultData")
    if rows is None:
        rows = []
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("Unexpected format for the FFWS observation series")
    sleep(MIN_INTERVAL_SECONDS)
    return response.content, rows, {"url": url, "parameters": parameters, "request_utc": started,
                                     "retrieved_at_utc": finished, "http_status": response.status_code}


def _at_cutoff(rows, id_field, value_field, stamp):
    values = {}
    for row in rows:
        if row.get("ymdhm") != stamp:
            continue
        station = row[id_field]
        value = number(row.get(value_field))
        if station in values and values[station] != value:
            raise ValueError("Conflicting FFWS observations for the same station and time")
        values[station] = value
    return values


def paired_values(level_rows, flow_by_station, cutoff):
    stamp = cutoff.strftime(STAMP)
    levels = _at_cutoff(level_rows, "wlobscd", "wl", stamp)
    measurements = {}
    for code, rows in sorted(flow_by_station.items()):
        level = levels.get(code)
        if level is None:
            continue
        flow = _at_cutoff(rows, "fwobscd", "fw", stamp).get(discharge_code(code))
        if flow is not None and flow >= 0:
            measurements[code] = dict(zip(FIELDS, (level, flow), strict=True))
    return measurements


def _storage(root, study_id):
    return root / land.SOURCE / "ffws" / archive.safe_name(study_id)


def _catalog(root, study_id, design, session):
    storage = _storage(root, study_id)
    if not (storage / "design").exists():
        expected = json.loads(design["input_hashes.json"])[VILLAGE_BOUNDARIES.as_posix()]
        if land.file_digest(root / VILLAGE_BOUNDARIES) != expected:
            raise ValueError("The FFWS station assignment and the H+1 study use different boundaries")
        layer = load_village_layer(root)
        if layer["status"] != "available":
            raise ValueError("Verified ADM4 polygons are required")
        body, rows, metadata = _request(session, STATIONS, {"agccd": "all", "bsncd": "all"})
        stations = map_stations(rows, layer["geojson"])
        cohort = {item["adm4_code"] for item in stations.values()}
        reports = json.loads(design["reports.json"])
        plan = {part: [day for day, codes in part_reports.items() if cohort.intersection(codes)]
                for part, part_reports in reports.items()}
        archive.publish(storage, "design", {
            "raw/stations.json": body, "request.json": archive.json_bytes(metadata),
            "stations.json": archive.json_bytes(stations), "dates.json": archive.json_bytes(plan),
            "weather_design.json": archive.json_bytes(archive.digest(design["reports.json"])),
        })
    files = archive.verified_files(storage / "design")
    if json.loads(files["weather_design.json"]) != archive.digest(design["reports.json"]):
        raise ValueError("FFWS plan differs from the named-case dates of the original study")
    return json.loads(files["stations.json"]), json.loads(files["dates.json"])


def _capture_date(session, api, storage, target, stations, *, entry=None):
    cutoff = cutoff_wib(target)
    stamp = cutoff.strftime(STAMP)
    start = (cutoff - timedelta(minutes=10)).strftime(STAMP)
    body, level_rows, info = _request(session, LATEST_BY_TIME, {"ymdhm": stamp})
    levels = _at_cutoff(level_rows, "wlobscd", "wl", stamp)
    files = {"raw/levels.json": body}
    requests_used = {"raw/levels.json": info}
    flow_by_station = {}
    for code in sorted(stations):
        if levels.get(code) is None:
            continue
        url = f"{api}/flow/Mst/{discharge_code(code)}/{start}/{stamp}"
        raw, flow, details = _request(session, url)
        filename = f"raw/flow_{code}.json"
        files[filename] = raw
        requests_used[filename] = details
        flow_by_station[code] = flow
    paired = paired_values(level_rows, flow_by_station, cutoff)
    archive.publish(storage, entry or target, files | {"requests.json": archive.json_bytes(requests_used)})
    return sum(levels.get(code) is not None for code in stations), len(paired)


def _all_report_dates(design):
    return {part: sorted(rows) for part, rows in json.loads(design["reports.json"]).items()}


def collect(root, study_id, *, all_dates=False):
    design = weather.load_design(root, study_id)
    storage = _storage(root, study_id)
    with collector_lock(storage), requests.Session() as session:
        stations, plan = _catalog(root, study_id, design, session)
        if all_dates:
            plan = _all_report_dates(design)
        dates = sorted({day for series in plan.values() for day in series})
        needed = [day for day in dates if not (storage / day).exists()]
        print(f"{len(stations)} mapped stations across {len(dates)} target dates; {len(needed)} to retrieve.", flush=True)
        if needed:
            api = _api(session)
            for day in needed:
                level_count, paired_count = _capture_date(session, api, storage, day, stations)
                print(f"{day}: {level_count} water levels, {paired_count} paired records", flush=True)


def load_observations(root, study_id, design, *, all_dates=False):
    storage = _storage(root, study_id)
    files = archive.verified_files(storage / "design")
    if json.loads(files["weather_design.json"]) != archive.digest(design["reports.json"]):
        raise ValueError("FFWS records were requested for a different H+1 design")
    stations = json.loads(files["stations.json"])
    plan = _all_report_dates(design) if all_dates else json.loads(files["dates.json"])
    output, counts = {}, {}
    for day in sorted({day for dates in plan.values() for day in dates}):
        path = storage / day
        if not path.exists():
            continue
        data = archive.verified_files(path)
        output[day], level_count = _read_measurements(data, stations, cutoff_wib(day))
        counts[day] = {"levels": level_count, "paired": len(output[day])}
    return stations, plan, output, counts


def _read_measurements(data, station_codes, cutoff):
    levels = json.loads(data["raw/levels.json"]).get("resultData") or []
    flows = {code: json.loads(data[f"raw/flow_{code}.json"]).get("resultData") or []
             for code in station_codes if f"raw/flow_{code}.json" in data}
    seen_levels = _at_cutoff(levels, "wlobscd", "wl", cutoff.strftime(STAMP))
    return paired_values(levels, flows, cutoff), sum(seen_levels.get(code) is not None for code in station_codes)


def _live_storage(root, target):
    return root / land.SOURCE / "ffws" / "live" / archive.safe_name(target)


def read_live(root, target, gauges, as_of):
    """Read observations for this forecast cutoff which were retrieved before display."""
    cutoff = cutoff_wib(target)
    if not cutoff <= as_of < cutoff.replace(hour=0) + timedelta(days=1):
        return {}
    station_codes = {gauge["station_code"] for gauge in gauges.values()}
    best, best_key = {}, None
    for path in sorted(_live_storage(root, target).glob("capture_*")):
        try:
            data = archive.verified_files(path)
            requests_used = json.loads(data["requests.json"])
            acquired = max(archive.stamp(info["retrieved_at_utc"]) for info in requests_used.values())
            if not cutoff <= acquired <= as_of:
                continue
            pairs, _ = _read_measurements(data, station_codes, cutoff)
        except (OSError, KeyError, TypeError, ValueError):
            continue
        key = (len(pairs), acquired)
        if best_key is None or key > best_key:
            best, best_key = pairs, key
    return best


def collect_live(root, target, gauges, as_of):
    """Archive one public FFWS snapshot for the active forecast date."""
    cutoff = cutoff_wib(target)
    if not gauges or not cutoff <= as_of < cutoff.replace(hour=0) + timedelta(days=1):
        return
    storage = _live_storage(root, target)
    stations = {gauge["station_code"]: gauge for gauge in gauges.values()}
    with collector_lock(storage):
        if len(read_live(root, target, gauges, as_of)) == len(stations):
            return
        with requests.Session() as session:
            api = _api(session)
            _capture_date(session, api, storage, target, stations, entry=archive.new_id("capture"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study_id")
    parser.add_argument("--all-dates", action="store_true")
    args = parser.parse_args()
    collect(ROOT_DIR, args.study_id, all_dates=args.all_dates)


if __name__ == "__main__":
    main()
