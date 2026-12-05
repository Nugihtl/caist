"""Strict, point-in-time predictor contract for the Stage 6B protocol."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

CALENDAR_FEATURES = ("calendar_season_sin", "calendar_season_cos")
STATIC_FEATURES = ("elevation_mean_m", "slope_mean_deg")
CHIRPS_WINDOWS = {"chirps_daily_mm_asof": 1, "chirps_trailing_3day_mm_asof": 3}
PREDICTION_TIMEZONE = "Asia/Jakarta"


@dataclass(frozen=True)
class FeatureProvenance:
    """Reviewed evidence for the supplied values, aligned to prediction rows."""

    source: str
    version: str
    evidence_reference: str
    available_at: pd.Series
    boundary_version: str | None = None
    observation_start: pd.Series | None = None
    observation_end: pd.Series | None = None


def feature_contract_spec() -> dict:
    """Serializable audit description; no conditional predictors are enabled."""
    return {
        "default_allowlist": list(CALENDAR_FEATURES),
        "conditional_static": list(STATIC_FEATURES),
        "conditional_chirps_window_days": dict(CHIRPS_WINDOWS),
        "cutoff": f"00:00 {PREDICTION_TIMEZONE} on target_date",
        "conditional_requirements": {
            "all": ["source", "version", "reviewed evidence reference", "row-aligned availability timestamp"],
            "static": ["reviewed boundary version"],
            "chirps": ["row-aligned observation start and end", "as-of publication/revision evidence"],
        },
    }


def _validate_feature_names(columns: Sequence[str]) -> tuple[str, ...]:
    """Reject unknown/forbidden names; conditional names still need per-row proof."""
    names = tuple(columns)
    if not names or len(names) != len(set(names)):
        raise ValueError("Daftar prediktor harus tidak kosong dan unik.")
    allowed = {*CALENDAR_FEATURES, *STATIC_FEATURES, *CHIRPS_WINDOWS}
    unauthorized = [name for name in names if name not in allowed]
    if unauthorized:
        raise ValueError(f"Prediktor tidak diizinkan: {unauthorized}.")
    return names


def _utc_timestamps(values: pd.Series | None, index: pd.Index, field: str) -> pd.Series:
    if (
        not isinstance(values, pd.Series)
        or not isinstance(values.dtype, pd.DatetimeTZDtype)
        or not values.index.equals(index)
        or values.isna().any()
    ):
        raise ValueError(f"{field} harus berupa timestamp berzona waktu lengkap, selaras dengan baris target.")
    return values.dt.tz_convert("UTC")


def _verify_provenance(name: str, proof: FeatureProvenance, cutoff: pd.Series) -> None:
    if not isinstance(proof, FeatureProvenance) or not all(
        isinstance(text, str) and text.strip()
        for text in (proof.source, proof.version, proof.evidence_reference)
    ):
        raise ValueError(f"{name} memerlukan sumber, versi, dan referensi bukti yang ditinjau.")
    available = _utc_timestamps(proof.available_at, cutoff.index, f"{name}.available_at")
    if available.gt(cutoff).any():
        raise ValueError(f"{name} tidak tersedia pada cutoff prediksi.")

    if name in STATIC_FEATURES:
        if not isinstance(proof.boundary_version, str) or not proof.boundary_version.strip():
            raise ValueError(f"{name} memerlukan versi batas kecamatan yang ditinjau.")
    else:
        start = _utc_timestamps(proof.observation_start, cutoff.index, f"{name}.observation_start")
        end = _utc_timestamps(proof.observation_end, cutoff.index, f"{name}.observation_end")
        if not end.sub(start).eq(pd.Timedelta(days=CHIRPS_WINDOWS[name])).all():
            raise ValueError(f"{name} memiliki durasi jendela observasi yang tidak sesuai.")
        if end.gt(available).any():
            raise ValueError(f"{name} memakai observasi yang belum selesai saat publikasi.")


def build_feature_frame(
    target_dates: pd.Series,
    *,
    requested: Sequence[str] = CALENDAR_FEATURES,
    conditional_values: pd.DataFrame | None = None,
    provenance: Mapping[str, FeatureProvenance] | None = None,
) -> pd.DataFrame:
    """Generate calendar features, and add only explicitly proven conditional values."""
    names = _validate_feature_names(requested)
    if (
        not pd.api.types.is_datetime64_dtype(target_dates.dtype)
        or not target_dates.index.is_unique
        or target_dates.isna().any()
        or not target_dates.eq(target_dates.dt.normalize()).all()
    ):
        raise ValueError("Tanggal target harus berupa hari kalender tanpa zona waktu, dengan indeks baris unik.")

    conditional = set(names) - set(CALENDAR_FEATURES)
    if conditional_values is not None and len(conditional_values.columns):
        _validate_feature_names(conditional_values.columns)
    supplied = set(conditional_values.columns) if conditional_values is not None else set()
    proofs = provenance if provenance is not None else {}
    if supplied != conditional or set(proofs) != conditional:
        raise ValueError("Prediktor kondisional memerlukan nilai dan bukti provenance tepat untuk setiap fitur diminta.")

    year_days = np.where(target_dates.dt.is_leap_year, 366, 365)
    phase = 2 * np.pi * (target_dates.dt.day_of_year - 1) / year_days
    features = pd.DataFrame(
        {CALENDAR_FEATURES[0]: np.sin(phase), CALENDAR_FEATURES[1]: np.cos(phase)},
        index=target_dates.index,
    )
    if conditional_values is not None and conditional:
        if not conditional_values.index.equals(target_dates.index):
            raise ValueError("Indeks prediktor kondisional tidak selaras dengan baris target.")
        cutoff = target_dates.dt.tz_localize(PREDICTION_TIMEZONE).dt.tz_convert("UTC")
        for name in names:
            if name not in conditional:
                continue
            _verify_provenance(name, proofs[name], cutoff)
            values = conditional_values[name]
            if (
                not (pd.api.types.is_integer_dtype(values) or pd.api.types.is_float_dtype(values))
                or values.isna().any()
                or not np.isfinite(values).all()
            ):
                raise ValueError(f"{name} harus berisi nilai numerik real, hingga, dan lengkap.")
            if name in CHIRPS_WINDOWS and values.lt(0).any():
                raise ValueError(f"{name} tidak boleh berisi hujan negatif.")
            features[name] = values
    return features.loc[:, list(names)]
