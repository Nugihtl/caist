"""Forecast-only revisions and spatial aggregation comparisons (no model fitting)."""

from collections import Counter, defaultdict
from datetime import date, datetime, time, timezone
import json
import math
from statistics import fmean

from . import ecmwf_forecast_archive as ar
from . import ecmwf_grid_acquisition as v3


NUMERIC_TOLERANCE_MM = 1e-9  # Ignore floating-point accumulation noise, not meteorological differences.

REVISION_FIELDS = (
    "cohort", "event_date", "district_code", "valid_time_utc", "unit", "previous_snapshot_id",
    "latest_snapshot_id", "previous_retrieval_completed_at_utc", "latest_retrieval_completed_at_utc",
    "previous_initialization_utc", "latest_initialization_utc", "previous_forecast", "latest_forecast",
    "revision_mm", "absolute_revision_mm", "percent_revision", "previous_model_lead_hours",
    "latest_model_lead_hours", "previous_snapshot_age_hours", "latest_snapshot_age_hours",
    "previous_hours_from_retrieval_to_valid", "latest_hours_from_retrieval_to_valid",
)
CROSSWALK_FIELDS = (
    "snapshot_id", "kind", "district_code", "valid_time_utc", "mir_mm", "voronoi_mm",
    "mir_minus_voronoi_mm", "absolute_difference_mm", "mir_coverage_fraction",
    "voronoi_coverage_fraction", "coverage_difference_pp", "mir_rank", "voronoi_rank",
    "rank_delta", "districts_in_hourly_ranking",
)
DAILY_FIELDS = (
    "snapshot_id", "event_date", "district_code", "method", "initialization_utc",
    "lead_window_start_hour", "lead_window_end_hour", "complete_hour_count", "required_hour_count",
    "forecast_mm", "chirps_mm", "forecast_minus_chirps_mm", "minimum_coverage_fraction",
)
OBS_FIELDS = (
    "event_date", "district_code", "district_name", "chirps_mm", "chirps_coverage", "chirps_variant",
    "chirps_source_tiff", "chirps_band", "district_flood_source", "district_flood_source_rows",
    "dibi_parent_code", "dibi_parent_date_ids", "comparison_day_convention", "flood_record_scope",
)


def rainfall(rows, method=None):
    return (r for r in rows if r["variable"] == "precipitation"
            and (method is None or r["aggregation_method"] == method))


def event_contains(valid, event_day):
    day = datetime.combine(date.fromisoformat(event_day), time.min, timezone.utc)
    return day < ar.stamp(valid) <= day + 24 * ar.HOUR


def revisions(items):
    """Compare adjacent retrievals (live) or adjacent distinct initialization times (archive)."""
    groups = defaultdict(list)
    for meta, district, _ in items:
        kind = meta["kind"]
        if kind not in ("live", "single_run"):
            continue
        event = meta.get("event_date")
        for row in rainfall(district, "mir"):
            if kind == "single_run" and (
                not event or not event_contains(row["valid_time_utc"], event)
            ):
                continue
            code = row["district_code"]
            support = meta.get("revision_support_fingerprints", {}).get(code, "")
            groups[kind, event, code, row["valid_time_utc"], support].append((meta, row))
    result = []
    for (kind, event, code, valid, _), records in sorted(groups.items()):
        by_time = sorted(records, key=lambda pair: (
            ar.stamp(pair[0]["retrieval_completed_at_utc"]), pair[0]["snapshot_id"],
        ))
        if kind == "single_run":
            # Repeated retrievals of one initialization are not distinct model revisions.
            runs = {}
            for meta, row in by_time:
                runs.setdefault(meta["model_initialization_utc"], (meta, row))
            by_time = [runs[t] for t in sorted(runs)]
        for (old, a), (new, b) in zip(by_time, by_time[1:]):
            p, latest = a["value"], b["value"]
            change = latest - p if latest is not None and p is not None else None
            pa = ar.stamp(old["retrieval_completed_at_utc"])
            pb = ar.stamp(new["retrieval_completed_at_utc"])
            as_of = max(pa, pb)
            valid_stamp = ar.stamp(valid)
            result.append(dict(
                cohort=kind, event_date=event, district_code=code, valid_time_utc=valid, unit="mm",
                previous_snapshot_id=old["snapshot_id"], latest_snapshot_id=new["snapshot_id"],
                previous_retrieval_completed_at_utc=old["retrieval_completed_at_utc"],
                latest_retrieval_completed_at_utc=new["retrieval_completed_at_utc"],
                previous_initialization_utc=old["model_initialization_utc"],
                latest_initialization_utc=new["model_initialization_utc"], previous_forecast=p,
                latest_forecast=latest, revision_mm=change, absolute_revision_mm=abs(change) if change is not None else None,
                percent_revision=100 * (change / p) if change is not None and p > 0 else None,
                previous_model_lead_hours=a["model_lead_hours"], latest_model_lead_hours=b["model_lead_hours"],
                previous_snapshot_age_hours=(as_of - pa) / ar.HOUR, latest_snapshot_age_hours=(as_of - pb) / ar.HOUR,
                previous_hours_from_retrieval_to_valid=(valid_stamp - pa) / ar.HOUR,
                latest_hours_from_retrieval_to_valid=(valid_stamp - pb) / ar.HOUR,
            ))
    return result


def descending_ranks(by_district):
    values = sorted(by_district.items(), key=lambda x: (-x[1], x[0]))
    result = {}
    i = 0
    while i < len(values):
        j = i + 1
        while j < len(values) and abs(values[j][1] - values[i][1]) <= NUMERIC_TOLERANCE_MM:
            j += 1
        for code, _ in values[i:j]:
            result[code] = (i + 1 + j) / 2
        i = j
    return result


def crosswalk_comparison(meta, district):
    by_time = defaultdict(lambda: defaultdict(dict))
    for row in rainfall(district):
        if meta["kind"] == "single_run" and not event_contains(row["valid_time_utc"], meta["event_date"]):
            continue
        methods = by_time[row["valid_time_utc"]][row["district_code"]]
        method = row["aggregation_method"]
        if method in methods:
            raise ValueError("Duplicate district-hour method")
        methods[method] = row
    output = []
    for t, codes in sorted(by_time.items()):
        paired = {code: methods for code, methods in codes.items()
                  if all(m in methods and methods[m]["value"] is not None for m in ("mir", "voronoi"))}
        ranks = {m: descending_ranks({code: methods[m]["value"] for code, methods in paired.items()})
                 if len(paired) >= 2 else {} for m in ("mir", "voronoi")}
        for code, methods in sorted(codes.items()):
            mir, voronoi = (methods.get(key, {}) for key in ("mir", "voronoi"))
            a, b = mir.get("value"), voronoi.get("value")
            c, d = mir.get("coverage_fraction"), voronoi.get("coverage_fraction")
            diff = a - b if a is not None and b is not None else None
            ra, rb = (ranks[key].get(code) for key in ("mir", "voronoi"))
            output.append(dict(
                snapshot_id=meta["snapshot_id"], kind=meta["kind"], district_code=code, valid_time_utc=t,
                mir_mm=a, voronoi_mm=b, mir_minus_voronoi_mm=diff,
                absolute_difference_mm=abs(diff) if diff is not None else None,
                mir_coverage_fraction=c, voronoi_coverage_fraction=d,
                coverage_difference_pp=100 * (c - d) if c is not None and d is not None else None,
                mir_rank=ra, voronoi_rank=rb, rank_delta=ra - rb if ra is not None and rb is not None else None,
                districts_in_hourly_ranking=len(paired) if len(paired) >= 2 else 0,
            ))
    return output


def daily_values(meta, district, observations):
    event = meta["event_date"]
    by_key = defaultdict(dict)
    for row in rainfall(district):
        if event_contains(row["valid_time_utc"], event):
            series = by_key[row["district_code"], row["aggregation_method"]]
            if row["valid_time_utc"] in series:
                raise ValueError("Duplicate historical day timestamp")
            first, last = meta["lead_window_start_hour"], meta["lead_window_end_hour"]
            if not first < row["model_lead_hours"] <= last:
                raise ValueError("Historical event intervals do not match the declared model leads")
            series[row["valid_time_utc"]] = row
    result = []
    for observation in observations:
        code, ref = observation["district_code"], observation["chirps_mm"]
        for method in ("mir", "voronoi"):
            rows = list(by_key[code, method].values())
            valid = [r["value"] for r in rows if r["value"] is not None]
            total = math.fsum(valid) if len(valid) == 24 else None
            result.append(dict(
                snapshot_id=meta["snapshot_id"], event_date=event, district_code=code, method=method,
                initialization_utc=meta["model_initialization_utc"],
                lead_window_start_hour=meta["lead_window_start_hour"],
                lead_window_end_hour=meta["lead_window_end_hour"], complete_hour_count=len(valid),
                required_hour_count=24, forecast_mm=total, chirps_mm=ref,
                forecast_minus_chirps_mm=total - ref if total is not None else None,
                minimum_coverage_fraction=min((r["coverage_fraction"] for r in rows), default=0),
            ))
    return result


def summary(rows):
    differences = [r["absolute_difference_mm"] for r in rows if r["absolute_difference_mm"] is not None]
    coverage = [abs(r["coverage_difference_pp"]) for r in rows if r["coverage_difference_pp"] is not None]
    rankings = [r["rank_delta"] for r in rows if r["rank_delta"] is not None]
    return {
        "paired_district_hours": len(differences),
        "mean_absolute_difference_mm": fmean(differences) if differences else None,
        "max_absolute_difference_mm": max(differences, default=None),
        "max_absolute_coverage_difference_pp": max(coverage, default=None),
        "district_hours_ranked": len(rankings),
        "district_hours_with_rank_change": sum(r != 0 for r in rankings),
        "max_absolute_rank_change": max(map(abs, rankings), default=None),
    }


def analyze(root):
    items, cross, daily = [], [], []
    fingerprints = defaultdict(list)
    frozen = {}
    catalog = []
    observations = {}
    for path in ar.entries(root, kinds=("live", "single_run")):
        meta, district, quality = ar.verify_entry(path)
        links = defaultdict(list)
        for r in ar.read_csv((path / "crosswalk_mir.csv").read_bytes()):
            links[r["district_code"]].append((r["node_id"], float(r["coverage_weight"])))
        meta["revision_support_fingerprints"] = {k: ar.digest(ar.json_bytes(sorted(v))) for k, v in links.items()}
        items.append((meta, district, quality))
        frozen[path.name] = ar.digest((path / "file_hashes.json").read_bytes())
        if path.name != meta["snapshot_id"] or sum(x[0]["snapshot_id"] == path.name for x in items) != 1:
            raise ValueError("Duplicate archive identity")
        fingerprints[meta["kind"], quality["snapshot_content_fingerprint"]].append(path.name)
        compared = crosswalk_comparison(meta, district)
        cross.extend(compared)
        catalog.append({"snapshot_id": path.name, "kind": meta["kind"], "event_date": meta.get("event_date"),
                        "crosswalk": summary(compared), "quality_issues": quality["issues"]})
        if meta["kind"] == "single_run":
            context = json.loads((path / "observation_context.json").read_bytes())
            daily.extend(daily_values(meta, district, context["districts"]))
            for record in context["districts"]:
                obs = record | {k: context[k] for k in (
                    "chirps_variant", "chirps_source_tiff", "chirps_band", "comparison_day_convention",
                    "flood_record_scope",
                )}
                key = (obs["event_date"], obs["district_code"])
                if observations.setdefault(key, obs) != obs:
                    raise ValueError("Conflicting preserved observation context")
    if not items:
        raise ValueError("No live or historical snapshots to analyze")
    changed = revisions(items)
    stats = {
        "numeric_tolerance_mm_for_ranking_ties_and_change_count": NUMERIC_TOLERANCE_MM,
        "snapshots": dict(Counter(x[0]["kind"] for x in items)),
        "matching_content_distinct_retrievals": [ids for ids in fingerprints.values() if len(ids) > 1],
        "crosswalk_by_kind": {
            kind: summary([r for r in cross if r["kind"] == kind]) for kind in ("live", "single_run")
        },
        "revisions_by_kind": {
            kind: {
                "pairs": len(values), "comparable_rainfall_pairs": len(delta),
                "changed_pairs": sum(v > NUMERIC_TOLERANCE_MM for v in delta),
                "mean_absolute_revision_mm": fmean(delta) if delta else None,
                "max_absolute_revision_mm": max(delta, default=None),
            } for kind in ("live", "single_run")
            for values in ([r for r in changed if r["cohort"] == kind],)
            for delta in ([r["absolute_revision_mm"] for r in values if r["absolute_revision_mm"] is not None],)
        },
        "historical_complete_district_method_windows": sum(r["complete_hour_count"] == 24 for r in daily),
        "historical_total_district_method_windows": len(daily),
    }
    return ar.publish(root / ar.ARCHIVE / "quality_reports", ar.new_id("analysis"), {
        "summary.json": ar.json_bytes(stats), "snapshot_crosswalk_summary.json": ar.json_bytes(catalog),
        "input_entry_manifest_hashes.json": ar.json_bytes(frozen),
        "revisions.csv": ar.csv_bytes(REVISION_FIELDS, changed),
        "crosswalk_comparison.csv": ar.csv_bytes(CROSSWALK_FIELDS, cross),
        "historical_daily_comparisons.csv": ar.csv_bytes(DAILY_FIELDS, daily),
        "observations_and_reports.csv": ar.csv_bytes(OBS_FIELDS, (
            r | {"dibi_parent_date_ids": ";".join(r["dibi_parent_date_ids"])}
            for r in observations.values()
        )),
    }), stats
