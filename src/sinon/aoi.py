"""Area of interest: a rectangle or any polygon read from a GeoJSON file.

A polygon lets the user draw the real boundary of a terminal or a reservoir: sites,
pixels and statistics outside it are ignored, which removes false positives near the edges.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from sinon.data.overpass import BBox


@dataclass(frozen=True)
class AOI:
    geometry: dict  # GeoJSON Polygon or MultiPolygon, EPSG:4326
    name: str = "Area of interest"

    @classmethod
    def from_bbox(cls, bbox: BBox, name: str = "Area of interest") -> AOI:
        w, s, e, n = bbox.west, bbox.south, bbox.east, bbox.north
        ring = [[w, s], [e, s], [e, n], [w, n], [w, s]]
        return cls({"type": "Polygon", "coordinates": [ring]}, name)

    @classmethod
    def from_geojson(cls, path: Path) -> AOI:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data.get("type") == "FeatureCollection":
            feats = data.get("features", [])
            if len(feats) != 1:
                raise ValueError("the GeoJSON file must contain exactly one polygon feature")
            data = feats[0]
        name = "Area of interest"
        if data.get("type") == "Feature":
            name = (data.get("properties") or {}).get("name", name)
            data = data["geometry"]
        if data.get("type") not in ("Polygon", "MultiPolygon"):
            raise ValueError(f"expected a Polygon or MultiPolygon, got {data.get('type')}")
        return cls(data, name)

    @property
    def shape(self):
        from shapely.geometry import shape

        return shape(self.geometry)

    @property
    def bbox(self) -> BBox:
        w, s, e, n = self.shape.bounds
        return BBox(w, s, e, n)

    def contains(self, lon: float, lat: float) -> bool:
        from shapely.geometry import Point

        return self.shape.covers(Point(lon, lat))

    @property
    def area_km2(self) -> float:
        """Area on the ground, with the local scale at the centroid (error < 0.5 % for an
        area a few tens of kilometres across)."""
        import math

        geom = self.shape
        lat = math.radians(geom.centroid.y)
        return geom.area * 111.32**2 * math.cos(lat)

    def buffered(self, metres: float) -> AOI:
        """Outline grown by `metres` on every side, e.g. when a mapped lake shore is lower
        than the reservoir's full level."""
        import math

        from shapely.geometry import mapping

        if metres <= 0:
            return self
        geom = self.shape
        # Degrees per metre differ in latitude and longitude: buffer in a locally scaled frame.
        kx = 111_320 * math.cos(math.radians(geom.centroid.y))
        from shapely.affinity import scale

        local = scale(geom, xfact=kx / 111_320, yfact=1.0, origin=geom.centroid)
        grown = local.buffer(metres / 111_320, join_style=2)
        back = scale(grown, xfact=111_320 / kx, yfact=1.0, origin=geom.centroid)
        return AOI(mapping(back), f"{self.name} (+{metres:.0f} m)")
