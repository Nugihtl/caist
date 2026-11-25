"""Phase 3.5: paired date-block uncertainty for the frozen proxy-label baselines."""

from __future__ import annotations

import argparse
import csv
import io
import json
import platform
import subprocess
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from importlib.metadata import version
from typing import Any

import numpy as np
import pandas as pd
from scipy.special import expit
from sklearn.metrics import average_precision_score, brier_score_loss

from config.settings import ROOT_DIR
from src.ml.calendar_baseline import LOGISTIC_CONFIG, REPORT_PATH as FROZEN_REPORT_PATH, _prepare_sample
from src.ml.evaluation_split import APPROVED_PROTOCOL, APPROVED_SHA256, EvaluationSplit
from src.ml.feature_contract import CALENDAR_FEATURES
from src.ml.target_engineering import REQUIRED_COLUMNS, STAGE4_PANEL

REPORT_PATH = ROOT_DIR / "experiments" / "stage6b_phase35" / "validation_uncertainty.json"
VALIDATION_BOUNDS = ("2023-01-04", "2024-12-28")
EXPECTED_COUNTS = {
    "candidates": 58000, "evaluated": 25716, "reported_event": 94, "pseudo_absence_hydro": 25622,
    "unique_positive_dates": 36, "unknown_no_report": 32284, "unavailable": 0,
}
REPETITIONS = 10_000
BASE_SEED = 20260305
VERIFY_ATOL = 1e-12
DESIGNS = {
    "stratified_7d": (7, True),
    "stratified_1d": (1, True),
    "stratified_14d": (14, True),
    "stratified_28d": (28, True),
    "unstratified_7d": (7, False),
}
METRICS = ("constant_ap", "logistic_ap", "delta_ap", "constant_brier", "logistic_brier", "delta_brier")


def _validation_panel(records: Iterator[Sequence[str]]) -> pd.DataFrame:
    """Read validation target rows and their H+1 origins; project no other labels."""
    header = next(records, ())
    if not set(REQUIRED_COLUMNS).issubset(header) or len(header) != len(set(header)):
        raise ValueError("Header panel Stage 4 tidak valid.")
    columns = [*REQUIRED_COLUMNS]
    if "boundary_version" in header:
        columns.append("boundary_version")
    positions = [header.index(name) for name in columns]
    date_position = header.index("date")
    window = APPROVED_PROTOCOL.validation
    first_origin = (window.start - timedelta(days=1)).isoformat()
    end = window.end.isoformat()
    return pd.DataFrame(
        ([row[i] for i in positions] for row in records if first_origin <= row[date_position] <= end),
        columns=columns,
    )


def _require_metrics(actual: dict[str, float], expected: dict[str, float]) -> None:
    for metric, reference in expected.items():
        if not np.isclose(actual[metric], reference, rtol=0, atol=VERIFY_ATOL):
            raise ValueError(f"Metrik {metric} berbeda dari Phase 3: {actual[metric]} vs {reference}.")


@dataclass(frozen=True)
class _DailyScores:
    dates: pd.DatetimeIndex
    positives: np.ndarray
    negatives: np.ndarray
    constant: float
    logistic: np.ndarray


def _load_frozen_validation() -> tuple[_DailyScores, dict[str, float], dict[str, Any]]:
    report_bytes = FROZEN_REPORT_PATH.read_bytes()
    frozen = json.loads(report_bytes)
    validated = frozen["partitions"]["validation"]
    models = frozen["models"]
    constant = models["constant"]
    logistic = models["seasonal_logistic"]
    coefficients = logistic["coefficients"]
    if (
        frozen["experiment"] != "stage6b_phase3_calendar_proxy_validation_only"
        or frozen["features"] != [{"name": name, "dtype": "float64"} for name in CALENDAR_FEATURES]
        or set(coefficients) != set(CALENDAR_FEATURES)
        or logistic["config"] != LOGISTIC_CONFIG
        or constant["config"] != {"score": "train proxy positive fraction"}
        or logistic["converged"] is not True
    ):
        raise ValueError("Konfigurasi eksperimen beku tidak sesuai dengan Phase 3.")
    dates = pd.date_range(APPROVED_PROTOCOL.validation.start, APPROVED_PROTOCOL.validation.end)
    if (
        (dates[0].date().isoformat(), dates[-1].date().isoformat()) != VALIDATION_BOUNDS
        or (validated["target_date_start"], validated["target_date_end"]) != VALIDATION_BOUNDS
        or len(dates) != 725
    ):
        raise ValueError("Kalender validasi berbeda dari Phase 3.")

    snapshot = STAGE4_PANEL.read_bytes()
    dataset_hash = sha256(snapshot).hexdigest()
    if dataset_hash != frozen["dataset_sha256"] or dataset_hash != APPROVED_SHA256:
        raise ValueError("SHA-256 panel berbeda dari snapshot Phase 3 yang disetujui.")
    with io.TextIOWrapper(io.BytesIO(snapshot), encoding="utf-8", newline="") as source:
        panel = _validation_panel(csv.reader(source))
    rows = EvaluationSplit(panel, APPROVED_PROTOCOL).development_partition("validation")
    sample = _prepare_sample(rows)
    if sample.keys_sha256 != validated["binary_keys_sha256"]:
        raise ValueError("Hash keanggotaan biner validasi berbeda dari Phase 3.")
    if any(sample.coverage[key] != count or validated["coverage"][key] != count
           for key, count in EXPECTED_COUNTS.items()):
        raise ValueError(f"Cakupan validasi berbeda dari Phase 3: {sample.coverage}.")

    score_a = float(constant["constant_score"])
    beta = np.array([coefficients[name] for name in CALENDAR_FEATURES], dtype=float)
    intercept = float(logistic["intercept"])
    if not 0 <= score_a <= 1 or not np.isfinite(beta).all() or not np.isfinite(intercept):
        raise ValueError("Parameter beku tidak valid.")
    score_b = expit(sample.X.to_numpy() @ beta + intercept)
    scores_a = np.full(len(sample.y), score_a)
    point = {
        "constant_ap": float(average_precision_score(sample.y, scores_a)),
        "logistic_ap": float(average_precision_score(sample.y, score_b)),
        "constant_brier": float(brier_score_loss(sample.y, scores_a)),
        "logistic_brier": float(brier_score_loss(sample.y, score_b)),
    }
    _require_metrics(point, {
        f"{name}_{metric}": model["validation"][key]
        for name, model in (("constant", constant), ("logistic", logistic))
        for metric, key in (("ap", "average_precision"), ("brier", "brier_score"))
    })
    point["delta_ap"] = point["logistic_ap"] - point["constant_ap"]
    point["delta_brier"] = point["logistic_brier"] - point["constant_brier"]

    day = dates.get_indexer(rows.loc[sample.y.index, "target_date"])
    if (day < 0).any():
        raise ValueError("Tanggal sampel tidak tercakup oleh kalender validasi.")
    labels = sample.y.to_numpy()
    positives = np.bincount(day[labels == 1], minlength=len(dates))
    negatives = np.bincount(day[labels == 0], minlength=len(dates))
    # All districts have identical calendar predictors within each date. Compress only after
    # scoring the exact binary rows and reproducing the Phase 3 ranking (including ties).
    daily_scores = np.zeros(len(dates))
    daily_scores[day] = score_b
    if not np.array_equal(daily_scores[day], score_b):
        raise ValueError("Skor logistik tidak identik bagi semua kecamatan pada satu tanggal.")
    daily = _DailyScores(dates, positives, negatives, score_a, daily_scores)
    _require_metrics(_WeightedMetrics(daily)(np.ones(len(dates), dtype=int)), point)
    return daily, point, {
        "phase3_report_sha256": sha256(report_bytes).hexdigest(),
        "dataset_sha256": dataset_hash,
        "binary_keys_sha256": sample.keys_sha256,
        "coverage": sample.coverage,
        "calendar_dates": len(dates),
        "dates_without_binary_observations": int(((positives + negatives) == 0).sum()),
    }


class _WeightedMetrics:
    """Exact district-row metrics using per-date counts and grouped score ties."""

    def __init__(self, daily: _DailyScores) -> None:
        self.positives, self.negatives = daily.positives, daily.negatives
        self.order = np.argsort(-daily.logistic, kind="stable")
        ordered = daily.logistic[self.order]
        self.tie_starts = np.r_[0, np.flatnonzero(ordered[1:] != ordered[:-1]) + 1]
        self.loss_a = self.positives * (1 - daily.constant) ** 2 + self.negatives * daily.constant ** 2
        self.loss_b = self.positives * (1 - daily.logistic) ** 2 + self.negatives * daily.logistic ** 2

    def __call__(self, weights: np.ndarray) -> dict[str, float]:
        pos, neg = self.positives * weights, self.negatives * weights
        n_pos, n_neg = int(pos.sum()), int(neg.sum())
        n = n_pos + n_neg
        ap_a = ap_b = brier_a = brier_b = float("nan")
        if n:
            brier_a = float(weights @ self.loss_a / n)
            brier_b = float(weights @ self.loss_b / n)
        if n_pos and n_neg:
            ap_a = n_pos / n
            group_pos = np.add.reduceat(pos[self.order], self.tie_starts)
            group_total = np.add.reduceat((pos + neg)[self.order], self.tie_starts)
            has_positive = group_pos > 0
            precision = group_pos.cumsum()[has_positive] / group_total.cumsum()[has_positive]
            ap_b = float(precision @ group_pos[has_positive] / n_pos)
        return dict(zip(METRICS, (ap_a, ap_b, ap_b - ap_a, brier_a, brier_b, brier_b - brier_a), strict=True))


def _block_weights(
    dates: pd.DatetimeIndex, length: int, stratified: bool, repetitions: int,
) -> Iterator[np.ndarray]:
    if dates.empty or not dates.equals(pd.date_range(dates[0], periods=len(dates))):
        raise ValueError("Bootstrap memerlukan kalender harian lengkap dan terurut.")
    quarters = dates.to_period("Q")
    cuts = np.flatnonzero(quarters[1:] != quarters[:-1]) + 1 if stratified else []
    edges = np.r_[0, np.asarray(cuts, dtype=int), len(dates)]
    strata = [(start, end - start) for start, end in zip(edges[:-1], edges[1:], strict=True)]
    if not 1 <= length <= min(size for _, size in strata) or repetitions < 1:
        raise ValueError("Panjang blok atau jumlah replikasi tidak valid.")
    # Independent, reproducible streams that do not depend on execution order.
    rng = np.random.Generator(np.random.PCG64(np.random.SeedSequence([BASE_SEED, length, int(stratified)])))
    offsets = np.arange(length)
    for _ in range(repetitions):
        weights = np.empty(len(dates), dtype=int)
        for start, size in strata:
            starts = rng.integers(0, size - length + 1, size=(size + length - 1) // length)
            sampled = (starts[:, None] + offsets).ravel()[:size]
            weights[start:start + size] = np.bincount(sampled, minlength=size)
        yield weights


def _bootstrap(daily: _DailyScores, length: int, stratified: bool, repetitions: int) -> dict[str, Any]:
    evaluate = _WeightedMetrics(daily)
    results = np.empty((repetitions, len(METRICS)))
    invalid = {"without_positive_only": 0, "without_pseudo_absence_only": 0, "empty": 0}
    for i, weights in enumerate(_block_weights(daily.dates, length, stratified, repetitions)):
        results[i] = tuple(evaluate(weights).values())
        if not np.isfinite(results[i, 2]):
            if not np.isfinite(results[i, 5]):
                invalid["empty"] += 1
            elif not weights @ daily.positives:
                invalid["without_positive_only"] += 1
            else:
                invalid["without_pseudo_absence_only"] += 1
    intervals = {}
    for name, values in zip(METRICS, results.T, strict=True):
        valid = values[np.isfinite(values)]
        intervals[name] = np.quantile(valid, [0.025, 0.975], method="linear").tolist() if valid.size else None
    ap_invalid = sum(invalid.values())
    return {
        "block_days": length,
        "stratified_by_year_quarter": stratified,
        "repetitions": repetitions,
        "seed_components": [BASE_SEED, length, int(stratified)],
        "confidence_intervals_95": intervals,
        "ap_informative_repetitions": repetitions - ap_invalid,
        "ap_noninformative_repetitions": ap_invalid,
        "ap_noninformative_percent": 100 * ap_invalid / repetitions,
        "ap_intervals_conditioned_on_both_classes": True,
        "brier_nonempty_repetitions": repetitions - invalid["empty"],
        "brier_empty_percent": 100 * invalid["empty"] / repetitions,
        "invalid_breakdown": invalid,
    }


def _influence(daily: _DailyScores, point: dict[str, float]) -> dict[str, Any]:
    evaluate = _WeightedMetrics(daily)
    weights = np.ones(len(daily.dates), dtype=int)
    results = []
    for index in np.flatnonzero(daily.positives):
        weights[index] = 0
        metrics = evaluate(weights)
        weights[index] = 1
        results.append({
            "omitted_date": daily.dates[index].date().isoformat(),
            "removed_positives": int(daily.positives[index]),
            "removed_pseudo_absences": int(daily.negatives[index]),
            **{key: value if np.isfinite(value) else None for key, value in metrics.items()},
            **{f"change_in_{key}": metrics[key] - point[key] if np.isfinite(metrics[key]) else None
               for key in ("delta_ap", "delta_brier")},
        })
    largest = {}
    for key in ("change_in_delta_ap", "change_in_delta_brier"):
        ordered = sorted((row for row in results if row[key] is not None), key=lambda row: -abs(row[key]))
        largest[key] = [{k: row[k] for k in ("omitted_date", key)} for row in ordered[:5]]
    return {"by_date": results, "largest_absolute_changes": largest}


def run_uncertainty() -> dict[str, Any]:
    """Verify the frozen experiment, then analyze validation only, without fitting."""
    python = platform.python_version()
    if python != "3.12.5":
        raise ValueError(f"Gunakan Python 3.12.5 dari .venv; aktual {python}.")

    def git(*args: str) -> str:
        return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=ROOT_DIR, text=True).strip()

    if git("branch", "--show-current") != "JAKOY":
        raise ValueError("Phase 3.5 harus berjalan di branch JAKOY.")
    daily, point, verification = _load_frozen_validation()
    designs = {name: _bootstrap(daily, length, stratified, REPETITIONS)
               for name, (length, stratified) in DESIGNS.items()}
    robust_designs = ("stratified_7d", "stratified_14d", "stratified_28d", "unstratified_7d")
    bounds = [designs[name]["confidence_intervals_95"]["delta_ap"] for name in robust_designs]
    return {
        "experiment": "stage6b_phase35_frozen_calendar_proxy_validation_only",
        "validation_target_dates": list(VALIDATION_BOUNDS),
        "test_labels_accessed": False,
        "models_refitted": False,
        "preflight": {"absolute_metric_tolerance": VERIFY_ATOL, **verification},
        "point_estimates": point,
        "interval_method": "paired moving-block bootstrap, linear percentile quantiles [0.025, 0.975]",
        "bootstrap": designs,
        "decision": {
            "predefined_ap_robustness_designs": list(robust_designs),
            "all_required_delta_ap_lower_bounds_positive": all(ci is not None and ci[0] > 0 for ci in bounds),
        },
        "leave_one_positive_date_out": _influence(daily, point),
        "reproducibility": {
            "git_branch": "JAKOY",
            "git_head": git("rev-parse", "HEAD"),
            "source_sha256": sha256((ROOT_DIR / "src/ml/calendar_uncertainty.py").read_bytes()).hexdigest(),
            "python": python,
            "dependencies": {name: version(name) for name in ("numpy", "pandas", "scipy", "scikit-learn")},
            "rng": "numpy PCG64(SeedSequence([base_seed, block_days, int(stratified)]))",
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", action="store_true", help="Cetak JSON Phase 3.5 tanpa menulis file.")
    args = parser.parse_args()
    if not args.preview and REPORT_PATH.exists():
        parser.error("Laporan sudah ada; gunakan --preview untuk memeriksa reproduksibilitas.")
    report = json.dumps(run_uncertainty(), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.preview:
        print(report, end="")
    else:
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        with REPORT_PATH.open("x", encoding="utf-8", newline="\n") as output:
            output.write(report)
        print(REPORT_PATH.relative_to(ROOT_DIR).as_posix())


if __name__ == "__main__":
    main()
