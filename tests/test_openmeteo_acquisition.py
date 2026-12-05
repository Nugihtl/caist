"""Offline checks for v2 coordinate gating and batch acquisition."""

import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from types import SimpleNamespace

import geopandas as gpd
import pytest
from shapely.geometry import LineString, Point, box

from src.data import openmeteo_acquisition as om


NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def spatial_inputs(tmp_path):
    boundary = tmp_path / om.BOUNDARY
    boundary.parent.mkdir(parents=True)
    features, rows = [], []
    for parent, (original, region, names) in om.PARENTS.items():
        for i, name in enumerate(names.split("|"), 1):
            j = len(rows)
            x, y = 107.2 + (j % 10) * 0.045, -7.2 + (j // 10) * 0.045
            features.append({
                "district_code": f"{parent}.{i:02d}", "district_name": name,
                "parent_code": parent, "parent_name": original, "source_metadata": om.BOUNDARY_VERSION,
                "geometry": box(x - 0.02, y - 0.02, x + 0.02, y + 0.02),
            })
            rows.append({
                "Kecamatan": "Astanaanyar" if name == "Astana Anyar" else name,
                "Wilayah Administratif": "Kab. Bandung Barat" if parent == "32.17" else region,
                "Lintang (Latitude)": f"{y:.6f}", "Bujur (Longitude)": f"{x:.6f}",
            })
    gpd.GeoDataFrame(features, crs=4326).to_file(boundary, driver="GeoJSON")
    om.write_csv(tmp_path / om.COORDINATE_SOURCE, list(rows[0]), rows)
    river = tmp_path / om.RIVER_SOURCE
    river.parent.mkdir(parents=True)
    gpd.GeoDataFrame(
        {"@id": ["way/test"], "waterway": ["river"]},
        geometry=[LineString([(107.19, -7.205), (107.21, -7.205)])], crs=4326,
    ).to_file(river, driver="GeoJSON")
    return tmp_path, rows


def rewrite_fixture(root, rows):
    path = root / om.COORDINATE_SOURCE
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def response_payload(product, lat, lon):
    weather = product.key == "weather"
    start = datetime(2026, 1, 1)
    times = [
        (start + timedelta(hours=i)).isoformat(timespec="minutes")
        if weather else (start + timedelta(days=i)).date().isoformat()
        for i in range(product.slots)
    ]
    return {
        "latitude": lat, "longitude": lon, "elevation": 700,
        "timezone": "Asia/Jakarta" if weather else "GMT",
        "utc_offset_seconds": 25200 if weather else 0,
        "generationtime_ms": 1.2,
        product.series: {"time": times} | {key: [1.0] * len(times) for key in product.units},
        f"{product.series}_units": product.units.copy(),
    }


class FakeSession:
    def __init__(self, include_flood=True):
        self.products = {p.url: p for p in reversed(om.products(72, include_flood))}
        self.calls = []
        self.reply = None

    def get(self, url, *, params, timeout, headers, allow_redirects):
        self.calls.append((url, params))
        assert timeout == 30 and not allow_redirects
        if self.reply:
            response = self.reply(len(self.calls), url, params)
            if response:
                return response
        product = self.products[url]
        payload = [
            response_payload(product, float(lat), float(lon))
            for lat, lon in zip(params["latitude"].split(","), params["longitude"].split(","))
        ]
        return SimpleNamespace(status_code=200, headers={}, content=json.dumps(payload).encode())


def test_coordinate_validation_exactly_80_and_preserves_values(spatial_inputs):
    root, supplied = spatial_inputs
    boundaries = om.load_boundaries(root)
    coordinates, rows, issues, audit = om.audit_coordinates(root, boundaries)
    assert len(coordinates) == 80
    assert not issues
    assert audit["planned_batches"] == 8
    assert audit["matched_polygon_rows"] == audit["points_inside_district"] == 80
    assert len({c.district_code for c in coordinates}) == 80
    assert all(boundaries.loc[c.district_code].geometry.contains(Point(c.longitude, c.latitude))
               for c in coordinates)
    assert rows[0]["original_latitude"] == supplied[0]["Lintang (Latitude)"]
    assert rows[3]["district_name"] == "Astana Anyar"
    river, audit_rows = om.river_samples(root, boundaries, rows)
    assert len(river) == 1
    sampled = next(row for row in audit_rows if row["status"] == "sampled")
    assert sampled["osm_id"] == "way/test" and sampled["distance_from_supplied_m"] > 0
    assert len(audit_rows) == 80


def test_invalid_coordinates_block_network_and_keep_originals(spatial_inputs, monkeypatch):
    root, rows = spatial_inputs
    rows[0]["Lintang (Latitude)"] = rows[1]["Lintang (Latitude)"]
    rows[0]["Bujur (Longitude)"] = rows[1]["Bujur (Longitude)"]
    rewrite_fixture(root, rows)
    monkeypatch.setattr(om.requests, "Session", lambda: pytest.fail("No HTTP before coordinate validation"))
    assert om.main(root, ["--include-flood-api"]) == 2
    run = next((root / om.OUTPUT).iterdir())
    assert not (run / "raw").exists()
    audit = json.loads((run / "metadata/coordinate_audit.json").read_bytes())
    assert audit["valid_districts"] == 78 and audit["planned_batches"] == 0
    assert audit["issues"] == {"point_outside_expected_polygon": 1, "duplicate_coordinate_pair": 2}
    assert len(list(csv.DictReader((run / "metadata/district_coordinates_audited.csv").open()))) == 80


def test_code_preferred_but_conflict_not_silently_accepted(spatial_inputs):
    root, rows = spatial_inputs
    boundaries = om.load_boundaries(root)
    for i, row in enumerate(rows):
        row["district_code"] = next(code for code, district in boundaries.iterrows()
                                    if district.district_name == ("Astana Anyar" if i == 3 else row["Kecamatan"]))
    rows[0]["district_code"] = rows[1]["district_code"]
    rewrite_fixture(root, rows)
    _, _, issues, audit = om.audit_coordinates(root, boundaries)
    reasons = {entry["issue"] for entry in issues}
    assert {"district_code_name_parent_conflict", "duplicate_district", "missing_district_from_csv"} <= reasons
    assert audit["unique_district_codes"] == 79


def test_projected_xy_and_wrong_declared_crs_are_not_guessed(spatial_inputs):
    with pytest.raises(ValueError, match="X/Y"):
        om.coordinate_columns(["district_code", "x", "y"])
    root, rows = spatial_inputs
    for row in rows:
        row["CRS"] = "EPSG:32748"
    rewrite_fixture(root, rows)
    with pytest.raises(ValueError, match="CRS CSV"):
        om.audit_coordinates(root, om.load_boundaries(root))


def test_weather_72_hours_nulls_and_rolling_sums():
    product = om.products(72, False)[0]
    point = om.Coordinate("32.73.10", "Astana Anyar", "Kota Bandung", -7, 107)
    payload = response_payload(product, -7, 107)
    del payload["hourly"]["soil_moisture_0_to_1cm"]
    payload["hourly"]["precipitation"][3] = None
    [(rows, info, error)] = om.parse_batch(product, json.dumps(payload), [point], NOW, "test")
    assert error is None and len(rows) == 72
    assert info["missing_variables"] == ["soil_moisture_0_to_1cm"]
    assert rows[0]["forecast_valid_time_utc"] == "2025-12-31T17:00:00Z"
    assert rows[0]["lead_hour"] is None
    assert [row["rainfall_accum_3h_mm"] for row in rows[:7]] == [None, None, 3, None, None, None, 3]
    assert rows[26]["rainfall_accum_24h_mm"] is None
    assert rows[27]["rainfall_accum_24h_mm"] == 24
    payload["hourly"]["time"][1] = payload["hourly"]["time"][0]
    [(_, _, error)] = om.parse_batch(product, json.dumps(payload), [point], NOW, "test")
    assert "interval tidak konsisten" in error
    payload["hourly"]["time"].pop()
    [(_, _, error)] = om.parse_batch(product, json.dumps(payload), [point], NOW, "test")
    assert "Diharapkan 72 jam, diterima 71" in error


def test_rainfall_not_labelled_mm_if_api_returns_another_unit():
    product = om.products(72, False)[0]
    point = om.Coordinate("32.73.10", "Astana Anyar", "Kota Bandung", -7, 107)
    payload = response_payload(product, -7, 107)
    payload["hourly_units"]["precipitation"] = "inch"
    [(rows, info, error)] = om.parse_batch(product, json.dumps(payload), [point], NOW, "test")
    assert error is None
    assert rows[0]["precipitation"] == 1.0 and rows[0]["rainfall_accum_1h_mm"] is None
    assert info["unit_issues"]["precipitation"] == {"returned": "inch", "expected": "mm"}


def test_flood_four_daily_values_and_duplicate_grid_cells():
    product = om.products(72, True)[1]
    points = [om.Coordinate(f"32.73.{i:02d}", str(i), "Kota Bandung", -7, 107 + i / 100)
              for i in range(1, 3)]
    payload = response_payload(product, -7, 107.015)
    payload["daily"]["river_discharge"][0] = None
    parsed = om.parse_batch(product, json.dumps([payload, payload]), points, NOW, "test")
    rows = [row for record, _, _ in parsed for row in record]
    assert len(rows) == 8 and rows[0]["river_discharge_missing"]
    assert rows[0]["river_discharge_unit"] == "m³/s"
    stats = om.summarize(product, {p.district_code: {"validation": r[1]} for p, r in zip(points, parsed)},
                         rows, points, [])
    assert stats["unique_returned_grid_cells"] == stats["duplicate_returned_grid_cells"] == 1
    assert stats["duplicate_record_keys"] == 0


def test_reversed_multilocation_response_is_rejected():
    product = om.products(72, False)[0]
    points = [om.Coordinate(f"32.73.{i:02d}", str(i), "Kota Bandung", -7, x)
              for i, x in enumerate([107.2, 107.6], 1)]
    payload = [response_payload(product, -7, x) for x in [107.6, 107.2]]
    with pytest.raises(ValueError, match="Urutan respons"):
        om.parse_batch(product, json.dumps(payload), points, NOW, "test", smoke=True)


def test_retry_saves_http_error_body_byte_for_byte(tmp_path):
    product = om.products(72, False)[0]
    point = om.Coordinate("32.73.01", "uji", "Kota Bandung", -7, 107)
    error_body = b'{ "error": true, "reason": "temporary" }\n'
    session = FakeSession()
    session.reply = lambda n, *_: SimpleNamespace(
        status_code=429, headers={"Retry-After": "2"}, content=error_body
    ) if n == 1 else None
    sleeps = []
    result, attempts, error = om.Client(session, sleep=sleeps.append, clock=lambda: 0).fetch(
        product, [point], tmp_path, tmp_path, "batch_001"
    )
    assert error is None and result
    assert [entry["http_status"] for entry in attempts] == [429, 200]
    assert (tmp_path / "batch_001.attempt-1.json").read_bytes() == error_body
    assert attempts[0]["sha256"] == sha256(error_body).hexdigest()
    assert sleeps[-1] == 2


def test_smoke_failure_prevents_full_acquisition(spatial_inputs):
    root, _ = spatial_inputs
    boundaries = om.load_boundaries(root)
    coordinates, _, _, audit = om.audit_coordinates(root, boundaries)
    session = FakeSession()
    session.reply = lambda *_: SimpleNamespace(status_code=400, headers={}, content=b'{"reason":"fixture error"}')
    out = om.new_run(root, NOW)
    manifest = om.acquire(root, out, NOW, coordinates, [], audit, include_flood=True,
                          client=om.Client(session, interval=0))
    assert len(session.calls) == 1
    assert manifest["products"]["weather"]["locations_not_attempted"] == 80
    assert manifest["smoke_test"]["status"] == "blocked_full_run"
    assert not list((out / "processed").iterdir())


def test_full_mocked_run_logs_failed_batch_and_does_not_touch_sqlite(spatial_inputs):
    root, _ = spatial_inputs
    db = root / "data/caist.sqlite"
    db.write_bytes(b"test sentinel: protect bytes")
    boundaries = om.load_boundaries(root)
    coordinates, rows, _, audit = om.audit_coordinates(root, boundaries)
    river, _ = om.river_samples(root, boundaries, rows)
    session = FakeSession()
    session.reply = lambda n, *_: SimpleNamespace(status_code=400, headers={}, content=b'{"reason":"bad batch"}') \
        if n == 3 else None
    out = om.new_run(root, NOW)
    manifest = om.acquire(root, out, NOW, coordinates, river, audit, include_flood=True,
                          client=om.Client(session, interval=0))
    weather = manifest["products"]["weather"]
    assert manifest["smoke_test"]["status"] == "passed"
    assert weather["successful_requests"] == 70 and weather["failed_requests"] == 10
    assert weather["actual_records"] == 70 * 72 and weather["http_attempts"] == 8
    assert manifest["products"]["flood_district"]["actual_records"] == 320
    assert manifest["products"]["flood_river"]["actual_records"] == 4
    assert len(list((out / "raw/weather_forecast").glob("*.json"))) == 9
    with (out / "metadata/acquisition_errors.csv").open() as fh:
        errors = list(csv.DictReader(fh))
    assert len(errors) == 10 and all(err["http_status"] == "400" for err in errors)
    assert db.read_bytes() == b"test sentinel: protect bytes"
