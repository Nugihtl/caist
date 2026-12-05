# CAIST V4 — Forecast archive and temporal validation

V4 reads existing V3 products without changing them. The archive is for
forecast backtesting, not ML, operational alerts, flood probabilities, or
forecast-skill claims.

```powershell
# Copy and independently reconstruct the original V3 snapshot (no HTTP).
.\.venv\Scripts\python.exe -B scripts/archive_ecmwf_forecasts.py ingest-v3

# Optional live checks: three requests, one node per request.
.\.venv\Scripts\python.exe -B scripts/archive_ecmwf_forecasts.py probe

# Optional bounded historical pilot: 3 dates × 3 initializations; ≤10 nodes/batch.
.\.venv\Scripts\python.exe -B scripts/archive_ecmwf_forecasts.py historical-pilot

# No HTTP: verify and rebuild in memory; then publish analytical tables separately.
.\.venv\Scripts\python.exe -B scripts/archive_ecmwf_forecasts.py verify
.\.venv\Scripts\python.exe -B scripts/archive_ecmwf_forecasts.py analyze
```

To add another V3 retrieval, pass its snapshot ID to `ingest-v3`. Do not
repeat an import using the same ID: it is rejected. A new retrieval of
identical content with a new ID is preserved. There is no polling,
scheduling, or full historical acquisition.

## Four different times

| Field | Meaning |
|---|---|
| `retrieval_started_at_utc` | Beginning of the archive acquisition's request window |
| `retrieval_completed_at_utc` | End of the request window; conservative as-of time for the complete snapshot |
| `model_initialization_utc` | Explicit run initialization, or null; never estimated from request time or `generationtime_ms` |
| `valid_time_utc` | Hourly timestamp from the response, normalized to UTC |

The [ECMWF API](https://open-meteo.com/en/docs/ecmwf-api) defines hourly
precipitation as **the preceding-hour sum** with an interval ending at
`valid_time_utc`. Temperature is instantaneous. The same timestamp does
not imply the same accumulation interval for every variable.

For live retrievals, `forecast_hour_index` is measured from the hour
containing retrieval completion: H+0 is that clock hour; H+1 is the next
hour boundary. H+0 precipitation ends before or at retrieval completion.
Unless retrieval completes exactly at the hour boundary, H+1 precipitation
straddles retrieval and is **not** a completely future interval. In that
case, the first fully future precipitation interval ends at H+2, and the
72nd ends at H+73. `fully_future_hour_index` numbers those rainfall
intervals, and numbers strictly future instantaneous timestamps separately
for temperature. It is not model lead time.

On 2026-12-03 at approximately 01:32 UTC, one-node probes requesting
72, 73 and 74 hours returned exactly those numbers of timestamps, all
starting at 01:00 UTC. They supplied **70, 71 and 72** completely future
precipitation intervals, respectively. The original V3 snapshot also
contained 70. A future collector requiring exactly 72 complete rainfall
intervals can request a buffer of 74, then select indices 1–72 after the
**actual** completion time. Recheck the count, particularly if a retrieval
crosses an hour boundary. V3 still requests 72 timestamps.

The live ECMWF endpoint did not expose initialization in the baseline or
these probes. The [Single Runs API](https://open-meteo.com/en/docs/single-runs-api)
uses the required UTC `run` parameter to select an initialization.
V4 records that request and checks the first returned timestamp and
any explicit initialization in the body. The archive is documented from
2024-03-14 for IFS HRES, including hindcasts. **Initialization is not
public release time.** Historical retrieval proves availability at the
recorded V4 retrieval time, not at the historical decision cutoff.

## Storage and reproducibility

`data/CAIST_ECMWF_ARCHIVE/` has `snapshots/`, `historical_runs/`,
`probes/`, and `quality_reports/`. Each committed forecast entry contains
its own byte-for-byte `raw/` files, the batch request manifest with
timestamps and HTTP status, frozen nodes and crosswalks, long-format
grid and district CSV tables, metadata, quality results, and SHA-256
file inventory. Neither PyArrow nor fastparquet was present in the
project environment, so V4 uses CSV. Blank CSV fields represent nulls.

An entry is staged on the same filesystem, files are flushed and synced,
and the complete directory is published with one rename. A per-ID
exclusive lock prevents another writer from publishing the same ID.
These are application-level append-only protections, not a signed or
write-once storage system. `verify` checks file/response hashes and
rebuilds grid rows, district rows, and quality results from the frozen
inputs. V3 import additionally checks the reconstructed values against
the original V3 tables.

For a grid value, `raw_response_hash` is the SHA-256 of its response.
For a district value, it is the SHA-256 of the serialized sorted unique
list of contributing response hashes; `source_response_hashes` resolves
that list. It is null if no relevant response exists. No missing values
are interpolated or filled with zero. A partial district can have
nonzero coverage but its weighted value remains null.

## Historical and spatial comparisons

The pilot ranks CHIRPS v3 DAILY_RNL district-date values with full coverage
from 2024-03-17 onward, requiring a processed district flood record and
a same-date, same-parent DIBI record. Retain up to two districts per date,
choose three dates at least seven days apart, and select them before
requesting IFS values. DIBI corroboration is not a precise onset,
and the CHIRPS estimate is not gauge truth. Keep observation and flood
context distinct from forecast records, with input hashes and TIFF band
identifiers. `observations_and_reports.csv` preserves the evidence.

For event date D, use the 00 UTC initializations at D−2, D−1, and D,
verifying the same UTC date for lead windows `(48,72]`, `(24,48]`,
and `(0,24]`. Sum only 24 complete hourly precipitation intervals;
H+0 is outside these windows. The comparison is conditional on matching
by UTC date (07:00–07:00 WIB); local CHIRPS TIFF metadata does not
certify a subdaily cutoff.

`revisions.csv` compares adjacent actual retrievals for live forecasts
or adjacent distinct model initializations for the same historical event,
district, valid time, and spatial weights. The cohorts are not mixed.
Percent revision is null when the previous baseline is zero or missing.
Snapshot age is measured at the later of the two retrieval completions;
the signed retrieval-to-valid offset is stored separately. Historical
model lead uses initialization, not retrospective download time.

`crosswalk_comparison.csv` reports per-district/hour rainfall and coverage
differences and descending rainfall ranks across jointly covered
districts. Ties are averaged, with a `1e-9 mm` tolerance for arithmetic
round-off. A single district cannot establish a rank comparison.
MIR remains the provisional primary weighting method, not a method
validated as scientifically superior.
