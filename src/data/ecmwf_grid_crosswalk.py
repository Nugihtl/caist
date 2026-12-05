"""Reconstruct O1280 nodes and the ECMWF MIR remapping grid boxes."""

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import re

import geopandas as gpd
import numpy as np
from pyproj import CRS
from scipy.special import roots_legendre
import shapely


BOUNDARY = Path("data/processed/spatial/batas_kecamatan_bandung_raya.geojson")
BOUNDARY_VERSION = "TASWIL1000020221227_DATA_BATAS_DESAKELURAHAN"
MODEL = "ecmwf_ifs"
GRID = "O1280"
MIR_VERSION = "a6aa934934a757a03e3399b8593a24598466e7d5"
METRIC_CRS = "EPSG:32748"
WEIGHT_TOLERANCE = 1e-8
METHODS = ("mir", "voronoi")
PARENTS = {"32.04": 31, "32.17": 16, "32.73": 30, "32.77": 3}


@dataclass(frozen=True)
class GridNode:
    node_id: str
    latitude: float
    longitude: float
    gaussian_row: int
    longitude_index: int
    number_of_longitudes: int


@dataclass(frozen=True)
class Relationship:
    node_id: str
    district_code: str
    district_name: str
    node_latitude: float
    node_longitude: float
    intersection_area_m2: float
    district_area_m2: float
    coverage_weight: float
    method: str
    model_name: str = MODEL
    grid_definition: str = GRID


@dataclass(frozen=True)
class Crosswalk:
    nodes: tuple[GridNode, ...]
    districts: dict[str, str]
    mir: tuple[Relationship, ...]
    voronoi: tuple[Relationship, ...]


def load_boundaries(path):
    frame = gpd.read_file(path)
    required = {"district_code", "district_name", "parent_code", "source_metadata"}
    if not required.issubset(frame.columns):
        raise ValueError(f"Missing boundary columns: {sorted(required - set(frame.columns))}")
    if frame.crs is None or not CRS(frame.crs).equals(CRS("EPSG:4326"), ignore_axis_order=True):
        raise ValueError("Expected WGS84 longitude/latitude for Stage 4 boundaries")
    if not frame.source_metadata.eq(BOUNDARY_VERSION).all():
        raise ValueError("Unexpected Stage 4 boundary source version")
    if not frame.district_code.map(lambda code: isinstance(code, str) and
                                   bool(re.fullmatch(r"32\.\d{2}\.\d{2}", code))).all():
        raise ValueError("Invalid district_code")
    if (not frame.district_code.is_unique
            or not frame.district_code.str[:5].eq(frame.parent_code).all()
            or Counter(frame.parent_code) != PARENTS
            or not frame.district_name.map(lambda name: isinstance(name, str) and bool(name.strip())).all()
            or frame.duplicated(["parent_code", "district_name"]).any()):
        raise ValueError("Unexpected district roster or duplicate identifiers")
    if (frame.geometry.isna().any() or frame.is_empty.any() or not frame.is_valid.all()
            or not frame.geom_type.isin(["Polygon", "MultiPolygon"]).all()
            or frame.geometry.duplicated().any()):
        raise ValueError("Invalid, missing, or duplicate district geometry")
    return frame.set_index("district_code").sort_index().to_crs(4326)


def gaussian_rows():
    """South-to-north centers and MIR edges from Gauss–Legendre quadrature."""
    roots, weights = roots_legendre(2560)
    edges = np.empty(2561)
    edges[:1281] = np.r_[-1.0, -1.0 + np.cumsum(weights[:1280])]
    edges[1280] = 0.0
    edges[1281:] = -edges[1279::-1]
    return np.degrees(np.arcsin(roots)), np.degrees(np.arcsin(edges))


def regional_grid(bounds):
    """Create a buffered local stencil for Bandung; this is not a global grid exporter."""
    west, south, east, north = bounds
    pad = 0.35  # More than four local grid intervals; include exterior nodes and neighbors.
    if not (106 < west - pad < east + pad < 109 and -9 < south - pad < north + pad < -5):
        raise ValueError("Bounds are outside the supported Bandung regional stencil")
    latitudes, edges = gaussian_rows()
    nodes, boxes = [], []
    for row in np.flatnonzero((latitudes >= south - pad) & (latitudes <= north + pad)):
        row = int(row)
        count = 4 * min(row + 1, 2560 - row) + 16
        step = 360 / count
        for index in range(int(np.floor((west - pad) / step)), int(np.ceil((east + pad) / step)) + 1):
            nodes.append(GridNode(f"{GRID}:{row}:{index}", float(latitudes[row]),
                                  360 * index / count, row, index, count))
            boxes.append(shapely.box(360 * (index - 0.5) / count, edges[row],
                                     360 * (index + 0.5) / count, edges[row + 1]))
    return tuple(nodes), np.asarray(boxes)


def projected_supports(nodes, boxes):
    """MIR convention (not API selection boundaries) and metric Voronoi proxies."""
    mir = gpd.GeoSeries(shapely.segmentize(boxes, 0.002), crs=4326).to_crs(METRIC_CRS)
    centers = gpd.GeoSeries(shapely.points([(n.longitude, n.latitude) for n in nodes]),
                            crs=4326).to_crs(METRIC_CRS).to_numpy()
    regions = shapely.get_parts(shapely.voronoi_polygons(shapely.MultiPoint(centers)))
    # Explicitly recover ownership rather than depend on GEOS output ordering.
    point_indices, region_indices = shapely.STRtree(regions).query(centers, predicate="within")
    expected = np.arange(len(nodes))
    if not (len(regions) == len(nodes) and np.array_equal(np.sort(point_indices), expected)
            and np.array_equal(np.sort(region_indices), expected)):
        raise ValueError("Could not uniquely match Voronoi regions to generating nodes")
    return mir.to_numpy(), regions[region_indices[np.argsort(point_indices)]]


def intersect(boundaries, nodes, supports, method):
    links = []
    tree = shapely.STRtree(supports)
    for code, district in boundaries.iterrows():
        area = district.geometry.area
        if not np.isfinite(area) or area <= 0:
            raise ValueError(f"Invalid projected area for {code}")
        indices = np.sort(tree.query(district.geometry, predicate="intersects"))
        areas = shapely.area(shapely.intersection(district.geometry, supports[indices]))
        for index, overlap in zip(indices, areas):
            if overlap > 0:
                node = nodes[index]
                links.append(Relationship(node.node_id, code, district.district_name,
                                          node.latitude, node.longitude, float(overlap), area,
                                          float(overlap / area), method))
    return tuple(links)


def build_crosswalk(boundaries):
    nodes, boxes = regional_grid(boundaries.total_bounds)
    metric = boundaries.to_crs(METRIC_CRS)
    mir, voronoi = projected_supports(nodes, boxes)
    a = intersect(metric, nodes, mir, "mir")
    b = intersect(metric, nodes, voronoi, "voronoi")
    used = {link.node_id for link in (*a, *b)}
    return Crosswalk(tuple(n for n in nodes if n.node_id in used),
                     boundaries.district_name.to_dict(), a, b)


def validate_geometry(crosswalk):
    """Gate live acquisition against audited counts, coverage, and node identity."""
    stats = {}
    keys = {n.node_id for n in crosswalk.nodes}
    if len(keys) != len(crosswalk.nodes):
        raise ValueError("Duplicate candidate node IDs")
    ids_by_method = []
    for method, links in zip(METHODS, (crosswalk.mir, crosswalk.voronoi)):
        pairs = {(link.node_id, link.district_code) for link in links}
        if len(pairs) != len(links):
            raise ValueError(f"Duplicate {method} relationships")
        counts = Counter(link.node_id for link in links)
        totals = Counter()
        for link in links:
            if not np.isfinite(link.coverage_weight) or link.coverage_weight <= 0:
                raise ValueError(f"Invalid {method} weight for {link.district_code}")
            totals[link.district_code] += link.coverage_weight
        error = max((abs(v - 1) for v in totals.values()), default=float("inf"))
        stats[method] = {"nodes": len(counts), "districts": len(totals), "links": len(links),
                         "shared_nodes": sum(v > 1 for v in counts.values()), "max_weight_sum_error": error}
        if set(totals) != set(crosswalk.districts) or error > WEIGHT_TOLERANCE:
            raise ValueError(f"Invalid {method} district coverage: {stats[method]}")
        ids_by_method.append(set(counts))
    expected = {"mir": (72, 80, 294, 53), "voronoi": (72, 80, 291, 53)}
    if (any(tuple(stats[m][k] for k in ("nodes", "districts", "links", "shared_nodes")) != expected[m]
            for m in METHODS) or not all(ids == keys for ids in ids_by_method)):
        raise ValueError(f"Grid differs from the audited benchmark; investigate before HTTP: {stats}")
    return stats
