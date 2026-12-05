"""Stage 6B Phase 3: a validation-only, experimental proxy-label baseline."""

from __future__ import annotations

import argparse
import csv
import io
import json
import platform
import subprocess
import warnings
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from hashlib import sha256
from importlib.metadata import version
from typing import Any

import numpy as np
import pandas as pd
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, precision_recall_curve
from threadpoolctl import threadpool_limits

from config.settings import ROOT_DIR
from src.ml.evaluation_split import (
    APPROVED_COUNTS,
    APPROVED_PROTOCOL,
    APPROVED_SHA256,
    APPROVED_TEST_KEYS_SHA256,
    LABEL_RADIUS_DAYS,
    EvaluationSplit,
)
from src.ml.feature_contract import CALENDAR_FEATURES, build_feature_frame
from src.ml.target_engineering import LABELS, REQUIRED_COLUMNS, STAGE4_PANEL, TARGET_STATUSES

REPORT_PATH = ROOT_DIR / "experiments" / "stage6b_phase3" / "validation_report.json"
SPLIT_BOUNDS = (
    ("2019-01-04", "2022-12-28"),
    ("2023-01-04", "2024-12-28"),
    ("2025-01-04", "2026-10-27"),
)
LOGISTIC_CONFIG = {
    "penalty": "l2", "C": 1.0, "solver": "lbfgs", "max_iter": 1000,
    "fit_intercept": True, "class_weight": None, "tol": 1e-4,
}


@dataclass(frozen=True)
class _Sample:
    X: pd.DataFrame
    y: pd.Series
    coverage: dict[str, int]
    keys_sha256: str


def _keys_digest(keys: Iterable[tuple[str, str]]) -> str:
    text = io.StringIO(newline="")
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(["district_code", "target_date"])
    writer.writerows(keys)
    return sha256(text.getvalue().encode("utf-8")).hexdigest()


def _verify_protocol() -> None:
    windows = APPROVED_PROTOCOL.windows()
    bounds = tuple((window.start.isoformat(), window.end.isoformat()) for window in windows)
    if bounds != SPLIT_BOUNDS or LABEL_RADIUS_DAYS != 3:
        raise ValueError("Batas APPROVED_PROTOCOL atau radius label berbeda dari rancangan Phase 3.")
    if any((right.start - left.end).days <= 6 for left, right in zip(windows, windows[1:])):
        raise ValueError("Jendela label lintas split tidak memenuhi embargo.")


def _development_panel(records: Iterator[Sequence[str]]) -> tuple[pd.DataFrame, str]:
    """Project only the development envelope; inspect only date/key elsewhere."""
    header = next(records, ())
    if not set(REQUIRED_COLUMNS).issubset(header) or len(header) != len(set(header)):
        raise ValueError("Header panel Stage 4 tidak valid.")
    columns = [*REQUIRED_COLUMNS]
    if "boundary_version" in header:
        columns.append("boundary_version")
    positions = [header.index(column) for column in columns]
    date_index, district_index = header.index("date"), header.index("district_code")
    day = timedelta(days=1)
    start = (APPROVED_PROTOCOL.train.start - day).isoformat()
    end = APPROVED_PROTOCOL.validation.end.isoformat()
    locked_start = (APPROVED_PROTOCOL.locked_test.start - day).isoformat()
    locked_end = (APPROVED_PROTOCOL.locked_test.end - day).isoformat()
    development = []
    locked_origins = []
    for row in records:
        when = row[date_index]
        if start <= when <= end:
            development.append([row[index] for index in positions])
        elif locked_start <= when <= locked_end:
            locked_origins.append((when, row[district_index]))
    ordered_keys = (
        (district, (date.fromisoformat(when) + day).isoformat()) for when, district in sorted(locked_origins)
    )
    return pd.DataFrame(development, columns=columns), _keys_digest(ordered_keys)


def _load_approved_development() -> tuple[EvaluationSplit, str, str]:
    _verify_protocol()
    snapshot = STAGE4_PANEL.read_bytes()
    digest = sha256(snapshot).hexdigest()
    if digest != APPROVED_SHA256:
        raise ValueError(f"SHA-256 panel berbeda: {digest}; diharapkan {APPROVED_SHA256}.")
    with io.TextIOWrapper(io.BytesIO(snapshot), encoding="utf-8", newline="") as source:
        panel, key_digest = _development_panel(csv.reader(source))
    if key_digest != APPROVED_TEST_KEYS_SHA256:
        raise ValueError("Hash keanggotaan test terkunci berbeda dari Phase 2.")
    # The splitter receives all label states within development, but no rows from locked test.
    return EvaluationSplit(panel, APPROVED_PROTOCOL), digest, key_digest


def _prepare_sample(rows: pd.DataFrame) -> _Sample:
    order = pd.MultiIndex.from_frame(rows[["target_date", "district_code"]])
    if rows.empty or not order.is_unique or not order.is_monotonic_increasing or not rows.index.is_unique:
        raise ValueError("Kunci sampel kosong, duplikat, atau tidak terurut menurut tanggal dan kecamatan.")
    if not rows["target_date"].sub(rows["feature_date"]).eq(pd.Timedelta(days=1)).all():
        raise ValueError("Tanggal target tidak sejajar dengan H+1.")

    status, labels = rows["target_status"], rows["flood_next_day"]
    valid = pd.Series(False, index=rows.index)
    for code, label_status in LABELS.items():
        valid |= status.eq(label_status) & labels.eq(code).fillna(False)
    valid |= status.isin(TARGET_STATUSES[3:]) & labels.isna()
    if not valid.fillna(False).all():
        raise ValueError("flood_next_day tidak konsisten dengan target_status.")

    binary = rows.loc[labels.isin([0, 1])]
    y = binary["flood_next_day"].astype("int8")
    if set(y.unique()) != {0, 1}:
        raise ValueError("Partisi eksperimen harus memuat kedua kelas proksi.")
    X = build_feature_frame(binary["target_date"], requested=CALENDAR_FEATURES)
    if tuple(X.columns) != CALENDAR_FEATURES or any(dtype != np.dtype("float64") for dtype in X.dtypes):
        raise ValueError("X harus tepat dua kolom kalender float64 dalam urutan yang disetujui.")
    if not X.index.equals(y.index) or not np.isfinite(X.to_numpy()).all():
        raise ValueError("Indeks X/y tidak selaras atau fitur kalender tidak lengkap.")

    counts = status.value_counts()
    coverage = {name: int(counts.get(name, 0)) for name in TARGET_STATUSES}
    coverage.update(
        candidates=len(rows), evaluated=len(y), unavailable=int(labels.isna().sum()),
        missing_calendar_values=0, unique_positive_dates=binary.loc[y.eq(1), "target_date"].nunique(),
    )
    keys = zip(binary["district_code"], binary["target_date"].dt.strftime("%Y-%m-%d"), strict=True)
    return _Sample(X, y, coverage, _keys_digest(keys))


def _constant_scores(y_train: pd.Series, validation_index: pd.Index) -> pd.Series:
    return pd.Series(float(y_train.mean()), index=validation_index, dtype="float64")


def _score_summary(scores: pd.Series) -> dict[str, float]:
    q05, median, q95 = scores.quantile([0.05, 0.5, 0.95])
    return {
        "min": float(scores.min()), "q05": float(q05), "median": float(median),
        "q95": float(q95), "max": float(scores.max()), "mean": float(scores.mean()),
        "std_population": float(scores.std(ddof=0)),
    }


def _evaluate_scores(y: pd.Series, scores: pd.Series) -> dict[str, Any]:
    if not scores.index.equals(y.index) or not scores.between(0, 1).fillna(False).all():
        raise ValueError("Skor validasi tidak selaras dengan y atau di luar rentang [0, 1].")
    precision, recall, _ = precision_recall_curve(y, scores)
    return {
        "average_precision": float(average_precision_score(y, scores)),
        "brier_score": float(brier_score_loss(y, scores)),
        "precision_recall_curve": {"precision": precision.tolist(), "recall": recall.tolist()},
        "score_summary": {
            "overall": _score_summary(scores),
            "reported_event": _score_summary(scores.loc[y.eq(1)]),
            "pseudo_absence_hydro": _score_summary(scores.loc[y.eq(0)]),
        },
    }


def _compare(train: _Sample, validation: _Sample) -> dict[str, Any]:
    constant = _constant_scores(train.y, validation.X.index)
    seasonal = LogisticRegression(**LOGISTIC_CONFIG)
    with threadpool_limits(limits=1), warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always")
        seasonal.fit(train.X, train.y)
        if seasonal.classes_.tolist() != [0, 1]:
            raise ValueError("Urutan kelas model tidak sesuai kontrak.")
        scores = pd.Series(seasonal.predict_proba(validation.X)[:, 1], index=validation.X.index)
    iterations = int(seasonal.n_iter_[0])
    convergence_warnings = [str(item.message) for item in captured if issubclass(item.category, ConvergenceWarning)]
    return {
        "constant": {
            "config": {"score": "train proxy positive fraction"},
            "constant_score": float(train.y.mean()),
            "converged": None,
            "validation": _evaluate_scores(validation.y, constant),
        },
        "seasonal_logistic": {
            "config": LOGISTIC_CONFIG.copy(),
            "sklearn_parameters": seasonal.get_params(deep=False),
            "coefficients": dict(zip(CALENDAR_FEATURES, seasonal.coef_[0].tolist(), strict=True)),
            "intercept": float(seasonal.intercept_[0]),
            "iterations": iterations,
            "converged": not convergence_warnings and iterations < LOGISTIC_CONFIG["max_iter"],
            "warnings": [str(item.message) for item in captured],
            "validation": _evaluate_scores(validation.y, scores),
        },
    }


def _git_metadata() -> dict[str, str]:
    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", "--no-optional-locks", *args], cwd=ROOT_DIR, encoding="utf-8",
        ).rstrip("\n")

    branch = git("branch", "--show-current")
    if branch != "JAKOY":
        raise ValueError(f"Baseline ini hanya dapat berjalan pada JAKOY; branch aktif: {branch!r}.")
    return {
        "branch": branch,
        "head": git("rev-parse", "HEAD"),
        "working_tree_porcelain": git("status", "--porcelain=v1", "--untracked-files=all"),
    }


def _code_fingerprints() -> dict[str, str]:
    paths = (
        "src/ml/calendar_baseline.py", "src/ml/evaluation_split.py",
        "src/ml/feature_contract.py", "src/ml/target_engineering.py", "config/settings.py",
    )
    return {path: sha256((ROOT_DIR / path).read_bytes()).hexdigest() for path in paths}


def run_experiment() -> dict[str, Any]:
    """Run only the approved two models; return a validation-only aggregate report."""
    python_version = platform.python_version()
    if python_version != "3.12.5":
        raise ValueError(f"Baseline memerlukan Python 3.12.5 dari .venv; aktual {python_version}.")
    git = _git_metadata()
    fingerprints = _code_fingerprints()
    split, dataset_digest, key_digest = _load_approved_development()
    samples = {}
    partitions = {}
    count_keys = (*TARGET_STATUSES[:3], "unique_positive_dates")
    for name, bounds in zip(("train", "validation"), SPLIT_BOUNDS[:2], strict=True):
        rows = split.development_partition(name)
        sample = _prepare_sample(rows)
        actual_bounds = tuple(value.date().isoformat() for value in (rows.target_date.min(), rows.target_date.max()))
        actual_counts = tuple(sample.coverage[key] for key in count_keys)
        if actual_bounds != bounds or actual_counts != APPROVED_COUNTS[name] or sample.coverage["unavailable"]:
            raise ValueError(f"Split {name} berbeda dari audit: tanggal {actual_bounds}, cakupan {sample.coverage}.")
        samples[name] = sample
        partitions[name] = {
            "target_date_start": bounds[0], "target_date_end": bounds[1],
            "coverage": sample.coverage, "binary_keys_sha256": sample.keys_sha256,
        }
    train, validation = samples["train"], samples["validation"]
    return {
        "experiment": "stage6b_phase3_calendar_proxy_validation_only",
        "dataset": "data/processed/fitur_harian_kecamatan.csv",
        "dataset_sha256": dataset_digest,
        "locked_test": {"keys_sha256": key_digest, "labels_used": False, "evaluated": False},
        "label_window_radius_days": LABEL_RADIUS_DAYS,
        "partitions": partitions,
        "features": [{"name": name, "dtype": str(dtype)} for name, dtype in train.X.dtypes.items()],
        "validation_ap_reference": float(validation.y.mean()),
        "models": _compare(train, validation),
        "reproducibility": {
            "python": python_version,
            "dependencies": {pkg: version(pkg) for pkg in
                             ("numpy", "pandas", "scikit-learn", "scipy", "joblib", "threadpoolctl")},
            "git": git,
            "source_sha256": fingerprints,
            "fit_and_predict_blas_threads": 1,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", action="store_true", help="Cetak JSON ke stdout tanpa menulis file.")
    args = parser.parse_args()
    if not args.preview and REPORT_PATH.exists():
        parser.error("Laporan sudah ada; pakai --preview untuk reproduksi tanpa menimpa hasil.")
    report = json.dumps(run_experiment(), indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if args.preview:
        print(report, end="")
    else:
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        with REPORT_PATH.open("x", encoding="utf-8", newline="\n") as output:
            output.write(report)
        print(REPORT_PATH.relative_to(ROOT_DIR).as_posix())


if __name__ == "__main__":
    main()
