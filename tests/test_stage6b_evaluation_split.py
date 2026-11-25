"""Offline split tests with a synthetic Stage 4 panel, not production data."""

from dataclasses import FrozenInstanceError
from datetime import date

import pandas as pd
import pytest

from src.ml.evaluation_split import (
    APPROVED_COUNTS,
    APPROVED_PROTOCOL,
    APPROVED_TEST_KEYS_SHA256,
    COUNT_KEYS,
    DateWindow,
    EvaluationSplit,
    SplitProtocol,
    verify_approved_audit,
)


def _window(start: str, end: str) -> DateWindow:
    return DateWindow(date.fromisoformat(start), date.fromisoformat(end))


@pytest.fixture
def protocol() -> SplitProtocol:
    return SplitProtocol(
        _window("2024-01-02", "2024-01-03"),
        _window("2024-01-10", "2024-01-11"),
        _window("2024-01-18", "2024-01-19"),
    )


@pytest.fixture
def synthetic_panel() -> pd.DataFrame:
    statuses = {1: "reported_event", 0: "pseudo_absence_hydro", -1: "unknown_no_report"}
    labels = {("SYN-A", 3): 1, ("SYN-A", 10): 0, ("SYN-B", 10): 1, ("SYN-A", 18): 1}
    rows = []
    for d in pd.date_range("2024-01-01", "2024-01-20"):
        for code in ("SYN-A", "SYN-B"):
            if (code, d.day) == ("SYN-B", 3):
                continue
            label = labels.get((code, d.day), -1)
            rows.append({
                "district_code": code, "district_name": f"Synthetic district {code}",
                "parent_code": f"P-{code}", "parent_name": f"Synthetic parent {code}",
                "date": d.strftime("%Y-%m-%d"), "flood_label": label, "label_status": statuses[label],
            })
    return pd.DataFrame(rows[::-1])


def test_inclusive_chronological_split_applies_globally(synthetic_panel, protocol):
    split = EvaluationSplit(synthetic_panel, protocol)
    for rows, start, end in [
        (split.development_partition("train"), "2024-01-02", "2024-01-03"),
        (split.development_partition("validation"), "2024-01-10", "2024-01-11"),
        (split.locked_test_keys(), "2024-01-18", "2024-01-19"),
    ]:
        assert rows["target_date"].unique().tolist() == pd.date_range(start, end).tolist()
        assert rows.groupby("target_date")["district_code"].nunique().eq(2).all()
        assert not rows.duplicated(["district_code", "target_date"]).any()

    val = split.development_partition("validation")
    assert val["target_date"].sub(val["feature_date"]).eq(pd.Timedelta(days=1)).all()
    assert len(val[val.flood_next_day.eq(0)]) == 1


def test_splits_and_label_windows_do_not_overlap_and_exclusions_are_audited(synthetic_panel, protocol):
    report = EvaluationSplit(synthetic_panel, protocol).audit()
    report_windows = list(report["splits"].values())
    for left, right in zip(report_windows, report_windows[1:]):
        assert left["label_window_end"] < right["label_window_start"]
    assert report["exclusions"]["embargo_train_validation"]["target_date_ranges"] == [
        {"start": "2024-01-04", "end": "2024-01-09"},
    ]
    assert report["exclusions"]["embargo_validation_test"]["target_date_ranges"] == [
        {"start": "2024-01-12", "end": "2024-01-17"},
    ]
    assert report["exclusions"]["after_locked_test"]["counts"]["end_of_series"] == 2
    accounted = [
        part["counts"]["total"] for section in ("splits", "exclusions") for part in report[section].values()
    ]
    assert sum(accounted) == report["rows"] == len(synthetic_panel)
    train = report["splits"]["train"]
    assert train["counts"]["unique_positive_dates"] == 1
    assert train["by_year"][0]["target_year"] == 2024
    assert sum(group["total"] for group in train["by_year_and_parent"]) == 4
    assert train["by_parent"][1]["reported_event"] == 0


def test_unknown_and_missing_targets_are_distinct_and_not_joined_across_regions(synthetic_panel, protocol):
    train = EvaluationSplit(synthetic_panel, protocol).development_partition("train")
    lookup = train.set_index(["district_code", "target_date"])
    jan3 = pd.Timestamp("2024-01-03")
    assert lookup.loc[("SYN-A", jan3), "flood_next_day"] == 1
    missing = lookup.loc[("SYN-B", jan3)]
    assert pd.isna(missing.flood_next_day)
    assert missing.target_status == "missing_target_date"
    unknown = lookup.loc[("SYN-B", pd.Timestamp("2024-01-02"))]
    assert unknown.flood_next_day == -1
    assert unknown.target_status == "unknown_no_report"


def test_duplicate_source_key_is_rejected(synthetic_panel, protocol):
    duplicate = pd.concat([synthetic_panel, synthetic_panel.iloc[[0]]])
    with pytest.raises(ValueError, match="duplikat"):
        EvaluationSplit(duplicate, protocol)


@pytest.mark.parametrize("validation_start", ["2024-01-02", "2024-01-08", "2024-01-09"])
def test_invalid_or_touching_inclusive_label_windows_are_rejected(validation_start):
    with pytest.raises(ValueError, match="tumpang tindih"):
        SplitProtocol(
            _window("2024-01-02", "2024-01-03"),
            _window(validation_start, "2024-01-11"),
            _window("2024-01-18", "2024-01-19"),
        )


def test_invalid_date_window_is_rejected():
    with pytest.raises(ValueError, match="start <= end"):
        _window("2024-01-03", "2024-01-02")


def test_approved_configuration_is_frozen():
    with pytest.raises(FrozenInstanceError):
        APPROVED_PROTOCOL.locked_test.end = date(2026, 10, 26)


def test_locked_test_is_keys_only_and_output_is_deterministic(synthetic_panel, protocol):
    split = EvaluationSplit(synthetic_panel, protocol)
    shuffled = EvaluationSplit(synthetic_panel.sample(frac=1, random_state=12), protocol)
    assert split.audit() == shuffled.audit()
    key_copy = split.locked_test_keys()
    assert list(key_copy.columns) == ["district_code", "target_date"]
    key_copy["district_code"] = "REPLACED"
    pd.testing.assert_frame_equal(split.locked_test_keys(), shuffled.locked_test_keys())
    train_copy = split.development_partition("train")
    train_copy["target_status"] = "REPLACED"
    pd.testing.assert_frame_equal(split.development_partition("train"), shuffled.development_partition("train"))
    with pytest.raises(ValueError, match="akses label"):
        split.development_partition("locked_test")


def test_approved_audit_rejects_drift_in_counts_or_test_membership():
    report = {
        "splits": {
            name: {"counts": dict(zip(COUNT_KEYS, values)) | {"total": sum(values[:3])}}
            for name, values in APPROVED_COUNTS.items()
        },
        "locked_test_keys_sha256": APPROVED_TEST_KEYS_SHA256,
    }
    verify_approved_audit(report)
    report["locked_test_keys_sha256"] = "different keys"
    with pytest.raises(ValueError, match="Kunci locked test berubah"):
        verify_approved_audit(report)
    report["splits"]["validation"]["counts"]["unknown_no_report"] -= 1
    with pytest.raises(ValueError, match="Hitungan validation berbeda"):
        verify_approved_audit(report)
