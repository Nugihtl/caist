"""Regression checks for rainfall coverage and chronological village rankings."""

from dataclasses import replace

import numpy as np
import pytest

from src.data import h1_village_validation_runs as runs
from src.ml import h1_village_validation as validation


def test_forecast_windows_take_one_run_before_midnight_wib():
    initialized, windows = runs.forecast_windows("2026-01-04")
    before, target = windows.values()
    assert initialized.isoformat() == "2026-01-03T00:00:00+00:00"
    assert (len(before), before[0], before[-1]) == (17, "2026-01-03T01:00:00Z", "2026-01-03T17:00:00Z")
    assert (len(target), target[0], target[-1]) == (24, "2026-01-03T18:00:00Z", "2026-01-04T17:00:00Z")


def test_totals_are_missing_if_even_one_hour_is_unknown():
    _, windows = runs.forecast_windows("2026-01-04")
    values = {(node, hour): 1.0 for node in ("complete", "gap") for hours in windows.values()
              for hour in hours}
    values["gap", windows[runs.FEATURES[1]][-1]] = None
    assert runs.total_rainfall(values, ("complete", "gap"), windows) == {
        "complete": dict(zip(runs.FEATURES, (17.0, 24.0))),
    }


def test_incomplete_regions_do_not_change_the_regional_candidate_set():
    day = "2026-01-04"
    villages = {
        "A1": {"district": "A", "prior": 5, "support": {"X": 1}},
        "A2": {"district": "A", "prior": 0, "support": {"X": 1}},
        "B1": {"district": "B", "prior": 1, "support": {"X": 0.4, "Y": 0.6}},
        "B2": {"district": "B", "prior": 0, "support": {"Y": 1}},
    }
    forecast = {"nodes": {"X": dict(zip(runs.FEATURES, (1, 10)))},
                "reused_nodes": 1, "archives": [], "unusable_batches": {}}
    args = ({day: ["A1"]}, villages, {day: forecast}, 1)
    regional, local, coverage = validation.build_choices(*args)
    assert regional == [] and coverage[0]["available_villages"] == 2
    assert local[0].codes == ("A1", "A2") and local[0].reported.tolist() == [0]

    forecast["nodes"]["Y"] = dict(zip(runs.FEATURES, (11, 20)))  # Same frozen date, complete grid.
    regional, _, coverage = validation.build_choices(*args)
    assert coverage[0]["regional_complete"]
    assert regional[0].codes == ("A1", "A2", "B1", "B2")
    assert regional[0].rain[2] == pytest.approx([7, 16])


def test_weather_fit_and_paired_test_only_use_their_own_cases():
    fit = validation.Choice("2025-12-01", ("A", "B"), np.array([0]), np.zeros(2),
                            np.array([[0, 20], [0, 0]]))
    test = replace(fit, day="2026-01-04", reported=np.array([1]))
    villages = {code: {"district": "A", "parent": "32.04"} for code in fit.codes}
    beta = validation.fit_weather([fit], {fit.day: fit.day}, 0.1)

    assert beta[0] == 0 and beta[1] > 0
    result = validation.summarize(
        validation.case_scores([test], beta, villages), {test.day: test.day}, runs.PROTOCOL,
    )
    lift = result["paired_log_score_gain"][validation.CANDIDATE]
    assert lift["mean"] < 0 and lift["episode_bootstrap_95"] is None
    assert result["village_days"] == 1  # A second location remains an alternative, not a negative.


def test_episodes_are_defined_before_coverage_filtering_and_ties_share_credit():
    groups = validation.episode_ids(["2026-01-01", "2026-01-04", "2026-01-07", "2026-02-01"], 3)
    assert groups["2026-01-01"] == groups["2026-01-07"] != groups["2026-02-01"]
    ranks, credit = validation.rank_diagnostics(np.array([2, 1, 1, 0]), count=2)
    assert ranks.tolist() == [1, 2.5, 2.5, 4]
    assert credit.tolist() == [1, 0.5, 0.5, 0]
