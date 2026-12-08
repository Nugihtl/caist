# ECMWF grid snapshot — GO

- Snapshot ID: `snapshot_20261206T130005717898Z_ac9136a2dc70`.
- Retrieval UTC: 2026-12-06T13:00:05.750849Z → 2026-12-06T13:00:10.800821Z.
- Model initialization UTC: UNKNOWN.
- Locked model/grid: `ecmwf_ifs` / `O1280`. MIR links: 294; Voronoi links: 291.
- Batches: 8/8 HTTP 200; 8 fully validated.
- Matched nodes: 72/72. Maximum center error: 1.2115375308767125 m.
- Hourly rows: 5328 grid; 5920 district.
- Districts: 80 complete; 0 incomplete.
- Identical valid-time axes: True.
- Source null values: {'precipitation': 0, 'temperature_2m': 0}.
- Duplicate center/time groups: 0.
- Exact response-body files and per-attempt HTTP status are indexed in `batch_manifest.json`.

## Quality issues

- None detected.

## Scientific limits

District values are model-derived estimates. MIR defines remapping boxes, not the API's exact selection boundaries or uniform rainfall inside a box. Shared nodes are not independent district forecasts. Incomplete estimates remain null. A single snapshot does not establish forecast skill or operational readiness; CHIRPS is not gauge truth, and precipitation is not flood probability.
