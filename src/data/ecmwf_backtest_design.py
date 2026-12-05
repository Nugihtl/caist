"""Freeze V5 documentary cohorts, CHIRPS references and the historical request plan."""

from collections import Counter, defaultdict
from datetime import date, timedelta
import json
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio

from . import chirps_extraction as ch
from . import ecmwf_forecast_archive as ar
from . import ecmwf_grid_crosswalk as geo


OUTPUT = Path("data/CAIST_BACKTEST_V5")
EVENTS = Path("data/processed/kejadian_banjir_kecamatan_harian.csv")
UNMATCHED = Path("data/processed/audit_bnpb_tidak_tercocok.csv")
DIBI = Path("data/dibi_banjir_jawa_barat_2015_2026.csv")
VALIDATION = Path("data/processed/laporan_validasi_stage4.json")
PROTOCOL = Path("docs/ecmwf_backtesting_v5.md")
FIRST = "2024-03-16"
GROUP_GAP = 3
CHRONOLOGICAL_CUT = "2025-12-31"
SEED = "CAIST-V5-predeclared-1"
THRESHOLDS = (1, 10, 20, 50)
COHORTS = ("flood_associated", "ordinary_no_report", "wet_no_report")
GEOMETRY = ("grid_nodes.csv", "crosswalk_mir.csv", "crosswalk_voronoi.csv")
INVENTORY_FIELDS = (
    "event_id", "date", "district_code", "district_name", "parent_code", "reporting_level", "cohort",
    "source_flood_record", "source_row", "original_parent_conflict", "match_source",
    "dibi_parent_date_ids", "chirps_mm", "chirps_coverage", "antecedent_chirps_3day_mm",
    "climatology_mm", "elevation_mean_m", "slope_mean_deg", "season", "included",
    "reason", "historical_run_eligibility", "event_group", "chronological_era",
)


def minus(day, days):
    return (date.fromisoformat(day) - timedelta(days=days)).isoformat()


def report_radius(days, radius=GROUP_GAP):
    return {minus(d, n) for d in days for n in range(-radius, radius + 1)}


def season(day):
    return "Nov-Apr" if int(day[5:7]) in (11, 12, 1, 2, 3, 4) else "May-Oct"


def grouped_dates(dates):
    result, last = {}, None
    for d in sorted(set(dates)):
        if last is None or minus(d, GROUP_GAP) > last:
            group = f"regional_{d}"
        result[d] = group
        last = d
    return result


def read_table(root, path):
    return pd.read_csv(root / path, dtype=str, keep_default_na=False)


def frozen_geometry(root):
    entry = root / ar.ARCHIVE / "snapshots" / ar.BASELINE_ID
    files = ar.verified_files(entry)
    inputs = json.loads(files["metadata/input_hashes.json"])
    if inputs[geo.BOUNDARY.as_posix()]["digest"] != ch._sha256(root / geo.BOUNDARY):
        raise ValueError("Canonical boundaries differ from the authenticated V4 crosswalk")
    frozen = {name: files[name] for name in GEOMETRY}
    weights = weight_table(frozen)
    stats = [len(ar.read_csv(frozen[n])) for n in GEOMETRY]
    if stats != [72, 294, 291] or len({code for code, _ in weights}) != 80:
        raise ValueError("Unexpected frozen V4 geometry inventory")
    return frozen, ar.digest((entry / "file_hashes.json").read_bytes())


def weight_table(files):
    weights = defaultdict(dict)
    for method in geo.METHODS:
        for r in ar.read_csv(files[f"crosswalk_{method}.csv"]):
            links = weights[r["district_code"], method]
            n, weight = r["node_id"], float(r["coverage_weight"])
            if n in links or not np.isfinite(weight) or weight <= 0 or r["method"] != method:
                raise ValueError("Invalid frozen crosswalk link")
            links[n] = weight
    if any(abs(sum(p.values()) - 1) > geo.WEIGHT_TOLERANCE for p in weights.values()):
        raise ValueError("Invalid frozen crosswalk coverage")
    return weights


def extract_reference(root, admin):
    """Reproduce the validated affine/area workflow in memory without publishing Stage 4 files."""
    existing = pd.read_csv(root / ch.OUTPUT / ch.DAILY_CSV, usecols=[
        "kecamatan_id", "date", ch.WEIGHTED, "coverage_fraction",
    ], dtype={"kecamatan_id": str})
    if existing.duplicated(["kecamatan_id", "date"]).any():
        raise ValueError("Duplicate keys in validated CHIRPS extraction")
    historical = existing[(existing.date < "2024-01-01") & (existing.coverage_fraction >= 1 - 1e-8)].copy()
    climate = historical.groupby(["kecamatan_id", historical.date.str[5:7]])[ch.WEIGHTED].mean().to_dict()
    dates = existing.loc[existing.date >= "2024-01-01", "date"]
    catalog = json.loads((root / ch.OUTPUT / ch.METADATA_JSON).read_bytes())
    hashes = {row["file"]: row["sha256"] for row in catalog["inputs"]}
    end = dates.max()
    available = pd.date_range("2024-01-01", end)
    grid, zones, frames, metadata = None, None, [], []
    with rasterio.Env(GDAL_PAM_ENABLED="NO", PROJ_NETWORK="OFF"):
        for y in sorted(set(available.year)):
            candidates = sorted((root / "data").glob(f"*chirps*v3*daily*rnl*{y}.tif"))
            if len(candidates) != 1:
                raise ValueError(f"Expected one CHIRPS DAILY_RNL TIFF for {y}")
            path = candidates[0]
            grid, yr = ch._read_year(path, available[available.year == y], grid)
            rel = path.relative_to(root).as_posix()
            if hashes.get(rel) != yr.metadata["sha256"]:
                raise ValueError(f"CHIRPS source differs from validated extraction: {rel}")
            metadata.append(yr.metadata | {"path": rel, "crs": str(grid.crs),
                                          "resolution_degrees": [abs(grid.transform.a), abs(grid.transform.e)]})
            if zones is None:
                zones = ch._zones(admin, grid)
            frames.extend(pd.DataFrame({"district_code": code, "date": yr.dates.strftime("%Y-%m-%d"),
                                         **ch._aggregate(zone, yr)})
                          for code, zone in zip(admin.index, zones, strict=True))
    df = pd.concat(frames, ignore_index=True)
    paired = df.merge(existing, left_on=["district_code", "date"], right_on=["kecamatan_id", "date"],
                      suffixes=("", "_stored"), validate="one_to_one")
    if (len(paired) != len(df) or len(df) != len(available) * len(admin)
            or not np.allclose(paired[ch.WEIGHTED], paired[ch.WEIGHTED + "_stored"], rtol=0, atol=1e-8,
                               equal_nan=True)
            or not np.allclose(paired.coverage_fraction, paired.coverage_fraction_stored, rtol=0, atol=1e-8)):
        raise ValueError("Raster recomputation differs from validated CHIRPS district-day results")
    complete = (df.coverage_fraction >= 1 - 1e-8) & df[ch.WEIGHTED].notna()
    available_days = sorted(df[complete].groupby("date").size().loc[lambda size: size == len(admin)].index)
    if not available_days or available_days[-1] < FIRST:
        raise ValueError("No fully covered region-wide CHIRPS dates in the study interval")
    reference = {(r.district_code, r.date): (r.rainfall_area_weighted_mm_day, r.coverage_fraction)
                 for r in df.itertuples() if r.coverage_fraction >= 1 - 1e-8
                 and np.isfinite(r.rainfall_area_weighted_mm_day)}
    return reference, climate, set(available_days), metadata, float(
        (paired[ch.WEIGHTED] - paired[ch.WEIGHTED + "_stored"]).abs().max())


def documentary_inventory(root, admin, end):
    district = read_table(root, EVENTS).to_dict("records")
    bnpb = read_table(root, UNMATCHED).to_dict("records")
    dibi = read_table(root, DIBI).to_dict("records")
    parent_ids = set(admin.parent_code)
    if len({(r["district_code"], r["date"]) for r in district}) != len(district):
        raise ValueError("Duplicate Stage 4 flood district-day keys")
    dibi_parent = defaultdict(list)
    dates = {r["date"] for r in district if r["date"]}
    evidence = []
    for r in dibi:
        when, code = r["Tanggal / Waktu Kejadian"], r["Kode Kabupaten"]
        day = when[:10]
        if r["Nama Kejadian"] != "Banjir" or not minus(FIRST, 3) <= day <= minus(end, -3):
            continue
        level = "regency_city" if len(code) == 5 else "province" if code in ("32", "") and not r["Kabupaten"] \
            else "unknown_or_ambiguous"
        target = code in parent_ids or level != "regency_city"
        if target:
            dates.add(day)
        if code in parent_ids and level == "regency_city":
            dibi_parent[code, day].append(r["id"])
        evidence.append(dict(source=DIBI.name, source_id=r["id"], date=day, original_time_text=when,
                             reporting_level=level, original_parent_code=code, district_codes="",
                             reason="report_screen_only" if target else "known_outside_region"))
    for r in bnpb:
        day = r["date"]
        if not minus(FIRST, 3) <= day <= minus(end, -3):
            continue
        matched = bool(r["matched_district_codes"] and r["match_status"] == "matched")
        target = r["parent_code"] in parent_ids or matched or not r["parent_code"]
        if target:
            dates.add(day)
        evidence.append(dict(source=r["source_file"], source_id=r["source_row"], date=day, original_time_text="",
                             reporting_level="district_matched_by_stage4" if matched else "unknown_or_ambiguous",
                             original_parent_code=r["parent_code"], district_codes=r["matched_district_codes"],
                             reason="stage4_matched" if matched else r["match_status"]))
    return district, evidence, dibi_parent, dates


def pick_controls(reference, dates, blocked, parents):
    """At most one independently pre-ranked candidate per year/parent/season/cohort."""
    strata = defaultdict(list)
    for (code, day), (value, _) in reference.items():
        if day < FIRST or day not in dates or day in blocked:
            continue
        kind = COHORTS[1] if value < 10 else COHORTS[2] if value >= 20 else None
        if kind:
            key = kind, day[:4], parents[code], season(day)
            rank = ar.digest(f"{SEED}|{kind}|{code}|{day}".encode())
            strata[key].append((rank, code, day))
    used, selected, audit = set(), [], []
    for year in sorted({d[:4] for d in dates if d >= FIRST}):
        for parent in sorted(set(parents.values())):
            for phase in ("May-Oct", "Nov-Apr"):
                for kind in COHORTS[1:]:
                    options = sorted(strata[kind, year, parent, phase])
                    eligible = next((x for x in options if x[2] not in used), None)
                    audit.append(dict(cohort=kind, year=year, parent_code=parent, season=phase,
                                      candidates=len(options), chosen_district=eligible[1] if eligible else None,
                                      chosen_date=eligible[2] if eligible else None,
                                      reason="deterministic_SHA256_selection" if eligible else "no_eligible_spaced_control"))
                    if eligible:
                        _, code, day = eligible
                        used.update(report_radius([day]))
                        selected.append((kind, code, day))
    return selected, audit


def build_plan(rows, weights):
    runs = defaultdict(set)
    for r in rows:
        if r["included"]:
            for offset in (0, 1, 2):
                runs[minus(r["date"], offset)].add(r["district_code"])
    return {day: {"districts": sorted(codes), "nodes": sorted({
        n for code in codes for m in geo.METHODS for n in weights[code, m]
    })} for day, codes in sorted(runs.items())}


def prepare(root):
    frozen, freeze_hash = frozen_geometry(root)
    admin = geo.load_boundaries(root / geo.BOUNDARY)
    parents = admin.parent_code.to_dict()
    reference, climate, complete_days, rasters, error = extract_reference(root, admin)
    latest = max(complete_days)
    district, evidence, dibi, blocked = documentary_inventory(root, admin, latest)
    terrain = read_table(root, ch.STATIC).set_index("district_code")
    rows = []

    def entry(kind, c, d, source=None):
        p = parents[c]
        val, cov = reference.get((c, d), (None, None))
        prior = [reference.get((c, minus(d, i)), (None, None))[0] for i in (1, 2, 3)]
        eligibility = FIRST <= d <= latest and d in complete_days and val is not None
        reason = ("documented_stage4_rbi_match" if source else "stratified_no_report_not_verified_nonflood")
        if not eligibility:
            reason = "outside_three_lead_study_dates" if not FIRST <= d <= latest else "incomplete_chirps_coverage"
        return dict(
            event_id=f"{kind}:{c}:{d}", date=d, district_code=c, district_name=admin.district_name[c],
            parent_code=p, reporting_level="district_matched_by_stage4" if source else "none_documented",
            cohort=kind, source_flood_record=source["source_files"] if source else None,
            source_row=source["source_rows"] if source else None,
            original_parent_conflict=source["source_parent_conflicts"] if source else None,
            match_source=source["match_sources"] if source else None,
            dibi_parent_date_ids=";".join(sorted(set(dibi[p, d]))), chirps_mm=val, chirps_coverage=cov,
            antecedent_chirps_3day_mm=sum(prior) if all(x is not None for x in prior) else None,
            climatology_mm=climate.get((c, d[5:7])),
            elevation_mean_m=float(terrain.loc[c, "elevation_mean_m"]),
            slope_mean_deg=float(terrain.loc[c, "slope_mean_deg"]), season=season(d),
            included=eligibility, reason=reason,
            historical_run_eligibility="documented_calendar_range_not_guaranteed" if eligibility else "ineligible",
            event_group=None, chronological_era=None,
        )

    rows.extend(entry(COHORTS[0], r["district_code"], r["date"], r) for r in district if r["date"] >= "2024-03-01")
    chosen, control_audit = pick_controls(reference, complete_days, report_radius(blocked), parents)
    rows.extend(entry(kind, c, when) for kind, c, when in chosen)
    group = grouped_dates(r["date"] for r in rows if r["included"])
    end_group = {gid: when for when, gid in sorted(group.items())}
    for r in rows:
        if r["included"]:
            g = r["event_group"] = group[r["date"]]
            r["chronological_era"] = "early" if end_group[g] <= CHRONOLOGICAL_CUT else "late"
    plan = build_plan(rows, weight_table(frozen))
    info = dict(
        first_date=FIRST, last_date=latest, dates_with_complete_regional_chirps=len(complete_days),
        selected=Counter(r["cohort"] for r in rows if r["included"]),
        event_groups=Counter({k: len({r["event_group"] for r in rows if r["included"] and r["cohort"] == k})
                              for k in COHORTS}),
        planned_initializations=len(plan),
        planned_fractional_volume_locations=sum(len(v["nodes"]) for v in plan.values()),
        planned_http_batches_upper_bound=sum((len(v["nodes"]) + 9) // 10 for v in plan.values()),
        max_chirps_reproduction_error_mm=error, raster_metadata=rasters,
        v4_frozen_manifest_sha256=freeze_hash, thresholds_mm=THRESHOLDS,
        stage4_validation_status=json.loads((root / VALIDATION).read_bytes())["status"],
        raw_bnpb_workbooks_present=sorted(p.name for p in (root / "data/raw/bnpb").glob("*.xlsx")),
    )
    if info["stage4_validation_status"] != "passed":
        raise ValueError("Stage 4 validation report did not pass")
    support = {c: admin.district_name[c] for c in sorted(admin.index)}
    files = frozen | {
        "protocol.md": (root / PROTOCOL).read_bytes(),
        "design_metadata.json": ar.json_bytes(info),
        "district_roster.json": ar.json_bytes(support),
        "request_plan.json": ar.json_bytes(plan),
        "sample_selection_audit.csv": ar.csv_bytes(INVENTORY_FIELDS, rows),
        "event_inventory.csv": ar.csv_bytes(INVENTORY_FIELDS, (r for r in rows if r["cohort"] == COHORTS[0])),
        "control_period_inventory.csv": ar.csv_bytes(INVENTORY_FIELDS, (r for r in rows if r["cohort"] != COHORTS[0])),
        "control_strata.csv": ar.csv_bytes(list(control_audit[0]), control_audit),
        "documentary_reporting_inventory.csv": ar.csv_bytes(list(evidence[0]), evidence),
        "input_hashes.json": ar.json_bytes({p.as_posix(): ch._sha256(root / p) for p in (
            geo.BOUNDARY, EVENTS, UNMATCHED, DIBI, VALIDATION, ch.STATIC, ch.OUTPUT / ch.DAILY_CSV,
            ch.OUTPUT / ch.METADATA_JSON, PROTOCOL,
        )} | {r["path"]: r["sha256"] for r in rasters}),
    }
    out = ar.publish(root / OUTPUT / ar.new_id("study"), "design", files)
    return out.parent, info
