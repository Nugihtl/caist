# CAIST V3 — Isolated ECMWF O1280 acquisition

V3 is a controlled weather acquisition prototype. It does not use the
administrative-coordinate CSV, the older acquisition CLI, SQLite, or any
GUI, ML, and river-discharge code.

```powershell
# Validate geometry only; no HTTP and no output files.
.\.venv\Scripts\python.exe -B scripts/acquire_ecmwf_grid.py

# Explicitly acquire ONE live snapshot after passing the geometry gate.
.\.venv\Scripts\python.exe -B scripts/acquire_ecmwf_grid.py --live

# Request two extra timestamp endpoints for a complete future 72-hour rainfall window.
.\.venv\Scripts\python.exe -B scripts/acquire_ecmwf_grid.py --live --forecast-hours 74
```

Exit codes: `0` = geometry-only check passed or complete validated snapshot;
`1` = snapshot was written but failed quality checks; `2` = geometry or
local I/O failure (the output may be partial if writing failed).

## Crosswalk and input provenance

- Canonical source: `data/processed/spatial/batas_kecamatan_bandung_raya.geojson`,
  keyed by `district_code`. The BIG 2026 geometry is not used for weights.
- [ECMWF O1280](https://confluence.ecmwf.int/display/FCST/Introducing+the+octahedral+reduced+Gaussian+grid):
  compute 2,560 roots with Gauss–Legendre quadrature, use 4i+16 longitudes per
  row (i counts toward the equator from the nearest pole, starting at 1).
  Node IDs use the zero-based south-to-north row and the zero-based
  Greenwich longitude index.
- Primary weights: [MIR latitude edges](https://github.com/ecmwf/mir/blob/a6aa934934a757a03e3399b8593a24598466e7d5/src/mir/repres/gauss/Gaussian.cc)
  integrate Gaussian quadrature weights; [MIR longitude edges](https://github.com/ecmwf/mir/blob/a6aa934934a757a03e3399b8593a24598466e7d5/src/mir/repres/gauss/reduced/Reduced.cc)
  are halfway between neighboring points on each row. Densify the box edges
  in EPSG:4326 before polygon intersection in EPSG:32748.
- Sensitivity weights: nearest-node Voronoi in EPSG:32748. Neither method
  declares the exact internal Open-Meteo cell-selection boundary. MIR
  describes a remapping convention, not measured rainfall within each box.
- A positive-area intersection counts even when the node is outside a
  district. The audit gate requires both methods to cover the same 72 nodes
  and all 80 districts, with 294 MIR / 291 Voronoi links and weights summing
  to 1 within `1e-8` per district. Counts are validation benchmarks, not
  inputs to node generation. A disagreement blocks all HTTP calls.
- Uses SciPy, already provided by the project's scikit-learn dependency,
  plus the existing spatial and HTTP stack. No package installation needed.

## Requests and quality rules

Only [the dedicated ECMWF endpoint](https://open-meteo.com/en/docs/ecmwf-api)
is used, explicitly with `models=ecmwf_ifs`, `cell_selection=nearest`,
`elevation=nan` once **per** location, `forecast_hours=72`, and
`timezone=Asia/Jakarta`. Variables are `precipitation` (mm of the preceding
hour) and `temperature_2m` (°C). There is no Best Match fallback, no
probability field, and no soil moisture feature changes.

Each snapshot has at most eight batches of ten or fewer nodes with the
current crosswalk. Transient network errors, HTTP 429, and 5xx can trigger
up to two retries. A terminal 429 or a transient response with `Retry-After`
over 20 seconds defers remaining batches. HTTP 400 and malformed successful
responses are not retried. Every HTTP body, including error bodies, is
written byte-for-byte from the HTTP client's response content, with a
SHA-256 digest and timings in the manifest.

- A returned center more than 5 geodesic meters from the expected node is
  not remapped. The mismatch and raw body are retained; the node is excluded
  from aggregation.
- Local API timestamps are validated as 72 unique consecutive hourly
  endpoints, then converted to UTC. If structurally valid responses disagree
  on the axis, district metrics are withheld for the whole snapshot. The
  first matched axis anchors diagnostic rows only; if no axis is usable,
  each district is marked incomplete in the quality report.
- Model initialization is unknown unless explicitly supplied. UTC
  retrieval times and `generationtime_ms` are not run initialization.
- Deduplicate each variable by model, grid, node, valid UTC time, snapshot
  and request configuration. Compare values independently and quarantine
  conflicts instead of silently retaining one. Shared district links do not
  create new weather observations.
- Full methods require every positively weighted node for that variable.
  No partial mean is published as a full district estimate. CSV nulls
  are blank; coverage, missing weight and available node counts remain
  explicit. Arithmetic mean, median, max and min use the unique MIR node
  set and are also withheld if it is incomplete.

## Outputs

`data/CAIST_ECMWF_GRID/runs/<snapshot_id>/` contains the grid and both
crosswalk tables, hourly grid and district tables, a request/response
manifest, JSON and Markdown quality reports, raw bodies, and snapshot/input
metadata. `raw/batch_NNN.json` is the first HTTP body if received on the
first attempt; later bodies use `batch_NNN_attempt_XX.json`. A transport
failure without an HTTP body has no raw file. Snapshot IDs are retrieval
IDs, not forecast runs. Files and run directories are created exclusively.

With full coverage the expected sizes are 5,184 grid-hour rows and 5,760
district-hour rows for the default 72 timestamps. For 74 timestamps, the
expected counts are 5,328 grid-hour rows and 5,920 district-hour rows.
The forecast archive checks how many precipitation intervals start after
retrieval and identifies the 72-hour window used by Monitoring. Seventy-two
nodes do not mean 80 independent forecasts.
District rainfall is a model-derived spatial estimate, not a gauge reading
or flood probability. CHIRPS is not direct gauge ground truth. One snapshot
establishes neither forecast skill nor operational readiness.
