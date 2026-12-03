"""Download only the pixels of a scene that cover an area of interest.

Cloud-Optimized GeoTIFFs can be read by HTTP range requests, so a 30 km area costs a few MB
instead of the ~1 GB full tile. Every band is resampled onto one common EPSG:4326 grid at
10 m, so bands of different native resolution (10 m, 20 m) line up pixel for pixel and the
result overlays exactly on web maps.
"""

from __future__ import annotations

import math
import os
import threading
from collections.abc import Sequence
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
MAX_PIXELS = 4e6  # above this, auto_resolution picks a coarser grid
# Grids for imagery are snapped outwards to this lattice (degrees): a band read on a grid
# depends only on the grid, so two outlines of one lake (OSM, JRC, grown by 500 m...) fall
# on the same grid and share the cached bands instead of downloading them again.
SNAP_DEG = 0.05


@dataclass(frozen=True)
class Grid:
    """A north-up EPSG:4326 pixel grid covering an area at roughly RESOLUTION_M metres."""

    west: float
    south: float
    east: float
    north: float
    width: int
    height: int
    resolution_m: float = RESOLUTION_M

    @classmethod
    def for_bbox(cls, bbox: BBox, resolution_m: float = RESOLUTION_M) -> Grid:
        lat = math.radians((bbox.south + bbox.north) / 2)
        dx = resolution_m / (111_320 * math.cos(lat))  # degrees of longitude per pixel
        dy = resolution_m / 110_540  # degrees of latitude per pixel
        width = max(1, math.ceil((bbox.east - bbox.west) / dx))
        height = max(1, math.ceil((bbox.north - bbox.south) / dy))
        return cls(bbox.west, bbox.south, bbox.east, bbox.north, width, height, resolution_m)

    @classmethod
    def snapped(cls, bbox: BBox, resolution_m: float = RESOLUTION_M,
                step: float = SNAP_DEG) -> Grid:
        """Grid over `bbox` widened to multiples of `step` degrees (see SNAP_DEG)."""
        def down(x):  # the small epsilon keeps 40.15 from becoming 40.10 + 0.0499999
            return round(math.floor(x / step + 1e-9) * step, 6)

        def up(x):
            return round(math.ceil(x / step - 1e-9) * step, 6)

        return cls.for_bbox(BBox(max(-180.0, down(bbox.west)), max(-90.0, down(bbox.south)),
                                 min(180.0, up(bbox.east)), min(90.0, up(bbox.north))),
                            resolution_m)

    @property
    def key(self) -> str:
        """Name of the grid in cache file names."""
        return (f"{self.west:.4f}_{self.south:.4f}_{self.east:.4f}_{self.north:.4f}_"
                f"{self.resolution_m:g}m")

    @property
    def transform(self):
        from rasterio.transform import from_bounds

        return from_bounds(self.west, self.south, self.east, self.north, self.width, self.height)

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        return (self.west, self.south, self.east, self.north)

    @property
    def pixel_area_km2(self) -> float:
        return self.resolution_m**2 / 1e6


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
    maybe: object = None  # boolean array: pixels the rule missed but that may belong to it


def auto_resolution(bbox: BBox, max_pixels: float = MAX_PIXELS) -> float:
    """Finest of 10, 20, 40, 80 m keeping the grid under `max_pixels`. Sentinel-2 files
    carry reduced-resolution copies (overviews), so a coarser grid also means proportionally
    fewer bytes downloaded: 20 m reads a quarter of the data of 10 m. For a lake of tens of
    km², the area changes by well under 1 % (only shore pixels are affected)."""
    for res in (10.0, 20.0, 40.0, 80.0):
        g = Grid.snapped(bbox, res)
        if g.width * g.height <= max_pixels:
            return res
    return 80.0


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


def _as_list(scenes: SceneRef | Sequence[SceneRef]) -> list[SceneRef]:
    return [scenes] if isinstance(scenes, SceneRef) else list(scenes)


def coverage(scenes: SceneRef | Sequence[SceneRef], area: AOI | BBox) -> float:
    """Share of the area of interest inside the valid-data footprint (0 to 1) of a scene, or
    of several same-day scenes together (adjacent tiles of one pass)."""
    scenes = _as_list(scenes)
    if any(s.geometry is None for s in scenes):
        return 1.0  # unknown footprint: assume full coverage rather than discard the scene
    from shapely.geometry import shape
    from shapely.ops import unary_union

    aoi = _as_aoi(area).shape
    footprint = unary_union([shape(s.geometry) for s in scenes])
    return footprint.intersection(aoi).area / aoi.area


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


def _read_on_grid(href: str, grid: Grid, *, categorical: bool = False, nodata: int = 0):
    """`nodata`: value meaning 'no data' in the output. Sentinel-2 uses 0; a layer where 0 is
    a real value (e.g. JRC 'never water') must pass another one, or GDAL turns its zeros
    into ones to keep them apart from no data."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.vrt import WarpedVRT
    from rasterio.warp import transform_bounds

    resampling = Resampling.nearest if categorical else Resampling.bilinear
    with _gdal_env():
        with rasterio.open(href) as src:
            w, s, e, n = transform_bounds(src.crs, "EPSG:4326", *src.bounds)
            if grid.east <= w or grid.west >= e or grid.north <= s or grid.south >= n:
                raise ValueError("area of interest does not intersect the scene")
            native_m = abs(src.res[0])
            if src.crs and src.crs.is_geographic:  # pixel size in degrees: convert
                lat = math.radians((grid.south + grid.north) / 2)
                native_m *= 111_320 * min(1.0, max(math.cos(lat), 0.1))
            level = _overview_level(native_m, src.overviews(1), grid.resolution_m)
        # Read a reduced-resolution copy when the grid is coarser than the file: far fewer
        # bytes over the network (the file's header is already in GDAL's cache).
        opts = {"OVERVIEW_LEVEL": level} if level >= 0 else {}
        with rasterio.open(href, **opts) as src, WarpedVRT(
                src, crs="EPSG:4326", transform=grid.transform, width=grid.width,
                height=grid.height, resampling=resampling, nodata=nodata) as vrt:
            return vrt.read()


def _overview_level(native_m: float, factors: list[int], target_m: float) -> int:
    """Index of the coarsest overview still at least as fine as the target, or -1 for the
    full-resolution data."""
    level = -1
    for i, f in enumerate(sorted(factors)):
        if native_m * f <= target_m * 1.01:
            level = i
    return level


def _write_tif(path: Path, data, grid: Grid) -> None:
    import rasterio

    profile = {"driver": "GTiff", "height": grid.height, "width": grid.width,
               "count": data.shape[0], "dtype": data.dtype, "crs": "EPSG:4326",
               "transform": grid.transform, "compress": "deflate", "nodata": 0}
    # Written under a temporary name, then renamed: a run stopped mid-write (Ctrl+C, crash)
    # leaves no half-written file that a later run would take for a valid cache entry.
    tmp = _tmp_name(path)
    try:
        with rasterio.open(tmp, "w", **profile) as dst:
            dst.write(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _tmp_name(path: Path) -> Path:
    # Unique per process and thread: parallel workers never share a temporary file.
    return path.with_name(f".{path.stem}.{os.getpid()}.{threading.get_ident()}.tmp{path.suffix}")


def _inside(aoi: AOI, grid: Grid):
    from rasterio.features import geometry_mask

    return geometry_mask([aoi.geometry], out_shape=(grid.height, grid.width),
                         transform=grid.transform, invert=True)


def _stem(scene: SceneRef | Sequence[SceneRef], aoi: AOI,
          resolution_m: float = RESOLUTION_M) -> str:
    scenes = _as_list(scene)
    extra = f"+{len(scenes) - 1}" if len(scenes) > 1 else ""
    res = "" if resolution_m == RESOLUTION_M else f"_{resolution_m:g}m"
    return f"{scenes[0].id}{extra}_{JsonCache.key(aoi.geometry)[:10]}{res}"


def _mosaic(scenes: list[SceneRef], backend: DataBackend, band: str, grid: Grid, aoi: AOI,
            out_dir: Path, refresh: bool, convert=None):
    """One band over the grid from several same-day tiles: each pixel from the first tile
    that has data there (0 = no data). Each tile is cached on its own, so a tile shared by
    two areas or two runs is read once. `convert(raw, scene)` is applied per tile, before
    merging, because two tiles may need different corrections."""
    out = None
    for sc in scenes:
        # Named after the grid, not the outline: see SNAP_DEG.
        raw = _band(sc, backend, band, grid, out_dir / f"{sc.id}_{grid.key}_{band}.tif",
                    refresh)
        val = convert(raw, sc) if convert else raw
        if out is None:
            out, filled = val.copy(), raw != 0
            continue
        take = (raw != 0) & ~filled
        out[take] = val[take]
        filled |= take
    return out, filled



def _save_png(rgba, path: Path) -> None:
    from PIL import Image

    tmp = _tmp_name(path)
    try:
        Image.fromarray(rgba, mode="RGBA").save(tmp, format="PNG")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


PREVIEW_MAX_PX = 1600


def fetch_preview(scenes: SceneRef | Sequence[SceneRef], backend: DataBackend,
                  area: AOI | BBox, out_dir: Path, *, refresh: bool = False,
                  max_px: int = PREVIEW_MAX_PX) -> Path:
    """True-colour WebP of the area's snapped grid (see SNAP_DEG), at most `max_px` on its longest side,
    adjacent tiles merged. Read from the file's reduced-resolution copies, so it costs a few
    hundred kB per pass, whatever the size of the area."""
    import numpy as np
    from PIL import Image

    scenes = _as_list(scenes)
    aoi = _as_aoi(area)
    full = Grid.snapped(aoi.bbox)
    res = max(RESOLUTION_M, RESOLUTION_M * max(full.width, full.height) / max_px)
    grid = Grid.snapped(aoi.bbox, res)
    out_dir.mkdir(parents=True, exist_ok=True)
    extra = f"+{len(scenes) - 1}" if len(scenes) > 1 else ""
    path = out_dir / f"{scenes[0].id}{extra}_{grid.key}_preview.webp"
    if not refresh and path.exists():
        return path
    rgb = None
    for sc in scenes:
        key = VISUAL_ASSET.get(sc.collection)
        if key is None or key not in sc.assets:
            raise NotImplementedError(f"no visual preview for {sc.collection}")
        data = _read_on_grid(backend.sign(sc.assets[key], sc.collection), grid)[:3]
        if rgb is None:
            rgb = data.copy()
            continue
        empty = ~rgb.any(axis=0) & data.any(axis=0)
        rgb[:, empty] = data[:, empty]
    tmp = _tmp_name(path)
    try:
        # Transparent where no tile has data (e.g. outside the satellite's swath), instead
        # of a black patch over the basemap.
        alpha = np.where(rgb.any(axis=0), 255, 0).astype("uint8")
        rgba = np.dstack([np.moveaxis(rgb, 0, -1).astype("uint8"), alpha])
        Image.fromarray(rgba, mode="RGBA").save(tmp, format="WEBP", quality=85)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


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
    import rasterio.errors

    if not refresh and cache_path.exists():
        try:
            with rasterio.open(cache_path) as ds:
                return ds.read(1)
        except rasterio.errors.RasterioError:
            cache_path.unlink(missing_ok=True)  # damaged (e.g. older version): fetch again
    keys = BAND_ASSETS.get(backend.name, {})
    asset = keys.get(band, band)
    if asset not in scene.assets:
        raise KeyError(f"{backend.name}: asset {asset!r} for band {band!r} not in scene "
                       f"(available: {', '.join(sorted(scene.assets))})")
    href = backend.sign(scene.assets[asset], scene.collection)
    data = _read_on_grid(href, grid, categorical=(band == "scl"))
    _write_tif(cache_path, data, grid)
    return data[0]


def aoi_cloud_free_fraction(scene: SceneRef | Sequence[SceneRef], backend: DataBackend,
                            area: AOI | BBox,
                            out_dir: Path, *, refresh: bool = False,
                            resolution_m: float = RESOLUTION_M) -> float | None:
    """Cloud-free share of the AOI from the scene classification layer alone: one small 20 m
    band, so a cloudy pass can be rejected before the other bands are downloaded.
    Returns None when the scene has no classification layer."""
    from sinon.analysis.indices import valid_pixels

    aoi = _as_aoi(area)
    grid = Grid.snapped(aoi.bbox, resolution_m)
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        scl, _ = _mosaic(_as_list(scene), backend, "scl", grid, aoi, out_dir, refresh)
    except KeyError:
        return None
    inside = _inside(aoi, grid)
    valid = valid_pixels(scl, inside.shape) & inside & (scl != 0)
    return float(valid.sum() / max(inside.sum(), 1))


def fetch_masks(scene: SceneRef | Sequence[SceneRef], backend: DataBackend, area: AOI | BBox,
                masks: list[str], out_dir: Path, *, refresh: bool = False,
                resolution_m: float = RESOLUTION_M) -> list[MaskResult]:
    """Compute masks over the AOI; clouds, shadows and pixels outside the AOI excluded.
    `scene` may be several same-day scenes (adjacent tiles of one pass), merged per band."""
    import numpy as np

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
    scenes = _as_list(scene)
    if any(sc.collection != SENTINEL_2_L2A for sc in scenes):
        raise NotImplementedError("masks need Sentinel-2 L2A")

    aoi = _as_aoi(area)
    grid = Grid.snapped(aoi.bbox, resolution_m)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = _stem(scene, aoi, resolution_m)  # mask images depend on the outline: keep it
    # Every mask needs at least one band to know where data exists.
    needed = sorted({b for m in masks for b in MASKS[m].bands} or {"green"})

    # One offset per file, checked on a visible band (see boa_offset): dark water keeps
    # visible bands well above the offset, unlike near or short-wave infrared.
    probe = next((b for b in ("green", "red", "blue") if b in needed), "green")
    offsets = {}
    for sc in scenes:
        sample = None
        if boa_offset(sc.properties):
            sample = _band(sc, backend, probe, grid,
                           out_dir / f"{sc.id}_{grid.key}_{probe}.tif", refresh)
        offsets[sc.id] = boa_offset(sc.properties, sample)

    def to_reflectance(raw, sc):
        return reflectance(raw, offsets[sc.id])

    bands, has_data = {}, None
    for b in needed:
        bands[b], filled = _mosaic(scenes, backend, b, grid, aoi, out_dir, refresh,
                                   to_reflectance)
        has_data = filled if has_data is None else has_data
    try:
        scl, _ = _mosaic(scenes, backend, "scl", grid, aoi, out_dir, refresh)
    except KeyError:
        scl = None  # no classification layer: clouds cannot be screened out

    inside = _inside(aoi, grid)
    usable = inside & has_data
    n_inside = max(int(inside.sum()), 1)

    results = []
    for name in masks:
        spec = MASKS[name]
        valid = judgeable(spec, bands, scl, usable)
        mask = compute_mask(spec, bands, scl, usable)
        maybe = None
        if spec.maybe is not None:
            with np.errstate(invalid="ignore"):
                maybe = np.asarray(spec.maybe(bands, scl), dtype=bool) & valid & ~mask
        png = out_dir / f"{stem}_{name}.png"
        _save_png(mask_rgba(mask, spec.colour), png)
        results.append(MaskResult(name, png, float(mask.sum()) * grid.pixel_area_km2,
                                  float(valid.sum() / n_inside), grid.bounds, mask=mask,
                                  valid=valid, maybe=maybe))
    return results
