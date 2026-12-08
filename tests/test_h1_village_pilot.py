"""Checks for matching positive village reports and ranking ties."""

import pytest

from src.ml.h1_village_pilot import case_percentile, report_days, top_districts


def test_mentions_use_verified_parent_and_deduplicate_same_day():
    def village(code, parent, name, status="VERIFIED"):
        return {"adm4_code": code, "adm3_code": parent, "desa_kelurahan_name": name,
                "verification_status": status}

    def report(parent, mentions, day="2021-01-06"):
        return {"district_code": parent, "date": day, "matched_villages": mentions}

    roster = [
        village("a", "district-a", "Sukamaju"),
        village("b", "district-b", "Sukamaju"),
        village("c", "district-a", "Ambiguous"),
        village("d", "district-a", "Ambiguous"),
        village("e", "district-a", "Unverified", status="UNKNOWN"),
    ]
    events = [
        report("district-a", "Suka Maju;Ambiguous;Unverified;Unknown"),
        report("district-a", "sukamaju"),
        report("district-b", "Sukamaju"),
        report("district-a", "Sukamaju", day="2022-03-01"),
    ]

    results = report_days(roster, events, ("2021-01-01", "2021-12-31"))
    assert results == {("district-a", "2021-01-06"): {"a"}, ("district-b", "2021-01-06"): {"b"}}
    assert top_districts(results) == ("district-a", "district-b")


def test_ranking_scores_positive_locations_and_handles_ties_without_labels():
    assert case_percentile({"a": 2, "b": 2, "c": 2}, {"a"}) == pytest.approx(0.5)
    assert case_percentile({"a": 4, "b": 2, "c": 1}, {"a"}) == pytest.approx(1.0)
    assert case_percentile({"a": 1, "b": 2, "c": 4}, {"a", "c"}) == pytest.approx(0.5)
    with pytest.raises(ValueError):
        case_percentile({"a": 2, "b": 1}, {"missing"})
