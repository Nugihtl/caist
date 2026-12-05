# CAIST — AI Agent Instructions

## Project Overview
CAIST is a Python desktop application for hydrological
monitoring and flood probability estimation in Bandung Raya.

Coverage:
- Kota Bandung
- Kabupaten Bandung
- Kabupaten Bandung Barat
- Kota Cimahi

Primary analytical unit: kecamatan per date.

## Technology Stack
- Python 3.12.5
- PySide6 and Qt WebEngine
- Leaflet.js
- Pandas and NumPy
- GeoPandas, Shapely, Pyogrio, PyProj, Rasterio
- Scikit-learn
- SQLite
- Pytest

Architecture: Python modular monolith.
Do not introduce new frameworks without approval.

## Current Development State
Stage 1: Project initialization implemented.
Stage 2: Desktop UI foundation implemented.
Stage 3: GIS map integration implemented.
Stage 4: Data preprocessing pipeline implemented.
Stage 5: SQLite data layer implemented.
Stage 6: Machine learning is the next priority.
Stage 7-10: Not yet verified complete.

Always verify actual repository state before proceeding.

## Important Data Context
- 80 kecamatan in Bandung Raya.
- Processed daily dataset covers 2015-01-01 to 2026-10-31.
- Stage 4 reports 345,760 district-date rows.
- Positive, pseudo-absence and unknown labels are distinct.
- 62 reports without usable locations were excluded.
- 3 reports lacked unique RBI matches.
- Some source download URLs and dates are unavailable.
- Raw raster/GDB inputs may be missing.
- SQLite can be initialized using:
  python -m src.database

These are reported historical facts, not guaranteed
properties of the current checkout. Verify them.

## Scientific Constraints
- Never fabricate observations or model predictions.
- Never interpret unknown labels as negative events.
- Pseudo-absence is not a verified non-event.
- Validate the flood_next_day target before training.
- Prevent temporal and spatial data leakage.
- Use chronological train/validation/test splits.
- Evaluate class imbalance and calibration.
- Do not create arbitrary risk thresholds.
- CHIRPS is not a real-time sensor or weather forecast.
- Monitoring and prediction are different processes.

## Development Rules
1. Read README.md and relevant source files.
2. Inspect Git branch, status and recent commits.
3. Work on one stage at a time.
4. Do not modify data/raw or overwrite processed outputs.
5. Do not rerun Stage 4 without verifying raw inputs.
6. Do not fabricate missing data.
7. Do not commit, push, reset or clean Git.
8. Do not change architecture without approval.
9. Use the project .venv Python interpreter.
10. Add tests for implementation changes.
11. Report actual test results, not assumptions.
12. Report blockers and limitations explicitly.
13. Ask approval before production file modifications.

## Current Objective
Audit readiness for Stage 6 machine learning.
Do not train models before dataset and label validation.
