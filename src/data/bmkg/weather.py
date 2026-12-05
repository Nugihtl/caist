"""Validate and audit BMKG weather records without assigning rainfall units."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
import math
from statistics import fmean

from shapely.geometry import Point

from . import admin
from .http import WEATHER_URL, attempts, fetch
from .nowcast import LOG_FIELDS, _log, districts
from .storage import ATTRIBUTION, BOUNDARY, PROCESSED, RAW, csv_bytes, digest, json_bytes
from .storage import publish, read_bundle, read_csv, run_id, safe_name, utc_now, utc_text


WIB = timezone(timedelta(hours=7))
DOCUMENTED = {
    "t": "degC", "hu": "%", "weather_desc": None, "weather_desc_en": None,
    "ws": "km/h", "wd": None, "tcc": "%", "vs_text": "km",
    "utc_datetime": "UTC", "local_datetime": "Asia/Jakarta", "analysis_date": "UTC",
}
FIELDS = ["datetime", "utc_datetime", "local_datetime", "analysis_date", "t", "hu", "weather",
          "weather_desc", "weather_desc_en", "ws", "wd", "wd_deg", "wd_to", "tcc", "vs", "vs_text", "tp", "image"]
LOCATION = [k for k, _ in admin.IDENTITY] + ["lat", "lon", "timezone"]
KEY = ("adm4", "analysis_utc", "valid_utc")
WEATHER_FIELDS = ["request_id", "sha256", "retrieved_at_utc", "record_sha256", "source", *LOCATION,
                  "analysis_utc", "valid_utc", "valid_wib", "point_in_stage4_district", *FIELDS,
                  "precipitation_raw", "precipitation_unit", "precipitation_semantics",
                  "extra_fields_json", "source_record_json"]
PILOT = "32.73.01.1001"
LOCATION_IDENTITY_VERSION = 2


class BadLocation(ValueError):
    pass


def source_json(body):
    def unique(pairs):
        result = {}
        for k, v in pairs:
            if k in result:
                raise ValueError(f"Duplicate JSON property: {k}")
            result[k] = v
        return result

    def reject(token):
        raise ValueError(f"Non-finite JSON constant: {token}")

    return json.loads(body, object_pairs_hook=unique, parse_constant=reject)


def parse_time(value, zone):
    if not isinstance(value, str) or len(value) < 19 or value[10] not in "T ":
        raise ValueError("Missing or invalid forecast timestamp")
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=zone)
    if dt.utcoffset() != zone.utcoffset(None):
        raise ValueError("Unexpected timestamp offset")
    return dt


def location(loc, expected, *, identity_version=LOCATION_IDENTITY_VERSION):
    if not isinstance(loc, dict):
        raise BadLocation("Missing BMKG lokasi object")
    for key, field in admin.IDENTITY:
        actual = loc.get(key)
        want = expected[field]
        if not isinstance(actual, str):
            raise BadLocation(f"{key} mismatch: {actual!r} != {want!r}")
        if key.startswith("adm"):
            matches = actual == want
        elif key == "kecamatan":
            code = expected["adm3_code"]
            matches = admin.place_name(code, actual) == admin.place_name(code, want)
        elif key == "desa" and identity_version == 2:
            code = expected["adm4_code"]
            matches = admin.place_name(code, actual) == admin.place_name(code, want)
        else:
            normalize = admin.parent_name if key == "kotkab" else admin.name
            matches = normalize(actual) == normalize(want)
        if not matches:
            raise BadLocation(f"{key} mismatch: {actual!r} != {want!r}")
        if key == "kotkab":
            token = admin.name(actual)
            if (want.casefold().startswith("kota ") and not token.startswith("kota ")) or (
                want.casefold().startswith("kabupaten ") and token.startswith("kota ")
            ):
                raise BadLocation(f"{key}: wrong city/regency identity")
    if loc.get("timezone") not in {"Asia/Jakarta", "+0700", "+07:00"}:
        raise BadLocation("Wrong/missing BMKG timezone")
    try:
        return admin.point(loc.get("lat"), loc.get("lon"))
    except ValueError as exc:
        raise BadLocation(str(exc)) from exc


def flatten(body, expected, geom=None, *, identity_version=LOCATION_IDENTITY_VERSION):
    payload = source_json(body)
    root = payload["lokasi"]
    coordinates = location(root, expected, identity_version=identity_version)
    inside = geom.covers(Point(coordinates)) if geom is not None else None
    rows, records, sizes = [], [], []
    groups = payload["data"]
    if not isinstance(groups, list):
        raise ValueError("Expected data[]")
    for group in groups:
        nested = group["lokasi"]
        if location(nested, expected, identity_version=identity_version) != coordinates:
            raise BadLocation("Root and nested locations have different coordinates")
        days = group["cuaca"]
        if not isinstance(days, list):
            raise ValueError("Expected cuaca[]")
        for day in days:
            if not isinstance(day, list):
                raise ValueError("Expected cuaca[][]")
            sizes.append(len(day))
            for item in day:
                analysis = parse_time(item["analysis_date"], timezone.utc)
                valid = parse_time(item["utc_datetime"], timezone.utc)
                local = parse_time(item["local_datetime"], WIB)
                if valid != local or (item.get("datetime") is not None and
                                      parse_time(item["datetime"], timezone.utc) != valid):
                    raise ValueError("UTC, local or datetime axes disagree")
                if valid < analysis:
                    raise ValueError("Forecast-valid time precedes analysis time")
                if any(item.get(k) is not None and (
                    type(item[k]) not in (int, float) or not math.isfinite(item[k]) or
                    (k in {"hu", "tcc"} and not 0 <= item[k] <= 100) or (k == "ws" and item[k] < 0)
                ) for k in ("t", "hu", "tcc", "ws")):
                    raise ValueError("Invalid documented numeric weather variable")
                records.append(item)
                rows.append({
                    **{k: root.get(k) for k in LOCATION}, **{k: item.get(k) for k in FIELDS},
                    "source": ATTRIBUTION, "analysis_utc": utc_text(analysis), "valid_utc": utc_text(valid),
                    "valid_wib": local.isoformat(), "point_in_stage4_district": inside,
                    "precipitation_raw": item.get("tp"), "precipitation_unit": None,
                    "precipitation_semantics": "SEMANTICS_UNVERIFIED",
                    "record_sha256": digest(json_bytes([root, nested, item])),
                    "source_record_json": json_bytes(item).decode().strip(),
                    "extra_fields_json": json_bytes({k: v for k, v in item.items() if k not in FIELDS}).decode().strip(),
                })
    if not rows:
        raise ValueError("No forecast records")
    return rows, records, sizes


def deduplicate(rows):
    grouped = defaultdict(dict)
    duplicates = Counter()
    for row in rows:
        key = tuple(row[k] for k in KEY)
        signature = row["record_sha256"]
        if signature in grouped[key]:
            duplicates[key] += 1
        grouped[key].setdefault(signature, row)
    clean, conflicts = [], []
    for key, variants in sorted(grouped.items()):
        (clean if len(variants) == 1 else conflicts).extend(variants.values())
    return clean, conflicts, sum(duplicates.values())


def axis(rows, retrieved=None):
    by_cycle = defaultdict(set)
    for row in rows:
        by_cycle[row["analysis_utc"]].add(datetime.fromisoformat(row["valid_utc"]))
    result = []
    for cycle, times in sorted(by_cycle.items()):
        times = sorted(times)
        init = datetime.fromisoformat(cycle)
        hours = lambda a, b: (a - b).total_seconds() / 3600
        intervals = Counter(str(hours(b, a)) for a, b in zip(times, times[1:]))
        result.append({
            "analysis_utc": cycle, "first_valid_utc": utc_text(times[0]), "last_valid_utc": utc_text(times[-1]),
            "valid_times": len(times), "interval_hours_json": json_bytes(intervals).decode().strip(),
            "span_hours": hours(times[-1], times[0]), "last_lead_from_analysis_hours": hours(times[-1], init),
            "last_lead_from_retrieval_hours": hours(times[-1], retrieved) if retrieved else None,
            "future_records_at_retrieval": sum(t > retrieved for t in times) if retrieved else None,
            "not_3_hour": sum(n for v, n in intervals.items() if float(v) != 3),
        })
    return result


def variable_audit(items):
    keys = set(FIELDS) | {k for item in items for k in item}
    output = []
    for key in sorted(keys):
        values = [row[key] for row in items if key in row]
        types = dict(Counter(type(v).__name__ if v is not None else "null" for v in values))
        numbers = [v for v in values if type(v) in (int, float)]
        missing = len(items) - len(values)
        nulls = types.get("null", 0)
        output.append({
            "field": key, "present": len(values), "absent": missing, "null": nulls,
            "missing_pct": 100 * (missing + nulls) / len(items) if items else None,
            "types_json": json_bytes(types).decode().strip(),
            # Raw value ranges are descriptive producer values, never rainfall statistics.
            "raw_numeric_min": min(numbers) if numbers else None,
            "raw_numeric_max": max(numbers) if numbers else None,
            "unit": DOCUMENTED.get(key), "unit_status": "DOCUMENTED" if DOCUMENTED.get(key) else (
                "NOT_APPLICABLE" if key in DOCUMENTED else "UNVERIFIED"),
            "semantics": "DOCUMENTED" if key in DOCUMENTED else "SEMANTICS_UNVERIFIED",
        })
    return output


def weather_csv(rows):
    def cell(value):
        return json_bytes(value).decode().strip() if isinstance(value, (dict, list)) else value

    return csv_bytes(({k: cell(v) for k, v in row.items()} for row in rows), WEATHER_FIELDS)


def summaries(registry, rows):
    expected = Counter(row["adm3_code"] for row in registry)
    by_valid = defaultdict(list)
    for row in rows:
        by_valid[row["adm3"], row["analysis_utc"], row["valid_utc"]].append(row)
    output = []
    for (district, cycle, stamp), values in sorted(by_valid.items()):
        record = {"adm3": district, "analysis_utc": cycle, "valid_utc": stamp, "expected_villages": expected[district],
                  "returned_villages": len(values), "coverage": len(values) / expected[district]}
        for field in ("t", "hu", "ws"):
            v = [row[field] for row in values if row[field] is not None]
            record.update({f"{field}_n": len(v), f"{field}_mean": fmean(v) if v else None,
                           f"{field}_min": min(v) if v else None, f"{field}_max": max(v) if v else None})
        for field in ("wd", "weather_desc"):
            cats = Counter(row[field] for row in values if isinstance(row[field], str))
            record[field + "_counts_json"] = json_bytes(cats).decode().strip()
        output.append(record)
    return output


def targets(registry, comparison, kind):
    codes = {row["adm4_code"]: row for row in registry}
    if kind == "weather":
        return sorted(codes)
    if PILOT not in codes:
        raise ValueError("Sukarasa absent from verified evidence")
    picks = {PILOT}
    for parent in sorted({r["adm2_code"] for r in registry} - {codes[PILOT]["adm2_code"]}):
        picks.add(min(code for code, r in codes.items() if r["adm2_code"] == parent))
    if kind == "smoke":
        picks.update(r["adm4_code"] for r in comparison if r["status"] in {"2025_ONLY", "NAME_CHANGED_SAME_CODE"})
        picks.update(r["adm4_code"] for r in comparison if r["status"] == "2022_ONLY")
    return [PILOT, *sorted(picks - {PILOT})]


def new_run(root, aid, kind, *, smoke_id=None, historical=None):
    raw = root / RAW
    boundary = (root / BOUNDARY).read_bytes()
    audit, old = {}, []
    if kind == "historical_probe":
        if historical is None:
            raise ValueError("A reviewed historical source must be supplied for the historical probe")
        # Only whitelisted immutable extraction bundles with a reviewed link to a raw decree.
        files = read_bundle(historical)
        review = json.loads(files["historical_review.json"])
        rel = review["raw_archive"].split("/")
        source_path = raw.joinpath(*map(safe_name, rel))
        source = read_bundle(source_path)
        if (not admin.official_ref(review["official_reference"])
                or digest(source["response.pdf"]) != review["source_sha256"]
                or review["extract_sha256"] != digest(files["historical_adm4.csv"])):
            raise ValueError("Historical probe evidence mismatch")
        found, _, _, problems, _ = admin.assess(districts(boundary), read_csv(files["historical_adm4.csv"]),
                                                read_csv(files["historical_counts.csv"]), admin.HISTORICAL,
                                                review["official_reference"])
        if any(r["reason"] != "missing_official_adm3_count" for r in problems):
            raise ValueError("Historical probe hierarchy/count validation failed")
        registry = list(found.values())
    else:
        if not aid:
            raise ValueError("Weather collection requires a verified --admin-id")
        audit = admin.verify(root, aid)
        if admin.REGISTRY not in audit or json.loads(audit[admin.AUDIT])["stage4_sha256"] != digest(boundary):
            raise ValueError("ADM4 registry is blocked or Stage 4 has changed")
        registry = read_csv(audit[admin.REGISTRY])
        archive = read_bundle(raw / "admin/audits" / safe_name(aid))
        old = read_csv(archive["evidence/historical_adm4.csv"])
        if kind == "weather":
            if not smoke_id:
                raise ValueError("Full weather collection requires a passing --smoke-id")
            smoke_id = safe_name(smoke_id)
            smoke_path = raw / "weather/runs" / smoke_id
            smoke_plan = json.loads(read_bundle(smoke_path / "plan")["manifest.json"])
            if (smoke_plan["kind"] != "smoke" or smoke_plan["admin_id"] != aid
                    or not validate(root, smoke_path)["smoke_passed"]):
                raise ValueError("No passing smoke for this verified registry")
    comparison = read_csv(audit["adm4_code_version_comparison.csv"]) if audit else []
    requested = targets(registry, comparison, kind)
    retired = set(requested) - {row["adm4_code"] for row in registry}
    previous = {r["adm4_code"]: r for r in old}
    old_targets = [{**{k: previous[code].get(k) for k in admin.REGISTRY_FIELDS},
                    "source_version": admin.HISTORICAL, "verification_status": "HISTORICAL_PROBE_ONLY"}
                   for code in sorted(retired)]
    path = raw / "weather/runs" / run_id(kind)
    publish(path, "plan", {
        "manifest.json": json_bytes({
            "kind": kind, "admin_id": aid, "smoke_id": smoke_id, "source": ATTRIBUTION,
            "created_at_utc": utc_text(utc_now()), "requested_adm4": requested,
            "location_identity_version": LOCATION_IDENTITY_VERSION,
            "historical_only": sorted(retired), "stage4_sha256": digest(boundary),
            "historical_review": review if kind == "historical_probe" else None,
        }),
        "registry.csv": csv_bytes(registry, admin.REGISTRY_FIELDS), "stage4.geojson": boundary,
        "historical_probe_targets.csv": csv_bytes(old_targets, admin.REGISTRY_FIELDS),
    })
    return path


def collect(root, path, client):
    plan = json.loads(read_bundle(path / "plan")["manifest.json"])
    for code in plan["requested_adm4"]:
        if not admin.ADM4.fullmatch(code):
            raise ValueError("Invalid ADM4 in immutable plan")
        fetch(client, root / RAW, path / safe_name(code), WEATHER_URL, params={"adm4": code})


def build_view(path, inputs):
    stage = districts(inputs["stage4.geojson"])
    plan = json.loads(inputs["manifest.json"])
    identity_version = plan.get("location_identity_version", 1)
    if identity_version not in (1, 2):
        raise ValueError("Unsupported weather location identity version")
    registry = read_csv(inputs["registry.csv"])
    by_code = {r["adm4_code"]: r for r in registry + read_csv(inputs["historical_probe_targets.csv"])}
    rows, items, failed, log, axes, checks = ([] for _ in range(6))
    completed, smoke_pass, success = set(), set(), set()
    local_duplicates = 0
    for code in plan["requested_adm4"]:
        expected = by_code[code]
        history = attempts(path / safe_name(code))
        log.extend(_log(code, history, WEATHER_URL, {"adm4": code}))
        if history:
            completed.add(code)
        meta, body = history[-1] if history else ({}, None)
        status, category, error = meta.get("http_status"), "http", None
        check = {"adm4": code, "http_status": status, "record_count": 0, "raw_sha256": meta.get("sha256")}
        try:
            if status != 200:
                raise ValueError("No successful HTTP response")
            category = "invalid_forecast"
            raw_rows, values, sizes = flatten(body, expected, stage[expected["adm3_code"]][1],
                                              identity_version=identity_version)
            retrieved = datetime.fromisoformat(meta["responded_at_utc"])
            clean, conflicts, duplicates = deduplicate(raw_rows)
            local_duplicates += duplicates
            details = axis(clean, retrieved)
            axes.extend({"adm4": code, **row} for row in details)
            check.update(record_count=len(raw_rows), deduplicated_count=len(clean), duplicates=duplicates,
                         conflicts=len(conflicts), group_sizes_json=json_bytes(sizes).decode().strip(),
                         stage4_point_match=clean[0]["point_in_stage4_district"] if clean else None)
            if conflicts:
                category = "conflicting_forecast_key"
                raise ValueError("Conflicting records share an ADM4/analysis/valid key")
            if any(datetime.fromisoformat(row["analysis_utc"]) > retrieved for row in clean):
                raise ValueError("Analysis time is after retrieval")
            if (any(r["future_records_at_retrieval"] for r in details)
                    and all(r["not_3_hour"] == 0 for r in details)
                    and all(r["point_in_stage4_district"] for r in clean)
                    and any(any(r[k] is not None for k in ("t", "hu", "ws", "weather_desc")) for r in clean)):
                smoke_pass.add(code)
            success.add(code)
            items.extend(values)
            rows.extend({**r, "request_id": meta["request_id"], "sha256": meta["sha256"],
                         "retrieved_at_utc": meta["responded_at_utc"]} for r in clean)
        except BadLocation as exc:
            error, category = str(exc), "invalid_location"
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            error = str(exc)
        if error:
            failed.append({"adm4": code, "category": category, "reason": error, "http_status": status})
        checks.append({**check, "status": category if error else "valid"})
    expected_counts = Counter(r["adm3_code"] for r in registry)
    if (len(set(plan["requested_adm4"])) != len(plan["requested_adm4"])
            or any(p.name not in {"plan", *plan["requested_adm4"]} for p in path.iterdir()
                   if not p.name.startswith(".staging-"))):
        raise ValueError("Duplicate target or unplanned weather journal entry")
    planned = Counter(by_code[code]["adm3_code"] for code in plan["requested_adm4"])
    returned = Counter(by_code[code]["adm3_code"] for code in success if code not in plan["historical_only"])
    coverage = [{"adm3": code, "expected_villages": n, "requested_villages": planned[code],
                 "returned_villages": returned[code], "coverage": returned[code] / n}
                for code, n in sorted(expected_counts.items())]
    selected_current = set(plan["requested_adm4"]) - set(plan["historical_only"])
    # A removed code may still be served by BMKG or may return 404; report
    # either outcome, but never put an old code in a current district count.
    historical_tested = all(code in success or any(r["adm4"] == code and r["http_status"] in (400, 404, 410)
                                                   for r in failed) for code in plan["historical_only"])
    quality = {
        "source": ATTRIBUTION, "kind": plan["kind"], "admin_id": plan["admin_id"],
        "smoke_passed": plan["kind"] == "smoke" and selected_current <= smoke_pass and historical_tested,
        "requested_adm4": len(plan["requested_adm4"]), "attempted_adm4": len(completed),
        "accepted_adm4": len(success), "failed_or_unattempted_adm4": len(failed),
        "http_status_distribution": dict(Counter(str(r["http_status"]) for r in log)),
        "http_attempts": len(log), "duplicates": local_duplicates, "forecast_rows": len(rows),
        "quarantined": dict(Counter(r["category"] for r in failed)),
        "analysis_cycles_utc": sorted({r["analysis_utc"] for r in rows}),
        "first_valid_utc": min((r["valid_utc"] for r in rows), default=None),
        "last_valid_utc": max((r["valid_utc"] for r in rows), default=None),
        "interval_counts_hours_by_adm4_cycle": dict(sum(
            (Counter(json.loads(r["interval_hours_json"])) for r in axes), Counter())),
        "span_hours_min": min((r["span_hours"] for r in axes), default=None),
        "span_hours_max": max((r["span_hours"] for r in axes), default=None),
        "districts_with_accepted_forecast": len(returned),
        "registry_scope": "2022_diagnostic_only" if plan["kind"] == "historical_probe" else "verified_2025",
        "tp_semantics": "SEMANTICS_UNVERIFIED", "attribution_required": True,
        "elapsed_seconds": _elapsed(log),
    }
    metrics = variable_audit(items)
    district_summaries = summaries(registry, [r for r in rows if r["adm4"] not in plan["historical_only"]])
    return {
        "weather_forecast.csv": weather_csv(rows),
        "weather_quality_report.json": json_bytes(quality),
        "weather_coverage_by_district.csv": csv_bytes(coverage, ["adm3", "expected_villages", "requested_villages",
                                                                  "returned_villages", "coverage"]),
        "weather_variable_audit.csv": csv_bytes(metrics, list(metrics[0])),
        "weather_time_axes.csv": csv_bytes(axes, ["adm4", "analysis_utc", "first_valid_utc", "last_valid_utc",
                                                 "valid_times", "interval_hours_json", "span_hours",
                                                 "last_lead_from_analysis_hours", "last_lead_from_retrieval_hours",
                                                 "future_records_at_retrieval", "not_3_hour"]),
        "weather_location_checks.csv": csv_bytes(checks, ["adm4", "http_status", "record_count", "raw_sha256",
                                                           "deduplicated_count", "duplicates", "conflicts",
                                                           "group_sizes_json", "stage4_point_match", "status"]),
        "weather_district_timestamps.csv": csv_bytes(district_summaries, [
            "adm3", "analysis_utc", "valid_utc", "expected_villages", "returned_villages", "coverage",
            *(f"{field}_{stat}" for field in ("t", "hu", "ws") for stat in ("n", "mean", "min", "max")),
            "wd_counts_json", "weather_desc_counts_json",
        ]),
        "failed_requests.csv": csv_bytes(failed, ["adm4", "category", "reason", "http_status"]),
        "request_log.csv": csv_bytes(log, LOG_FIELDS),
    }


def _elapsed(log):
    return (datetime.fromisoformat(max(r["finished_at_utc"] for r in log)) -
            datetime.fromisoformat(min(r["requested_at_utc"] for r in log))).total_seconds() if log else 0


def validate(root, path, *, write=False):
    inputs = read_bundle(path / "plan")
    if digest(inputs["stage4.geojson"]) != json.loads(inputs["manifest.json"])["stage4_sha256"]:
        raise ValueError("Boundary hash mismatch")
    view = build_view(path, inputs)
    target = root / PROCESSED / "weather" / path.name
    if target.exists():
        if read_bundle(target) != view:
            raise ValueError("Weather view differs from raw replay")
    elif write:
        publish(target.parent, target.name, view)
    else:
        raise ValueError("No completed weather view to verify; resume the run")
    return json.loads(view["weather_quality_report.json"])
