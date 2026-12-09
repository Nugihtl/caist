# CAIST V5 — Historical rainfall backtest

Study period: 2024-03-16 to 2026-10-31.

**Decision: do not proceed to supervised flood ML on this evidence.** The data support an initialized-run rainfall comparison only. No verified negative flood outcomes, publication-time record, or gauge-based validation were established.

- Selected periods: `{'flood_associated': 115, 'ordinary_no_report': 24, 'wet_no_report': 18}`.
- Regional temporal clusters, not proven independent: `{'flood_associated': 31, 'ordinary_no_report': 24, 'wet_no_report': 18}`.
- Run coverage: `{'retrieved_with_issues': 5, 'retrieved_complete_axis': 231}`; 3 reused from V4.
- Complete windows: `{'mir': 464, 'voronoi': 464}`. Incomplete: `{'mir': 7, 'voronoi': 7}`.

## MIR daily rainfall verification

| Lead | Pairs / planned | Groups | MAE (95% group interval) | RMSE | Bias | Pearson | Spearman | Kendall tau-b | MAE skill vs climatology |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0–24 h | 156/157 | 72 | 8.94 [6.48, 11.85] | 14.46 | -5.19 | 0.26 | 0.44 | 0.32 | 0.17 |
| 24–48 h | 154/157 | 72 | 10.38 [7.56, 13.47] | 15.16 | -8.08 | 0.23 | 0.30 | 0.21 | 0.04 |
| 48–72 h | 154/157 | 72 | 10.09 [7.27, 13.24] | 14.89 | -8.37 | 0.34 | 0.49 | 0.35 | 0.07 |

Errors are mm/24 h. See `verification_metrics.csv` for relative bias, uncertainty, and all 80 district rows per lead and method, including zero-pair districts.
Kendall tau-b was added after the V5 protocol and is an exploratory descriptive analysis.

## Rainfall threshold counts and scores (MIR 0–24 h)

| Threshold | Hits / false alarms / misses / correct negatives | POD | FAR | CSI | Frequency bias |
|---|---|---:|---:|---:|---:|
| ≥1 mm | 137 / 9 / 8 / 2 | 0.94 | 0.06 | 0.89 | 1.01 |
| ≥10 mm | 61 / 8 / 35 / 52 | 0.64 | 0.12 | 0.59 | 0.72 |
| ≥20 mm | 13 / 8 / 40 / 95 | 0.25 | 0.38 | 0.21 | 0.40 |
| ≥50 mm | 0 / 1 / 5 / 150 | — | — | — | — |

Undefined or sample-gated scores are shown as —. These are **rainfall** thresholds.

## Sensitivity and association

- MIR/Voronoi paired windows: 464; mean/max absolute difference 0.12/2.09 mm.
- Forecast revisions: 308/314 comparable adjacent-initialization pairs; mean/max absolute revision 5.01/49.40 mm.
- The association output separately labels totals through the report date and strictly pre-date totals from the same D−2 run. It cannot determine pre-onset rainfall. Ordinary and wet controls were selected by report absence and reference rainfall, not verified flood absence.

| Group | Median forecast 24 h through date | Median forecast 48 h strictly pre-date | Median antecedent CHIRPS 3 d |
|---|---:|---:|---:|
| Flood-associated | 6.60 mm (n=113) | 12.70 mm (n=113) | 35.57 mm (n=115) |
| Ordinary no-report | 2.08 mm (n=23) | 4.97 mm (n=23) | 10.76 mm (n=24) |
| Wet no-report | 9.58 mm (n=18) | 11.04 mm (n=18) | 24.47 mm (n=18) |

Partial-support diagnostic sums in the window table mix available support and hours; they are not 24-hour estimates and are not used in any metric.

## Evidence classification

- **Supported:** documentary district-day inventory, validated CHIRPS overlay, aligned run-specific comparisons where complete, and descriptive errors within this sample.
- **Preliminary:** differences by lead, cohort, and spatial weighting against a gridded reference. UTC labels align at the disaggregation level; unknown station windows remain.
- **Inconclusive:** generalizable forecast-skill and district-level rankings in sparse strata; storm groups are temporal proxies, and the verification sample is deliberately enriched.
- **Not testable here:** verified non-flood outcomes, exact flood onset, historical public release-time performance, causal flood effects, and gauge-based or operational skill.
