"""Command-line entry points; preflight and validation never issue HTTP."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

import requests

from . import admin, nowcast, weather
from .http import Client, Deferred, RATE
from .storage import ATTRIBUTION, BOUNDARY, PROCESSED, RAW, collector_lock, digest, read_bundle, read_csv, safe_name


def preflight(root):
    boundary = (root / BOUNDARY).read_bytes()
    stage = nowcast.districts(boundary)
    info = {
        "source": ATTRIBUTION, "network": False, "writes": False, "requests_per_minute": RATE,
        "stage4_sha256": digest(boundary), "stage4_districts": len(stage),
        "districts_by_adm2": dict(Counter(p["parent_code"] for p, _ in stage.values())),
        "archive_root": RAW.as_posix(), "processed_root": PROCESSED.as_posix(),
    }
    return info


def verify_run(root, product, id_):
    folders = {"weather": weather, "nowcast": nowcast}
    return folders[product].validate(root, root / RAW / product / "runs" / safe_name(id_))


def report(root):
    """Replay completed views; detect duplicate/conflicting forecast keys across runs."""
    out = {"source": ATTRIBUTION, "admin_audits": {}, "runs": {}, "incomplete_runs": []}
    signatures = defaultdict(Counter)
    for path in sorted((root / PROCESSED / "admin").glob("admin_*")):
        out["admin_audits"][path.name] = json.loads(admin.verify(root, path.name)[admin.AUDIT])
    for product in ("weather", "nowcast"):
        for path in sorted((root / RAW / product / "runs").glob("*")):
            if not (path / "plan").is_dir():
                continue
            target = root / PROCESSED / product / path.name
            if not target.is_dir():
                out["incomplete_runs"].append(path.name)
                continue
            quality = verify_run(root, product, path.name)
            out["runs"][path.name] = quality
            if product == "weather":
                # Compare all run scopes but do not collapse their retrieval provenance.
                for row in read_csv(read_bundle(target)["weather_forecast.csv"]):
                    signatures[tuple(row[k] for k in weather.KEY)][row["record_sha256"]] += 1
    out["forecast_key_audit"] = {
        "distinct_keys": len(signatures),
        "identical_repeated_rows": sum(sum(n - 1 for n in group.values()) for group in signatures.values()),
        "conflicting_keys": [key for key, group in sorted(signatures.items()) if len(group) > 1],
    }
    return out


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group(required=True)
    for action in ("preflight", "audit-admin", "smoke-test", "collect-weather",
                   "collect-nowcast", "validate", "report"):
        group.add_argument("--" + action, action="store_true")
    p.add_argument("--source-dir", type=Path, help="reviewed evidence folder for --audit-admin")
    p.add_argument("--admin-id", help="passing immutable administrative audit ID")
    p.add_argument("--smoke-id", help="passing smoke ID for --collect-weather")
    p.add_argument("--run-id", help="resume existing run, or select a run for validation")
    p.add_argument("--historical-probe", type=Path,
                   help="diagnostic --smoke-test using reviewed 2022 evidence; cannot open the bulk gate")
    p.add_argument("--dry-run", action="store_true", help="offline only; do not create any output")
    return p


def main(root, argv=None):
    args = parser().parse_args(argv)
    try:
        if args.historical_probe and not args.smoke_test:
            raise ValueError("--historical-probe is only available with --smoke-test")
        if args.dry_run or args.preflight:
            result = preflight(root)
            if args.admin_id:
                result["admin_status"] = json.loads(admin.verify(root, args.admin_id)[admin.AUDIT])["status"]
            code = 0
        elif args.audit_admin:
            aid, result = admin.audit(root, args.source_dir)
            result = {"admin_id": aid, **result}
            code = 0 if result["status"] == "VERIFIED" else 2
        elif args.report or args.validate:
            if args.run_id:
                name = safe_name(args.run_id)
                product = "nowcast" if name.startswith("nowcast_") else "weather"
                result = (json.loads(admin.verify(root, name)[admin.AUDIT]) if name.startswith("admin_")
                          else verify_run(root, product, name))
            else:
                result = report(root)
            code = 0
        else:
            impact = args.collect_nowcast
            product = "nowcast" if impact else "weather"
            kind = "nowcast" if impact else ("historical_probe" if args.historical_probe else
                                             "smoke" if args.smoke_test else "weather")
            module = nowcast if impact else weather
            with collector_lock(root / RAW), requests.Session() as session:
                if args.run_id:
                    rid = safe_name(args.run_id)
                    kind = "historical_probe" if args.smoke_test and rid.startswith("historical_probe_") else kind
                    if not rid.startswith(kind + "_"):
                        raise ValueError(f"{rid} does not belong to this command")
                    path = root / RAW / product / "runs" / rid
                    plan = json.loads(read_bundle(path / "plan")["manifest.json"])
                    if not impact and plan.get("kind") != kind:
                        raise ValueError("Run kind differs from its manifest")
                elif impact:
                    path = nowcast.new_run(root)
                else:
                    path = weather.new_run(root, args.admin_id, kind, smoke_id=args.smoke_id,
                                           historical=args.historical_probe)
                print(f"Run: {path.name}", file=sys.stderr, flush=True)
                if not (root / PROCESSED / product / path.name).exists():
                    module.collect(root, path, Client(session))
                quality = module.validate(root, path, write=True)
                result = {"run_id": path.name, **quality}
                code = 0 if (
                    not quality.get("failed_rows", 0) and not quality.get("failed_or_unattempted_adm4", 0)
                    and (kind != "smoke" or quality["smoke_passed"])
                ) else 2
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return code
    except (OSError, KeyError, ValueError) as exc:
        prefix = "Deferred; resume using --run-id" if isinstance(exc, Deferred) else "BMKG stopped"
        print(f"{prefix}: {exc}", file=sys.stderr)
        return 2
