"""Synthetic point-in-time feature contract checks, without raw inputs or models."""

from dataclasses import replace

import pandas as pd
import pytest

from src.ml.feature_contract import CALENDAR_FEATURES, FeatureProvenance, build_feature_frame


@pytest.fixture
def target_dates() -> pd.Series:
    # WIB midnight on March 1 is February 29 at 17:00 UTC.
    return pd.Series(pd.to_datetime(["2024-01-01", "2024-03-01"]), index=["SYN-A", "SYN-B"])


def test_default_calendar_is_reproducible_and_leap_year_aware(target_dates):
    features = build_feature_frame(target_dates)
    assert list(features.columns) == list(CALENDAR_FEATURES)
    assert features.iloc[0].tolist() == [0.0, 1.0]
    assert ((features[CALENDAR_FEATURES[0]] ** 2 + features[CALENDAR_FEATURES[1]] ** 2) - 1).abs().max() < 1e-12
    pd.testing.assert_frame_equal(features, build_feature_frame(target_dates))


@pytest.mark.parametrize("name", [
    "flood_label", "label_status", "flood_event_rows", "flood_reported", "flood_next_day", "target_status",
    "target_date_rain", "source_event_rows", "future_bnpb_count", "district_code", "target_date",
    "chirps_pixel_count", "landcover_share_sum", "added_unreviewed_feature", "precipitation_mm_day", "rain_3day_mm",
])
def test_forbidden_metadata_and_unknown_names_fail_closed(target_dates, name):
    with pytest.raises(ValueError, match="Prediktor tidak diizinkan"):
        build_feature_frame(target_dates, requested=[name])


def test_extra_columns_and_supplied_calendar_are_not_silently_accepted(target_dates):
    with pytest.raises(ValueError, match="Prediktor tidak diizinkan"):
        build_feature_frame(target_dates, conditional_values=pd.DataFrame({"new_column": [1, 2]}))
    with pytest.raises(ValueError, match="Prediktor kondisional"):
        build_feature_frame(target_dates, conditional_values=pd.DataFrame({CALENDAR_FEATURES[0]: [1, 2]}))


@pytest.mark.parametrize("name", [
    "elevation_mean_m", "slope_mean_deg", "chirps_daily_mm_asof", "chirps_trailing_3day_mm_asof",
])
def test_conditional_predictors_are_disabled_without_proof(target_dates, name):
    with pytest.raises(ValueError, match="memerlukan nilai dan bukti provenance"):
        build_feature_frame(target_dates, requested=[name])


@pytest.fixture
def rain_case(target_dates):
    name = "chirps_daily_mm_asof"
    cutoff = target_dates.dt.tz_localize("Asia/Jakarta").dt.tz_convert("UTC")
    observation_end = cutoff - pd.Timedelta(hours=3)
    proof = FeatureProvenance(
        source="Synthetic CHIRPS fixture", version="SYN-v1", evidence_reference="SYN audit",
        available_at=cutoff - pd.Timedelta(hours=1), observation_start=observation_end - pd.Timedelta(days=1),
        observation_end=observation_end,
    )
    return name, pd.DataFrame({name: [1.0, 5.0]}, index=target_dates.index), proof, cutoff


def test_chirps_can_only_be_enabled_with_explicit_as_of_proof(target_dates, rain_case):
    name, values, proof, _ = rain_case
    features = build_feature_frame(
        target_dates, requested=[*CALENDAR_FEATURES, name], conditional_values=values, provenance={name: proof},
    )
    pd.testing.assert_series_equal(features[name], values[name])


def test_chirps_late_publication_is_rejected_in_wib(target_dates, rain_case):
    name, values, proof, cutoff = rain_case
    late = replace(proof, available_at=cutoff + pd.Timedelta(minutes=1))
    with pytest.raises(ValueError, match="tidak tersedia pada cutoff"):
        build_feature_frame(target_dates, requested=[name], conditional_values=values, provenance={name: late})


def test_three_day_chirps_window_requires_three_full_days(target_dates, rain_case):
    daily_name, values, proof, _ = rain_case
    name = "chirps_trailing_3day_mm_asof"
    values = values.rename(columns={daily_name: name})
    with pytest.raises(ValueError, match="durasi jendela"):
        build_feature_frame(target_dates, requested=[name], conditional_values=values, provenance={name: proof})
    trailing = replace(proof, observation_start=proof.observation_end - pd.Timedelta(days=3))
    pd.testing.assert_frame_equal(
        build_feature_frame(target_dates, requested=[name], conditional_values=values, provenance={name: trailing}),
        values,
    )


def test_future_or_incomplete_observation_cannot_be_made_eligible_by_a_publication_claim(target_dates, rain_case):
    name, values, proof, cutoff = rain_case
    future = replace(proof, observation_start=cutoff, observation_end=cutoff + pd.Timedelta(days=1))
    with pytest.raises(ValueError, match="belum selesai"):
        build_feature_frame(target_dates, requested=[name], conditional_values=values, provenance={name: future})
    missing = replace(proof, observation_start=None)
    with pytest.raises(ValueError, match=r"observation_start.*timestamp"):
        build_feature_frame(target_dates, requested=[name], conditional_values=values, provenance={name: missing})
    wrong_window = replace(proof, observation_start=proof.observation_start - pd.Timedelta(days=1))
    with pytest.raises(ValueError, match="durasi jendela"):
        build_feature_frame(
            target_dates, requested=[name], conditional_values=values, provenance={name: wrong_window},
        )


def test_static_requires_reviewed_vintage_boundary_and_aligned_evidence(target_dates, rain_case):
    _, _, proof, _ = rain_case
    name = "elevation_mean_m"
    values = pd.DataFrame({name: [550.0, 710.0]}, index=target_dates.index)
    with pytest.raises(ValueError, match="versi batas"):
        build_feature_frame(target_dates, requested=[name], conditional_values=values, provenance={name: proof})
    static_proof = replace(proof, source="Synthetic DEM", boundary_version="SYN boundary v1")
    wrong_index = replace(static_proof, available_at=static_proof.available_at.reset_index(drop=True))
    with pytest.raises(ValueError, match="selaras"):
        build_feature_frame(
            target_dates, requested=[name], conditional_values=values, provenance={name: wrong_index},
        )
    options = dict(requested=[name], conditional_values=values, provenance={name: static_proof})
    pd.testing.assert_frame_equal(build_feature_frame(target_dates, **options), values)
