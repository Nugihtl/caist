"""Audit reviewed flood evidence and label district-level 72-hour forecast windows."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import io
import json
from pathlib import Path

from config.settings import BOUNDARIES_FILE, ROOT_DIR


DEFAULT_EVIDENCE = ROOT_DIR / "data/processed/flood_evidence/bnpb_public_pilot_2026-12-06.csv"
EVIDENCE_FIELDS = ("evidence_id", "episode_id", "district_code", "kind",
                   "start_at", "end_at", "source", "note")
KINDS = ("onset", "observed_flood", "verified_clear")
WINDOW = timedelta(hours=72)


@dataclass(frozen=True)
class Evidence:
    evidence_id: str
    episode_id: str
    district_code: str
    kind: str
    start: datetime
    end: datetime


@dataclass(frozen=True)
class Label:
    value: int | None
    status: str
    evidence_ids: tuple[str, ...]
    episode_ids: tuple[str, ...]


def parse_timestamp(value: str) -> datetime:
    if "T" not in value:
        raise ValueError("Use an ISO 8601 date and time")
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("A timestamp needs a UTC offset")
    return stamp.astimezone(timezone.utc)


def csv_rows(raw: bytes, fields: tuple[str, ...]):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    if reader.fieldnames != list(fields):
        raise ValueError(f"Expected CSV header {','.join(fields)}")
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"CSV row {reader.line_num} has the wrong number of fields")
        yield reader.line_num, {name: value.strip() for name, value in row.items()}


def read_evidence(raw: bytes, district_codes: set[str]) -> list[Evidence]:
    records = []
    ids = set()
    for line, row in csv_rows(raw, EVIDENCE_FIELDS):
        try:
            evidence_id = row["evidence_id"]
            episode_id = row["episode_id"]
            district = row["district_code"]
            kind = row["kind"]
            if not evidence_id or evidence_id in ids:
                raise ValueError("Evidence IDs must be nonempty and unique")
            if district not in district_codes:
                raise ValueError(f"Unknown Stage 4 district code {district!r}")
            if kind not in KINDS:
                raise ValueError(f"Unknown evidence kind {kind!r}")
            if bool(episode_id) != (kind != "verified_clear"):
                raise ValueError("Flood observations need an episode ID; clear intervals leave it blank")
            if not row["source"] or not row["note"]:
                raise ValueError("A traceable source and review note are required")
            start = parse_timestamp(row["start_at"])
            end = parse_timestamp(row["end_at"])
            if end <= start:
                raise ValueError("The end must follow the start")
        except ValueError as exc:
            raise ValueError(f"Evidence row {line}: {exc}") from exc
        records.append(Evidence(evidence_id, episode_id, district, kind, start, end))
        ids.add(evidence_id)
    return records


def by_district(records: list[Evidence]) -> dict[str, list[Evidence]]:
    grouped = defaultdict(list)
    for record in records:
        grouped[record.district_code].append(record)
    return {code: sorted(group, key=lambda record: record.start) for code, group in grouped.items()}


def conflicts(records: list[Evidence]) -> list[tuple[str, str]]:
    clear = [item for item in records if item.kind == "verified_clear"]
    flood = [item for item in records if item.kind != "verified_clear"]
    return sorted((a.evidence_id, b.evidence_id) for a in clear for b in flood
                  if a.start < b.end and b.start < a.end)


def assess_window(records: list[Evidence], issued_at: datetime) -> Label:
    """Assess one district with records sorted by start time."""
    end = issued_at + WINDOW
    overlapping = [item for item in records if item.start < end and issued_at < item.end]
    issues = conflicts(overlapping)
    if issues:
        return Label(None, "conflicting_evidence", tuple(sorted({key for pair in issues for key in pair})), ())
    onsets = [item for item in overlapping if item.kind == "onset"
              and issued_at < item.start and item.end <= end]
    if onsets:
        return Label(1, "verified_onset", tuple(item.evidence_id for item in onsets),
                     tuple(sorted({item.episode_id for item in onsets})))
    flood = [item for item in overlapping if item.kind != "verified_clear"]
    if flood:
        return Label(None, "onset_unresolved", tuple(item.evidence_id for item in flood),
                     tuple(sorted({item.episode_id for item in flood})))

    covered_until = issued_at
    used = []
    for item in overlapping:
        if item.start > covered_until:
            break
        if item.end > covered_until:
            covered_until = item.end
            used.append(item.evidence_id)
        if covered_until >= end:
            return Label(0, "verified_clear", tuple(used), ())
    return Label(None, "coverage_incomplete", tuple(used), ())


def audit(boundary_raw: bytes, evidence_raw: bytes, windows_raw: bytes | None = None) -> dict:
    boundary = json.loads(boundary_raw)
    codes = [feature["properties"]["district_code"] for feature in boundary["features"]]
    if not codes or len(codes) != len(set(codes)):
        raise ValueError("District boundary codes must be unique and nonempty")
    code_set = set(codes)
    records = read_evidence(evidence_raw, code_set)
    grouped = by_district(records)
    counts = Counter(record.kind for record in records)
    conflicting = [pair for code in sorted(grouped) for pair in conflicts(grouped[code])]
    report = {
        "boundary_sha256": sha256(boundary_raw).hexdigest(),
        "evidence_sha256": sha256(evidence_raw).hexdigest(),
        "districts_in_scope": len(codes),
        "districts_with_evidence": sorted(grouped),
        "evidence_counts": {kind: counts[kind] for kind in KINDS},
        "district_onset_episodes": len({(r.district_code, r.episode_id) for r in records if r.kind == "onset"}),
        "conflicts": conflicting,
        "label_evidence_status": ("conflicts_to_review" if conflicting else
                                  "both_classes_need_evaluation" if counts["onset"] and counts["verified_clear"]
                                  else "missing_onsets_or_clear_coverage"),
    }
    if windows_raw is not None:
        windows = []
        seen = set()
        for line, row in csv_rows(windows_raw, ("district_code", "issued_at")):
            code = row["district_code"]
            try:
                issued_at = parse_timestamp(row["issued_at"])
                if code not in code_set or (code, issued_at) in seen:
                    raise ValueError(f"Unknown district or duplicate forecast origin {code!r}")
            except ValueError as exc:
                raise ValueError(f"Window row {line}: {exc}") from exc
            seen.add((code, issued_at))
            label = assess_window(grouped.get(code, []), issued_at)
            windows.append({"district_code": code, "issued_at": issued_at.isoformat(),
                            "valid_until": (issued_at + WINDOW).isoformat(), **asdict(label)})
        report["windows_sha256"] = sha256(windows_raw).hexdigest()
        report["window_status_counts"] = dict(Counter(row["status"] for row in windows))
        report["windows"] = windows
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, default=DEFAULT_EVIDENCE)
    parser.add_argument("--boundary", type=Path, default=BOUNDARIES_FILE)
    parser.add_argument("--windows", type=Path, help="Optional CSV of forecast district_code and issued_at")
    args = parser.parse_args(argv)
    try:
        report = audit(args.boundary.read_bytes(), args.evidence.read_bytes(),
                       args.windows.read_bytes() if args.windows else None)
    except (OSError, csv.Error, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))
    return int(bool(report["conflicts"]))


if __name__ == "__main__":
    raise SystemExit(main())
