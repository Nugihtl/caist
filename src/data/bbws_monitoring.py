"""Read public BBWS Citarum station observations inside the CAIST boundary."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import math

from shapely.geometry import Point


WIB = timezone(timedelta(hours=7), "WIB")
BASE = "https://sih3.wscitarum.id/api/monitoring/v2/list/hidrologi"
FEEDS = {"pch": f"{BASE}/pch", "pda": f"{BASE}/pda"}


@dataclass(frozen=True)
class Observation:
    station: str
    district: str
    observed_at: datetime
    rain_mm_per_day: float | None
    water_level_m: float | None
    discharge_m3_s: float | None


def number(value) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def observation_time(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    if len(value) <= 10:
        return None
    return stamp.astimezone(WIB) if stamp.utcoffset() is not None else stamp.replace(tzinfo=WIB)


def read_feed(raw: bytes, kind: str, scope) -> list[Observation]:
    if kind not in FEEDS:
        raise ValueError("Unknown SIH3 feed")
    document = json.loads(raw)
    if not isinstance(document, dict) or not isinstance(document.get("data"), list):
        raise ValueError("Unexpected SIH3 station list")
    stations = {}
    for item in document["data"]:
        if not isinstance(item, dict):
            raise ValueError("Unexpected SIH3 station item")
        coords = item.get("coordinates")
        if not isinstance(coords, dict):
            continue
        latitude, longitude = number(coords.get("latitude")), number(coords.get("longitude"))
        stamp = observation_time(item.get("time"))
        name = item.get("name")
        if (latitude is None or longitude is None or stamp is None
                or not isinstance(name, str) or not name.strip()):
            continue
        location = Point(longitude, latitude)
        matches = [props["district_name"] for props, polygon in scope.values() if polygon.covers(location)]
        if len(matches) != 1:
            continue
        rain = number(item.get("rainvol")) if kind == "pch" else None
        level = number(item.get("water_level")) if kind == "pda" else None
        flow = number(item.get("flow_rate")) if kind == "pda" else None
        rain = rain if rain is not None and rain >= 0 else None
        # The portal uses a zero in these two fields for unavailable readings.
        level = level if level is not None and level > 0 else None
        flow = flow if flow is not None and flow > 0 else None
        if rain is None and level is None and flow is None:
            continue
        key = str(item.get("id") or name), latitude, longitude
        previous = stations.get(key)
        if previous is None or stamp > previous.observed_at:
            stations[key] = Observation(name.strip(), matches[0], stamp, rain, level, flow)
    return sorted(stations.values(), key=lambda row: (row.district, row.station))
