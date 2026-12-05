"""Archive BMKG's Indonesian RSS and linked CAP, without flood inference."""

from collections import Counter
from datetime import datetime
import json
import math
import re
import xml.etree.ElementTree as ET

from shapely.geometry import Polygon, shape

from .http import RSS_URL, attempts, fetch
from .storage import ATTRIBUTION, BOUNDARY, PROCESSED, RAW, csv_bytes, digest, json_bytes
from .storage import publish, read_bundle, run_id, utc_now, utc_text


CAP = "{urn:oasis:names:tc:emergency:cap:1.2}"
CAP_URL = re.compile(re.escape(RSS_URL) + r"/[A-Za-z0-9_-]+_alert\.xml")
RSS_FIELDS = ["title", "link", "guid", "pubDate", "description"]
ALERT_FIELDS = ["identifier", "sender", "sent", "status", "msgType", "scope", "references"]
INFO_FIELDS = ["senderName", "event", "urgency", "severity", "certainty", "effective",
               "onset", "expires", "headline", "description", "web", "language"]
TIME_FIELDS = ["sent", "effective", "onset", "expires"]
AREA_FIELDS = ["areaDesc", "polygon_json", "circle_json", "geocode_json", "altitude", "ceiling"]
PARENTS = {"32.04": 31, "32.17": 16, "32.73": 30, "32.77": 3}


def districts(body):
    doc = json.loads(body)
    crs = doc.get("crs")
    if (doc["type"] != "FeatureCollection" or crs not in (
            None, {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}}
    )):
        raise ValueError("Expected canonical WGS84 Stage 4 FeatureCollection")
    result = {}
    for feature in doc["features"]:
        p = feature["properties"]
        code = p["district_code"]
        if (not re.fullmatch(r"32\.\d{2}\.\d{2}", code) or code in result
                or code.rsplit(".", 1)[0] != p["parent_code"]):
            raise ValueError(f"Invalid or duplicate Stage 4 district code: {code}")
        geom = shape(feature["geometry"])
        if geom.geom_type not in {"Polygon", "MultiPolygon"} or geom.is_empty or not geom.is_valid:
            raise ValueError(f"Invalid Stage 4 district polygon: {code}")
        xmin, ymin, xmax, ymax = geom.bounds
        if not (105 < xmin < xmax < 110 and -9 < ymin < ymax < -5):
            raise ValueError(f"Stage 4 district bounds outside West Java: {code}")
        result[code] = p, geom
    if Counter(p["parent_code"] for p, _ in result.values()) != PARENTS:
        raise ValueError("Stage 4 district counts differ")
    return result


def xml(body):
    text = body.decode("utf-8-sig")
    if len(body) > 10_000_000 or re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.I):
        raise ValueError("XML DTD/entity declarations or oversized document not allowed")
    return ET.fromstring(text)


def parse_rss(body):
    tree = xml(body)
    channel = tree.find("channel")
    if tree.tag != "rss" or channel is None:
        raise ValueError("Expected RSS channel")
    rows = [{key: node.findtext(key) for key in RSS_FIELDS} for node in channel.findall("item")]
    return channel.findtext("lastBuildDate"), rows


def cap_time(value):
    if value is None:
        return None
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("CAP time lacks a UTC offset")
    return utc_text(dt)


def parse_cap(body):
    node = xml(body)
    if node.tag != CAP + "alert":
        raise ValueError("Expected CAP 1.2 alert root")
    alert = {key: node.findtext(CAP + key) for key in ALERT_FIELDS}
    if not all(alert[key] for key in ("identifier", "sender", "sent", "status", "msgType")):
        raise ValueError("Required CAP header missing")
    alert["sent_utc"] = cap_time(alert["sent"])
    info_rows, area_rows = [], []
    for i, info in enumerate(node.findall(CAP + "info")):
        row = {"info_index": i, **{key: info.findtext(CAP + key) for key in INFO_FIELDS}}
        for key in TIME_FIELDS[1:]:
            row[key + "_utc"] = cap_time(row[key])
        start = row["effective_utc"] or alert["sent_utc"]
        if row["expires_utc"] and datetime.fromisoformat(row["expires_utc"]) < datetime.fromisoformat(start):
            raise ValueError("CAP expires earlier than effective time")
        info_rows.append(row)
        for j, area in enumerate(info.findall(CAP + "area")):
            area_rows.append({
                "info_index": i, "area_index": j, "areaDesc": area.findtext(CAP + "areaDesc"),
                "polygon_json": json_bytes([el.text for el in area.findall(CAP + "polygon")]).decode().strip(),
                "circle_json": json_bytes([el.text for el in area.findall(CAP + "circle")]).decode().strip(),
                "geocode_json": json_bytes([{
                    "valueName": el.findtext(CAP + "valueName"), "value": el.findtext(CAP + "value")
                } for el in area.findall(CAP + "geocode")]).decode().strip(),
                "altitude": area.findtext(CAP + "altitude"), "ceiling": area.findtext(CAP + "ceiling"),
            })
    return alert, info_rows, area_rows


def cap_polygon(value):
    if not isinstance(value, str):
        raise ValueError("Missing polygon text")
    points = []
    for pair in value.split():
        lat, lon = map(float, pair.split(","))
        if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("Coordinates out of WGS84 bounds")
        points.append((lon, lat))
    if len(points) < 4 or points[0] != points[-1]:
        raise ValueError("CAP polygon ring not explicitly closed")
    if any(abs(a[0] - b[0]) >= 180 for a, b in zip(points, points[1:])):
        raise ValueError("Unsupported antimeridian polygon")
    geom = Polygon(points)
    if not geom.is_valid or geom.is_empty or geom.area <= 0:
        raise ValueError("Invalid or degenerate polygon")
    return geom


def impacts(area, geometries):
    """Report positive-area overlaps, not merely shared boundary points."""
    overlap, unresolved, validity = [], [], []
    for index, raw in enumerate(json.loads(area["polygon_json"])):
        try:
            polygon = cap_polygon(raw)
        except (ValueError, OverflowError) as exc:
            unresolved.append({"polygon_index": index, "reason": str(exc), "polygon": raw})
            validity.append({"polygon_index": index, "status": "invalid", "touch_only_count": 0})
            continue
        touches = 0
        for code, (props, district) in sorted(geometries.items()):
            if not polygon.intersects(district):
                continue
            if polygon.intersection(district).area > 0:
                overlap.append({"polygon_index": index, "district_code": code,
                                "district_name": props["district_name"], "method": "polygon_positive_area"})
            else:
                touches += 1
        validity.append({"polygon_index": index, "status": "valid", "touch_only_count": touches})
    if not validity:
        unresolved.append({"polygon_index": None, "reason": "no_polygon_or_validated_area_identity", "polygon": None})
    elif json.loads(area["circle_json"]):
        unresolved.append({"polygon_index": None, "reason": "circles_not_mapped", "polygon": None})
    return overlap, unresolved, validity


def cap_job(link):
    return "cap_" + digest(link.encode())[:24]


def collect(root, path, client):
    raw = root / RAW
    fetch(client, raw, path / "rss", RSS_URL, suffix="xml")
    rss = attempts(path / "rss")
    if rss[-1][0]["http_status"] == 200:
        try:
            _, items = parse_rss(rss[-1][1])
        except (ValueError, ET.ParseError):
            return
        for link in sorted({r["link"] for r in items if CAP_URL.fullmatch(r["link"] or "")}):
            fetch(client, raw, path / cap_job(link), link, suffix="xml")


def build_view(path, inputs):
    geoms = districts(inputs["stage4.geojson"])
    requests_log, failed, alerts, infos, areas, overlaps, unresolved, validity = ([] for _ in range(8))
    requests_log.extend(_log("rss", attempts(path / "rss"), RSS_URL))
    latest = requests_log[-1] if requests_log else {}
    rss_error, build_date, items = None, None, []
    if latest.get("http_status") == 200:
        try:
            build_date, items = parse_rss(attempts(path / "rss")[-1][1])
        except (ValueError, ET.ParseError) as exc:
            rss_error = str(exc)
    else:
        rss_error = "RSS HTTP request unsuccessful or not attempted"
    if rss_error:
        failed.append({"link": RSS_URL, "reason": rss_error})
    by_link = Counter(row["link"] for row in items)
    seen = {}
    for link in sorted(by_link, key=lambda value: value or ""):
        if not CAP_URL.fullmatch(link or ""):
            failed.append({"link": link, "reason": "not_an_official_indonesian_cap_link"})
            continue
        journal = attempts(path / cap_job(link))
        requests_log.extend(_log(cap_job(link), journal, link))
        if not journal or journal[-1][0]["http_status"] != 200:
            failed.append({"link": link, "reason": "CAP HTTP request unsuccessful or not attempted"})
            continue
        meta, raw = journal[-1]
        try:
            alert, info_list, area_list = parse_cap(raw)
        except (ValueError, ET.ParseError) as exc:
            failed.append({"link": link, "reason": str(exc)})
            continue
        identity = tuple(alert[k] for k in ("sender", "identifier", "sent_utc"))
        problem = ("duplicate_cap_identity_same_body" if seen.get(identity) == meta["sha256"] else
                   "conflicting_cap_identity" if identity in seen else None)
        seen.setdefault(identity, meta["sha256"])
        ref = {"link": link, "identifier": alert["identifier"]}
        alerts.append({**alert, **ref, "request_id": meta["request_id"], "sha256": meta["sha256"],
                       "retrieved_at_utc": meta["responded_at_utc"], "duplicate_status": problem})
        infos.extend({**ref, **info} for info in info_list)
        if not area_list:
            unresolved.append({**ref, "reason": "no_CAP_area"})
        for area in area_list:
            key = {**ref, "info_index": area["info_index"], "area_index": area["area_index"]}
            areas.append({**ref, **area})
            hits, missing, statuses = impacts(area, geoms)
            overlaps.extend({**key, **row} for row in hits)
            unresolved.extend({**key, **row} for row in missing)
            validity.extend({**key, **row} for row in statuses)
    cap_links = {k for k in by_link if CAP_URL.fullmatch(k or "")}
    if any(p.name not in {"plan", "rss"} | {cap_job(link) for link in cap_links}
           for p in path.iterdir() if not p.name.startswith(".staging-")):
        raise ValueError("Unplanned nowcast journal entry")
    parsed = {row["link"]: row for row in alerts}
    conflicts = {tuple(row[k] for k in ("sender", "identifier", "sent_utc"))
                 for row in alerts if row["duplicate_status"] == "conflicting_cap_identity"}
    for row in overlaps:
        source = parsed[row["link"]]
        identity = tuple(source[k] for k in ("sender", "identifier", "sent_utc"))
        row["status"] = "conflicting_cap_identity" if identity in conflicts else "mapped"
    impacted = [row for row in overlaps if row["status"] == "mapped"]
    quality = {
        "source": ATTRIBUTION, "rss_http_status": latest.get("http_status"), "rss_error": rss_error,
        "rss_last_build_date": build_date, "rss_items": len(items), "unique_official_cap_links": len(cap_links),
        "cap_http_200": sum(r["http_status"] == 200 and r["job"] != "rss" for r in requests_log),
        "cap_parsed": len(alerts), "polygon_validity": dict(Counter(r["status"] for r in validity)),
        "unresolved_rows": len(unresolved), "failed_rows": len(failed), "request_attempts": len(requests_log),
        "duplicate_or_conflicting_identities": sum(bool(row["duplicate_status"]) for row in alerts),
        "intersecting_alerts": len({tuple(parsed[r["link"]][k] for k in ("sender", "identifier", "sent_utc"))
                                   for r in impacted}),
        "intersecting_districts": len({r["district_code"] for r in impacted}),
        "stage4_sha256": digest(inputs["stage4.geojson"]),
        "warning": "CAP polygon overlap, not verified flood or proof of an active local warning after retrieval",
    }
    ref_fields = ["link", "identifier"]
    loc_fields = ref_fields + ["info_index", "area_index"]
    return {
        "nowcast_quality_report.json": json_bytes(quality),
        "request_log.csv": csv_bytes(requests_log, LOG_FIELDS),
        "failed_requests.csv": csv_bytes(failed, ["link", "reason"]),
        "rss_items.csv": csv_bytes(items, RSS_FIELDS),
        "cap_alerts.csv": csv_bytes(alerts, ["link", *ALERT_FIELDS, "sent_utc",
                                           "request_id", "sha256", "retrieved_at_utc", "duplicate_status"]),
        "cap_info.csv": csv_bytes(infos, ref_fields + ["info_index", *INFO_FIELDS, *(k + "_utc" for k in TIME_FIELDS[1:])]),
        "cap_areas.csv": csv_bytes(areas, loc_fields + AREA_FIELDS),
        "cap_polygon_quality.csv": csv_bytes(validity, loc_fields + ["polygon_index", "status", "touch_only_count"]),
        "cap_district_impacts.csv": csv_bytes(overlaps, loc_fields + [
            "polygon_index", "district_code", "district_name", "method", "status"]),
        "cap_unresolved.csv": csv_bytes(unresolved, loc_fields + ["polygon_index", "reason", "polygon"]),
    }


LOG_FIELDS = ["job", "request_id", "attempt", "method", "url", "parameters", "timeout_seconds", "allow_redirects",
              "requested_at_utc", "responded_at_utc", "finished_at_utc", "http_status", "headers",
              "error", "transient", "retry_after_seconds", "raw_file", "sha256"]


def _log(job, journal, url, params=None):
    for entry, _ in journal:
        if entry["url"] != url or entry["parameters"] != params:
            raise ValueError(f"Wrong endpoint/parameters in {job}")
        yield {"job": job, **entry, "headers": json_bytes(entry["headers"]).decode().strip(),
               "parameters": json_bytes(entry["parameters"]).decode().strip(),
               "timeout_seconds": json_bytes(entry["timeout_seconds"]).decode().strip()}


def new_run(root):
    boundary = (root / BOUNDARY).read_bytes()
    districts(boundary)
    path = root / RAW / "nowcast/runs" / run_id("nowcast")
    publish(path, "plan", {"stage4.geojson": boundary, "manifest.json": json_bytes({
        "product": "BMKG Indonesian Weather Nowcast / CAP 1.2", "source": ATTRIBUTION,
        "created_at_utc": utc_text(utc_now()), "rss_url": RSS_URL, "stage4_sha256": digest(boundary),
    })})
    return path


def validate(root, path, *, write=False):
    inputs = read_bundle(path / "plan")
    if json.loads(inputs["manifest.json"])["stage4_sha256"] != digest(inputs["stage4.geojson"]):
        raise ValueError("Boundary hash mismatch")
    view = build_view(path, inputs)
    parent = root / PROCESSED / "nowcast"
    target = parent / path.name
    if target.exists():
        if read_bundle(target) != view:
            raise ValueError("Nowcast view differs from raw replay")
    elif write:
        publish(parent, path.name, view)
    else:
        raise ValueError("No completed nowcast view to verify; resume the run")
    return json.loads(view["nowcast_quality_report.json"])
