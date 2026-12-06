"""Regression checks for the frozen H+1 classroom experiment."""

from datetime import date
import json
import math

import pytest

from src.ml.h1_demo import REPORT_PATH, load_h1_demo


def test_demo_score_reproduces_calendar_baseline_on_leap_day():
    baseline = load_h1_demo()
    assert baseline is not None
    target = date(2024, 2, 29)
    weights = json.loads(REPORT_PATH.read_bytes())["models"]["seasonal_logistic"]
    phase = math.tau * (target.timetuple().tm_yday - 1) / 366
    logit = (weights["intercept"]
             + weights["coefficients"]["calendar_season_sin"] * math.sin(phase)
             + weights["coefficients"]["calendar_season_cos"] * math.cos(phase))
    assert baseline.score(target) == pytest.approx(1 / (1 + math.exp(-logit)), abs=1e-12)


def test_demo_excludes_dates_outside_frozen_validation():
    baseline = load_h1_demo()
    with pytest.raises(ValueError, match="di luar masa validasi"):
        baseline.score(date(2026, 12, 6))


def test_incompatible_model_report_is_unavailable(tmp_path):
    path = tmp_path / "report.json"
    report = json.loads(REPORT_PATH.read_bytes())
    report["locked_test"]["evaluated"] = True
    path.write_text(json.dumps(report), encoding="utf-8")
    assert load_h1_demo(path) is None
