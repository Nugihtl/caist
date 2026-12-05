"""Synthetic checks for the retrospective CHIRPS extraction pipeline."""

from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import rasterio
from rasterio.crs import CRS
from rasterio.transform import from_origin
from shapely.geometry import Polygon, box

from src.data import chirps_extraction as chirps


def _boundary(geometry, *, crs=chirps.AREA_CRS):
    return gpd.GeoDataFrame(
        {"district_code": ["001.02"], "district_name": ["Nama Uji"],
         "parent_code": ["001"], "parent_name": ["Wilayah Uji"]},
        geometry=[geometry], crs=crs,
    )


def _write_tiff(path, values, descriptions, *, transform=None, crs="EPSG:4326", nodata=None):
    values = np.asarray(values, dtype=np.float32)
    count, height, width = values.shape
    with rasterio.open(path, "w", driver="GTiff", width=width, height=height, count=count,
                       dtype="float32", crs=crs, transform=transform or from_origin(107, -6.8, 0.05, 0.05),
                       nodata=nodata) as raster:
        raster.write(values)
        for band, description in enumerate(descriptions, 1):
            if description is not None:
                raster.set_band_description(band, description)


def test_area_weighted_and_all_touched_means_use_actual_affine_areas():
    grid = chirps._Grid(CRS.from_string(chirps.AREA_CRS), from_origin(500000, 9202000, 2000, 2000), 1, 2)
    boundaries = _boundary(box(501500, 9200000, 503500, 9202000))
    zone, = chirps._zones(boundaries, grid)
    np.testing.assert_array_equal(zone.pixels, [0, 1])
    np.testing.assert_allclose(zone.areas_m2, [1e6, 3e6])
    annual = chirps._Year(pd.date_range("2024-02-28", periods=3),
                         np.array([[10, 20], [10, np.nan], [np.nan, np.nan]]),
                         np.array([[True, True], [True, False], [False, False]]), {})
    output = chirps._aggregate(zone, annual)
    np.testing.assert_allclose(output[chirps.WEIGHTED], [17.5, 10, np.nan])
    np.testing.assert_allclose(output[chirps.TOUCHED], [15, 10, np.nan])
    np.testing.assert_allclose(output["coverage_fraction"], [1, .25, 0])
    np.testing.assert_allclose(output["valid_intersection_area_km2"], [4, 1, 0])
    np.testing.assert_array_equal(output["valid_pixel_count"], [2, 1, 0])
    assert output["boundary_area_km2"] == 4
    assert output["intersecting_pixel_count"] == 2
    assert output["raster_overlap_fraction"] == 1


def test_geometry_partly_outside_grid_uses_full_boundary_as_denominator():
    grid = chirps._Grid(CRS.from_string(chirps.AREA_CRS), from_origin(500000, 9202000, 2000, 2000), 1, 1)
    zone, = chirps._zones(_boundary(box(499000, 9200000, 501000, 9202000)), grid)
    annual = chirps._Year(pd.date_range("2024-01-01", periods=1), np.array([[9]]), np.array([[True]]), {})
    output = chirps._aggregate(zone, annual)
    assert output["raster_overlap_fraction"] == 0.5
    assert output["coverage_fraction"].item() == 0.5
    assert output[chirps.WEIGHTED].item() == 9


def test_zone_outside_grid_keeps_zero_coverage_and_missing_rainfall():
    grid = chirps._Grid(CRS.from_string(chirps.AREA_CRS), from_origin(500000, 9202000, 2000, 2000), 1, 1)
    zone, = chirps._zones(_boundary(box(490000, 9200000, 491000, 9202000)), grid)
    annual = chirps._Year(pd.date_range("2024-01-01", periods=1), np.array([[9]]), np.array([[True]]), {})
    output = chirps._aggregate(zone, annual)
    assert output["raster_overlap_fraction"] == output["coverage_fraction"].item() == 0
    assert np.isnan(output[chirps.WEIGHTED]).all()
    assert np.isnan(output[chirps.TOUCHED]).all()


def test_read_year_preserves_nodata_mask_including_nonfinite_pixels(tmp_path):
    tif = tmp_path / "synthetic.tif"
    _write_tiff(tif, [[[10, -9999, np.nan, np.inf]]], ["20240229_precipitation"], nodata=-9999)
    _, year = chirps._read_year(tif, pd.date_range("2024-02-29", periods=1), None)
    assert year.metadata["nodata"] == -9999
    assert year.metadata["invalid_pixel_days_entire_grid"] == 3
    np.testing.assert_array_equal(year.valid, [[True, False, False, False]])


def test_read_year_rejects_unmasked_negative_rain(tmp_path):
    tif = tmp_path / "negative.tif"
    _write_tiff(tif, [[[10, -1]]], ["20240229_precipitation"])
    with pytest.raises(ValueError, match="hujan negatif"):
        chirps._read_year(tif, pd.date_range("2024-02-29", periods=1), None)


def test_band_date_sequence_handles_leap_year():
    expected = pd.date_range("2024-01-01", "2024-12-31")
    names = expected.strftime("%Y%m%d_precipitation").tolist()
    result = chirps._band_dates(names, expected, "synthetic.tif")
    assert len(result) == 366
    assert result[59] == pd.Timestamp("2024-02-29")


@pytest.mark.parametrize(("names", "message"), [
    (["20240228_precipitation", "20240301_precipitation"], "jumlah band"),
    (["20240228_precipitation", "20240228_precipitation", "20240301_precipitation"], "duplikat"),
    (["20240228_precipitation", "20240301_precipitation", "20240302_precipitation"], "tanggal hilang"),
    (["20240229_precipitation", "20240228_precipitation", "20240301_precipitation"], "urutan band"),
    (["20240228_precipitation", "20240230_precipitation", "20240301_precipitation"], "tanggal kalender"),
    (["20240228_precipitation", None, "20240301_precipitation"], "deskripsi band"),
])
def test_band_validation_rejects_wrong_sequence(names, message):
    with pytest.raises(ValueError, match=message):
        chirps._band_dates(names, pd.date_range("2024-02-28", periods=3), "synthetic.tif")


def test_read_year_rejects_grid_and_crs_inconsistency(tmp_path):
    a, b, c = (tmp_path / f"{name}.tif" for name in "abc")
    expected = pd.date_range("2024-01-01", periods=1)
    desc = ["20240101_precipitation"]
    _write_tiff(a, [[[1]]], desc)
    _write_tiff(b, [[[1]]], desc, transform=from_origin(107.0001, -6.8, .05, .05))
    _write_tiff(c, [[[1]]], desc, crs="EPSG:3857")
    grid, _ = chirps._read_year(a, expected, None)
    with pytest.raises(ValueError, match="grid raster tidak konsisten"):
        chirps._read_year(b, expected, grid)
    with pytest.raises(ValueError, match="EPSG:4326"):
        chirps._read_year(c, expected, grid)


@pytest.mark.parametrize("geometry", [Polygon(), Polygon([(0, 0), (2, 2), (0, 2), (2, 0)])])
def test_invalid_and_empty_boundary_rejected(geometry):
    with pytest.raises(ValueError, match="poligon valid"):
        chirps._verify_geometry(_boundary(geometry))


def test_administrative_join_rejects_duplicate_id_conflicting_parent_and_missing_key():
    boundaries = _boundary(box(107, -7, 107.01, -6.99), crs="EPSG:4326")
    static = boundaries[list(chirps.ADMIN)]
    with pytest.raises(ValueError, match="district_code duplikat"):
        chirps._verify_admin(boundaries, pd.concat([static, static]))
    with pytest.raises(ValueError, match="hubungan administratif ambigu|administratif ambigu"):
        chirps._verify_admin(boundaries, static.assign(parent_code="002"))
    with pytest.raises(ValueError, match="tersedia"):
        chirps._verify_admin(boundaries, static.drop(columns="district_code"))
    second = boundaries.assign(district_code="001.03", geometry=[box(107.01, -7, 107.02, -6.99)])
    two = gpd.GeoDataFrame(pd.concat([second, boundaries]), crs=boundaries.crs)
    # Repeated names are OK because the unique code controls the relationship.
    assert chirps._verify_admin(two, two[list(chirps.ADMIN)]).district_code.tolist() == ["001.02", "001.03"]


def test_preflight_reports_missing_rasters(tmp_path):
    with pytest.raises(FileNotFoundError, match=r"2015\.tif.*2026\.tif"):
        chirps.run_extraction(tmp_path, preflight_only=True)


def test_output_key_validation_rejects_duplicate_missing_and_unexpected_dates():
    dates = pd.date_range("2024-01-01", periods=2)
    frame = pd.DataFrame({"kecamatan_id": ["001", "001", "002", "002"], "date": dates.tolist() * 2})
    ids = ["001", "002"]
    chirps._validate_keys(frame, "kecamatan_id", ids, dates, "sintetis")
    with pytest.raises(ValueError, match="duplikat"):
        chirps._validate_keys(pd.concat([frame, frame.iloc[:1]]), "kecamatan_id", ids, dates, "sintetis")
    with pytest.raises(ValueError, match="Kartesius"):
        chirps._validate_keys(frame.iloc[1:], "kecamatan_id", ids, dates, "sintetis")
    with pytest.raises(ValueError, match="tanggal tidak cocok"):
        chirps._validate_keys(frame.assign(date=frame.date + pd.Timedelta(days=1)),
                              "kecamatan_id", ids, dates, "sintetis")


def test_end_to_end_candidate_preserves_code_and_never_overwrites(tmp_path, monkeypatch):
    monkeypatch.setattr(chirps, "START", "2024-02-28")
    monkeypatch.setattr(chirps, "END", "2024-02-29")
    monkeypatch.setattr(chirps, "YEARS", (2024,))
    monkeypatch.setattr(chirps, "PARENTS", {"001": 1})
    monkeypatch.setattr(chirps, "EXPECTED_DATES", 2)
    monkeypatch.setattr(chirps, "EXPECTED_ROWS", 2)
    boundaries = _boundary(box(107.01, -6.84, 107.09, -6.81), crs="EPSG:4326")
    # Write only to pytest's temporary directory; no production input is used.
    boundary_path = tmp_path / chirps.BOUNDARY
    boundary_path.parent.mkdir(parents=True)
    boundaries.to_file(boundary_path, driver="GeoJSON")
    boundaries[list(chirps.ADMIN)].to_csv(tmp_path / chirps.STATIC, index=False)
    pd.DataFrame({"district_code": ["001.02", "001.02"], "date": ["2024-02-28", "2024-02-29"],
                  "flood_label": ["untouched", "untouched"]}).to_csv(tmp_path / chirps.PANEL, index=False)
    _write_tiff(tmp_path / "data/caist_chirps_v3_daily_rnl_2024.tif", [[[10, 30]], [[5, -9999]]],
                ["20240228_precipitation", "20240229_precipitation"], nodata=-9999)
    report = chirps.run_extraction(tmp_path, preflight_only=True)
    dest = tmp_path / chirps.OUTPUT
    assert report["invalid_pixel_days_positive_area_union"] == 1
    assert not dest.exists()
    chirps.run_extraction(tmp_path)
    daily = pd.read_csv(dest / chirps.DAILY_CSV, dtype={"kecamatan_id": str})
    assert daily.kecamatan_id.tolist() == ["001.02", "001.02"]
    assert daily.date.tolist() == ["2024-02-28", "2024-02-29"]
    assert sorted(daily.valid_pixel_count) == [1, 2]
    assert "flood_label" not in daily
    audit = pd.read_csv(dest / chirps.AUDIT_CSV)
    assert audit.incomplete_coverage_dates.tolist() == [1]
    assert audit.missing_rainfall_dates.tolist() == [0]
    meta = json.loads((dest / chirps.METADATA_JSON).read_bytes())
    assert meta["rows"] == 2
    assert meta["boundary"]["sha256"] == chirps._sha256(boundary_path)
    with pytest.raises(FileExistsError, match="tidak ditimpa"):
        chirps.run_extraction(tmp_path)
