"""Exercise aligned issue times and provenance in the 72-hour evaluation inputs."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

import pytest

from src.ml import flood_72h_evaluation_inputs as inputs
from src.ml.flood_window_labels import EVIDENCE_FIELDS


ORIGIN = datetime(2025, 5, 12, tzinfo=timezone.utc)
CODE = "32.04.12"


def fixture(tmp_path, monkeypatch, records):
    boundary = tmp_path / inputs.BOUNDARY
    boundary.parent.mkdir(parents=True)
    boundary.write_text(json.dumps({"features": [{"properties": {"district_code": CODE}}]}))
    paths = [tmp_path / name for name in records]
    digest = sha256(boundary.read_bytes()).hexdigest()

    def entries(root, *, kinds):
        assert kinds == ("live",)
        return paths

    def files(path):
        return {
            "metadata.json": json.dumps({"kind": "live", "snapshot_id": path.name}).encode(),
            "metadata/input_hashes.json": json.dumps({
                inputs.BOUNDARY.as_posix(): {"digest": digest},
            }).encode(),
            "snapshot": records[path.name],
        }

    monkeypatch.setattr(inputs, "entries", entries)
    monkeypatch.setattr(inputs, "verified_files", files)
    monkeypatch.setattr(inputs, "read_rainfall_snapshot", lambda bundle: bundle["snapshot"])


def snapshot(available, mm):
    return {
        "retrieved_at": available,
        "districts": {CODE: {"periods": [
            {"start": ORIGIN + timedelta(days=i), "end": ORIGIN + timedelta(days=i + 1), "rainfall_mm": mm}
            for i in range(3)
        ]}},
    }


def evidence(*rows):
    return ("\n".join((",".join(EVIDENCE_FIELDS), *rows)) + "\n").encode()


def test_latest_available_forecast_is_selected_once_per_issue(tmp_path, monkeypatch):
    fixture(tmp_path, monkeypatch, {
        "early": snapshot(ORIGIN - timedelta(minutes=25), 1),
        "newer": snapshot(ORIGIN - timedelta(minutes=15), 2),
        "incomplete": None,
    })
    report, rows = inputs.assemble(tmp_path, evidence())
    row, = rows
    assert report["collapsed_overlapping_origins"] == 1
    assert report["incomplete_live_archives"] == ["incomplete"]
    assert report["status"] == "missing_binary_label_classes"
    assert row["forecast_snapshot_id"] == "newer"
    assert row["issued_at_utc"] == ORIGIN.isoformat()
    assert row["valid_until_utc"] == (ORIGIN + timedelta(hours=72)).isoformat()
    assert row["rain_48_72_mm"] == 2
    assert row["label"]["value"] is None


def test_onset_uses_aligned_target_and_keeps_episode_id(tmp_path, monkeypatch):
    fixture(tmp_path, monkeypatch, {"present": snapshot(ORIGIN - timedelta(minutes=45), 1)})
    onset = "traceable,event,32.04.12,onset,2025-05-12T00:05Z,2025-05-12T00:06Z,test source,test note"
    report, rows = inputs.assemble(tmp_path, evidence(onset))
    assert report["label_status_counts"] == {"verified_onset": 1}
    assert rows[0]["label"]["episode_ids"] == ("event",)
    assert report["status"] == "missing_binary_label_classes"


def test_forecast_postdating_cutoff_is_rejected(tmp_path, monkeypatch):
    fixture(tmp_path, monkeypatch, {"late": snapshot(ORIGIN + timedelta(minutes=1), 1)})
    with pytest.raises(ValueError, match="Forecast and target windows differ"):
        inputs.assemble(tmp_path, evidence())


def test_same_time_forecasts_with_different_values_are_rejected(tmp_path, monkeypatch):
    timestamp = ORIGIN - timedelta(minutes=15)
    fixture(tmp_path, monkeypatch, {"a": snapshot(timestamp, 1), "b": snapshot(timestamp, 2)})
    with pytest.raises(ValueError, match="Conflicting forecasts"):
        inputs.assemble(tmp_path, evidence())


def test_a_window_that_has_not_ended_cannot_enter_evaluation(tmp_path, monkeypatch):
    fixture(tmp_path, monkeypatch, {"present": snapshot(ORIGIN - timedelta(minutes=30), 1)})
    onset = "early,event,32.04.12,onset,2025-05-12T00:05Z,2025-05-12T00:06Z,test source,test note"
    report, rows = inputs.assemble(tmp_path, evidence(onset), as_of=ORIGIN + timedelta(hours=71))
    assert report["label_status_counts"] == {"window_pending": 1}
    assert rows[0]["label"]["value"] is None
    report, rows = inputs.assemble(tmp_path, evidence(onset), as_of=ORIGIN + timedelta(hours=72))
    assert report["label_status_counts"] == {"verified_onset": 1}
    assert rows[0]["label"]["value"] == 1
