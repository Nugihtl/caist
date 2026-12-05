# CAIST V5 — Predeclared rainfall backtest protocol

Freeze this protocol, input hashes, the entire selection, and the request
plan **before** opening any ECMWF forecast values for this study. Do not
change the sample, cutoffs, metrics, or control strata based on errors.

## Population and controls

- Start 2024-03-16: the [Single Runs archive](https://open-meteo.com/en/docs/single-runs-api)
  documents O1280 from 2024-03-14, and the three target-day leads need D−2.
  End at the last fully covered, raster-validated CHIRPS date. Archive dates
  are eligible to attempt, not guaranteed available.
- Include every Stage 4 district-day matched to documentary BNPB/RBI
  evidence in that interval with a complete CHIRPS estimate. Retain the
  report date, source rows, match method and original-parent conflicts.
  Inventory DIBI reporting levels and ambiguous/unmatched BNPB separately;
  never expand a higher-level report into district events. The source
  BNPB workbooks, if unprovisioned, cannot be independently rechecked.
- Exclude from the control pool any day within ±3 days of a target-area
  district event, DIBI parent report, unresolved target BNPB report, or
  date-only province/unknown report that might cover the region. Do not use
  Stage 4 pseudo-absence as a verified negative. No-report is not no flood.
- Take at most one ordinary (`<10 mm`) and one wet (`≥20 mm`) no-report
  district-day per **year × parent administration × season** stratum;
  Nov–Apr wet season, May–Oct dry season. Use a fixed SHA-256 ordering of
  eligible district/date pairs, not ECMWF. Cycle cohorts and strata in
  fixed order; keep control dates more than three days apart region-wide.
  Empty strata remain empty. This is an enriched case/control sample, not
  population prevalence or an unbiased estimate of regional forecast skill.
- A regional event group joins selected dates separated by at most three
  days, transitively; districts on one date share a group. This is a
  dependence proxy, not verified storm segmentation or proof of independence.
  Use group-complete early (ending by 2025-12-31) and late descriptive
  comparisons, in addition to pooled verification. There is no train/test
  fitting or random district-hour split.

## Forecast, reference, and estimands

- Source: fixed ECMWF IFS HRES `ecmwf_ifs`, nearest, `elevation=nan`,
  Single Runs, initialized 00 UTC D−2/D−1/D. Reuse hash-verified V4
  retrievals when they cover the entire planned support for that run;
  otherwise use V4 request/parsing/archive code in a new V5 directory.
  Request each initialization once for the union of required districts.
  Use no more than 10 nodes per HTTP batch; no retries on this pass,
  and stop issuing work when the provider returns HTTP 429. Preserve
  status, provenance and raw bodies, including failures.
- Freeze and copy **the V4 baseline** grid and both crosswalks; never
  rebuild them. Verify the boundary digest before using the CHIRPS overlay.
  Compare MIR primary to Voronoi. Full forecasts require each supported
  node for every one of 24 exact hourly endpoints. Report coverage and
  missing hours; do not interpolate or publish renormalized partial totals.
- Verify the same UTC day D (`D 01:00` through `D+1 00:00` precipitation
  endpoints) at leads (0,24], (24,48] and (48,72]. Read source rasters
  using CAIST's validated affine-pixel area intersection and mask rules
  and compare to the published extraction. The [CHIRPS v3 daily README](https://data.chc.ucsb.edu/products/CHIRPS/v3.0/daily/readme.txt)
  documents approximately 00–00 UTC for ERA5 disaggregation, not all
  station observation windows of the underlying pentad. This is
  daily comparison to a separate gridded estimate, partly ERA5-derived,
  not exact hourly or independent gauge verification.
- Report standard district-day MAE, RMSE, signed (forecast minus reference)
  bias, Pearson/Spearman, and relative bias only where defined. Report a
  fixed pre-study 2015–2023 district/month CHIRPS mean benchmark and
  `1 − MAE_forecast / MAE_climatology` on the same pairs. It is a simple
  retrospective reference, not a historical publication benchmark.
- Rain thresholds: inclusive ≥1, ≥10, ≥20 and ≥50 mm/24 h. Always show
  confusion counts. Withhold POD/FAR/CSI/frequency bias unless there are
  at least 30 complete pairs and 5 groups each with an observed exceedance
  and non-exceedance. Never interpret these as flood thresholds.
- Give percentile 95% intervals (2,000 draws, fixed seed) for continuous
  errors and the benchmark contrast, resampling whole regional groups
  and requiring at least 10 groups. Label posterior gaps and small strata;
  no significance claims or multiplicity fishing. District metrics show
  all 80 codes, including zero-pair districts.
- Flood association is descriptive: use the **same D−2 run** for
  24/48/72-hour windows ending at the end of D, the maximum district
  hourly rain of that run, and separately the 48 forecast hours ending
  at D 00 UTC. Ending on D may include hours after onset; no exact event
  clock is available. Antecedent CHIRPS uses D−3 through D−1; terrain is
  the existing Stage 4 SRTM-derived elevation/slope, not a new DEM claim.
  Compare within already defined cohorts, not causally.
- Compare adjacent initialization times for the same district/UTC day
  and same MIR weights. Percentage revisions require a positive previous
  amount. Do not infer as-issued revisions or warning skill.

## Commands

Run with the project `.venv`. `prepare` consumes local inputs only and
publishes a new immutable design. `collect <study_id>` accesses only the
fixed Single Runs plan and preserves each result. `evaluate <study_id>`
uses local data only and publishes an immutable evaluation. Unattempted
or failed runs remain in the denominator. Do not deploy or train models.
