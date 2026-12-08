"""Offline tests for the Stage 3 GeoJSON loader and embedded map widget."""

from __future__ import annotations

import json
import os
from time import monotonic

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import geopandas as gpd  # noqa: E402
from shapely.geometry import LineString, Point, Polygon  # noqa: E402

from PySide6.QtWidgets import QApplication  # noqa: E402

from src.gis.map_data import _load_layer, _outside_area_mask, group_h1_scores  # noqa: E402

_QT_APP = QApplication.instance() or QApplication([])


def test_polygon_layer_filters_label_points(tmp_path):
    """Synthetic test-only GeoJSON: one polygon and one label point."""
    polygon = Polygon([(0, 0), (2, 0), (2, 2), (0, 2), (0, 0)])
    frame = gpd.GeoDataFrame(
        {"name": ["Test area", "Label only"]},
        geometry=[polygon, Point(1, 1)],
        crs="EPSG:4326",
    )
    path = tmp_path / "synthetic_test_only.geojson"
    frame.to_file(path, driver="GeoJSON")

    result = _load_layer(path, {"Polygon", "MultiPolygon"})

    assert result["status"] == "available"
    assert result["count"] == 1
    assert all(
        feature["geometry"]["type"] in {"Polygon", "MultiPolygon"}
        for feature in result["geojson"]["features"]
    )


def test_invalid_polygon_is_reported_without_changing_raw_input(tmp_path):
    """Synthetic invalid geometry is rejected for explicit processed repair."""
    bow_tie = Polygon([(3, 0), (5, 2), (3, 2), (5, 0), (3, 0)])
    frame = gpd.GeoDataFrame(
        {"name": ["Invalid test polygon"]},
        geometry=[bow_tie],
        crs="EPSG:4326",
    )
    path = tmp_path / "synthetic_test_only.geojson"
    frame.to_file(path, driver="GeoJSON")

    result = _load_layer(path, {"Polygon", "MultiPolygon"})

    assert result["status"] == "error"
    assert "data/processed/spatial/" in result["message"]
    assert path.is_file()


def test_river_layer_keeps_line_features_only(tmp_path):
    """Synthetic test-only GeoJSON with a line and an unrelated point."""
    frame = gpd.GeoDataFrame(
        {"name": ["Test river", "Label only"]},
        geometry=[LineString([(107.5, -6.9), (107.6, -6.8)]), Point(107.55, -6.85)],
        crs="EPSG:4326",
    )
    path = tmp_path / "synthetic_test_only.geojson"
    frame.to_file(path, driver="GeoJSON")

    result = _load_layer(path, {"LineString", "MultiLineString"})

    assert result["status"] == "available"
    assert result["count"] == 1
    assert result["geojson"]["features"][0]["properties"]["name"] == "Test river"


def test_h1_score_groups_use_fixed_boundaries_even_if_ranks_change():
    thresholds = [1.0, 2.0, 3.0]
    scores = {
        "a": {"score": 0.99, "rank": 5},
        "b": {"score": 1.0, "rank": 4},
        "c": {"score": 2.0, "rank": 3},
        "d": {"score": 3.0, "rank": 2},
        "e": {"score": 3.0, "rank": 1},
    }
    groups = group_h1_scores(scores, thresholds)
    assert groups["by_village"] == {"a": 0, "b": 1, "c": 2, "d": 3, "e": 3}
    assert [level["count"] for level in groups["levels"]] == [1, 1, 1, 2]
    changed_ranks = {"a": {"score": 0.99, "rank": 1}, "b": {"score": 1.0, "rank": 2}}
    assert group_h1_scores(changed_ranks, thresholds)["by_village"] == {"a": 0, "b": 1}
    assert group_h1_scores({"d": scores["d"]}, thresholds)["by_village"] == {"d": 3}


def test_h1_score_groups_exclude_missing_scores_and_missing_thresholds():
    scores = {"a": {"score": 0.0}, "missing": {"rank": 1}, "invalid": {"score": float("nan")}}
    assert group_h1_scores(scores, [1.0, 2.0, 3.0])["by_village"] == {"a": 0}
    groups = group_h1_scores(scores, [])
    assert groups["by_village"] == {}
    assert all(level["count"] == 0 for level in groups["levels"])


def test_outside_mask_uses_the_union_of_admin_polygons():
    from shapely.geometry import box, mapping, shape

    features = [
        {"geometry": mapping(box(107 + offset, -7, 108 + offset, -6))}
        for offset in (0, 1, 3)
    ]
    layer = {"status": "available", "geojson": {"features": features}}
    mask = shape(_outside_area_mask(layer))

    assert mask.is_valid
    assert mask.contains(Point(106.5, -6.5))
    assert mask.contains(Point(109.5, -6.5))
    assert not mask.covers(Point(108, -6.5))
    assert not mask.covers(Point(110.5, -6.5))
    assert _outside_area_mask({"status": "unavailable"}) is None


def test_map_bridge_returns_only_fixed_payload(monkeypatch):
    """Bridge smoke check; it has no filesystem or arbitrary-code API."""
    from app.widgets import leaflet_map

    monkeypatch.setattr(
        leaflet_map, "load_map_payload", lambda: {"boundaries": None, "rivers": None}
    )
    bridge = leaflet_map._MapBridge(
        {"boundaries": {"count": 0}, "rivers": {"count": 0}}
    )

    payload = json.loads(bridge.getMapData())

    assert payload == {"boundaries": {"count": 0}, "rivers": {"count": 0}}
    assert not hasattr(bridge, "readFile")
    assert not hasattr(bridge, "runCommand")


def test_leaflet_widget_loads_local_map_without_network(monkeypatch):
    """Widget initialization is local-only; tile/CDN requests are not asserted."""
    from app.widgets import leaflet_map

    monkeypatch_payload = {
        "boundaries": {"status": "unavailable", "count": 0, "geojson": None},
        "rivers": {"status": "unavailable", "count": 0, "geojson": None},
        "coverage_note": "Test fixture only",
    }
    monkeypatch.setattr(leaflet_map, "load_map_payload", lambda: monkeypatch_payload)
    widget = leaflet_map.LeafletMapWidget()

    assert widget.view is not None
    assert widget.view.url().toLocalFile().endswith("map/index.html")
    assert widget.channel is not None


def test_leaflet_canvas_follows_webview_after_resize_and_reshow(monkeypatch):
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineUrlRequestInterceptor
    from PySide6.QtWidgets import QSizePolicy, QStackedWidget, QWidget

    from app.widgets import leaflet_map

    class BlockRemoteTiles(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):
            if info.requestUrl().scheme() in {"http", "https"}:
                info.block(True)

    def wait_for(predicate, timeout=3):
        deadline = monotonic() + timeout
        while not predicate():
            assert monotonic() < deadline, "Timed out waiting for WebEngine"
            QTest.qWait(20)

    def evaluate(code):
        loop = QEventLoop()
        timeout = QTimer()
        timeout.setSingleShot(True)
        timeout.timeout.connect(loop.quit)
        result = []

        def receive(value):
            result.append(value)
            loop.quit()

        widget.map_page.runJavaScript(code, receive)
        timeout.start(2000)
        loop.exec()
        assert result, "WebEngine did not answer"
        return result[0]

    def assert_canvas_matches_view():
        expected = list(widget.view.size().toTuple())
        script = """JSON.stringify((() => {
            const node = document.getElementById("map");
            const size = window.caistMap?.map.getSize();
            return [node?.clientWidth, node?.clientHeight, size?.x, size?.y];
        })())"""
        wait_for(lambda: json.loads(evaluate(script)) == expected * 2)
        assert expected[1] >= 420

    payload = {
        "boundaries": {
            "status": "available", "count": 1,
            "geojson": {"type": "FeatureCollection", "features": [{
                "type": "Feature",
                "properties": {"district_code": "test", "district_name": "Test district"},
                "geometry": {"type": "Polygon", "coordinates": [[
                    [107.0, -7.0], [107.005, -7.0], [107.005, -6.995],
                    [107.0, -6.995], [107.0, -7.0],
                ]]},
            }]},
        },
        "rivers": {"status": "unavailable", "count": 0},
        "coverage_note": "Test fixture only",
    }
    geometry = payload["boundaries"]["geojson"]["features"][0]["geometry"]
    payload["villages"] = {
        "status": "available", "count": 2,
        "geojson": {"type": "FeatureCollection", "source_edition": "Test fixture only", "features": [{
            "type": "Feature", "geometry": geometry,
            "properties": {"adm4_code": code, "village_name": name,
                           "district_name": "Test district", "parent_name": "Test city"},
        } for code, name in (("test", "Test village"), ("other", "Other village"))]},
    }
    payload["village_history"] = {"test": {"reported_days": 1, "last_report": "2024-01-09"}}
    payload["outside_mask"] = _outside_area_mask(payload["villages"])

    monkeypatch.setattr(leaflet_map, "load_map_payload", lambda: payload)
    profile = QWebEngineProfile.defaultProfile()
    blocker = BlockRemoteTiles()
    profile.setUrlRequestInterceptor(blocker)
    stack = QStackedWidget()
    try:
        widget = leaflet_map.LeafletMapWidget()
        blank = QWidget()
        stack.addWidget(widget)
        stack.addWidget(blank)
        stack.resize(720, 540)
        stack.show()

        assert widget.view.minimumHeight() == 420
        assert widget.view.sizeHint().height() == 480
        assert widget.view.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Expanding
        assert widget.view.sizePolicy().verticalPolicy() == QSizePolicy.Policy.Expanding
        wait_for(lambda: widget.status_label.text() == "2 kelurahan dan desa · 1 kecamatan", timeout=10)
        wait_for(lambda: evaluate("window.caistMap.map.getZoom()") == 12)
        assert_canvas_matches_view()
        assert evaluate("getComputedStyle(document.getElementById('map-status')).display") == "none"
        mask = evaluate("""JSON.stringify((() => {
            const map = window.caistMap.map;
            const pane = map.getPane("study-mask");
            const mask = Object.values(map._layers).find(layer => layer.options?.pane === "study-mask" && layer.feature);
            return [pane.style.pointerEvents, Number(pane.style.zIndex), mask.options.interactive, mask.options.fillColor];
        })())""")
        assert json.loads(mask) == ["none", 350, False, "#6b7280"]
        reading = {
            "rank": 1, "score": 3.5, "station": "Test gauge", "report_days": 1, "rain_mm": 13, "built_up_share": 0.35,
            "elevation_p10_m": 650, "river": {"water_level_m": 6.1, "discharge_m3_s": 188.12},
        }
        rankings = {"test": reading, "other": reading | {"rank": 2, "score": 0.5, "station": None, "river": None}}
        groups = group_h1_scores(rankings, [1.0, 2.0, 3.0])
        widget.bridge.set_village_data({
            "weather": {
                "test": {"cycle": "05/12/2026", "slots": [{
                    "valid": "05/12 19:00", "weather": "Hujan ringan", "temperature": 21,
                    "humidity": 80, "wind": 9,
                }]},
            },
            "h1": {"target": "06/12/2026", "retrieved": "05/12/2026", "river_time": "05/12/2026 07.00 WIB",
                   "rankings": rankings},
            "h1_groups": groups,
        })
        wait_for(lambda: evaluate("document.querySelector('.h1-legend').hidden") is False)
        matches = json.loads(evaluate("""JSON.stringify(Object.values(window.caistMap.map._layers)
            .filter(layer => Number.isFinite(layer.feature?.properties.indexScore))
            .map(layer => [layer.feature.properties.indexScore, layer.options.fillColor]))"""))
        assert dict(matches) == {3.5: groups["levels"][3]["color"], 0.5: groups["levels"][0]["color"]}
        legend = evaluate('JSON.stringify(Array.from(document.querySelectorAll(".h1-groups div"), row => row.textContent))')
        assert json.loads(legend) == ["Sangat tinggi", "Tinggi", "Sedang", "Rendah"]
        assert evaluate('document.querySelector(".legend-district").parentElement.textContent') == "Batas kecamatan"
        assert evaluate('document.querySelector(".legend-area").parentElement.textContent') == "Batas kelurahan/desa"
        assert evaluate('document.querySelector(".h1-legend-label").textContent') == "Indeks banjir H+1 · eksperimen"
        assert evaluate('document.querySelector(".leaflet-control-layers-overlays").textContent').count("Batas kelurahan/desa") == 1
        assert evaluate('document.getElementById("h1-map-view") === null')
        assert evaluate('document.querySelector(".village-search") === null')
        village_popup = "window.caistMap.map._popup?.getContent()?.textContent"
        opened = []
        widget.open_village("test", opened.append)
        wait_for(lambda: opened == [True])
        contents = evaluate(village_popup)
        assert "Hujan ringan" in contents and "Sangat tinggi · Skor indeks 3,5" in contents
        assert "05/12/2026 07.00 WIB" in contents and "188,12 m³/s" in contents
        assert "Tinggi muka air" in contents and "Elevasi (persentil ke-10)" in contents
        assert "Lahan terbangun" in contents and "09/01/2024" in contents
        opened.clear()
        widget.open_village("other", opened.append)
        wait_for(lambda: opened == [True])
        assert "Wilayah belum memiliki pasangan pos sungai" in evaluate(village_popup)
        widget.bridge.set_village_data({})
        wait_for(lambda: evaluate("document.querySelector('.h1-legend').hidden") is True)

        assert evaluate("window.caistMap.map.setView([-6.92, 107.61], 11, {animate: false}).getZoom()") == 11

        stack.setCurrentWidget(blank)
        stack.resize(555, 440)
        stack.setCurrentWidget(widget)
        assert_canvas_matches_view()
        assert evaluate("window.caistMap.map.getZoom()") == 11
    finally:
        stack.close()
        profile.setUrlRequestInterceptor(None)


def _synthetic_admin_rows(codes, start=0):
    """Build test-only kecamatan geometries and RBI-shaped attributes."""
    from shapely.geometry import box

    rows = []
    for offset, (code, district, parent_code, parent) in enumerate(codes, start):
        x = 107.0 + offset * 0.001
        rows.append(
            {
                "KDCPUM": code,
                "KDPKAB": parent_code,
                "WADMKC": district,
                "WADMKK": parent,
                "WADMPR": "Jawa Barat",
                "NAMOBJ": district,
                "METADATA": "synthetic_test_only",
                "geometry": box(x, -7.0, x + 0.0005, -6.9995),
            }
        )
    return gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326")


def test_rbi_kecamatan_builder_selects_exact_eighty_features():
    """Synthetic test-only inputs mimic the two GDB source coverage patterns."""
    from src.gis.boundary_processing import (
        EXPECTED_COUNTS,
        build_bandung_raya_layer,
    )

    names = {
        "32.04": ("Bandung", 31),
        "32.17": ("Bandung Barat", 16),
        "32.73": ("Kota Bandung", 30),
        "32.77": ("Kota Cimahi", 3),
    }
    primary_rows = []
    secondary_rows = []
    for parent_code, (parent, count) in names.items():
        for number in range(1, count + 1):
            district_code = f"{parent_code}.{number:02d}"
            item = (
                district_code,
                f"Kecamatan {number}",
                parent_code,
                parent,
            )
            if parent_code == "32.17":
                secondary_rows.append(item)
            else:
                primary_rows.append(item)

    result = build_bandung_raya_layer(
        _synthetic_admin_rows(primary_rows),
        _synthetic_admin_rows(secondary_rows, start=len(primary_rows)),
    )

    assert len(result) == sum(EXPECTED_COUNTS.values()) == 80
    assert result["district_code"].is_unique
    assert result.crs.to_epsg() == 4326
    assert result.geom_type.isin({"Polygon", "MultiPolygon"}).all()
    assert result.groupby("parent_code").size().to_dict() == EXPECTED_COUNTS


def test_rbi_kecamatan_builder_rejects_incomplete_source():
    """The builder must not label an incomplete set as complete."""
    import pytest

    from src.gis.boundary_processing import build_bandung_raya_layer

    primary = _synthetic_admin_rows([("32.04.01", "Test", "32.04", "Bandung")])
    secondary = _synthetic_admin_rows([("32.17.01", "Test", "32.17", "Bandung Barat")])

    with pytest.raises(ValueError, match="Target kecamatan tidak lengkap"):
        build_bandung_raya_layer(primary, secondary)


def test_coverage_note_only_confirms_complete_verified_parent_counts():
    from src.gis.map_data import _coverage_note

    counts = {"32.04": 31, "32.17": 16, "32.73": 30, "32.77": 3}
    names = {
        "32.04": "Bandung",
        "32.17": "Bandung Barat",
        "32.73": "Kota Bandung",
        "32.77": "Kota Cimahi",
    }
    features = []
    for parent_code, count in counts.items():
        for number in range(count):
            features.append(
                {
                    "properties": {
                        "district_code": f"{parent_code}.{number:02d}",
                        "parent_code": parent_code,
                        "parent_name": names[parent_code],
                    }
                }
            )
    layer = {"status": "available", "geojson": {"features": features}}

    assert "80 kecamatan" in _coverage_note(layer)
    layer["geojson"]["features"].pop()
    assert "belum tervalidasi" in _coverage_note(layer)


def test_rbi_kecamatan_builder_rejects_duplicate_geometries():
    import pytest

    from src.gis.boundary_processing import build_bandung_raya_layer

    primary_codes = []
    secondary_codes = []
    for parent_code, (parent, count) in {
        "32.04": ("Bandung", 31),
        "32.17": ("Bandung Barat", 16),
        "32.73": ("Kota Bandung", 30),
        "32.77": ("Kota Cimahi", 3),
    }.items():
        target = secondary_codes if parent_code == "32.17" else primary_codes
        target.extend(
            (f"{parent_code}.{number:02d}", f"Kecamatan {number}", parent_code, parent)
            for number in range(1, count + 1)
        )
    primary = _synthetic_admin_rows(primary_codes)
    primary.at[1, "geometry"] = primary.geometry.iloc[0]

    with pytest.raises(ValueError, match="duplikat"):
        build_bandung_raya_layer(
            primary,
            _synthetic_admin_rows(secondary_codes, start=len(primary_codes)),
        )
