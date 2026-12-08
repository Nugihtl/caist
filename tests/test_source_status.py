from datetime import datetime, timedelta

from src.data import source_status
from src.data.ecmwf_grid_acquisition import JAKARTA


NOW = datetime(2026, 12, 8, 12, tzinfo=JAKARTA)


def test_source_status_reports_independent_coverage_and_dates(monkeypatch, tmp_path):
    monkeypatch.setattr(source_status, "load_latest_weather", lambda root: {"quality": {
        "accepted_adm4": 6,
        "requested_adm4": 8,
        "last_valid_utc": (NOW - timedelta(hours=1)).isoformat(),
    }})
    monkeypatch.setattr(source_status, "load_latest_rainfall", lambda root: {
        "retrieved_at": NOW - timedelta(hours=2),
        "districts": {"kecamatan-uji": {"periods": [{"end": NOW + timedelta(days=2)}]}},
    })
    monkeypatch.setattr(source_status, "load_model", lambda root: {
        "villages": {"a": {"support": {"node": 1}}, "b": {"support": {"node": 1}}},
        "district_boundary_sha256": "batas-uji",
        "gauges": {"a": {"station_code": "pos-uji"}},
    })
    monkeypatch.setattr(source_status, "load_village_h1_rainfall", lambda *args, **kwargs: {
        "rainfall_mm": {"b": 12}, "retrieved_at": NOW - timedelta(hours=1),
    })
    monkeypatch.setattr(source_status.ffws, "read_live", lambda *args: {
        "pos-uji": {"water_level_m": 2, "discharge_m3_s": 5},
    })

    status = source_status.load_source_status(tmp_path, now=NOW)

    assert status["bmkg"][0] == "Arsip kedaluwarsa"
    assert "6/8" in status["bmkg"][1]
    assert status["ecmwf"] == ("Tersedia", "1 kecamatan · 72 jam · Diambil 08/12/2026 10.00 WIB.")
    assert status["ecmwf_h1"][0] == "Sebagian tersedia"
    assert "1/2 desa dan kelurahan untuk 09/12/2026" in status["ecmwf_h1"][1]
    assert status["ffws"][0] == "Tersedia"
    assert "08/12/2026 07.00 WIB" in status["ffws"][1]
    assert status["demnas"][0] == status["worldcover_h1"][0] == "Tersedia"


def test_source_status_keeps_valid_results_when_an_archive_cannot_be_read(monkeypatch, tmp_path):
    def invalid_archive(root):
        raise ValueError("Arsip uji rusak")

    monkeypatch.setattr(source_status, "load_latest_rainfall", invalid_archive)
    monkeypatch.setattr(source_status, "load_latest_weather", lambda root: None)

    status = source_status.load_source_status(tmp_path, now=NOW)

    assert status["ecmwf"][0] == "Gagal dibaca"
    assert status["bmkg"][0] == "Belum tersedia"
    assert status["ecmwf_h1"][0] == "Belum tersedia"
