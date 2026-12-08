"""Extract verified DEMNAS and ESA WorldCover features for the CAIST village roster."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
from hashlib import file_digest as hash_file
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.features import geometry_mask, geometry_window
from rasterio.io import MemoryFile
from rasterio.merge import merge
from rasterio.vrt import WarpedVRT
from rasterio.warp import Resampling
import requests

from config.settings import ROOT_DIR
from src.data import ecmwf_forecast_archive as archive
from src.data.spatial_preprocessing import LANDCOVER
from src.gis.village_boundaries import ROSTER, VILLAGE_BOUNDARIES, load_village_layer


SOURCE = Path("data/CAIST_H1_CONDITIONS")
EXPERIMENT = Path("experiments/h1_village_conditions")
WORLDCOVER_TILE = "ESA_WorldCover_10m_2021_v200_S09E105_Map.tif"
WORLDCOVER_URL = f"https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/{WORLDCOVER_TILE}"
DEMNAS_SERVICE = "https://geoservices.big.go.id/raster/rest/services/DEMNAS/DEM_Indonesia/ImageServer"
FEATURES = ("elevation_p10_m", "built_up_share")
DEM_RESOLUTION = 1 / 3600  # Aggregate native elevations at one arc second (about 30 m).
MIN_COVERAGE = 0.95


def file_digest(path):
    with path.open("rb") as stream:
        return hash_file(stream, "sha256").hexdigest()


def load_worldcover(root):
    directory = root / SOURCE / "worldcover_2021"
    metadata = directory / "source.json"
    raster = directory / WORLDCOVER_TILE
    if not metadata.exists():
        with requests.get(WORLDCOVER_URL, stream=True, timeout=(10, 60), allow_redirects=False) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise ValueError("WorldCover returned an unexpected redirect or partial response")
            body = response.content
            if not 0 < len(body) <= 100 * 1024 * 1024:
                raise ValueError("Unexpected size for the published WorldCover tile")
            with MemoryFile(body) as memory, memory.open() as dataset:
                if dataset.crs.to_epsg() != 4326 or dataset.count != 1 or dataset.dtypes[0] != "uint8":
                    raise ValueError("Unexpected WorldCover map structure")
            archive.publish(root / SOURCE, directory.name, {
                WORLDCOVER_TILE: body,
                "source.json": archive.json_bytes({
                    "url": WORLDCOVER_URL, "edition": "ESA WorldCover 2021 v200",
                    "downloaded_at_utc": datetime.now(timezone.utc).isoformat(),
                    "last_modified": response.headers.get("Last-Modified"),
                    "etag": response.headers.get("ETag"),
                    "sha256": archive.digest(body),
                }),
            })
    inputs = json.loads(metadata.read_bytes())
    if inputs["url"] != WORLDCOVER_URL or inputs["sha256"] != file_digest(raster):
        raise ValueError("Downloaded WorldCover tile differs from its provenance")
    return raster, inputs


def _overlaps(dataset, bounds):
    west, south, east, north = bounds
    box = dataset.bounds
    return box.left < east and box.right > west and box.bottom < north and box.top > south


def _elevation_mosaic(tiles, bounds):
    with ExitStack() as sources:
        images, used = [], []
        for tile in tiles:
            dataset = sources.enter_context(rasterio.open(tile))
            if not _overlaps(dataset, bounds):
                continue
            if dataset.crs is not None and dataset.crs.to_epsg() != 4326:
                raise ValueError(f"Unexpected geographic CRS in {tile.name}")
            # The BIG DEMNAS service documents geographic WGS84 for these tiles.
            images.append(sources.enter_context(WarpedVRT(dataset, src_crs="EPSG:4326", crs="EPSG:4326",
                                                         nodata=np.nan)))
            used.append(tile)
        if not images:
            raise ValueError("Local DEMNAS tiles do not intersect the village boundaries")
        mosaic, transform = merge(
            images, bounds=tuple(bounds), res=DEM_RESOLUTION, target_aligned_pixels=True,
            nodata=np.nan, resampling=Resampling.average,
        )
    return mosaic[0], transform, used


def polygon_pixels(dataset, geometry, recognized):
    """Return valid pixel values and their fraction of the mapped village footprint."""
    window = geometry_window(dataset, [geometry], boundless=True)
    values = dataset.read(1, window=window, boundless=True, masked=True)
    inside = geometry_mask([geometry], out_shape=values.shape, transform=dataset.window_transform(window),
                           all_touched=True, invert=True)
    valid = inside & ~np.ma.getmaskarray(values) & recognized(values.data)
    footprint = int(inside.sum())
    return values.data[valid], (int(valid.sum()) / footprint if footprint else 0.0)


def summarize_features(frame, dem, cover):
    features = {}
    for code, geometry in frame.geometry.items():
        elevation, elev_coverage = polygon_pixels(dem, geometry, lambda x: np.isfinite(x) & (x > -500) & (x < 9000))
        mapped, cover_coverage = polygon_pixels(cover, geometry, lambda x: np.isin(x, tuple(LANDCOVER)))
        features[code] = {
            FEATURES[0]: float(np.percentile(elevation, 10)) if elev_coverage >= MIN_COVERAGE else None,
            FEATURES[1]: float(np.mean(mapped == 50)) if cover_coverage >= MIN_COVERAGE else None,
            "elevation_coverage": elev_coverage, "land_cover_coverage": cover_coverage,
        }
    return features


def prepare(root):
    bounds_hash = file_digest(root / VILLAGE_BOUNDARIES)
    registry_hash = file_digest(root / ROSTER)
    layer = load_village_layer(root)
    if layer["status"] != "available":
        raise ValueError("Verified ADM4 polygons are required")
    frame = gpd.GeoDataFrame.from_features(layer["geojson"], crs=4326).set_index("adm4_code").sort_index()
    if frame.is_empty.any() or not frame.is_valid.all() or not frame.geom_type.isin(["Polygon", "MultiPolygon"]).all():
        raise ValueError("Invalid ADM4 geometry")
    land_path, land_meta = load_worldcover(root)
    demnas = sorted((root / "data").glob("DEMNAS_*_v1.0.tif"))
    elevation, transform, used = _elevation_mosaic(demnas, frame.total_bounds)
    with MemoryFile() as memory:
        with memory.open(driver="GTiff", dtype=elevation.dtype, count=1, width=elevation.shape[1],
                         height=elevation.shape[0], transform=transform, crs=4326, nodata=np.nan) as raster:
            raster.write(elevation, 1)
        with memory.open() as dem, rasterio.open(land_path) as cover:
            features = summarize_features(frame, dem, cover)
    if bounds_hash != file_digest(root / VILLAGE_BOUNDARIES) or registry_hash != file_digest(root / ROSTER):
        raise ValueError("ADM4 inputs changed during the extraction")

    now = archive.new_id("terrain")
    target = root / EXPERIMENT / f"{now}.json"
    archive.write_new(target, archive.json_bytes({
        "version": 1,
        "villages": features,
        "minimum_mapped_fraction": MIN_COVERAGE,
        "demnas": {
            "product": "DEMNAS v1.0", "source": DEMNAS_SERVICE, "vertical_datum": "EGM2008",
            "working_resolution_degrees": DEM_RESOLUTION,
            "native_tiles": {p.relative_to(root).as_posix(): file_digest(p) for p in used},
        },
        "worldcover": land_meta,
        "adm4_boundary_sha256": bounds_hash,
        "adm4_registry_sha256": registry_hash,
    }))
    totals = {name: sum(row[name] is not None for row in features.values()) for name in FEATURES}
    print(f"{target}\nFeatures with coverage: {totals} / {len(features)}", flush=True)
    return target


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    prepare(ROOT_DIR)


if __name__ == "__main__":
    main()
