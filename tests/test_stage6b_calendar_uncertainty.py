"""Offline synthetic tests for the paired, validation-only uncertainty analysis."""

import json
from hashlib import sha256

import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import average_precision_score, brier_score_loss

from src.ml import calendar_uncertainty as analysis
from src.ml.target_engineering import REQUIRED_COLUMNS


@pytest.fixture
def daily():
    # Includes a date with no binary rows and tied scores across distinct dates.
    return analysis._DailyScores(
        pd.date_range("2024-03-29", periods=6),
        np.array([2, 0, 0, 0, 0, 1]), np.array([1, 2, 0, 0, 4, 1]),
        0.3, np.array([0.8, 0.8, 0.0, 0.0, 0.1, 0.6]),
    )


def _expanded_reference(daily, multiplicities):
    labels, a, b = [], [], []
    for p, n, score, w in zip(daily.positives, daily.negatives, daily.logistic, multiplicities, strict=True):
        labels.extend([1] * (p * w) + [0] * (n * w))
        a.extend([daily.constant] * ((p + n) * w))
        b.extend([score] * ((p + n) * w))
    return np.array([
        average_precision_score(labels, a), average_precision_score(labels, b),
        brier_score_loss(labels, a), brier_score_loss(labels, b),
    ])


def test_date_weighting_matches_expanded_district_metrics_and_preserves_ties(daily):
    evaluate = analysis._WeightedMetrics(daily)
    weights = np.array([2, 3, 1, 2, 0, 1])
    actual = evaluate(weights)
    reference = _expanded_reference(daily, weights)
    np.testing.assert_allclose(
        [actual[m] for m in ("constant_ap", "logistic_ap", "constant_brier", "logistic_brier")], reference,
    )
    assert actual["delta_ap"] == pytest.approx(reference[1] - reference[0])
    assert actual["delta_brier"] == pytest.approx(reference[3] - reference[2])


def test_block_weights_preserve_stratum_lengths_calendar_gaps_and_seed(daily):
    # Three calendar dates on either side of the quarter boundary: for a
    # three-day block, there is exactly one allowable start in each stratum.
    for weights in analysis._block_weights(daily.dates, 3, True, 4):
        np.testing.assert_array_equal(weights, np.ones(6))
    first = list(analysis._block_weights(daily.dates, 2, True, 12))
    second = list(analysis._block_weights(daily.dates, 2, True, 12))
    np.testing.assert_array_equal(first, second)
    for weights in first:
        assert weights[:3].sum() == weights[3:].sum() == 3
    assert any((weights > 1).any() for weights in first)
    with pytest.raises(ValueError, match="kalender harian"):
        list(analysis._block_weights(daily.dates.delete(2), 2, True, 2))
    with pytest.raises(ValueError, match="Panjang blok"):
        list(analysis._block_weights(daily.dates, 4, True, 2))
    assert all(w.sum() == 6 for w in analysis._block_weights(daily.dates, 4, False, 3))


def test_percentile_delta_is_paired_and_invalid_replicates_are_excluded(monkeypatch):
    daily = analysis._DailyScores(
        pd.date_range("2024-01-01", periods=3), np.array([1, 0, 0]), np.array([0, 2, 0]),
        0.3, np.array([0.9, 0.2, 0.0]),
    )
    weights = np.array([[1, 1, 1], [2, 1, 0], [0, 3, 0], [3, 0, 0], [0, 0, 3]])
    monkeypatch.setattr(analysis, "_block_weights", lambda *args: iter(weights))
    result = analysis._bootstrap(daily, 1, True, len(weights))
    assert result["invalid_breakdown"] == {"without_positive_only": 1, "without_pseudo_absence_only": 1, "empty": 1}
    assert result["ap_noninformative_percent"] == 60
    assert result["ap_informative_repetitions"] == 2
    assert result["brier_nonempty_repetitions"] == 4
    assert result["brier_empty_percent"] == 20
    assert result["ap_intervals_conditioned_on_both_classes"] is True
    bounds = result["confidence_intervals_95"]
    assert bounds["logistic_ap"] == [1, 1]
    assert bounds["delta_ap"] == pytest.approx(np.quantile([2 / 3, 1 / 2], [0.025, 0.975]))
    assert bounds["delta_brier"] == pytest.approx(np.quantile([
        (0.01 + 2 * 0.04 - 0.49 - 2 * 0.09) / 3,
        (2 * 0.01 + 2 * 0.04 - 2 * 0.49 - 2 * 0.09) / 4,
        0.04 - 0.09,
        0.01 - 0.49,
    ], [0.025, 0.975]))


def test_all_empty_intervals_are_null_not_zero(monkeypatch, daily):
    monkeypatch.setattr(analysis, "_block_weights", lambda *args: iter([np.array([0, 0, 6, 0, 0, 0])]))
    result = analysis._bootstrap(daily, 1, True, 1)
    assert result["ap_noninformative_percent"] == result["brier_empty_percent"] == 100
    assert all(interval is None for interval in result["confidence_intervals_95"].values())


def test_influence_removes_entire_positive_date_and_reports_both_deltas(daily):
    point = analysis._WeightedMetrics(daily)(np.ones(6, dtype=int))
    result = analysis._influence(daily, point)
    assert [row["omitted_date"] for row in result["by_date"]] == ["2024-03-29", "2024-04-03"]
    for omit, row in zip([0, 5], result["by_date"], strict=True):
        weights = np.ones(6, dtype=int)
        weights[omit] = 0
        ap_a, ap_b, br_a, br_b = _expanded_reference(daily, weights)
        assert row["removed_positives"] == daily.positives[omit]
        assert row["removed_pseudo_absences"] == daily.negatives[omit]
        assert row["delta_ap"] == pytest.approx(ap_b - ap_a)
        assert row["delta_brier"] == pytest.approx(br_b - br_a)
        assert row["change_in_delta_ap"] == pytest.approx(ap_b - ap_a - point["delta_ap"])
    for key, rows in result["largest_absolute_changes"].items():
        assert abs(rows[0][key]) >= abs(rows[1][key])


def test_nonvalidation_records_do_not_expose_labels():
    date_position = REQUIRED_COLUMNS.index("date")

    class GuardedRow(list):
        def __getitem__(self, i):
            assert i == date_position, "A non-validation record must expose only its date"
            return super().__getitem__(i)

    def row(date):
        return ["SYN", "Synthetic", "SYN-P", "Synthetic parent", date, "0", "pseudo_absence_hydro"]

    records = iter([
        REQUIRED_COLUMNS, GuardedRow(row("2022-12-28")), row("2023-01-03"),
        row("2024-12-28"), GuardedRow(row("2024-12-29")), GuardedRow(row("2025-01-04")),
    ])
    assert analysis._validation_panel(records)["date"].tolist() == ["2023-01-03", "2024-12-28"]


@pytest.fixture
def frozen_synthetic(tmp_path, monkeypatch):
    targets = pd.to_datetime(["2023-01-04", "2023-01-05", "2023-01-06"])
    rows = pd.DataFrame({
        "district_code": "SYN",
        "feature_date": targets - pd.Timedelta(days=1),
        "target_date": targets,
        "target_status": ["reported_event", "pseudo_absence_hydro", "unknown_no_report"],
        "flood_next_day": [1, 0, -1],
    })
    sample = analysis._prepare_sample(rows)
    frozen_path, dataset_path = tmp_path / "report.json", tmp_path / "panel.csv"
    dataset_path.write_text(",".join(REQUIRED_COLUMNS) + "\n", encoding="utf-8")
    digest = sha256(dataset_path.read_bytes()).hexdigest()
    frozen = {
        "experiment": "stage6b_phase3_calendar_proxy_validation_only",
        "dataset_sha256": digest,
        "features": [{"name": name, "dtype": "float64"} for name in analysis.CALENDAR_FEATURES],
        "partitions": {"validation": {
            "target_date_start": "2023-01-04", "target_date_end": "2024-12-28",
            "binary_keys_sha256": sample.keys_sha256, "coverage": sample.coverage.copy(),
        }},
        "models": {
            "constant": {"constant_score": 0.25, "config": {"score": "train proxy positive fraction"},
                         "validation": {"average_precision": 0.5, "brier_score": 0.3125}},
            "seasonal_logistic": {
                "converged": True, "config": analysis.LOGISTIC_CONFIG,
                "coefficients": dict.fromkeys(analysis.CALENDAR_FEATURES, 0.0),
                "intercept": 0.0, "validation": {"average_precision": 0.5, "brier_score": 0.25},
            },
        },
    }

    class ValidationOnly:
        def __init__(self, panel, protocol):
            assert protocol is analysis.APPROVED_PROTOCOL

        def development_partition(self, name):
            assert name == "validation"
            return rows

    def forbidden(*args, **kwargs):
        pytest.fail("Fitting is forbidden")

    from sklearn.linear_model import LogisticRegression

    monkeypatch.setattr(LogisticRegression, "fit", forbidden)
    monkeypatch.setattr(analysis, "STAGE4_PANEL", dataset_path)
    monkeypatch.setattr(analysis, "FROZEN_REPORT_PATH", frozen_path)
    monkeypatch.setattr(analysis, "APPROVED_SHA256", digest)
    monkeypatch.setattr(analysis, "EXPECTED_COUNTS", sample.coverage)
    monkeypatch.setattr(analysis, "EvaluationSplit", ValidationOnly)
    return frozen, frozen_path


def test_frozen_validation_reconstruction_without_fit(frozen_synthetic):
    frozen, path = frozen_synthetic
    path.write_text(json.dumps(frozen))
    daily, point, report = analysis._load_frozen_validation()
    assert report["calendar_dates"] == 725
    assert report["dates_without_binary_observations"] == 723
    assert daily.constant == 0.25
    assert point["delta_ap"] == 0
    assert point["delta_brier"] == pytest.approx(-0.0625)


@pytest.mark.parametrize(("mismatch", "message"), [
    ("digest", "SHA-256"), ("membership", "Hash keanggotaan"), ("counts", "Cakupan"),
    ("brier", "logistic_brier"), ("ap", "constant_ap"), ("schema", "Konfigurasi"),
])
def test_preflight_rejects_frozen_mismatches(frozen_synthetic, mismatch, message):
    frozen, path = frozen_synthetic
    validation = frozen["partitions"]["validation"]
    if mismatch == "digest":
        frozen["dataset_sha256"] = "wrong"
    elif mismatch == "membership":
        validation["binary_keys_sha256"] = "wrong"
    elif mismatch == "counts":
        validation["coverage"]["unique_positive_dates"] += 1
    elif mismatch == "brier":
        frozen["models"]["seasonal_logistic"]["validation"]["brier_score"] += 0.01
    elif mismatch == "ap":
        frozen["models"]["constant"]["validation"]["average_precision"] += 0.01
    else:
        frozen["features"].append({"name": "unauthorized", "dtype": "float64"})
    path.write_text(json.dumps(frozen))
    with pytest.raises(ValueError, match=message):
        analysis._load_frozen_validation()
