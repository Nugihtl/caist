"""The new H+1 predictors keep unavailable raster cells out of the model."""

import geopandas as gpd
import numpy as np
import pytest
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from shapely.geometry import box

from src.data import h1_village_land as land
from src.ml import h1_village_conditions as conditions
from src.ml import h1_village_validation as validation


def test_polygon_features_respect_coverage_and_recognized_land_classes():
    frame = gpd.GeoDataFrame(
        geometry=[box(0.01, 0.01, 1.99, 1.99), box(3.01, 0.01, 3.99, 1.99)],
        index=["covered", "outside"], crs=4326,
    )
    profile = dict(driver="GTiff", width=2, height=2, count=1, crs=4326, transform=from_origin(0, 2, 1, 1))
    with MemoryFile() as dem_memory, MemoryFile() as land_memory:
        with dem_memory.open(**profile, dtype="float32", nodata=np.nan) as raster:
            raster.write(np.array([[600, 700], [800, 900]], dtype="float32"), 1)
        with land_memory.open(**profile, dtype="uint8", nodata=0) as raster:
            raster.write(np.array([[50, 50], [30, 0]], dtype="uint8"), 1)
        with dem_memory.open() as dem, land_memory.open() as cover:
            values = land.summarize_features(frame, dem, cover)
    assert values["covered"]["elevation_p10_m"] == pytest.approx(630)
    assert values["covered"]["land_cover_coverage"] == 0.75
    assert values["covered"]["built_up_share"] is None
    assert values["outside"]["elevation_p10_m"] is None
    assert values["outside"]["built_up_share"] is None


def test_terrain_features_map_to_same_villages_without_filling_missing_values():
    available = {
        "b": {"elevation_p10_m": 500, "built_up_share": 0.75},
        "a": {"elevation_p10_m": 700, "built_up_share": 0.25},
        "c": {"elevation_p10_m": 625, "built_up_share": None},
    }
    standardized = conditions.standardize_terrain({code: {} for code in available}, available)
    assert set(standardized) == {"a", "b"}
    assert standardized["a"].tolist() == [1, -1]
    assert standardized["b"].tolist() == [-1, 1]


def test_terrain_fit_can_learn_a_signed_adjustment_and_ignores_test_labels():
    day = "2025-12-01"
    training = validation.Choice(day, ("a", "b"), np.array([0]), np.zeros(2), np.zeros((2, 2)))
    features = {"a": np.array([-1, 0]), "b": np.array([1, 0])}

    learned = conditions._fit_terrain([training], {day: day}, features, 0.1, True)

    assert learned[0] < 0 and learned[1:].tolist() == [0, 0, 0]
    assert conditions._features(training, features, True) @ learned == pytest.approx([-learned[0], learned[0]])


def test_station_cutoff_keeps_only_matching_level_and_discharge():
    from src.data import h1_village_ffws as ffws

    cutoff = ffws.cutoff_wib("2026-04-10")
    assert cutoff.isoformat() == "2026-04-09T07:00:00+07:00"
    code = "206036003"
    levels = [
        {"wlobscd": code, "ymdhm": "202604090700", "wl": 6.1},
        {"wlobscd": code, "ymdhm": "202604090710", "wl": 6.3},
    ]
    flows = [
        {"fwobscd": "206035003", "ymdhm": "202604090710", "fw": 200},
        {"fwobscd": "206035002", "ymdhm": "202604090700", "fw": 900},
        {"fwobscd": "206035003", "ymdhm": "202604090700", "fw": 188.12},
    ]
    assert ffws.paired_values(levels, {code: flows}, cutoff) == {
        code: {"water_level_m": 6.1, "discharge_m3_s": 188.12},
    }
    assert not ffws.paired_values(levels, {code: flows[:2]}, cutoff)


def test_assign_gauge_only_if_one_village_covers_its_coordinates():
    from shapely.geometry import mapping
    from src.data import h1_village_ffws as ffws

    layer = {"features": [
        {"geometry": mapping(box(0, 0, 1, 1)),
         "properties": {"adm4_code": "a", "village_name": "A", "district_name": "B"}},
        {"geometry": mapping(box(1, 0, 2, 1)),
         "properties": {"adm4_code": "c", "village_name": "C", "district_name": "B"}},
    ]}
    registry = [
        {"wlobscd": code, "obsnm": code, "lon": x, "lat": 0.5}
        for code, x in [("206036003", 0.5), ("206016005", 1), ("206026028", 3)]
    ]
    assert {code: row["adm4_code"] for code, row in ffws.map_stations(registry, layer).items()} == {
        "206036003": "a",
    }


def test_station_selection_cannot_use_test_availability():
    from src.ml import h1_village_river as river

    stations = {"gauge1": {"adm4_code": "a"}, "gauge2": {"adm4_code": "a"}, "elsewhere": {"adm4_code": "b"}}
    first = {"water_level_m": 3, "discharge_m3_s": 50}
    second = {"water_level_m": 5, "discharge_m3_s": 60}
    future = {"water_level_m": 9, "discharge_m3_s": 200}
    readings = {
        "2025-03-02": {"gauge1": first, "gauge2": first},
        "2025-03-07": {"gauge1": second},
        "2026-04-10": {"gauge1": future, "gauge2": future, "elsewhere": future},
    }
    selected, scales = river.select_gauges(stations, readings, ("2025-03-02", "2025-03-07"))
    assert selected == {"a": "gauge1"}
    assert scales["gauge1"][0][0] == 4
    assert scales["gauge1"][1][0] == 1
