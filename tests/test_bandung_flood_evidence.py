"""Check clock alignment of the station comparison without fitting a model."""

import csv
from datetime import date

from scripts.audit_bandung_flood_evidence import diagnostic_rainfall_pairs


def test_diagnostic_reports_both_observation_date_conventions(tmp_path):
    path = tmp_path / "verification.csv"
    code = "32.73.01"
    row = {
        "method": "mir", "district_code": code, "date": "2025-01-01", "weighted_mm": "14",
        "valid_window_start_utc": "2025-01-01T00:00:00Z", "valid_window_end_utc": "2025-01-02T00:00:00Z",
        "lead_end_hours": "24",
    }
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
        writer.writerow({**row, "method": "voronoi", "weighted_mm": "999"})

    gauges = {(code, date(2025, 1, 1)): [10, 14], (code, date(2025, 1, 2)): [20]}
    result = diagnostic_rainfall_pairs(path, gauges)
    assert result["forecast_district_days"] == 1
    assert result["comparisons"]["date_at_start"]["by_lead_end_h"]["24"] == {"pairs": 1, "mae_mm": 2, "bias_mm": 2}
    assert result["comparisons"]["date_at_end"]["by_lead_end_h"]["24"] == {"pairs": 1, "mae_mm": 6, "bias_mm": -6}
