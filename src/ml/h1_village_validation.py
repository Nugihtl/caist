"""Test whether initialized rainfall improves the ranking of named flood reports."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
import json
import math

import numpy as np
from scipy.optimize import minimize
from scipy.special import logsumexp
from scipy.stats import rankdata

from config.settings import ROOT_DIR
from src.data import ecmwf_forecast_archive as archive
from src.data import h1_village_validation_runs as acquisition
from src.gis.village_boundaries import PARENTS


HISTORY = "history"
CANDIDATE = "history_and_forecast"
HEURISTIC = "history_times_forecast"
MEASURES = ("mean_log_score", "mean_percentile", "top_10_fraction")


@dataclass(frozen=True)
class Choice:
    """Positive cases and comparable locations on one date or district-date."""

    day: str
    codes: tuple[str, ...]
    reported: np.ndarray
    history: np.ndarray
    rain: np.ndarray


def episode_ids(dates, gap_days):
    """Keep nearby reports in the same time block even if a run is missing."""
    groups = {}
    first = previous = None
    for day in sorted(set(dates)):
        current = date.fromisoformat(day)
        if previous is None or (current - previous).days > gap_days:
            first = day
        groups[day] = first
        previous = current
    return groups


def village_rainfall(villages, nodes):
    return {
        code: [math.fsum(weight * nodes[node][feature] for node, weight in spec["support"].items())
               for feature in acquisition.FEATURES]
        for code, spec in villages.items()
        if spec["support"] and spec["support"].keys() <= nodes.keys()
    }


def _choice(day, codes, observed, villages, rain, smoothing):
    codes = tuple(sorted(codes))
    if len(codes) < 2 or not observed or not observed.issubset(codes):
        raise ValueError("Invalid comparison set for a flood-report location")
    return Choice(
        day, codes, np.array([i for i, code in enumerate(codes) if code in observed]),
        np.log([villages[code]["prior"] + smoothing for code in codes]),
        np.array([rain[code] for code in codes]),
    )


def build_choices(reports, villages, forecasts, smoothing):
    """Include an area-date only when all its alternative locations have rainfall."""
    districts = defaultdict(set)
    for code, row in villages.items():
        districts[row["district"]].add(code)
    regional, within_district, coverage = [], [], []
    for day, codes in sorted(reports.items()):
        observed = set(codes)
        if len(observed) != len(codes) or not observed or not observed <= villages.keys():
            raise ValueError("Invalid frozen ADM4 flood-report locations")
        details = forecasts[day]
        rain = village_rainfall(villages, details["nodes"])
        complete = rain.keys() == villages.keys()
        if complete:
            regional.append(_choice(day, rain, observed, villages, rain, smoothing))
        positives = defaultdict(set)
        for code in observed:
            positives[villages[code]["district"]].add(code)
        for district, matches in sorted(positives.items()):
            candidates = districts[district]
            if candidates <= rain.keys() and len(candidates) >= 2:
                within_district.append(_choice(day, candidates, matches, villages, rain, smoothing))
        coverage.append({
            "date_wib": day, "known_reports": len(observed), "forecast_nodes": len(details["nodes"]),
            "available_villages": len(rain), "regional_complete": complete,
            **{key: details[key] for key in ("reused_nodes", "archives", "unusable_batches")},
        })
    return regional, within_district, coverage


def _fit_weights(choices, groups):
    by_day = Counter(row.day for row in choices)
    by_episode = Counter(groups[day] for day in by_day)
    return [1 / (len(by_episode) * by_episode[groups[row.day]] * by_day[row.day]) for row in choices]


def fit_weather(choices, groups, penalty):
    """Fit rainfall adjustments to historical odds using training episodes only."""
    predictors = [np.log1p(row.rain) for row in choices]
    return fit_adjustments(choices, groups, predictors, penalty, [(0, None)] * len(acquisition.FEATURES))


def fit_adjustments(choices, groups, predictors, penalty, bounds):
    """Fit additions to the historical scores on matched positive-report dates."""
    if not choices:
        return None
    inputs = list(zip(choices, predictors, _fit_weights(choices, groups), strict=True))
    if any(values.shape != (len(row.codes), len(bounds)) or not np.all(np.isfinite(values))
           for row, values, _ in inputs):
        raise ValueError("Predictors must cover the same alternatives as the score")

    def loss(beta):
        value = 0.5 * penalty * np.dot(beta, beta)
        gradient = penalty * beta
        for row, features, weight in inputs:
            logits = row.history + features @ beta
            log_weights = logits - logsumexp(logits)
            value -= weight * log_weights[row.reported].mean()
            gradient += weight * (np.exp(log_weights) @ features - features[row.reported].mean(axis=0))
        return value, gradient

    model = minimize(loss, np.zeros(len(bounds)), jac=True, method="L-BFGS-B", bounds=bounds)
    if not model.success or not np.all(np.isfinite(model.x)):
        raise ValueError(f"Conditional rainfall model did not converge: {model.message}")
    return model.x


def _logits(row, beta):
    models = {
        HISTORY: row.history,
        HEURISTIC: row.history + np.log(np.maximum(row.rain[:, 1], 0.01)),
    }
    if beta is not None:
        models[CANDIDATE] = row.history + np.log1p(row.rain) @ beta
    return models


def rank_diagnostics(logits, count=10):
    """Give tied locations their average rank and fractional shortlist credit."""
    values = -np.round(logits, decimals=10)
    rank = rankdata(values, method="average")
    first = rankdata(values, method="min")
    last = rankdata(values, method="max")
    return rank, np.clip((count - first + 1) / (last - first + 1), 0, 1)


def _case_values(row, models):
    output = {}
    for method, scores in models.items():
        rank, shortlist = rank_diagnostics(scores)
        output[method] = dict(zip(MEASURES, (
            (scores - logsumexp(scores))[row.reported],
            (1 - (rank - 1) / (len(row.codes) - 1))[row.reported],
            shortlist[row.reported],
        )))
    return output


def case_scores(choices, beta, villages):
    return score_models(choices, villages, lambda row: _logits(row, beta))


def score_models(choices, villages, predict):
    results = []
    for row in choices:
        values = _case_values(row, predict(row))
        for offset, i in enumerate(row.reported):
            code = row.codes[i]
            results.append({
                "date_wib": row.day, "adm4_code": code, "parent": villages[code]["parent"],
                "district": villages[code]["district"],
                "scores": {model: {metric: float(scores[offset]) for metric, scores in stats.items()}
                           for model, stats in values.items()},
            })
    return results


def _episode_means(rows, groups, measure):
    by_day = defaultdict(list)
    for row in rows:
        by_day[row["date_wib"]].append(measure(row))
    by_episode = defaultdict(list)
    for day, scores in by_day.items():
        by_episode[groups[day]].append(float(np.mean(scores)))
    return np.array([np.mean(by_episode[group]) for group in sorted(by_episode)])


def _paired_log_lift(rows, groups, other, protocol):
    effects = _episode_means(rows, groups, lambda row: (
        row["scores"][other]["mean_log_score"] - row["scores"][HISTORY]["mean_log_score"]
    ))
    interval = None
    if len(effects) >= protocol["minimum_test_episodes"]:
        rng = np.random.default_rng(protocol["bootstrap_seed"])
        draws = rng.choice(effects, size=(protocol["bootstrap_draws"], len(effects)), replace=True)
        interval = np.quantile(draws.mean(axis=1), [0.025, 0.975]).tolist()
    return {
        "mean": float(effects.mean()), "episode_bootstrap_95": interval, "episodes": len(effects),
        "episodes_improved": int(np.count_nonzero(effects > 1e-10)),
        "episodes_tied": int(np.count_nonzero(np.abs(effects) <= 1e-10)),
    }


def summarize(rows, groups, protocol):
    methods = rows[0]["scores"] if rows else {}
    scores = {}
    for method in methods:
        scores[method] = {}
        for measure in MEASURES:
            episodes = _episode_means(rows, groups, lambda row: row["scores"][method][measure])
            scores[method][measure] = float(episodes.mean())
    return {
        "dates": len({row["date_wib"] for row in rows}),
        "episodes": len({groups[row["date_wib"]] for row in rows}),
        "village_days": len(rows),
        "unique_villages": len({row["adm4_code"] for row in rows}),
        "scores": scores,
        "paired_log_score_gain": {
            model: _paired_log_lift(rows, groups, model, protocol) for model in methods if model != HISTORY
        },
    }


def _rankings(choices, beta, villages):
    for row in choices:
        ranks = {name: rank_diagnostics(logits)[0] for name, logits in _logits(row, beta).items()}
        reported = set(row.reported)
        order = ranks.get(CANDIDATE, ranks[HISTORY])
        for i in np.argsort(order, kind="stable"):
            code = row.codes[i]
            yield {
                "date_wib": row.day, "adm4_code": code, "village": villages[code]["name"],
                "district_code": villages[code]["district"], "parent_code": villages[code]["parent"],
                "reported_flood": "reported" if i in reported else "unknown",
                "prior_reported_days": villages[code]["prior"],
                **{feature: round(row.rain[i, j], 6) for j, feature in enumerate(acquisition.FEATURES)},
                "history_rank": ranks[HISTORY][i], "heuristic_rank": ranks[HEURISTIC][i],
                "weather_adjusted_rank": ranks[CANDIDATE][i] if CANDIDATE in ranks else "",
            }


def _coverage(reports, villages, groups):
    codes = [code for date_codes in reports.values() for code in date_codes]
    return {
        "dates": len(reports), "episodes": len(set(groups.values())),
        "village_days": len(codes), "unique_villages": len(set(codes)),
        "known_positive_days_by_parent": dict(Counter(villages[code]["parent"] for code in codes)),
    }


def _scope(fit, test, groups, villages, protocol):
    beta = fit_weather(fit, groups["fit"], protocol["ridge_strength"])
    details = case_scores(test, beta, villages)
    return beta, details, {
        "fitted_coefficients": None if beta is None else dict(zip(acquisition.FEATURES, beta.tolist())),
        "fit_comparisons": len(fit),
        "fit_episodes": len({groups["fit"][row.day] for row in fit}),
        "test_comparisons": len(test),
        "test": summarize(details, groups["test"], protocol),
    }


def evaluate(root, study_id):
    files = acquisition.load_design(root, study_id)
    protocol = json.loads(files["protocol.json"])
    if files["protocol.json"] != archive.json_bytes(acquisition.PROTOCOL):
        raise ValueError("Frozen design uses a different study protocol")
    reports = json.loads(files["reports.json"])
    villages = json.loads(files["villages.json"])
    forecasts = acquisition.forecast_totals(root, study_id, files)
    groups, regional, coverage, local = {}, {}, {}, {}
    for part in ("fit", "test"):
        groups[part] = episode_ids(reports[part], protocol["episode_gap_days"])
        regional[part], local[part], coverage[part] = build_choices(
            reports[part], villages, forecasts, protocol["history_smoothing_count"],
        )
    beta, test_details, result = _scope(regional["fit"], regional["test"], groups, villages, protocol)
    subgroup = defaultdict(list)
    for row in test_details:
        subgroup[row["parent"]].append(row)
    comparison = result["test"]["paired_log_score_gain"].get(CANDIDATE, {})
    interval = comparison.get("episode_bootstrap_95")
    pilot_report = json.loads((root / "experiments/h1_village/report.json").read_bytes())
    pilot_districts = set(pilot_report["districts"])
    beyond_pilot = [row for row in test_details if row["district"] not in pilot_districts]
    output = {
        "study_id": study_id, "protocol": protocol,
        "source_hashes": json.loads(files["input_hashes.json"]),
        "village_count": len(villages), "native_ifs_nodes": len(archive.read_csv(files["grid_nodes.csv"])),
        "villages_supported_by_one_grid_node": sum(len(row["support"]) == 1 for row in villages.values()),
        "history_villages_with_reports": sum(row["prior"] > 0 for row in villages.values()),
        "for_each_split": {
            part: {"planned": _coverage(reports[part], villages, groups[part]),
                   "reported_district_days": json.loads(files["coverage.json"])[part],
                   "forecasts": coverage[part]}
            for part in ("fit", "test")
        },
        "regional": result,
        "test_by_parent": {p: summarize(subgroup[p], groups["test"], protocol) for p in PARENTS},
        "regional_test_outside_pilot": summarize(beyond_pilot, groups["test"], protocol),
        "within_district_diagnostic": _scope(local["fit"], local["test"], groups, villages, protocol)[2],
        "evidence": {
            "positive_holdout_log_lift_with_interval": interval is not None and interval[0] > 0,
            "test_has_known_positive_reports_in_all_four_jurisdictions": all(subgroup[p] for p in PARENTS),
            "unreported_village_dates_are_unknown": True,
            "historical_publication_time_verified": False,
            "measures_operational_flood_probabilities": False,
        },
    }
    rows = list(_rankings(regional["test"], beta, villages))
    artifacts = {"report.json": archive.json_bytes(output)}
    if rows:
        artifacts["rankings.csv"] = archive.csv_bytes(list(rows[0]), rows)
    target = archive.publish(root / acquisition.OUTPUT / study_id, archive.new_id("result"), artifacts)
    print(target, flush=True)
    print(json.dumps(result, indent=2), flush=True)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study_id")
    args = parser.parse_args()
    evaluate(ROOT_DIR, args.study_id)


if __name__ == "__main__":
    main()
