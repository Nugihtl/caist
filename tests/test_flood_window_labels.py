"""Exercise the label contract without inventing production observations."""

import json

import pytest

from src.ml.flood_window_labels import DEFAULT_EVIDENCE, EVIDENCE_FIELDS, audit
from config.settings import BOUNDARIES_FILE


CODES = ("32.04.12", "32.77.01")
BOUNDARY = json.dumps({"features": [{"properties": {"district_code": code}} for code in CODES]}).encode()
HEADER = ",".join(EVIDENCE_FIELDS)
ORIGIN = "2025-05-12T00:00+07:00"
END = "2025-05-15T00:00+07:00"


def ledger(*rows):
    return "\n".join((HEADER, *rows)).encode()


def row(id_, kind, start, end, *, code=CODES[0]):
    episode = "" if kind == "verified_clear" else "test-episode"
    return f"{id_},{episode},{code},{kind},{start},{end},test source,test evidence"


def check(*rows, origin=ORIGIN, code=CODES[0]):
    query = f"district_code,issued_at\n{code},{origin}\n".encode()
    return audit(BOUNDARY, ledger(*rows), query)["windows"][0]


def test_unknown_without_verified_coverage_or_with_a_gap():
    assert check()["status"] == "coverage_incomplete"
    a = row("a", "verified_clear", ORIGIN, "2025-05-13T00:00+07:00")
    b = row("b", "verified_clear", "2025-05-13T00:01+07:00", END)
    assert check(a, b)["value"] is None


def test_adjacent_clear_intervals_cover_only_their_district():
    middle = "2025-05-13T00:00+07:00"
    a = row("a", "verified_clear", ORIGIN, middle)
    b = row("b", "verified_clear", middle, END)
    result = check(b, a)
    assert result["value"] == 0
    assert result["evidence_ids"] == ("a", "b")
    assert check(a, b, code=CODES[1])["value"] is None


def test_flood_observation_without_onset_remains_unknown():
    event = row("flood", "observed_flood", "2025-05-14T00:00+07:00", END)
    assert check(event)["status"] == "onset_unresolved"


def test_onset_must_be_strictly_future_and_inside_the_window():
    event = row("onset", "onset", "2025-05-14T23:59+07:00", END)
    assert check(event)["value"] == 1
    assert check(event)["episode_ids"] == ("test-episode",)
    assert check(event, origin="2025-05-14T23:59+07:00")["value"] is None
    late = row("late", "onset", "2025-05-14T23:59+07:00", "2025-05-15T00:01+07:00")
    assert check(late)["value"] is None
    at_end = row("after", "onset", END, "2025-05-15T00:01+07:00")
    assert check(at_end)["value"] is None


def test_conflicting_sources_do_not_produce_labels():
    event = row("event", "onset", "2025-05-14T21:00+07:00", "2025-05-14T21:01+07:00")
    clear = row("clear", "verified_clear", ORIGIN, END)
    result = check(event, clear)
    assert result["status"] == "conflicting_evidence"
    assert result["value"] is None
    assert audit(BOUNDARY, ledger(event, clear))["conflicts"] == [("clear", "event")]


@pytest.mark.parametrize("candidate,match", [
    (row("a", "verified_clear", "2025-05-12T00:00", END), "UTC offset"),
    (row("b", "verified_clear", END, ORIGIN), "end must follow"),
    (row("c", "onset", ORIGIN, END, code="32.00.00"), "Unknown Stage 4"),
    (row("d", "verified_clear", ORIGIN, END).removesuffix("test evidence"), "review note"),
])
def test_invalid_evidence(candidate, match):
    with pytest.raises(ValueError, match=match):
        audit(BOUNDARY, ledger(candidate))


def test_duplicate_windows_are_detected_across_timezone_representations():
    query = f"district_code,issued_at\n{CODES[0]},{ORIGIN}\n{CODES[0]},2025-05-11T17:00Z\n".encode()
    with pytest.raises(ValueError, match="duplicate forecast origin"):
        audit(BOUNDARY, ledger(), query)


def test_committed_public_pilot_passes_structural_checks_without_clear_coverage():
    result = audit(BOUNDARIES_FILE.read_bytes(), DEFAULT_EVIDENCE.read_bytes())
    assert result["districts_in_scope"] == 80
    assert result["evidence_counts"] == {"onset": 3, "observed_flood": 3, "verified_clear": 0}
    assert result["label_evidence_status"] == "missing_onsets_or_clear_coverage"
    assert result["conflicts"] == []
