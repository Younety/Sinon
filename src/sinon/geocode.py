"""Find an area of interest by name (a lake, a port, a town) instead of typing coordinates.

Uses Nominatim, OpenStreetMap's geocoder, which returns the real outline of a place when OSM
has it (a reservoir's shoreline, a port's boundary). Usage policy:
https://operations.osmfoundation.org/policies/nominatim/ - at most one request per second,
an identifying User-Agent, results cached, no autocomplete, no bulk or scheduled geocoding.
SinoN geocodes only what a user types, once, and caches the answer for a year.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import httpx

from sinon.aoi import AOI
from sinon.cache import DAY, JsonCache, Throttle, polite_request
from sinon.config import settings

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "sinon-eo (github.com/Younety/sinon)"
_THROTTLE = Throttle(1.1)  # policy: 1 request per second at most
GEOCODE_TTL_S = 365 * DAY
POINT_BUFFER_M = 2000  # a place known only as a point becomes a 4 km square


@dataclass(frozen=True)
class Place:
    name: str
    category: str  # e.g. "natural/water", "landuse/industrial"
    osm_ref: str  # e.g. "relation/123456"
    bbox: tuple[float, float, float, float]  # west, south, east, north
    geometry: dict | None  # GeoJSON outline when OSM has one

    def to_aoi(self) -> AOI:
        if self.geometry and self.geometry.get("type") in ("Polygon", "MultiPolygon"):
            return AOI(self.geometry, self.name)
        w, s, e, n = self.bbox
        if e - w < 1e-6 or n - s < 1e-6:  # a point: draw a square around it
            lat = (s + n) / 2
            dlon = POINT_BUFFER_M / (111_320 * math.cos(math.radians(lat)))
            dlat = POINT_BUFFER_M / 110_540
            w, e, s, n = w - dlon, e + dlon, s - dlat, n + dlat
        from sinon.data.overpass import BBox

        return AOI.from_bbox(BBox(w, s, e, n), self.name)


def _parse(results: list[dict]) -> list[Place]:
    places = []
    for r in results:
        south, north, west, east = (float(v) for v in r["boundingbox"])  # Nominatim order
        places.append(Place(
            name=r.get("display_name", r.get("name", "?")),
            category=f"{r.get('category', r.get('class', '?'))}/{r.get('type', '?')}",
            osm_ref=f"{r.get('osm_type', '?')}/{r.get('osm_id', '?')}",
            bbox=(west, south, east, north),
            geometry=r.get("geojson"),
        ))
    return places


def geocode(query: str, *, limit: int = 5, country: str | None = None,
            client: httpx.Client | None = None, cache: JsonCache | None = None,
            refresh: bool = False) -> list[Place]:
    query = query.strip()
    if not query:
        raise ValueError("empty place name")
    params = {"q": query, "format": "jsonv2", "polygon_geojson": 1, "limit": limit,
              # simplify outlines to ~50 m: plenty for an AOI, far lighter to store and draw
              "polygon_threshold": 0.0005}
    if country:
        params["countrycodes"] = country.lower()  # ISO 3166-1 alpha-2, e.g. "es"
    cache = cache if cache is not None else JsonCache(settings.cache_dir / "geocode")
    key = cache.key(NOMINATIM_URL, params)
    if not refresh and (payload := cache.get(key, GEOCODE_TTL_S)) is not None:
        return _parse(payload)

    own = client is None
    client = client or httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT})
    try:
        payload = polite_request(client, "GET", NOMINATIM_URL, params=params,
                                 throttle=_THROTTLE).json()
    finally:
        if own:
            client.close()
    cache.set(key, payload)
    return _parse(payload)
