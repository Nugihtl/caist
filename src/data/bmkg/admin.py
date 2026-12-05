"""Versioned administrative evidence; never derive village codes from names."""

from collections import Counter
import json
import math
import os
import re
from urllib.parse import urlsplit

from .nowcast import districts
from .storage import BOUNDARY, PROCESSED, RAW, csv_bytes, digest, json_bytes
from .storage import publish, read_bundle, read_csv, relative_path, run_id, safe_name


CURRENT = "300.2.2-2138/2025 as amended by 300.2.2-2430/2025"
HISTORICAL = "100.1.1-6117/2022"
REGISTRY = "adm4_registry.csv"
AUDIT = "adm4_registry_audit.json"
ADM4 = re.compile(r"32\.\d{2}\.\d{2}\.[123]\d{3}")
REGISTRY_FIELDS = ["adm1_code", "adm1_name", "adm2_code", "adm2_name", "adm3_code",
                   "kecamatan_name", "adm4_code", "desa_kelurahan_name", "latitude", "longitude",
                   "source_document", "source_version", "verification_status"]
IDENTITY = [("adm1", "adm1_code"), ("adm2", "adm2_code"), ("adm3", "adm3_code"), ("adm4", "adm4_code"),
            ("provinsi", "adm1_name"), ("kotkab", "adm2_name"), ("kecamatan", "kecamatan_name"),
            ("desa", "desa_kelurahan_name")]
COMPARISON_FIELDS = ["adm4_code", "adm3_code_2022", "adm3_code_2025",
                     "name_2022", "name_2025", "status"]


def name(value):
    return " ".join(value.casefold().split())


def parent_name(value):
    return re.sub(r"^(kabupaten|kab\.|kota)\s+", "", name(value))


def place_name(code, value):
    normalized = name(value)
    # Both renames retain their administrative codes in Kepmendagri 300.2.2-2138/2025.
    if code == "32.73.10" and normalized == "astana anyar":
        return "astanaanyar"
    if code == "32.73.23.1004" and normalized == "mekarmulya":
        return "mekar jaya"
    return normalized


def official_ref(url):
    split = urlsplit(url)
    host = split.hostname or ""
    return (split.scheme == "https" and not split.username and not split.password
            and (host.endswith(".kemendagri.go.id") or host == "peraturan.bpk.go.id"))


def point(lat, lon):
    try:
        x, y = float(lon), float(lat)
    except (ValueError, TypeError) as exc:
        raise ValueError("Missing or invalid coordinates") from exc
    if not (math.isfinite(x) and math.isfinite(y) and 105 < x < 110 and -9 < y < -5):
        raise ValueError("Coordinates outside West Java bounds")
    return x, y


def check_parent(row, stage):
    code = row["adm3_code"]
    if code not in stage:
        return "unmapped_stage4_adm3"
    props = stage[code][0]
    if row["adm2_code"] != props["parent_code"] or row["adm1_code"] != "32":
        return "parent_code_mismatch"
    if (parent_name(row["adm2_name"]) != parent_name(props["parent_name"])
            or (name(row["adm2_name"]).startswith("kota ") != code.startswith(("32.73.", "32.77.")))
            or name(row["adm1_name"]) != name(props["province_name"])
            or place_name(code, row["kecamatan_name"]) != place_name(code, props["district_name"])):
        return "parent_name_mismatch"
    return None


def assess(stage, inventory, totals, version, source):
    """Validate scoped extracts, including independent official counts per ADM3."""
    errors, valid = [], {}
    matches, declared = set(), {}
    duplicates = {code for code, n in Counter(r.get("adm4_code") for r in inventory).items() if n > 1}
    district_dupes = {code for code, n in Counter(r.get("adm3_code") for r in totals).items() if n > 1}
    for r in totals:
        code = r.get("adm3_code")
        try:
            error = check_parent(r, stage)
            count = int(r["expected_adm4"])
            if code in district_dupes or count < 1:
                error = error or "duplicate_district_or_invalid_count"
        except (KeyError, ValueError, TypeError):
            error = "malformed_district_total"
        if error:
            errors.append({"version": version, "adm3_code": code, "reason": error})
        else:
            declared[code] = count
            matches.add(code)
    for r in inventory:
        code, parent = r.get("adm4_code"), r.get("adm3_code")
        try:
            error = check_parent(r, stage)
            if not ADM4.fullmatch(code or "") or code.rsplit(".", 1)[0] != parent:
                error = "adm4_parent_mismatch"
            elif code in duplicates:
                error = "duplicate_adm4"
            elif not r["desa_kelurahan_name"].strip():
                error = "missing_adm4_name"
            if r.get("latitude") or r.get("longitude"):
                point(r.get("latitude"), r.get("longitude"))
        except (KeyError, ValueError, TypeError):
            error = "invalid_or_incomplete_adm4_row"
        if error:
            errors.append({"version": version, "adm3_code": parent, "adm4_code": code, "reason": error})
        else:
            valid[code] = {k: r.get(k) or None for k in REGISTRY_FIELDS} | {
                "source_document": source, "source_version": version, "verification_status": "CANDIDATE",
            }
    counts = Counter(r["adm3_code"] for r in valid.values())
    for code in sorted(stage):
        if code not in declared or counts[code] != declared[code]:
            errors.append({"version": version, "adm3_code": code,
                           "reason": "missing_official_adm3_count" if code not in declared else "adm4_count_mismatch",
                           "expected": declared.get(code), "found": counts[code]})
    return valid, matches, declared, errors, sorted(d for d in duplicates if d is not None)


def compare(old, new, *, complete):
    rows = []
    for code in sorted(old.keys() | new.keys()):
        a, b = old.get(code, {}), new.get(code, {})
        a_name, b_name = a.get("desa_kelurahan_name"), b.get("desa_kelurahan_name")
        if not complete:
            status = "COMPARISON_INCOMPLETE"
        elif not a:
            status = "2025_ONLY"
        elif not b:
            status = "2022_ONLY"
        elif any(name(a[k]) != name(b[k]) for _, k in IDENTITY):
            status = "NAME_CHANGED_SAME_CODE"
        else:
            status = "UNCHANGED"
        rows.append(dict(adm4_code=code, adm3_code_2022=a.get("adm3_code"), adm3_code_2025=b.get("adm3_code"),
                         name_2022=a_name, name_2025=b_name, status=status))
    return rows


def evidence_state(files):
    """Check provenance binding, not the truth of the reviewer's transcription."""
    manifest = json.loads(files.get("evidence.json", b"{}"))
    error = []
    for key, version in (("current", CURRENT), ("historical", HISTORICAL)):
        ev = manifest.get(key, {})
        if (not official_ref(ev.get("official_reference", "")) or ev.get("version") != version
                or not ev.get("review_notes") or not ev.get("reviewer")
                or not ev.get("identity_source") or not ev.get("count_source")):
            error.append(f"{key}: missing reviewed, versioned official identity/count provenance")
            continue
        required = [ev["identity_source"], ev["count_source"], key + "_adm4.csv", key + "_counts.csv"]
        if key == "current":
            required.append(ev.get("amendment_source"))
        if any(not k or k not in files or digest(files[k]) != ev.get("sha256", {}).get(k)
               for k in required):
            error.append(f"{key}: missing or mismatched source/extract SHA-256")
    return manifest, error


def build_audit(boundary, files):
    stage = districts(boundary)
    evidence, problems = evidence_state(files)
    sources = json.loads(files.get("source_checks.json", b"{}"))
    results = {}
    for key, version in (("current", CURRENT), ("historical", HISTORICAL)):
        docs = evidence.get(key, {})
        vals = read_csv(files[key + "_adm4.csv"]) if key + "_adm4.csv" in files else []
        totals = read_csv(files[key + "_counts.csv"]) if key + "_counts.csv" in files else []
        results[key] = assess(stage, vals, totals, version, docs.get("official_reference"))
    candidates, matched, declared, current_issues, duplicates = results["current"]
    previous, previous_matched, previous_counts, previous_issues, previous_dupes = results["historical"]
    complete = not (problems or current_issues or previous_issues)
    comparison = compare(previous, candidates, complete=complete)
    accepted = [{**r, "verification_status": "VERIFIED"} for _, r in sorted(candidates.items())] if complete else []
    audit = {
        "status": "VERIFIED" if complete else "BLOCKED", "current_version": CURRENT, "historical_version": HISTORICAL,
        "stage4_sha256": digest(boundary), "districts_expected": len(stage),
        "districts_matched": len(matched), "historical_districts_matched": len(previous_matched),
        "missing_districts": sorted(stage.keys() - matched), "current_candidate_adm4": len(candidates),
        "historical_candidate_adm4": len(previous), "verified_adm4": len(accepted),
        "official_adm4_total": sum(declared.values()) if len(declared) == len(stage) else None,
        "duplicate_adm4_codes": duplicates, "historical_duplicate_adm4_codes": previous_dupes,
        "unresolved_rows": len(current_issues) + len(previous_issues), "provenance_blockers": problems,
        "comparison_status": "COMPLETE" if complete else "INCOMPLETE",
        "comparison_counts": dict(Counter(r["status"] for r in comparison)),
        "source_checks": sources,
    }
    found = Counter(r["adm3_code"] for r in candidates.values())
    old_found = Counter(r["adm3_code"] for r in previous.values())
    district_table = [{"adm3_code": code, "adm2_code": p["parent_code"], "kecamatan_name": p["district_name"],
                       "expected_2025": declared.get(code), "candidate_2025": found[code],
                       "verified_2025": found[code] if complete else 0, "expected_2022": previous_counts.get(code),
                       "candidate_2022": old_found[code]} for code, (p, _) in sorted(stage.items())]
    out = {
        AUDIT: json_bytes(audit),
        "adm4_unresolved.csv": csv_bytes(current_issues + previous_issues,
                                         ["version", "adm3_code", "adm4_code", "reason", "expected", "found"]),
        "adm4_code_version_comparison.csv": csv_bytes(comparison, COMPARISON_FIELDS),
        "adm4_district_inventory.csv": csv_bytes(district_table, list(district_table[0])),
        "adm4_registry_candidates.csv": csv_bytes([r for _, r in sorted(candidates.items())], REGISTRY_FIELDS),
    }
    if accepted:
        out[REGISTRY] = csv_bytes(accepted, REGISTRY_FIELDS)
    return out


def audit(root, source_dir=None):
    boundary = (root / BOUNDARY).read_bytes()
    files = {}
    if source_dir is not None:
        entries = [p for p in source_dir.rglob("*") if p.is_file()]
        for path in entries:
            key = path.relative_to(source_dir).as_posix()
            relative_path(key)
            files[key] = path.read_bytes()
    view = build_audit(boundary, files)
    aid = run_id("admin")
    publish(root / RAW / "admin/audits", aid, {"stage4.geojson": boundary,
                                             **{"evidence/" + k: v for k, v in files.items()}})
    target = publish(root / PROCESSED / "admin", aid, view)
    # Expose the requested stable path for the first passing registry. Later revisions remain versioned.
    if REGISTRY in view:
        fixed = root / PROCESSED / REGISTRY
        if not fixed.exists():
            try:
                os.link(target / REGISTRY, fixed)
            except FileExistsError:
                pass
    return aid, json.loads(view[AUDIT])


def verify(root, aid):
    aid = safe_name(aid)
    files = read_bundle(root / RAW / "admin/audits" / aid)
    view = read_bundle(root / PROCESSED / "admin" / aid)
    if build_audit(files["stage4.geojson"], {
        k.removeprefix("evidence/"): v for k, v in files.items() if k.startswith("evidence/")
    }) != view:
        raise ValueError("Administrative audit does not reproduce from evidence")
    return view
