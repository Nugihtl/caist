"""Offline Phase 3 tests; all rows and scores in fixtures are synthetic."""

from __future__ import annotations

import csv
import io
from datetime import timedelta
from hashlib import sha256

import pandas as pd
import pytest

from src.ml import calendar_baseline as baseline
from src.ml.feature_contract import CALENDAR_FEATURES
from src.ml.target_engineering import REQUIRED_COLUMNS


@pytest.fixture
def development_rows():
    def rows(start, labels):
        dates = pd.date_range(start, periods=len(labels))
        statuses = {
            1: "reported_event", 0: "pseudo_absence_hydro", -1: "unknown_no_report", None: "missing_target_date",
        }
        return pd.DataFrame({
            "district_code": "SYN-A",
            "feature_date": dates - pd.Timedelta(days=1),
            "target_date": dates,
            "target_status": [statuses[label] for label in labels],
            "flood_next_day": pd.array(labels, dtype="Int8"),
            "flood_reported": "synthetic extra source field that must not enter X",
        })
    return rows("2019-02-01", [0, 0, 1, -1, None]), rows("2023-06-01", [1, 0, 1, -1])


def test_constant_uses_train_binary_fraction_on_validation_index(development_rows):
    train_rows, val_rows = development_rows
    train, val = map(baseline._prepare_sample, (train_rows, val_rows))
    scores = baseline._constant_scores(train.y, val.X.index)
    assert scores.index.equals(val.y.index)
    assert scores.tolist() == [1 / 3] * 3
    assert val.y.mean() == 2 / 3
    assert baseline._evaluate_scores(val.y, scores)["average_precision"] == pytest.approx(2 / 3)


def test_sample_excludes_unknown_and_unavailable_without_using_raw_columns(development_rows):
    train = baseline._prepare_sample(development_rows[0])
    assert tuple(train.X.columns) == CALENDAR_FEATURES
    assert train.y.tolist() == [0, 0, 1]
    assert train.X.index.equals(train.y.index)
    assert train.coverage["unknown_no_report"] == 1
    assert train.coverage["unavailable"] == train.coverage["missing_target_date"] == 1
    assert train.coverage["candidates"] == 5
    assert train.coverage["missing_calendar_values"] == 0


@pytest.mark.parametrize("extra", ["flood_next_day", "precipitation_mm_day", "new_unverified_feature"])
def test_predictor_schema_rejects_unapproved_columns(development_rows, monkeypatch, extra):
    calendar = baseline.build_feature_frame
    monkeypatch.setattr(baseline, "build_feature_frame", lambda *a, **kw: calendar(*a, **kw).assign(**{extra: 0}))
    with pytest.raises(ValueError, match="tepat dua kolom kalender"):
        baseline._prepare_sample(development_rows[0])


def test_reversed_feature_index_and_nonchronological_sample_are_rejected(development_rows, monkeypatch):
    train_rows = development_rows[0]
    with pytest.raises(ValueError, match="tidak terurut"):
        baseline._prepare_sample(train_rows.iloc[::-1])
    calendar = baseline.build_feature_frame
    monkeypatch.setattr(baseline, "build_feature_frame", lambda *a, **kw: calendar(*a, **kw).iloc[::-1])
    with pytest.raises(ValueError, match="Indeks X/y"):
        baseline._prepare_sample(train_rows)


def test_horizon_and_unknown_status_mismatch_are_rejected(development_rows):
    train = development_rows[0]
    wrong_date = train.assign(feature_date=train.feature_date - pd.Timedelta(days=1))
    with pytest.raises(ValueError, match="H\\+1"):
        baseline._prepare_sample(wrong_date)
    train.loc[train.target_status.eq("unknown_no_report"), "flood_next_day"] = 0
    with pytest.raises(ValueError, match="tidak konsisten"):
        baseline._prepare_sample(train)


def test_fitting_uses_train_only_and_both_predictions_share_validation_membership(development_rows, monkeypatch):
    train, val = map(baseline._prepare_sample, development_rows)
    fit_calls, prediction_calls, evaluation_calls = [], [], []

    class RecordingLogistic(baseline.LogisticRegression):
        def fit(self, X, y):
            fit_calls.append((X.copy(), y.copy()))
            return super().fit(X, y)

        def predict_proba(self, X):
            prediction_calls.append(X.copy())
            return super().predict_proba(X)

    evaluate = baseline._evaluate_scores

    def record_scores(y, scores):
        evaluation_calls.append((y.copy(), scores.index.copy()))
        return evaluate(y, scores)

    monkeypatch.setattr(baseline, "LogisticRegression", RecordingLogistic)
    monkeypatch.setattr(baseline, "_evaluate_scores", record_scores)
    result = baseline._compare(train, val)
    assert set(result) == {"constant", "seasonal_logistic"}
    assert len(fit_calls) == len(prediction_calls) == 1
    pd.testing.assert_frame_equal(fit_calls[0][0], train.X)
    pd.testing.assert_series_equal(fit_calls[0][1], train.y)
    pd.testing.assert_frame_equal(prediction_calls[0], val.X)
    assert len(evaluation_calls) == 2
    for used_y, used_index in evaluation_calls:
        pd.testing.assert_series_equal(used_y, val.y)
        assert used_index.equals(val.X.index)
    assert result["seasonal_logistic"]["config"] == {
        "penalty": "l2", "fit_intercept": True, "class_weight": None, "C": 1.0,
        "solver": "lbfgs", "max_iter": 1000, "tol": 1e-4,
    }


def test_metrics_agree_with_hand_calculation_and_do_not_report_thresholds():
    y = pd.Series([0, 1, 1, 0])
    scores = pd.Series([0.1, 0.9, 0.4, 0.8])
    result = baseline._evaluate_scores(y, scores)
    assert result["average_precision"] == pytest.approx((1 + 2 / 3) / 2)
    assert result["brier_score"] == pytest.approx((0.01 + 0.01 + 0.36 + 0.64) / 4)
    assert set(result["precision_recall_curve"]) == {"precision", "recall"}
    assert result["score_summary"]["reported_event"]["mean"] == pytest.approx(0.65)


def test_repeated_baselines_have_identical_results(development_rows):
    train, val = map(baseline._prepare_sample, development_rows)
    assert baseline._compare(train, val) == baseline._compare(train, val)


def _source_row(district, day, label="0"):
    return [district, "Synthetic district", "SYN-P", "Synthetic parent", day, label, "pseudo_absence_hydro"]


def test_locked_source_rows_use_keys_only_and_never_read_their_labels():
    class LockedRow(list):
        def __getitem__(self, position):
            assert position in (REQUIRED_COLUMNS.index("date"), REQUIRED_COLUMNS.index("district_code"))
            return super().__getitem__(position)

    locked = baseline.APPROVED_PROTOCOL.locked_test
    origin = (locked.start - timedelta(days=1)).isoformat()
    rows = iter([
        REQUIRED_COLUMNS,
        LockedRow(_source_row("SYN-B", origin, "UNREADABLE")),
        _source_row("SYN-A", "2024-12-28"),
        LockedRow(_source_row("SYN-A", origin, "UNREADABLE")),
        LockedRow(_source_row("SYN-B", locked.end.isoformat(), "UNREADABLE")),
    ])
    panel, digest = baseline._development_panel(rows)
    assert panel["date"].tolist() == ["2024-12-28"]
    expected_keys = f"district_code,target_date\nSYN-A,{locked.start}\nSYN-B,{locked.start}\n"
    assert digest == sha256(expected_keys.encode("utf-8")).hexdigest()


def test_loader_stops_on_snapshot_or_membership_drift(tmp_path, monkeypatch):
    snapshot = tmp_path / "synthetic.csv"
    text = io.StringIO(newline="")
    writer = csv.writer(text)
    writer.writerow(REQUIRED_COLUMNS)
    writer.writerow(_source_row("SYN-A", "2019-01-03"))
    payload = text.getvalue().encode("utf-8")
    snapshot.write_bytes(payload)
    monkeypatch.setattr(baseline, "STAGE4_PANEL", snapshot)
    with pytest.raises(ValueError, match="SHA-256 panel berbeda"):
        baseline._load_approved_development()
    monkeypatch.setattr(baseline, "APPROVED_SHA256", sha256(payload).hexdigest())
    with pytest.raises(ValueError, match="Hash keanggotaan test terkunci berbeda"):
        baseline._load_approved_development()


def test_runner_uses_only_the_development_api_and_stops_on_count_drift(development_rows, monkeypatch):
    calls = []

    class DevelopmentOnly:
        def development_partition(self, name):
            calls.append(name)
            return {"train": development_rows[0], "validation": development_rows[1]}[name]

        def __getattr__(self, name):
            raise AssertionError(f"Runner attempted to open forbidden split state: {name}")

    monkeypatch.setattr(baseline, "_git_metadata", lambda: {"branch": "JAKOY"})
    monkeypatch.setattr(baseline, "_load_approved_development", lambda: (DevelopmentOnly(), "SYN", "SYN"))

    def unexpected_fit(*args):
        pytest.fail("Fitting must stop on contract drift")

    monkeypatch.setattr(baseline, "_compare", unexpected_fit)
    with pytest.raises(ValueError, match="Split train berbeda"):
        baseline.run_experiment()
    assert calls == ["train"]


def test_successful_runner_requests_only_train_and_validation(development_rows, monkeypatch):
    calls = []
    partitions = {}
    for name, (start, end), fixture in zip(
        ("train", "validation"), baseline.SPLIT_BOUNDS[:2], development_rows, strict=True,
    ):
        rows = fixture.loc[fixture["flood_next_day"].isin([0, 1])].iloc[:2].copy()
        if rows["flood_next_day"].nunique() != 2:
            rows = fixture.iloc[[0, 2]].copy()
        rows["target_date"] = pd.to_datetime([start, end])
        rows["feature_date"] = rows["target_date"] - pd.Timedelta(days=1)
        partitions[name] = rows

    class DevelopmentOnly:
        def development_partition(self, name):
            calls.append(name)
            return partitions[name]

        def __getattr__(self, name):
            raise AssertionError(f"Runner attempted to open forbidden split state: {name}")

    monkeypatch.setattr(baseline, "_git_metadata", lambda: {"branch": "JAKOY"})
    monkeypatch.setattr(baseline, "_load_approved_development", lambda: (DevelopmentOnly(), "SYN", "SYN"))
    monkeypatch.setattr(baseline, "APPROVED_COUNTS", {"train": (1, 1, 0, 1), "validation": (1, 1, 0, 1)})
    report = baseline.run_experiment()
    assert calls == ["train", "validation"]
    assert report["locked_test"] == {"keys_sha256": "SYN", "labels_used": False, "evaluated": False}
    assert report["validation_ap_reference"] == 0.5
