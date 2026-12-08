"""Evaluate measured river conditions where a village contains an FFWS gauge."""

from __future__ import annotations

from collections import defaultdict
import numpy as np

from src.data import h1_village_ffws as ffws
from src.data import h1_village_land as land
from src.data import h1_village_validation_runs as rainfall
from src.ml import h1_village_validation as benchmark


BASE = "history_terrain_and_forecast"
FULL = "history_terrain_forecast_level_and_discharge"


def _values(record):
    return np.array([record[ffws.FIELDS[0]], np.log1p(record[ffws.FIELDS[1]])])


def select_gauges(stations, measurements, training_dates):
    """Choose one local gauge and a scale per village using only training dates."""
    training = defaultdict(list)
    for day in training_dates:
        for code, record in measurements.get(day, {}).items():
            training[code].append(_values(record))

    alternatives = defaultdict(list)
    for code, readings in training.items():
        if len(readings) >= 2:
            alternatives[stations[code]["adm4_code"]].append(code)
    selected, transforms = {}, {}
    for adm4, candidates in alternatives.items():
        station = min(candidates, key=lambda code: (-len(training[code]), code))
        observed = np.array(training[station])
        spread = observed.std(axis=0)
        spread[spread <= 1e-12] = 1.0
        selected[adm4] = station
        transforms[station] = (observed.mean(axis=0), spread)
    return selected, transforms


def _condition_choices(reports, villages, forecasts, measurements, gauges, transforms, smoothing):
    rows, conditions = [], {}
    for day, positives in sorted(reports.items()):
        recorded = measurements.get(day, {})
        rain = benchmark.village_rainfall(villages, forecasts[day]["nodes"])
        eligible = {
            code: (_values(recorded[station]) - transforms[station][0]) / transforms[station][1]
            for code, station in gauges.items() if station in recorded and code in rain
        }
        observed = eligible.keys() & set(positives)
        if len(eligible) < 2 or not observed:
            continue
        conditions[day] = eligible
        rows.append(benchmark._choice(day, eligible, observed, villages, rain, smoothing))
    return rows, conditions


def _predictors(choice, terrain, gauge=None):
    surface = np.stack([terrain[code] for code in choice.codes])
    rain = np.log1p(choice.rain)
    if gauge is None:
        return np.column_stack((surface, rain))
    observed_river = np.stack([gauge[choice.day][code] for code in choice.codes])
    return np.column_stack((surface, rain, observed_river))


def _rankings(choices, predict, gauges, measurements):
    for row in choices:
        ranks = {name: benchmark.rank_diagnostics(scores)[0] for name, scores in predict(row).items()}
        reported = set(row.reported)
        for position in np.argsort(ranks[FULL], kind="stable"):
            code = row.codes[position]
            station = gauges[code]
            yield {
                "date_wib": row.day,
                "adm4_code": code,
                "station_code": station,
                "report_status": "reported" if position in reported else "unknown",
                "rain_forecast_target_mm": float(row.rain[position, 1]),
                **measurements[row.day][station],
                **{name + "_rank": float(values[position]) for name, values in ranks.items()},
            }


def evaluate(root, study_id, design, protocol, reports, groups, villages, terrain, forecasts):
    stations, plan, measurements, inventory = ffws.load_observations(root, study_id, design)
    gauges, transforms = select_gauges(stations, measurements, reports["fit"])
    comparisons, conditions = {}, {}
    for part in ("fit", "test"):
        comparisons[part], conditions[part] = _condition_choices(
            reports[part], villages, forecasts, measurements, gauges, transforms,
            protocol["history_smoothing_count"],
        )
    result = {
        "report_date_coverage": {part: {"planned": len(dates),
                                          "retrieved": sum(day in measurements for day in dates)}
                                 for part, dates in plan.items()},
        "station_count": len(stations),
        "villages_with_mapped_gauges": len({station["adm4_code"] for station in stations.values()}),
        "selected_gauges": {adm4: stations[code] | {"station_code": code} for adm4, code in gauges.items()},
        "date_inventory": inventory,
        "ffws_fields": list(ffws.FIELDS),
        "cutoff": "D-1 07:00 WIB, same recorded timestamp at each station",
        "publication_time_verified": False,
        "for_each_split": {
            part: {"comparable_dates": len(rows), "reported_village_days": sum(len(row.reported) for row in rows),
                   "candidates_per_date": {row.day: len(row.codes) for row in rows}}
            for part, rows in comparisons.items()
        },
    }
    if not all(comparisons.values()):
        result["status"] = "insufficient_paired_evaluations"
        return result

    fit, test = comparisons["fit"], comparisons["test"]
    fitted = {}
    base_bounds = [(None, None)] * len(land.FEATURES) + [(0, None)] * len(rainfall.FEATURES)
    for name, with_river in ((BASE, False), (FULL, True)):
        feature_matrix = [_predictors(row, terrain, conditions["fit"] if with_river else None) for row in fit]
        bounds = base_bounds + ([(0, None)] * len(ffws.FIELDS) if with_river else [])
        fitted[name] = benchmark.fit_adjustments(
            fit, groups["fit"], feature_matrix, protocol["ridge_strength"], bounds,
        )

    def predict(row):
        return {
            benchmark.HISTORY: row.history,
            BASE: row.history + _predictors(row, terrain) @ fitted[BASE],
            FULL: row.history + _predictors(row, terrain, conditions["test"]) @ fitted[FULL],
        }

    counts = benchmark.score_models(test, villages, predict)
    summary = benchmark.summarize(counts, groups["test"], protocol)
    rankings = list(_rankings(test, predict, gauges, measurements))
    result.update({
        "status": "exploratory_on_measured_villages",
        "test_metrics": summary,
        "village_ranks_changed_by_river": sum(row[BASE + "_rank"] != row[FULL + "_rank"] for row in rankings),
        "test_rankings": rankings,
        "additional_log_score_vs_same_model_without_gauges": (
            summary["scores"][FULL]["mean_log_score"] - summary["scores"][BASE]["mean_log_score"]
        ),
        "fitted_combined_coefficients": dict(zip(land.FEATURES + rainfall.FEATURES + ffws.FIELDS,
                                                 fitted[FULL].tolist(), strict=True)),
    })
    return result
