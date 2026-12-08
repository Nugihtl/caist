"""V5 precipitation windows, paired rainfall metrics, and group-based uncertainty."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import math
import warnings

import numpy as np
from scipy import stats

from . import ecmwf_backtest_design as design
from . import ecmwf_grid_acquisition as v3


MIN_BOOTSTRAP_GROUPS = 10
MIN_CATEGORICAL_ROWS = 30
MIN_CATEGORICAL_GROUPS_PER_CLASS = 5
BOOTSTRAP_DRAWS = 2000
HOUR = timedelta(hours=1)


def midnight(day):
    return datetime.fromisoformat(day).replace(tzinfo=timezone.utc)


def aligned_period(start, hours):
    if start.tzinfo is None or start.utcoffset() != timedelta(0) or start != start.replace(
            minute=0, second=0, microsecond=0) or hours <= 0:
        raise ValueError("Preceding-hour rainfall must use whole UTC intervals")
    return tuple(v3.utc_text(start + i * HOUR) for i in range(1, hours + 1))


def aggregate(values, links, endpoints):
    """Withhold full statistics if even one required value is missing."""
    if not links or not endpoints or len(set(endpoints)) != len(endpoints):
        raise ValueError("Expected district support and unique valid times")
    expected_weight = math.fsum(links.values())
    node_hours = Counter()
    hour_values, counts, fractions, diagnostics = [], [], [], []
    full = len(links)
    for t in endpoints:
        available = [(n, values.get((n, t)), w) for n, w in links.items()
                     if values.get((n, t)) is not None]
        weight = math.fsum(w for _, _, w in available)
        counts.append(len(available))
        fractions.append(weight / expected_weight)
        node_hours.update(n for n, _, _ in available)
        if available:
            diagnostics.append(math.fsum(v * w for _, v, w in available) / weight)
        if len(available) == full:
            hour_values.append(math.fsum(v * w for _, v, w in available) / expected_weight)
    complete = len(hour_values) == len(endpoints)
    node_totals = [math.fsum(values[n, t] for t in endpoints) for n in links] if complete else []
    return dict(weighted_mm=math.fsum(hour_values) if complete else None,
                unique_node_mean_mm=math.fsum(node_totals) / full if complete else None,
                max_node_total_mm=max(node_totals) if complete else None,
                max_weighted_hour_mm=max(hour_values) if complete else None,
                min_hourly_coverage_pct=100 * min(fractions),
                mean_hourly_coverage_pct=100 * np.mean(fractions),
                missing_coverage_weight=1 - min(fractions),
                required_nodes=full, available_nodes=min(counts),
                nodes_complete_all_hours=sum(v == len(endpoints) for v in node_hours.values()),
                usable_hours=len(hour_values), missing_hours=len(endpoints) - len(hour_values),
                partial_diagnostic_sum_available_support_mm=math.fsum(diagnostics)
                if diagnostics and not complete else None,
                partial_diagnostic_hours_with_any_support=len(diagnostics) if not complete else None)


def windows(periods, support, forecasts, inventory):
    """Triangular, no-leakage alignment: same verifying date; different runs."""
    rows = []
    source = {r["initialization_utc"][:10]: r for r in inventory}
    keys = set()
    for period in periods:
        day, district = period["date"], period["district_code"]
        start = midnight(day)
        endpoints = aligned_period(start, 24)
        for lead in (0, 24, 48):
            init = start - lead * HOUR
            init_day = init.date().isoformat()
            evidence = source[init_day]
            for method in ("mir", "voronoi"):
                k = period["event_id"], lead, method
                if k in keys:
                    raise ValueError("Duplicate forecast window ID")
                keys.add(k)
                if endpoints[0] != v3.utc_text(init + (lead + 1) * HOUR):
                    raise ValueError("Model lead does not align with preceding-hour endpoints")
                result = aggregate(forecasts.get(init_day, {}), support[district, method], endpoints)
                rows.append(period | result | dict(
                    method=method, lead_start_hours=lead, lead_end_hours=lead + 24,
                    initialization_utc=v3.utc_text(init), valid_window_start_utc=v3.utc_text(start),
                    valid_window_end_utc=endpoints[-1], snapshot_id=evidence["snapshot_id"],
                    retrieval_completed_at_utc=evidence["retrieval_completed_at_utc"],
                    archive_status=evidence["status"],
                ))
    return rows


def association(periods, support, forecasts):
    result = []
    for r in periods:
        day = midnight(r["date"])
        init = day - 48 * HOUR
        data = forecasts.get(init.date().isoformat(), {})
        links = support[r["district_code"], "mir"]
        out = {}
        for hours in (24, 48, 72):
            a = aggregate(data, links, aligned_period(day + (24 - hours) * HOUR, hours))
            out[f"forecast_{hours}h_through_report_day_mm"] = a["weighted_mm"]
            out[f"complete_hours_of_{hours}"] = a["usable_hours"]
            if hours == 72:
                out["max_hourly_within_72h_mm"] = a["max_weighted_hour_mm"]
        for hours in (24, 48):
            a = aggregate(data, links, aligned_period(day - hours * HOUR, hours))
            out[f"forecast_{hours}h_strictly_pre_date_mm"] = a["weighted_mm"]
        result.append(r | out | {"initialization_utc": v3.utc_text(init)})
    return result


def numeric(rows, key):
    return np.asarray([float(r[key]) for r in rows], dtype=float)


def correlation(a, b, spearman=False, kendall=False):
    if len(a) < 3 or np.ptp(a) <= 1e-12 or np.ptp(b) <= 1e-12:
        return None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", stats.NearConstantInputWarning)
        if kendall:
            value = stats.kendalltau(a, b, variant="b").statistic
        elif spearman:
            value = stats.spearmanr(a, b).statistic
        else:
            value = stats.pearsonr(a, b).statistic
    return float(value) if np.isfinite(value) else None


def paired(rows):
    return [r for r in rows if r["weighted_mm"] is not None and r["chirps_mm"] is not None]


def safe_ratio(a, b):
    return float(a / b) if b else None


def group_intervals(rows):
    # Aggregate sufficient statistics per entire storm group before resampling.
    groups = defaultdict(lambda: np.zeros(6))
    for r in rows:
        diff = r["weighted_mm"] - r["chirps_mm"]
        climatology = r["climatology_mm"]
        s = groups[r["event_group"]]
        s[:4] += [1, abs(diff), diff * diff, diff]
        if climatology is not None:
            s[4:] += [abs(diff), abs(climatology - r["chirps_mm"])]
    labels = ("mae", "rmse", "mbe", "mae_skill")
    if len(groups) < MIN_BOOTSTRAP_GROUPS:
        return {f"{k}_ci_{side}": None for k in labels for side in ("low", "high")}
    matrix = np.array([groups[key] for key in sorted(groups)])
    rng = np.random.default_rng(20260316)
    counts = rng.multinomial(len(matrix), np.full(len(matrix), 1 / len(matrix)), BOOTSTRAP_DRAWS)
    n, abs_error, square, signed, same_pairs, benchmark = (counts @ matrix).T
    skill = np.divide(same_pairs, benchmark, out=np.full_like(benchmark, np.nan), where=benchmark > 0)
    result = {}
    for key, v in zip(labels, (abs_error / n, np.sqrt(square / n), signed / n, 1 - skill)):
        finite = v[np.isfinite(v)]
        low, high = np.quantile(finite, [0.025, 0.975]).tolist() if len(finite) else [None, None]
        result.update({f"{key}_ci_low": low, f"{key}_ci_high": high})
    return result


def continuous(rows, *, uncertainty=False):
    selected = paired(rows)
    a, b = numeric(selected, "weighted_mm"), numeric(selected, "chirps_mm")
    err = a - b
    group_counts = Counter(r["event_group"] for r in selected)
    comparison = [r for r in selected if r["climatology_mm"] is not None]
    reference = numeric(comparison, "chirps_mm")
    mae_b = float(np.mean(abs(numeric(comparison, "climatology_mm") - reference))) if len(reference) else None
    mae_f = float(np.mean(abs(numeric(comparison, "weighted_mm") - reference))) if len(reference) else None
    return dict(
        pairs=len(a), planned=len(rows), groups=len(group_counts),
        group_weight_effective_count_proxy=safe_ratio(len(a) ** 2, sum(n ** 2 for n in group_counts.values())),
        mae_mm=float(np.mean(abs(err))) if len(a) else None,
        rmse_mm=float(np.sqrt(np.mean(err ** 2))) if len(a) else None,
        mean_bias_error_mm=float(np.mean(err)) if len(a) else None,
        relative_bias_pct=safe_ratio(100 * err.sum(), b.sum()),
        pearson=correlation(a, b), spearman=correlation(a, b, spearman=True),
        kendall=correlation(a, b, kendall=True),
        climatology_pairs=len(comparison), climatology_mae_mm=mae_b,
        same_pairs_forecast_mae_mm=mae_f, mae_skill=1 - mae_f / mae_b if mae_b else None,
        sample_status="insufficient_groups_for_interval" if len(group_counts) < MIN_BOOTSTRAP_GROUPS else "descriptive",
    ) | (group_intervals(selected) if uncertainty else {})


def _climatology_wilcoxon(rows):
    """Compare absolute errors on matched cases, giving each event group one difference."""
    groups = defaultdict(list)
    for row in paired(rows):
        climatology = row.get("climatology_mm")
        group = row.get("event_group")
        if climatology is not None and group:
            reference = row["chirps_mm"]
            groups[group].append(abs(row["weighted_mm"] - reference) - abs(climatology - reference))

    # Round the differences before ranking so floating-point noise does not split ties.
    differences = np.round([math.fsum(values) / len(values) for values in groups.values()], 10)
    nonzero = differences[differences != 0]
    test = stats.wilcoxon(nonzero, alternative="two-sided") if nonzero.size else None
    return dict(
        pairs=sum(map(len, groups.values())), groups=len(groups),
        median_difference_mm=float(np.median(differences)) if differences.size else None,
        statistic=float(test.statistic) if test is not None else None,
        p_value=float(test.pvalue) if test is not None else None,
        p_holm=None,
    )


def wilcoxon_against_climatology(rows_by_lead):
    """Adjust the exploratory two-sided tests over the planned lead family with Holm."""
    results = {lead: _climatology_wilcoxon(rows) for lead, rows in rows_by_lead.items()}
    available = sorted((row for row in results.values() if row["p_value"] is not None), key=lambda row: row["p_value"])
    adjusted = 0.0
    for offset, row in enumerate(available):
        adjusted = max(adjusted, min(1.0, (len(results) - offset) * row["p_value"]))
        row["p_holm"] = adjusted
    return results


def contingency(rows, threshold):
    selected = paired(rows)
    h = f = m = cn = 0
    yes, no = set(), set()
    for r in selected:
        observed, predicted = r["chirps_mm"] >= threshold, r["weighted_mm"] >= threshold
        (yes if observed else no).add(r["event_group"])
        h += observed and predicted
        m += observed and not predicted
        f += not observed and predicted
        cn += not observed and not predicted
    enough = len(selected) >= MIN_CATEGORICAL_ROWS and min(len(yes), len(no)) >= MIN_CATEGORICAL_GROUPS_PER_CLASS
    return dict(threshold_mm=threshold, pairs=len(selected), observed_event_groups=len(yes),
                observed_nonevent_groups=len(no), hits=h, false_alarms=f, misses=m, correct_negatives=cn,
                pod=safe_ratio(h, h + m) if enough else None, far=safe_ratio(f, h + f) if enough else None,
                csi=safe_ratio(h, h + m + f) if enough else None,
                frequency_bias=safe_ratio(h + f, h + m) if enough else None,
                sample_status="reported_where_defined" if enough else "insufficient_event_support")


def per_method(rows, method, lead):
    return [r for r in rows if r["method"] == method and r["lead_start_hours"] == lead]


def revisions(rows):
    groups = defaultdict(list)
    for r in rows:
        if r["method"] == "mir":
            groups[r["event_id"]].append(r)
    result = []
    for key, group in sorted(groups.items()):
        runs = sorted(group, key=lambda r: r["initialization_utc"])
        for p, n in zip(runs, runs[1:]):
            old, new = p["weighted_mm"], n["weighted_mm"]
            diff = new - old if new is not None and old is not None else None
            result.append(dict(event_id=key, district_code=p["district_code"], date=p["date"], cohort=p["cohort"],
                               event_group=p["event_group"], unit="mm/24h", previous_forecast_mm=old,
                               latest_forecast_mm=new, revision_mm=diff,
                               absolute_revision_mm=abs(diff) if diff is not None else None,
                               percentage_revision=safe_ratio(100 * diff, old) if diff is not None else None,
                               previous_init=p["initialization_utc"], latest_init=n["initialization_utc"],
                               previous_snapshot_id=p["snapshot_id"], latest_snapshot_id=n["snapshot_id"],
                               lead_end_difference_hours=n["lead_end_hours"] - p["lead_end_hours"]))
    return result


def crosswalk(rows):
    groups = defaultdict(dict)
    for r in rows:
        groups[r["event_id"], r["lead_start_hours"]][r["method"]] = r
    result = []
    for (event, lead), group in sorted(groups.items()):
        a, b = group["mir"], group["voronoi"]
        p, q = a["weighted_mm"], b["weighted_mm"]
        result.append(dict(event_id=event, date=a["date"], district_code=a["district_code"],
                           cohort=a["cohort"], event_group=a["event_group"],
                           lead_start_hours=lead, mir_mm=p, voronoi_mm=q,
                           mir_minus_voronoi_mm=p - q if p is not None and q is not None else None,
                           coverage_difference_pp=a["min_hourly_coverage_pct"] - b["min_hourly_coverage_pct"],
                           mir_minimum_nodes=a["available_nodes"], voronoi_minimum_nodes=b["available_nodes"]))
    return result


def association_summary(rows):
    keys = ("forecast_24h_through_report_day_mm", "forecast_48h_through_report_day_mm",
            "forecast_72h_through_report_day_mm", "max_hourly_within_72h_mm",
            "forecast_24h_strictly_pre_date_mm", "forecast_48h_strictly_pre_date_mm",
            "antecedent_chirps_3day_mm", "elevation_mean_m", "slope_mean_deg", "chirps_mm")
    result = []
    for cohort in design.COHORTS:
        for key in keys:
            available = [r for r in rows if r["cohort"] == cohort and r[key] is not None]
            vals = numeric(available, key)
            lo, med, hi = np.quantile(vals, [.25, .5, .75]).tolist() if len(vals) else (None, None, None)
            result.append(dict(cohort=cohort, statistic=key, paired_periods=len(vals),
                               groups=len({r["event_group"] for r in available}),
                               p25=lo, median=med, p75=hi))
    return result
