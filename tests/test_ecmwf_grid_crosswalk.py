"""Reproduction benchmarks with the original Stage 4 polygons (no HTTP)."""

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import shapely

from src.data import ecmwf_grid_crosswalk as geo


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def boundaries():
    return geo.load_boundaries(ROOT / geo.BOUNDARY)


@pytest.fixture(scope="module")
def crosswalk(boundaries):
    return geo.build_crosswalk(boundaries)


def test_gaussian_rows_and_mir_quadrature_edges():
    lat, edges = geo.gaussian_rows()
    assert len(lat) == 2560 and len(edges) == 2561
    assert np.all(np.diff(lat) > 0)
    assert np.allclose(lat, -lat[::-1])
    assert edges[0] == -90 and edges[1280] == 0 and edges[-1] == 90
    assert np.all((edges[:-1] < lat) & (lat < edges[1:]))
    assert not np.allclose(edges[1:-1], (lat[1:] + lat[:-1]) / 2, rtol=0, atol=1e-6)


def test_reduced_longitudes_grid_bounds_and_node_ids(boundaries):
    nodes, boxes = geo.regional_grid(boundaries.total_bounds)
    assert nodes == geo.regional_grid(boundaries.total_bounds)[0]
    i = next(i for i, n in enumerate(nodes) if n.node_id == "O1280:1181:1418")
    node = nodes[i]
    assert node.latitude == pytest.approx(-6.924428689827662)
    assert node.longitude == pytest.approx(107.60539629005059)
    assert node.number_of_longitudes == 4 * (node.gaussian_row + 1) + 16
    assert boxes[i].bounds[2] - boxes[i].bounds[0] == pytest.approx(360 / node.number_of_longitudes)
    assert boxes[i].covers(shapely.Point(node.longitude, node.latitude))
    assert len({n.number_of_longitudes for n in nodes}) > 1


def test_canonical_mir_and_voronoi_benchmarks(crosswalk):
    stats = geo.validate_geometry(crosswalk)
    assert stats["mir"] | {"max_weight_sum_error": 0} == {
        "nodes": 72, "districts": 80, "links": 294, "shared_nodes": 53, "max_weight_sum_error": 0,
    }
    assert stats["voronoi"]["links"] == 291 and stats["voronoi"]["nodes"] == 72
    assert stats["mir"]["max_weight_sum_error"] < 3e-9
    assert stats["voronoi"]["max_weight_sum_error"] < 1e-10
    assert set(crosswalk.mir) != set(crosswalk.voronoi)
    eastings = [(n.gaussian_row, n.longitude_index) for n in crosswalk.nodes]
    assert eastings == sorted(eastings)


def test_exterior_center_still_contributes(crosswalk, boundaries):
    links = [link for link in crosswalk.mir if link.district_code == "32.73.10"]
    assert len(links) == 1 and links[0].coverage_weight == pytest.approx(1)
    rel = links[0]
    assert not boundaries.geometry["32.73.10"].contains(shapely.Point(rel.node_longitude, rel.node_latitude))
    assert rel.intersection_area_m2 == pytest.approx(rel.district_area_m2)
    assert sum(link.district_code == "32.73.11" for link in crosswalk.mir) == 1
    assert sum(link.district_code == "32.73.11" for link in crosswalk.voronoi) == 2


def test_geometry_gate_rejects_discrepancies(crosswalk):
    with pytest.raises(ValueError, match="investigate"):
        geo.validate_geometry(replace(crosswalk, nodes=crosswalk.nodes[:-1]))
    with pytest.raises(ValueError, match="district coverage"):
        geo.validate_geometry(replace(crosswalk, mir=crosswalk.mir[:-1]))
