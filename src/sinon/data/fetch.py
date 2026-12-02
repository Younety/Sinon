"""Download only the pixels of a scene that cover an area of interest.

Cloud-Optimized GeoTIFFs can be read by HTTP range requests, so a 30 km area costs a few MB
instead of the ~1 GB full tile. Every band is resampled onto one common EPSG:4326 grid at
10 m, so bands of different native resolution (10 m, 20 m) line up pixel for pixel and the
result overlays exactly on web maps.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from sinon.aoi import AOI
from sinon.cache import JsonCache
from sinon.data.backends.base import SENTINEL_2_L2A, DataBackend, SceneRef
from sinon.data.overpass import BBox

# Which asset to read for a quick visual, per canonical collection.
VISUAL_ASSET = {SENTINEL_2_L2A: "visual"}  # true-colour composite, 8-bit RGB, 10 m

# Band names used by SinoN -> asset keys in each catalogue.
BAND_ASSETS = {
    "earth-search": {"blue": "blue", "red": "red", "green": "green", "nir": "nir",
                     "swir16": "swir16", "swir22": "swir22", "scl": "scl"},
    "planetary-computer": {"blue": "B02", "red": "B04", "green": "B03", "nir": "B08",
                           "swir16": "B11", "swir22": "B12", "scl": "SCL"},
    "cdse": {"blue": "B02_10m", "red": "B04_10m", "green": "B03_10m", "nir": "B08_10m",
             "swir16": "B11_20m", "swir22": "B12_20m", "scl": "SCL_20m"},
}

RESOLUTION_M = 10.0


@dataclass(frozen=True)
class Grid:
    """A north-up EPSG:4326 pixel grid covering an area at roughly RESOLUTION_M metres."""

    west: float
    south: float
    east: float
    north: float
    width: int
    height: int

    @classmethod
    def for_bbox(cls, bbox: BBox, resolution_m: float = RESOLUTION_M) -> Grid:
        lat = math.radians((bbox.south + bbox.north) / 2)
        dx = resolution_m / (111_320 * math.cos(lat))  # degrees of longitude per pixel
        dy = resolution_m / 110_540  # degrees of latitude per pixel
        width = max(1, math.ceil((bbox.east - bbox.west) / dx))
        height = max(1, math.ceil((bbox.north - bbox.south) / dy))
        return cls(bbox.west, bbox.south, bbox.east, bbox.north, width, height)

    @property
    def transform(self):
        from rasterio.transform import from_bounds

        return from_bounds(self.west, self.south, self.east, self.north, self.width, self.height)

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        return (self.west, self.south, self.east, self.north)

    @property
    def pixel_area_km2(self) -> float:
        return RESOLUTION_M**2 / 1e6


@dataclass(frozen=True)
class Clip:
    scene_id: str
    tif_path: Path
    png_path: Path
    bounds: tuple[float, float, float, float]  # west, south, east, north (EPSG:4326)


@dataclass(frozen=True, eq=False)
class MaskResult:
    name: str
    png_path: Path
    area_km2: float  # masked area inside the AOI, cloud-free pixels only
    valid_fraction: float  # share of the AOI that was cloud-free and had data
    bounds: tuple[float, float, float, float]
    mask: object = None  # boolean array on the common grid, kept for comparisons
    valid: object = None  # boolean array: pixels that could be judged (in AOI, data, no cloud)


def _as_aoi(area: AOI | BBox) -> AOI:
    return area if isinstance(area, AOI) else AOI.from_bbox(area)


def _gdal_env():
    import rasterio

    return rasterio.Env(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",  # avoids listing remote "directories"
        AWS_NO_SIGN_REQUEST="YES",
        CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff,.TIF,.jp2",
        # Fewer, larger HTTP requests: merge adjacent byte ranges, ask several per request,
        # reuse connections (HTTP/2) and keep recently read blocks in memory.
        GDAL_HTTP_MERGE_CONSECUTIVE_RANGES="YES",
        GDAL_HTTP_MULTIRANGE="YES",
        GDAL_HTTP_VERSION="2",
        VSI_CACHE="TRUE",
        VSI_CACHE_SIZE=str(64 * 1024 * 1024),
    )


def coverage(scene: SceneRef, area: AOI | BBox) -> float:
    """Share of the area of interest inside the scene's valid-data footprint (0 to 1)."""
    if scene.geometry is None:
        return 1.0  # unknown footprint: assume full coverage rather than discard the scene
    from shapely.geometry import shape

    aoi = _as_aoi(area).shape
    return shape(scene.geometry).intersection(aoi).area / aoi.area


def pick_scene(scenes: list[SceneRef], area: AOI | BBox | None = None) -> SceneRef:
    """Scenes covering the whole area first, then least cloudy, then most recent.

    Sentinel-2 tiles overlap; an area near a tile edge is often only partly inside a given
    tile, which shows up as an empty band on the map.
    """
    if not scenes:
        raise LookupError("no scene found for this area and period")

    def rank(s: SceneRef):
        cov = coverage(s, area) if area is not None else 1.0
        cloud = s.cloud_cover if s.cloud_cover is not None else 100.0
        return (cov < 0.99, -cov if cov < 0.99 else 0.0, cloud, -s.acquired_at.timestamp())

    return min(scenes, key=rank)


def _read_on_grid(href: str, grid: Grid, *, categorical: bool = False):
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.vrt import WarpedVRT
    from rasterio.warp import transform_bounds

    resampling = Resampling.nearest if categorical else Resampling.bilinear
    with _gdal_env(), rasterio.open(href) as src:
        w, s, e, n = transform_bounds(src.crs, "EPSG:4326", *src.bounds)
        if grid.east <= w or grid.west >= e or grid.north <= s or grid.south >= n:
            raise ValueError("area of interest does not intersect the scene")
        with WarpedVRT(src, crs="EPSG:4326", transform=grid.transform, width=grid.width,
                       height=grid.height, resampling=resampling, nodata=0) as vrt:
            return vrt.read()


def _write_tif(path: Path, data, grid: Grid) -> None:
    import rasterio

    profile = {"driver": "GTiff", "height": grid.height, "width": grid.width,
               "count": data.shape[0], "dtype": data.dtype, "crs": "EPSG:4326",
               "transform": grid.transform, "compress": "deflate", "nodata": 0}
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(data)


def _inside(aoi: AOI, grid: Grid):
    from rasterio.features import geometry_mask

    return geometry_mask([aoi.geometry], out_shape=(grid.height, grid.width),
                         transform=grid.transform, invert=True)


def _stem(scene: SceneRef, aoi: AOI) -> str:
    return f"{scene.id}_{JsonCache.key(aoi.geometry)[:10]}"


def _save_png(rgba, path: Path) -> None:
    from PIL import Image

    Image.fromarray(rgba, mode="RGBA").save(path)


def fetch_clip(scene: SceneRef, backend: DataBackend, area: AOI | BBox, out_dir: Path,
               *, refresh: bool = False) -> Clip:
    """True-colour clip of the area; pixels outside the AOI or without data are transparent."""
    try:
        import numpy as np
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError('install the "eo" extra: pip install -e ".[eo]"') from exc

    aoi = _as_aoi(area)
    asset_key = VISUAL_ASSET.get(scene.collection)
    if asset_key is None or asset_key not in scene.assets:
        raise NotImplementedError(f"no visual preview yet for {scene.collection}")

    out_dir.mkdir(parents=True, exist_ok=True)
    stem = _stem(scene, aoi)
    tif_path, png_path = out_dir / f"{stem}.tif", out_dir / f"{stem}.png"
    grid = Grid.for_bbox(aoi.bbox)

    # Same scene + same area = same pixels: never download them twice.
    if not refresh and tif_path.exists() and png_path.exists():
        return Clip(scene.id, tif_path, png_path, grid.bounds)

    href = backend.sign(scene.assets[asset_key], scene.collection)
    data = _read_on_grid(href, grid)
    _write_tif(tif_path, data, grid)

    rgb = np.moveaxis(data[:3], 0, -1).astype("uint8")
    keep = rgb.any(axis=-1) & _inside(aoi, grid)
    _save_png(np.dstack([rgb, np.where(keep, 255, 0).astype("uint8")]), png_path)
    return Clip(scene.id, tif_path, png_path, grid.bounds)


def _band(scene: SceneRef, backend: DataBackend, band: str, grid: Grid, cache_path: Path,
          refresh: bool):
    import rasterio

    if not refresh and cache_path.exists():
        with rasterio.open(cache_path) as ds:
            return ds.read(1)
    keys = BAND_ASSETS.get(backend.name, {})
    asset = keys.get(band, band)
    if asset not in scene.assets:
        raise KeyError(f"{backend.name}: asset {asset!r} for band {band!r} not in scene "
                       f"(available: {', '.join(sorted(scene.assets))})")
    href = backend.sign(scene.assets[asset], scene.collection)
    data = _read_on_grid(href, grid, categorical=(band == "scl"))
    _write_tif(cache_path, data, grid)
    return data[0]


def aoi_cloud_free_fraction(scene: SceneRef, backend: DataBackend, area: AOI | BBox,
                            out_dir: Path, *, refresh: bool = False) -> float | None:
    """Cloud-free share of the AOI from the scene classification layer alone: one small 20 m
    band, so a cloudy pass can be rejected before the other bands are downloaded.
    Returns None when the scene has no classification layer."""
    from sinon.analysis.indices import valid_pixels

    aoi = _as_aoi(area)
    grid = Grid.for_bbox(aoi.bbox)
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        scl = _band(scene, backend, "scl", grid, out_dir / f"{_stem(scene, aoi)}_scl.tif",
                    refresh)
    except KeyError:
        return None
    inside = _inside(aoi, grid)
    valid = valid_pixels(scl, inside.shape) & inside & (scl != 0)
    return float(valid.sum() / max(inside.sum(), 1))


def fetch_masks(scene: SceneRef, backend: DataBackend, area: AOI | BBox, masks: list[str],
                out_dir: Path, *, refresh: bool = False) -> list[MaskResult]:
    """Compute masks over the AOI; clouds, shadows and pixels outside the AOI excluded."""
    from sinon.analysis.indices import (
        MASKS,
        boa_offset,
        compute_mask,
        judgeable,
        mask_rgba,
        reflectance,
    )

    unknown = [m for m in masks if m not in MASKS]
    if unknown:
        raise ValueError(f"unknown mask(s) {unknown}; see `sinon masks` for the list")
    if scene.collection != SENTINEL_2_L2A:
        raise NotImplementedError("masks need Sentinel-2 L2A")

    aoi = _as_aoi(area)
    grid = Grid.for_bbox(aoi.bbox)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = _stem(scene, aoi)
    # Every mask needs at least one band to know where data exists.
    needed = sorted({b for m in masks for b in MASKS[m].bands} or {"green"})

    offset = boa_offset(scene.properties)
    raw = {b: _band(scene, backend, b, grid, out_dir / f"{stem}_{b}.tif", refresh)
           for b in needed}
    bands = {b: reflectance(v, offset) for b, v in raw.items()}
    try:
        scl = _band(scene, backend, "scl", grid, out_dir / f"{stem}_scl.tif", refresh)
    except KeyError:
        scl = None  # no classification layer: clouds cannot be screened out

    inside = _inside(aoi, grid)
    usable = inside & (next(iter(raw.values())) != 0)
    n_inside = max(int(inside.sum()), 1)

    results = []
    for name in masks:
        spec = MASKS[name]
        valid = judgeable(spec, bands, scl, usable)
        mask = compute_mask(spec, bands, scl, usable)
        png = out_dir / f"{stem}_{name}.png"
        _save_png(mask_rgba(mask, spec.colour), png)
        results.append(MaskResult(name, png, float(mask.sum()) * grid.pixel_area_km2,
                                  float(valid.sum() / n_inside), grid.bounds, mask=mask,
                                  valid=valid))
    return results
