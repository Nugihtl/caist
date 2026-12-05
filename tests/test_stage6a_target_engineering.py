"""Unit tests using synthetic district-day rows only, never Stage 4 production data."""

from __future__ import annotations

import pandas as pd
import pytest

from src.ml.target_engineering import (
    audit_feature_columns,
    audit_target_date_rain,
    build_next_day_targets,
    summarize_targets,
)


def _row(district: str, date: str, label: int, **overrides) -> dict:
    statuses = {1: "reported_event", 0: "pseudo_absence_hydro", -1: "unknown_no_report"}
    return {
        "district_code": district,
        "district_name": f"Synthetic district {district}",
        "parent_code": "P-A",
        "parent_name": "Synthetic parent A",
        "date": date,
        "flood_label": label,
        "label_status": statuses[label],
        **overrides,
    }


@pytest.fixture
def synthetic_panel() -> pd.DataFrame:
    # Intentionally unsorted; B has a later row but no row on January 1.
    return pd.DataFrame([
        _row("A", "2024-01-02", 0),
        _row("B", "2023-12-31", 0, parent_code="P-B", parent_name="Synthetic parent B"),
        _row("A", "2023-12-31", -1),
        _row("A", "2024-01-03", 1),
        _row("A", "2024-01-01", -1),
        _row("B", "2024-01-02", 1, parent_code="P-B", parent_name="Synthetic parent B"),
        _row("A", "2023-12-30", 0),
    ])


def _lookup(targets: pd.DataFrame, district: str, date: str) -> pd.Series:
    return targets.set_index(["district_code", "feature_date"]).loc[district, pd.Timestamp(date)]


def test_exact_horizon_preserves_unknown_and_uses_only_same_district(synthetic_panel):
    before = synthetic_panel.copy(deep=True)
    targets = build_next_day_targets(synthetic_panel)
    assert len(targets) == len(before)
    pd.testing.assert_frame_equal(synthetic_panel, before)
    assert (targets["target_date"] - targets["feature_date"]).eq(pd.Timedelta(days=1)).all()
    assert str(targets["flood_next_day"].dtype) == "Int8"

    unknown = _lookup(targets, "A", "2023-12-31")
    assert unknown.target_date == pd.Timestamp("2024-01-01")
    assert (unknown.flood_next_day, unknown.target_status) == (-1, "unknown_no_report")
    pseudo = _lookup(targets, "A", "2024-01-01")
    assert (pseudo.flood_next_day, pseudo.target_status) == (0, "pseudo_absence_hydro")
    positive = _lookup(targets, "A", "2024-01-02")
    assert (positive.flood_next_day, positive.target_status) == (1, "reported_event")

    gap = _lookup(targets, "B", "2023-12-31")
    assert pd.isna(gap.flood_next_day)  # Not A's January 1 or B's January 2 label.
    assert gap.target_status == "missing_target_date"
    assert set(targets.loc[targets.target_status.eq("end_of_series"), "district_code"]) == {"A", "B"}
    assert targets.loc[targets.target_status.eq("end_of_series"), "flood_next_day"].isna().all()


def test_leap_day_is_not_skipped():
    panel = pd.DataFrame([_row("A", "2024-02-28", -1), _row("A", "2024-02-29", 1)])
    result = _lookup(build_next_day_targets(panel), "A", "2024-02-28")
    assert result.target_date == pd.Timestamp("2024-02-29")
    assert result.flood_next_day == 1


@pytest.mark.parametrize("overrides", [
    {"district_name": "Synthetic renamed district"},
    {"parent_code": "P-B", "parent_name": "Synthetic parent B"},
    {"boundary_version": "v2"},
])
def test_boundary_change_does_not_bridge_labels(overrides):
    panel = pd.DataFrame([
        _row("A", "2024-01-01", 0, boundary_version="v1"),
        _row("A", "2024-01-02", 1, **({"boundary_version": "v1"} | overrides)),
        _row("A", "2024-01-03", 1, **({"boundary_version": "v1"} | overrides)),
    ])
    targets = build_next_day_targets(panel)
    changed = _lookup(targets, "A", "2024-01-01")
    assert pd.isna(changed.flood_next_day)
    assert changed.target_status == "boundary_change"
    assert changed.boundary_version == "v1"
    assert _lookup(targets, "A", "2024-01-02").flood_next_day == 1


def test_recode_is_not_joined_by_name():
    panel = pd.DataFrame([
        _row("A", "2024-01-01", 0),
        _row("B", "2024-01-02", 1, district_name="Synthetic district A"),
    ])
    targets = build_next_day_targets(panel)
    assert targets["flood_next_day"].isna().all()
    assert targets["target_status"].eq("end_of_series").all()


def test_boundary_proxy_also_works_without_a_version_column():
    panel = pd.DataFrame([
        _row("A", "2024-01-01", 0),
        _row("A", "2024-01-02", 1, parent_code="P-B"),
    ])
    changed = _lookup(build_next_day_targets(panel), "A", "2024-01-01")
    assert changed.target_status == "boundary_change"
    assert pd.isna(changed.flood_next_day)


def test_duplicate_district_date_is_rejected(synthetic_panel):
    duplicate = synthetic_panel.iloc[[0]].assign(flood_label=1, label_status="reported_event")
    with pytest.raises(ValueError, match="duplikat"):
        build_next_day_targets(pd.concat([synthetic_panel, duplicate]))


@pytest.mark.parametrize("date", ["2023-02-29", "2024-1-01", "2024-01-01T00:00:00+07:00", None])
def test_invalid_or_ambiguous_dates_are_rejected(date):
    with pytest.raises(ValueError, match="hari kalender valid"):
        build_next_day_targets(pd.DataFrame([_row("A", date, 0)]))


@pytest.mark.parametrize(("overrides", "error"), [
    ({"flood_label": None}, "flood_label"),
    ({"flood_label": 2}, "flood_label"),
    ({"label_status": "reported_event"}, "label_status"),
    ({"boundary_version": ""}, "boundary_version"),
    ({"parent_code": None}, "parent_code"),
])
def test_invalid_label_and_geography_are_rejected(overrides, error):
    with pytest.raises(ValueError, match=error):
        build_next_day_targets(pd.DataFrame([_row("A", "2024-01-01", 0, **overrides)]))


def test_missing_columns_and_empty_panel_are_rejected(synthetic_panel):
    with pytest.raises(ValueError, match="Kolom wajib"):
        build_next_day_targets(synthetic_panel.drop(columns="label_status"))
    with pytest.raises(ValueError, match="kosong"):
        build_next_day_targets(synthetic_panel.iloc[:0])


def test_report_uses_target_year_keeps_zero_positive_years_and_counts_unknowns(synthetic_panel):
    report = summarize_targets(build_next_day_targets(synthetic_panel))
    years = {row["target_year"]: row for row in report["by_target_year"]}
    assert years[2023]["reported_event"] == 0
    assert years[2023]["unknown_no_report"] == 1
    assert years[2024]["reported_event"] == 1
    assert years[2024]["missing_target_date"] == 1
    parents = {row["parent_code"]: row for row in report["by_parent"]}
    assert parents["P-A"]["reported_event"] == 1
    assert parents["P-B"]["proxy_binary_rows"] == 0
    assert report["overall"]["total"] == len(synthetic_panel)
    assert report["overall"]["proxy_binary_rows"] == 2
    assert sum(row["total"] for row in report["by_target_year_and_parent"]) == len(synthetic_panel)


def test_outcome_weather_and_unreviewed_columns_do_not_enter_target_output(synthetic_panel):
    panel = synthetic_panel.assign(
        flood_event_rows=1, flood_reported=1, precipitation_mm_day=42,
        rain_3day_mm=42, precipitation_next_day=99,
        landcover_60_bare_sparse_vegetation_share=0, chirps_pixel_count=1,
    )
    audit = audit_feature_columns(panel.columns)
    assert audit["excluded_label_or_outcome"] == [
        "flood_label", "label_status", "flood_event_rows", "flood_reported",
    ]
    assert audit["historical_rain_requires_as_of_proof"] == ["precipitation_mm_day", "rain_3day_mm"]
    assert audit["static_requires_vintage_review"] == ["landcover_60_bare_sparse_vegetation_share"]
    assert audit["excluded_quality_control"] == ["chirps_pixel_count"]
    assert audit["excluded_unreviewed"] == ["precipitation_next_day"]
    targets = build_next_day_targets(panel)
    assert list(targets.columns) == [
        "district_code", "district_name", "parent_code", "parent_name",
        "feature_date", "target_date", "flood_next_day", "target_status",
    ]


def test_dry_component_audit_uses_target_date_and_keeps_unavailable_rain_separate():
    panel = pd.DataFrame([
        _row("A", "2024-01-01", -1, precipitation_mm_day=1, rain_3day_mm=3),
        _row("A", "2024-01-02", 1, precipitation_mm_day=5, rain_3day_mm=8),
        _row("A", "2024-01-03", -1, precipitation_mm_day=1, rain_3day_mm=None),
        _row("A", "2024-01-04", 0, precipitation_mm_day=1, rain_3day_mm=9),
    ])
    audit = {
        row["target_status"]: row for row in audit_target_date_rain(panel, build_next_day_targets(panel))
    }
    assert audit["reported_event"]["does_not_meet_dry_component"] == 1
    assert audit["reported_event"]["meets_dry_component"] == 0
    assert audit["pseudo_absence_hydro"]["meets_dry_component"] == 1
    assert audit["unknown_no_report"]["rain_unavailable"] == 1
