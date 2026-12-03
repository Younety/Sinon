"""Outlines of water bodies that cover every level the lake has reached, and then some.

An OpenStreetMap outline is usually traced at one water level, often an ordinary one: the
satellite cannot count water beyond it, so high levels are flattened (seen on Buendía:
36 km² mapped, 82.6 km² at full supply level). The JRC Global Surface Water "extent" layer
marks every 30 m pixel where Landsat saw water at least once between 1984 and 2020. The
outline used by SinoN is:

    (JRC water pieces touching the OSM outline) ∪ (OSM outline), holes filled,
    grown by a margin.

Why each step:
- only the pieces touching the lake: nearby ponds and rivers are left out;
- the OSM outline is kept too, in case the JRC layer misses a recent reservoir;
- holes filled: an island that floods in a record year must be inside the outline (the
  water mask still counts it as dry land when it is dry);
- the margin: room for a level above anything seen up to 2020. A level that still reaches
  the edge is caught while measuring (see `edge_contact` in sinon.analysis.series).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sinon.aoi import AOI
from sinon.data.overpass import BBox

DEFAULT_MARGIN_M = 250.0
JRC_RES_M = 30.0
JRC_PERIOD = (date(1984, 1, 1), date(2020, 12, 31))  # version served by Planetary Computer
OUTLINE_SOURCE = "jrc_gsw_max_extent"


@dataclass(frozen=True)
class OutlineResult:
    geometry: dict
    source: str  # e.g. "jrc_gsw_max_extent+osm+250m"
    jrc_area_km2: float  # JRC pieces kept, before the margin
    area_km2: float
    jrc_geometry: dict | None = None  # those pieces, holes filled (None: JRC saw nothing)


def _search_box(aoi: AOI, km: float = 5.0) -> BBox:
    """The lake's box, widened so arms beyond the mapped outline are inside it."""
    b = aoi.bbox
    dlat = km / 111.0 + 0.2 * (b.north - b.south)
    dlon = km / 85.0 + 0.2 * (b.east - b.west)
    return BBox(max(-180, b.west - dlon), max(-90, b.south - dlat),
                min(180, b.east + dlon), min(90, b.north + dlat))


def jrc_extent(box: BBox, backend=None):
    """Boolean array (True = water seen at least once) on a 30 m grid over `box`, and the
    grid. JRC tiles are 10° × 10°: a box on a tile edge reads both."""
    import numpy as np

    from sinon.data.backends import JRC_GSW
    from sinon.data.backends.stac import PlanetaryComputer
    from sinon.data.fetch import Grid, _read_on_grid

    backend = backend or PlanetaryComputer()
    grid = Grid.for_bbox(box, JRC_RES_M)
    scenes = backend.search(JRC_GSW, box, *JRC_PERIOD, limit=10)
    water = np.zeros((grid.height, grid.width), dtype=bool)
    found = False
    for sc in scenes:
        key = next((k for k in sc.assets if k.lower() in ("extent", "max_extent")), None)
        if key is None:
            continue
        try:
            data = _read_on_grid(backend.sign(sc.assets[key], JRC_GSW), grid, categorical=True,
                                 nodata=255)
        except ValueError:  # tile listed by the catalogue but not overlapping the grid
            continue
        water |= data[0] == 1  # 0 = never water, 255 = no data
        found = True
    if not found:
        raise LookupError("no JRC Global Surface Water tile found for this area")
    return water, grid


def lake_outline(aoi: AOI, *, margin_m: float = DEFAULT_MARGIN_M, backend=None,
                 extent=None, base_label: str = "osm") -> OutlineResult:
    """Outline of the lake drawn as `aoi` (usually from OSM), extended to its maximum
    extent since 1984 (see module docstring). `extent` = (water, grid) skips the download
    (tests, or a caller that already has it)."""
    from rasterio.features import shapes
    from shapely.geometry import MultiPolygon, Polygon, mapping, shape
    from shapely.ops import unary_union

    water, grid = extent if extent is not None else jrc_extent(_search_box(aoi), backend)
    osm = aoi.shape
    pieces = [shape(g) for g, v in shapes(water.astype("uint8"), mask=water,
                                          transform=grid.transform, connectivity=8) if v == 1]
    touching = [p for p in pieces if p.intersects(osm)]
    jrc = unary_union(touching) if touching else None
    merged = unary_union([osm, jrc]) if jrc is not None else osm

    def fill(g):
        polys = [g] if isinstance(g, Polygon) else list(g.geoms)
        return unary_union([Polygon(p.exterior) for p in polys])

    lake = fill(merged)
    grown = AOI(mapping(lake)).buffered(margin_m).shape if margin_m > 0 else lake
    grown = fill(grown.simplify(JRC_RES_M / 2 / 111_320, preserve_topology=True))
    if isinstance(grown, MultiPolygon) and len(grown.geoms) == 1:
        grown = grown.geoms[0]
    geometry = mapping(grown)
    source = OUTLINE_SOURCE + (f"+{base_label}" if jrc is not None
                               else f"-none+{base_label}") + \
        (f"+{margin_m:g}m" if margin_m > 0 else "")
    jrc_area = AOI(mapping(jrc)).area_km2 if jrc is not None else 0.0
    jrc_geom = mapping(fill(jrc)) if jrc is not None else None
    return OutlineResult(geometry, source, jrc_area, AOI(geometry).area_km2, jrc_geom)
