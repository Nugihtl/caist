"""Leakage checks for the research baseline and its dry-run entry point."""

import json

from src.ml import flood_72h_experiment as experiment
from src.ml.flood_window_labels import parse_timestamp


CALIBRATION = parse_timestamp("2025-01-10T00:00Z")
TEST = parse_timestamp("2025-01-20T00:00Z")
SEEN = "32.04.12"
UNSEEN = "32.77.03"


def row(code, start, end, value, episode=None, rain=1):
    return {
        "district_code": code,
        "issued_at_utc": f"2025-01-{start:02d}T00:00Z",
        "valid_until_utc": f"2025-01-{end:02d}T00:00Z",
        "rain_0_24_mm": rain,
        "rain_24_48_mm": rain / 2,
        "rain_48_72_mm": rain / 4,
        "label": {"value": value, "episode_ids": [episode] if episode else []},
    }


def test_split_excludes_crossing_windows_unknowns_and_earlier_spatial_holdout():
    train = row(SEEN, 2, 5, 1, "train")
    calibration = row(SEEN, 10, 13, 0)
    test_seen = row(SEEN, 20, 23, 0)
    test_unseen = row(UNSEEN, 20, 23, 1, "test")
    pairs = [
        train, calibration, test_seen, test_unseen, row(SEEN, 1, 4, None),
        row(UNSEEN, 2, 5, 1, "discard"), row(SEEN, 8, 11, 0), row(SEEN, 18, 21, 0),
    ]
    groups, audit = experiment.partition(pairs, CALIBRATION, TEST, {UNSEEN})
    assert groups == {
        "train": [train], "calibration": [calibration],
        "test_seen": [test_seen], "test_unseen": [test_unseen],
    }
    assert audit["excluded_crossing_windows"] == 2
    assert len(audit["partitions_missing_classes"]) == 4


def test_episode_leakage_is_detected_across_training_and_test():
    pairs = [
        row(SEEN, 4, 7, 1, "shared"), row(SEEN, 20, 23, 1, "shared"),
        row(UNSEEN, 20, 23, 1, "shared"),
    ]
    _, audit = experiment.partition(pairs, CALIBRATION, TEST, {UNSEEN})
    assert audit["episodes_crossing_partitions"] == {"shared": ["test", "train"]}


def test_blocked_cli_never_fits_even_when_run_is_requested(monkeypatch, tmp_path, capsys):
    file = tmp_path / "evidence.csv"
    file.write_bytes(b"fictional test")
    pairs = [row(SEEN, 2, 5, None), row(UNSEEN, 20, 23, None)]
    monkeypatch.setattr(experiment, "assemble", lambda *_: ({"label_status_counts": {}}, pairs))

    def wrong(_):
        raise AssertionError("A blocked experiment fitted a model")

    monkeypatch.setattr(experiment, "compare", wrong)
    code = experiment.main([
        "--evidence", str(file), "--calibration-start", CALIBRATION.isoformat(),
        "--test-start", TEST.isoformat(), "--holdout-district", UNSEEN, "--run-experiment",
    ])
    assert code == 2
    assert json.loads(capsys.readouterr().out)["status"] == "no_go"


def test_comparison_pipeline_uses_disjoint_synthetic_partitions():
    examples = [
        row(SEEN, 1, 4, 0), row(SEEN, 4, 7, 1, "train", rain=20),
        row(SEEN, 11, 14, 0), row(SEEN, 14, 17, 1, "calibration", rain=20),
        row(SEEN, 20, 23, 0), row(SEEN, 23, 26, 1, "seen", rain=20),
        row(UNSEEN, 20, 23, 0), row(UNSEEN, 23, 26, 1, "unseen", rain=20),
    ]
    groups, audit = experiment.partition(examples, CALIBRATION, TEST, {UNSEEN})
    assert audit["partitions_missing_classes"] == []
    assert audit["episodes_crossing_partitions"] == {}
    results = experiment.compare(groups)
    assert set(results) == {"test_seen", "test_unseen"}
    for metrics in results.values():
        assert metrics["constant_train_prevalence"]["brier"] == 0.25
        assert metrics["rainfall_logistic"]["average_precision"] == 1.0
        assert metrics["rainfall_logistic_calibrated"]["average_precision"] == 1.0
