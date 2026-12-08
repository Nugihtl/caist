"""Evaluate the frozen V5 rainfall study, render plots, and retain explicit denominators."""

from collections import Counter, defaultdict
import io
import json
import math

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np

from . import ecmwf_backtest_design as design
from . import ecmwf_backtest_metrics as met
from . import ecmwf_backtest_runs as runs
from . import ecmwf_forecast_archive as ar
from . import ecmwf_grid_crosswalk as geo


COHORT_LABELS = dict(zip(design.COHORTS, ("Flood-associated", "Ordinary no-report", "Wet no-report")))


def levels(table, roster):
    """Predeclared views; district summaries include districts without a pair."""
    summaries = []
    categories = []
    for method in geo.METHODS:
        for lead in (0, 24, 48):
            group = met.per_method(table, method, lead)
            keys = [
                ("overall", "all", group, True),
                *(("cohort", key, [r for r in group if r["cohort"] == key], True)
                  for key in design.COHORTS),
                *(("chronological", key, [r for r in group if r["chronological_era"] == key], True)
                  for key in ("early", "late")),
                *(("season", key, [r for r in group if r["season"] == key], True)
                  for key in ("May-Oct", "Nov-Apr")),
                *(("district", key, [r for r in group if r["district_code"] == key], False)
                  for key in roster),
            ]
            for kind, key, rows, ci in keys:
                identity = dict(method=method, lead_start_hours=lead, lead_end_hours=lead + 24,
                                stratum_type=kind, stratum=key)
                summaries.append(identity | met.continuous(rows, uncertainty=ci))
                if kind in ("overall", "cohort"):
                    categories.extend(identity | met.contingency(rows, threshold) for threshold in design.THRESHOLDS)
    return summaries, categories


def plots(table, verification, contingency, spatial, association):
    results = {}

    def new():
        fig, ax = plt.subplots(figsize=(8.3, 5.2), layout="constrained")
        ax.grid(alpha=.2)
        return fig, ax

    def save(fig, name):
        with io.BytesIO() as stream:
            fig.savefig(stream, format="png", dpi=135)
            results[f"figures/{name}.png"] = stream.getvalue()
        plt.close(fig)

    def no_data(ax, text="No complete forecast/reference pairs"):
        ax.text(.5, .5, text, ha="center", transform=ax.transAxes)

    lead0 = met.paired(met.per_method(table, "mir", 0))
    fig, ax = new()
    for label in design.COHORTS:
        rows = [r for r in lead0 if r["cohort"] == label]
        if rows:
            ax.scatter(met.numeric(rows, "chirps_mm"), met.numeric(rows, "weighted_mm"),
                       alpha=.7, s=22, label=f"{COHORT_LABELS[label]} (n={len(rows)})")
    if lead0:
        edge = max(max(r["chirps_mm"], r["weighted_mm"]) for r in lead0)
        ax.plot([0, edge], [0, edge], color="0.4", ls="--", lw=1)
        ax.legend()
    else:
        no_data(ax)
    ax.set(xlabel="CHIRPS estimate (mm/24 h)", ylabel="MIR IFS HRES (mm/24 h)",
           title=f"Rainfall scatter, 0–24 h • {len(lead0)} district-days")
    save(fig, "forecast_chirps_scatter")

    fig, ax = new()
    date_rows = defaultdict(list)
    for r in lead0:
        date_rows[r["date"]].append(r)
    days = sorted(date_rows)
    if days:
        ts = [met.midnight(d) for d in days]
        for key, label, marker in (("chirps_mm", "CHIRPS estimate", "o"),
                                   ("weighted_mm", "IFS HRES (MIR)", "x")):
            ax.scatter(ts, [np.mean(met.numeric(date_rows[d], key)) for d in days],
                       marker=marker, s=20, label=label, alpha=.8)
        ax.xaxis.set_major_locator(mdates.MonthLocator(interval=4))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
        ax.legend()
    else:
        no_data(ax)
    ax.set(title=f"Matched daily means on {len(days)} sampled UTC dates (n={len(lead0)} district-days)",
           ylabel="Mean across selected districts (mm/24 h)", xlabel="UTC date; gaps are unsampled")
    save(fig, "forecast_chirps_time_series")

    vs = [r for r in verification if r["stratum_type"] == "overall" and r["method"] == "mir"]
    for name in ("mae", "rmse"):
        fig, ax = new()
        for k, r in enumerate(vs):
            y, low, high = r[f"{name}_mm"], r[f"{name}_ci_low"], r[f"{name}_ci_high"]
            if y is not None:
                ax.scatter([k], [y], color="tab:blue")
                if low is not None:
                    ax.vlines(k, low, high, color="tab:blue", linewidth=2)
        ax.set_xticks(range(len(vs)), [f"{r['lead_start_hours']}–{r['lead_end_hours']} h\n"
                                     f"n={r['pairs']}; groups={r['groups']}" for r in vs])
        ax.set(title=f"{name.upper()} by lead • MIR; intervals resample whole regional groups", ylabel="mm/24 h")
        if all(r[f"{name}_mm"] is None for r in vs):
            no_data(ax)
        save(fig, f"{name}_by_lead")

    fig, ax = new()
    cats = [r for r in contingency if r["stratum_type"] == "overall" and r["method"] == "mir"
            and r["lead_start_hours"] == 0]
    for metric, mark in (("pod", "o"), ("far", "s"), ("csi", "^")):
        if any(r[metric] is not None for r in cats):
            ax.plot(range(len(cats)), [r[metric] if r[metric] is not None else np.nan for r in cats],
                    marker=mark, label=metric.upper())
    if any(r["pod"] is not None for r in cats):
        ax.legend()
    else:
        no_data(ax, "Metrics withheld: insufficient class support")
    ax.set_xticks(range(len(cats)), [f"≥{r['threshold_mm']} mm\nn={r['pairs']}; event groups={r['observed_event_groups']}"
                                       for r in cats])
    ax.set(title="Rainfall detection, MIR 0–24 h • missing markers are withheld/undefined", ylim=(-.04, 1.04))
    save(fig, "rainfall_threshold_metrics")

    fig, ax = new()
    ss = [r for r in spatial if r["mir_minus_voronoi_mm"] is not None]
    if ss:
        for lead in (0, 24, 48):
            rows = [r for r in ss if r["lead_start_hours"] == lead]
            ax.scatter(met.numeric(rows, "mir_mm"), met.numeric(rows, "voronoi_mm"),
                       alpha=.5, s=17, label=f"{lead}–{lead + 24} h (n={len(rows)})")
        edge = max(max(r["mir_mm"], r["voronoi_mm"]) for r in ss)
        ax.plot([0, edge], [0, edge], "--", color="0.4", lw=1)
        ax.legend()
    else:
        no_data(ax, "No paired crosswalk estimates")
    ax.set(title=f"Crosswalk sensitivity • {len(ss)} paired district-windows",
           xlabel="MIR estimate (mm/24 h)", ylabel="Voronoi estimate (mm/24 h)")
    save(fig, "mir_voronoi")

    fig, ax = new()
    data, ticks, pos = [], [], []
    for i, key in enumerate(design.COHORTS, 1):
        rows = [r for r in association if r["cohort"] == key and r["forecast_24h_through_report_day_mm"] is not None]
        ticks.append(f"{COHORT_LABELS[key]}\nn={len(rows)}; g={len({r['event_group'] for r in rows})}")
        if rows:
            data.append(met.numeric(rows, "forecast_24h_through_report_day_mm"))
            pos.append(i)
    if data:
        ax.boxplot(data, positions=pos)
    else:
        no_data(ax, "No complete comparable association windows")
    ax.set_xticks(range(1, len(ticks) + 1), ticks)
    ax.set(title="Forecast rain through the report day • same D−2 initialization",
           ylabel="MIR rainfall (mm/24 h); no-report is not verified absence")
    save(fig, "flood_associated_vs_controls")
    return results


def evaluate(root, study_id):
    site, files, plan = runs.load_study(root, study_id)
    design_info = json.loads(files["design_metadata.json"])
    roster = json.loads(files["district_roster.json"])
    support = design.weight_table(files)
    selected = []
    keys = set()
    for row in ar.read_csv(files["sample_selection_audit.csv"]):
        if row["included"] != "True":
            continue
        if row["event_id"] in keys:
            raise ValueError("Duplicate sample period")
        keys.add(row["event_id"])
        for k in ("chirps_mm", "antecedent_chirps_3day_mm", "climatology_mm", "chirps_coverage",
                  "elevation_mean_m", "slope_mean_deg"):
            row[k] = float(row[k]) if row[k] else None
        selected.append(row)
    if not selected:
        raise ValueError("Study has no selected periods")
    eras = defaultdict(set)
    for r in selected:
        eras[r["event_group"]].add(r["chronological_era"])
    if any(len(x) != 1 for x in eras.values()):
        raise ValueError("Event group leakage across chronological sets")
    forecast, inventory = runs.load_results(root, site, plan)
    table = met.windows(selected, support, forecast, inventory)
    assoc = met.association(selected, support, forecast)
    changes = met.revisions(table)
    spatial = met.crosswalk(table)
    metrics, contingency = levels(table, roster)
    association_stats = met.association_summary(assoc)
    known = [r["absolute_revision_mm"] for r in changes if r["absolute_revision_mm"] is not None]
    spatial_known = [abs(r["mir_minus_voronoi_mm"]) for r in spatial if r["mir_minus_voronoi_mm"] is not None]
    quality = dict(
        study_id=study_id, design_manifest_sha256=ar.digest((site / "design/file_hashes.json").read_bytes()),
        study_period=[design_info["first_date"], design_info["last_date"]],
        selected_periods=design_info["selected"], regional_group_counts=design_info["event_groups"],
        verified_independent_events=None, verified_nonflood_periods=0,
        documented_flood_dates=len({r["date"] for r in selected if r["cohort"] == "flood_associated"}),
        districts_with_documented_periods=len({r["district_code"] for r in selected if r["cohort"] == "flood_associated"}),
        districts_with_any_selected_period=len({r["district_code"] for r in selected}),
        no_group_crosses_chronological_eras=True,
        requested_initializations=len(plan), run_status_counts=Counter(r["status"] for r in inventory),
        http_status_counts=Counter(s for r in inventory for s in (r["http_statuses"] or "").split(";") if s),
        retrieved_in_v5=sum((r["acquisition_archive"] or "").startswith(design.OUTPUT.as_posix()) for r in inventory),
        reused_v4_runs=sum((r["acquisition_archive"] or "").startswith(ar.ARCHIVE.as_posix()) for r in inventory),
        complete_windows_by_method={m: sum(r["method"] == m and r["missing_hours"] == 0 for r in table)
                                    for m in geo.METHODS},
        incomplete_windows_by_method={m: sum(r["method"] == m and r["missing_hours"] > 0 for r in table)
                                      for m in geo.METHODS},
        paired_crosswalk_windows=len(spatial_known),
        mean_abs_mir_voronoi_mm=math.fsum(spatial_known) / len(spatial_known) if spatial_known else None,
        max_abs_mir_voronoi_mm=max(spatial_known, default=None),
        max_abs_coverage_difference_pp=max(abs(r["coverage_difference_pp"]) for r in spatial),
        comparable_revisions=len(known), planned_revisions=len(changes),
        max_absolute_revision_mm=max(known, default=None),
        mean_absolute_revision_mm=math.fsum(known) / len(known) if known else None,
        case_design_is_not_population_prevalence=True, original_bnpb_workbooks_present=design_info["raw_bnpb_workbooks_present"],
        evaluation="retrospective run-based daily comparison; not operational or as-issued",
    )

    def as_csv(rows):
        columns = list(dict.fromkeys(k for r in rows for k in r))
        return ar.csv_bytes(columns, rows)

    artifacts = {
        "historical_run_inventory.csv": as_csv(inventory),
        "forecast_verification.csv": as_csv(table),
        "verification_metrics.csv": as_csv(metrics),
        "district_event_comparison.csv": as_csv(assoc),
        "flood_association_summary.csv": as_csv(association_stats),
        "mir_voronoi_comparison.csv": as_csv(spatial),
        "contingency_metrics.csv": as_csv(contingency),
        "forecast_revisions.csv": as_csv(changes),
        "quality_report.json": ar.json_bytes(quality),
        "backtesting_report.md": report(quality, metrics, contingency, association_stats).encode(),
    } | {name: files[name] for name in (
        "event_inventory.csv", "control_period_inventory.csv", "sample_selection_audit.csv",
    )} | plots(table, metrics, contingency, spatial, assoc)
    destination = ar.publish(site / "evaluations", ar.new_id("evaluation"), artifacts)
    return destination, quality


def report(quality, metrics, categorical, association):
    def f(value, places=2):
        return "—" if value is None else f"{value:.{places}f}"
    lines = [
        "# CAIST V5 — Historical rainfall backtest", "",
        f"Study period: {quality['study_period'][0]} to {quality['study_period'][1]}.", "",
        "**Decision: do not proceed to supervised flood ML on this evidence.** The data support an "
        "initialized-run rainfall comparison only. No verified negative flood outcomes, "
        "publication-time record, or gauge-based validation were established.", "",
        f"- Selected periods: `{dict(quality['selected_periods'])}`.",
        f"- Regional temporal clusters, not proven independent: `{dict(quality['regional_group_counts'])}`.",
        f"- Run coverage: `{dict(quality['run_status_counts'])}`; "
        f"{quality['reused_v4_runs']} reused from V4.",
        f"- Complete windows: `{quality['complete_windows_by_method']}`. "
        f"Incomplete: `{quality['incomplete_windows_by_method']}`.",
        "", "## MIR daily rainfall verification", "",
        "| Lead | Pairs / planned | Groups | MAE (95% group interval) | RMSE | Bias | Pearson | Spearman | Kendall tau-b | MAE skill vs climatology |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in metrics:
        if r["method"] == "mir" and r["stratum_type"] == "overall":
            lines.append(f"| {r['lead_start_hours']}–{r['lead_end_hours']} h | {r['pairs']}/{r['planned']} "
                         f"| {r['groups']} | {f(r['mae_mm'])} [{f(r['mae_ci_low'])}, {f(r['mae_ci_high'])}] "
                         f"| {f(r['rmse_mm'])} | {f(r['mean_bias_error_mm'])} | {f(r['pearson'])} | {f(r['spearman'])} "
                         f"| {f(r['kendall'])} | {f(r['mae_skill'])} |")
    lines += ["", "Errors are mm/24 h. See `verification_metrics.csv` for relative bias, "
               "uncertainty, and all 80 district rows per lead and method, including zero-pair districts.",
               "Kendall tau-b was added after the V5 protocol and is an exploratory descriptive analysis.",
               "", "## Rainfall threshold counts and scores (MIR 0–24 h)", "",
               "| Threshold | Hits / false alarms / misses / correct negatives | POD | FAR | CSI | Frequency bias |",
               "|---|---|---:|---:|---:|---:|"]
    for r in categorical:
        if r["method"] == "mir" and r["stratum_type"] == "overall" and r["lead_start_hours"] == 0:
            lines.append(f"| ≥{r['threshold_mm']} mm | {r['hits']} / {r['false_alarms']} / {r['misses']} "
                         f"/ {r['correct_negatives']} | {f(r['pod'])} | {f(r['far'])} | {f(r['csi'])} "
                         f"| {f(r['frequency_bias'])} |")
    lines += ["", "Undefined or sample-gated scores are shown as —. These are **rainfall** thresholds.",
              "", "## Sensitivity and association", "",
              f"- MIR/Voronoi paired windows: {quality['paired_crosswalk_windows']}; mean/max absolute "
              f"difference {f(quality['mean_abs_mir_voronoi_mm'])}/{f(quality['max_abs_mir_voronoi_mm'])} mm.",
              f"- Forecast revisions: {quality['comparable_revisions']}/{quality['planned_revisions']} comparable "
              f"adjacent-initialization pairs; mean/max absolute revision "
              f"{f(quality['mean_absolute_revision_mm'])}/{f(quality['max_absolute_revision_mm'])} mm.",
              "- The association output separately labels totals through the report date and strictly "
              "pre-date totals from the same D−2 run. It cannot determine pre-onset rainfall. Ordinary "
              "and wet controls were selected by report absence and reference rainfall, not verified flood absence.",
              "", "| Group | Median forecast 24 h through date | Median forecast 48 h strictly pre-date | "
              "Median antecedent CHIRPS 3 d |",
              "|---|---:|---:|---:|"]
    for cohort in design.COHORTS:
        group = {r["statistic"]: r for r in association if r["cohort"] == cohort}
        values = [group[key] for key in ("forecast_24h_through_report_day_mm",
                                        "forecast_48h_strictly_pre_date_mm", "antecedent_chirps_3day_mm")]
        lines.append(f"| {COHORT_LABELS[cohort]} | "
                     + " | ".join(f"{f(r['median'])} mm (n={r['paired_periods']})" for r in values) + " |")
    lines += ["", "Partial-support diagnostic sums in the window table mix available support and hours; "
              "they are not 24-hour estimates and are not used in any metric.",
              "", "## Evidence classification", "",
              "- **Supported:** documentary district-day inventory, validated CHIRPS overlay, aligned "
              "run-specific comparisons where complete, and descriptive errors within this sample.",
              "- **Preliminary:** differences by lead, cohort, and spatial weighting against a gridded "
              "reference. UTC labels align at the disaggregation level; unknown station windows remain.",
              "- **Inconclusive:** generalizable forecast-skill and district-level rankings in sparse strata; "
              "storm groups are temporal proxies, and the verification sample is deliberately enriched.",
              "- **Not testable here:** verified non-flood outcomes, exact flood onset, historical public "
              "release-time performance, causal flood effects, and gauge-based or operational skill.", ""]
    return "\n".join(lines)
