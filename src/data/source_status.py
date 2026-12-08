"""Read availability of the weather archives and inputs used by CAIST."""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from config.settings import ROOT_DIR
from src.data import h1_village_ffws as ffws
from src.data.bmkg.ui_reader import load_latest_weather
from src.data.ecmwf_forecast_archive import stamp
from src.data.ecmwf_grid_acquisition import JAKARTA
from src.data.ecmwf_rainfall_reader import h1_start, load_latest_rainfall, load_village_h1_rainfall
from src.ml.h1_unified import load_model


SourceStatus = tuple[str, str]
_READ_ERRORS = (OSError, KeyError, TypeError, ValueError)


def _wib(value: datetime) -> str:
    return value.astimezone(JAKARTA).strftime("%d/%m/%Y %H.%M WIB")


def _coverage_status(available: int, expected: int) -> str:
    if not available:
        return "Belum tersedia"
    return "Sebagian tersedia" if available < expected else "Tersedia"


def _checked(reader: Callable[[], SourceStatus], detail: str) -> SourceStatus:
    try:
        return reader()
    except _READ_ERRORS:
        return "Gagal dibaca", detail


def _bmkg_status(root: Path, now: datetime) -> SourceStatus:
    archive = load_latest_weather(root)
    if archive is None:
        return "Belum tersedia", "Arsip prakiraan cuaca lokal belum tersedia."
    quality = archive["quality"]
    available = quality["accepted_adm4"]
    expected = quality["requested_adm4"]
    coverage = f"{available}/{expected} desa dan kelurahan pada arsip terakhir."
    last_valid = quality["last_valid_utc"]
    if not last_valid:
        return "Belum tersedia", coverage
    end = stamp(last_valid)
    status = "Arsip kedaluwarsa" if now > end else _coverage_status(available, expected)
    return status, f"{coverage} Waktu berlaku terakhir {_wib(end)}."


def _ecmwf_status(root: Path, now: datetime) -> SourceStatus:
    archive = load_latest_rainfall(root)
    if archive is None:
        return "Belum tersedia", "Arsip hujan dengan 72 jam lengkap belum tersedia."
    districts = archive["districts"]
    end = max(period["end"] for row in districts.values() for period in row["periods"])
    status = "Arsip kedaluwarsa" if now >= end else "Tersedia"
    return status, f"{len(districts)} kecamatan · 72 jam · Diambil {_wib(archive['retrieved_at'])}."


def _village_rain_status(root: Path, now: datetime, model: dict) -> SourceStatus:
    support = {code: village["support"] for code, village in model["villages"].items()}
    forecast = load_village_h1_rainfall(now, model["district_boundary_sha256"], support, root=root)
    target = h1_start(now).strftime("%d/%m/%Y")
    if forecast is None:
        return "Belum tersedia", f"Prakiraan hujan lengkap untuk {target} belum tersedia."
    count = len(forecast["rainfall_mm"])
    return (
        _coverage_status(count, len(support)),
        f"{count}/{len(support)} desa dan kelurahan untuk {target} · "
        f"Diambil {_wib(forecast['retrieved_at'])}.",
    )


def _ffws_status(root: Path, now: datetime, gauges: dict) -> SourceStatus:
    target = h1_start(now).date().isoformat()
    pairs = ffws.read_live(root, target, gauges, now)
    return (
        _coverage_status(len(pairs), len(gauges)),
        f"{len(pairs)}/{len(gauges)} wilayah berpos dengan pasangan tinggi muka air dan debit "
        f"pada {_wib(ffws.cutoff_wib(target))}.",
    )


def load_source_status(root: Path = ROOT_DIR, *, now: datetime | None = None) -> dict[str, SourceStatus]:
    """Report local availability without making requests to providers."""
    now = datetime.now(JAKARTA) if now is None else now
    status = {
        "bmkg": _checked(lambda: _bmkg_status(root, now), "Arsip prakiraan cuaca BMKG gagal dibaca."),
        "ecmwf": _checked(lambda: _ecmwf_status(root, now), "Arsip prakiraan hujan ECMWF gagal dibaca."),
    }
    try:
        model = load_model(root)
    except _READ_ERRORS:
        status.update(dict.fromkeys(
            ("ecmwf_h1", "ffws", "demnas", "worldcover_h1"),
            ("Belum tersedia", "Parameter H+1 belum dapat dibaca."),
        ))
        return status

    scope = len(model["villages"])
    status.update({
        "ecmwf_h1": _checked(lambda: _village_rain_status(root, now, model), "Prakiraan H+1 gagal dibaca."),
        "ffws": _checked(lambda: _ffws_status(root, now, model["gauges"]), "Arsip FFWS gagal dibaca."),
        "demnas": ("Tersedia", f"Elevasi persentil ke-10 untuk {scope} desa dan kelurahan di model."),
        "worldcover_h1": ("Tersedia", f"Proporsi lahan terbangun untuk {scope} desa dan kelurahan di model."),
    })
    return status
