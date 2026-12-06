"""Read the frozen H+1 calendar experiment for the classroom demo."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import json
import math
from pathlib import Path

import pandas as pd
from scipy.special import expit

from config.settings import ROOT_DIR
from src.ml.feature_contract import CALENDAR_FEATURES, build_feature_frame


REPORT_PATH = ROOT_DIR / "experiments" / "stage6b_phase3" / "validation_report.json"


@dataclass(frozen=True)
class ValidationMetrics:
    average_precision: float
    brier_score: float


@dataclass(frozen=True)
class H1Demo:
    first_target: date
    last_target: date
    reported_events: int
    dry_controls: int
    unknown_days: int
    constant: ValidationMetrics
    seasonal: ValidationMetrics
    coefficients: tuple[float, ...]
    intercept: float

    def score(self, target_date: date) -> float:
        if not self.first_target <= target_date <= self.last_target:
            raise ValueError("Tanggal target berada di luar masa validasi H+1.")
        features = build_feature_frame(pd.Series([pd.Timestamp(target_date)]))
        logit = self.intercept + float(features.to_numpy()[0] @ self.coefficients)
        return float(expit(logit))


def _metrics(model: dict) -> ValidationMetrics:
    results = model["validation"]
    ap, brier = float(results["average_precision"]), float(results["brier_score"])
    if not (0 <= ap <= 1 and 0 <= brier <= 1):
        raise ValueError("Metrik validasi berada di luar rentang.")
    return ValidationMetrics(ap, brier)


def load_h1_demo(path: Path | None = None) -> H1Demo | None:
    """Load only the validation report and return an unavailable state on bad input."""
    try:
        report = json.loads((REPORT_PATH if path is None else path).read_bytes())
        validation = report["partitions"]["validation"]
        coverage = validation["coverage"]
        constant = report["models"]["constant"]
        seasonal = report["models"]["seasonal_logistic"]
        if (
            report["experiment"] != "stage6b_phase3_calendar_proxy_validation_only"
            or report["features"] != [{"name": name, "dtype": "float64"} for name in CALENDAR_FEATURES]
            or report["locked_test"]["labels_used"] is not False
            or report["locked_test"]["evaluated"] is not False
            or seasonal["converged"] is not True
            or set(seasonal["coefficients"]) != set(CALENDAR_FEATURES)
        ):
            raise ValueError("Laporan validasi tidak sesuai dengan baseline H+1.")
        first = date.fromisoformat(validation["target_date_start"])
        last = date.fromisoformat(validation["target_date_end"])
        counts = (
            int(coverage["reported_event"]), int(coverage["pseudo_absence_hydro"]),
            int(coverage["unknown_no_report"]),
        )
        weights = tuple(float(seasonal["coefficients"][feature]) for feature in CALENDAR_FEATURES)
        intercept = float(seasonal["intercept"])
        if (
            first > last or min(counts) < 0 or sum(counts[:2]) != coverage["evaluated"]
            or not all(math.isfinite(p) for p in (*weights, intercept))
        ):
            raise ValueError("Periode, cakupan, atau parameter validasi tidak sah.")
        return H1Demo(first, last, *counts, _metrics(constant), _metrics(seasonal), weights, intercept)
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        return None
