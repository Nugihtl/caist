"""Read BNPB reports with a uniquely matched name and district in the ADM4 roster."""

from collections import defaultdict
from pathlib import Path
import re

from src.data.bmkg.storage import read_csv
from src.gis.village_boundaries import read_roster


EVENTS = Path("data/processed/kejadian_banjir_kecamatan_harian.csv")


def _name_key(name: str) -> str:
    return re.sub(r"[\W_]", "", name.casefold())


def report_days(registry: list[dict], events: list[dict], period: tuple[str, str] | None = None) -> dict:
    """Resolve historical positive mentions to one current ADM4 within a district."""
    keys = defaultdict(list)
    for row in registry:
        if row["verification_status"] == "VERIFIED":
            keys[row["adm3_code"], _name_key(row["desa_kelurahan_name"])].append(row["adm4_code"])
    cases = defaultdict(set)
    for row in events:
        district, day = row["district_code"], row["date"]
        if period is not None and not period[0] <= day <= period[1]:
            continue
        for name in row["matched_villages"].split(";"):
            possible = keys[district, _name_key(name)]
            if len(possible) == 1:
                cases[district, day].add(possible[0])
    return dict(cases)


def load_village_history(root: Path) -> dict | None:
    """Summarize known reported dates by ADM4. A missing source remains explicit."""
    try:
        events = read_csv((root / EVENTS).read_bytes())
        roster = read_roster(root)
        mentions = report_days(list(roster.values()), events)
    except (OSError, KeyError, TypeError, ValueError):
        return None

    by_code = defaultdict(set)
    for (_, day), codes in mentions.items():
        for code in codes:
            by_code[code].add(day)
    return {code: {"reported_days": len(days), "last_report": max(days)} for code, days in by_code.items()}
