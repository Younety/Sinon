"""Discover candidate sites in OpenStreetMap through the Overpass API.

OSM data is ODbL: anything stored from here must keep source="osm" and licence="ODbL-1.0".
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from sinon.cache import DAY, JsonCache, Throttle, polite_request
from sinon.config import settings

# Overpass asks clients not to run parallel queries; one request every 2 s is well within limits.
_THROTTLE = Throttle(2.0)
# OSM objects change slowly: a month-old answer is fine for site discovery.
OVERPASS_TTL_S = 30 * DAY

# Overpass filters per kind of site. Tags documented on wiki.openstreetmap.org.
KIND_FILTERS: dict[str, list[str]] = {
    "oil_tank": [
        '["man_made"="storage_tank"]["content"~"^(oil|crude_oil|fuel)$"]',
    ],
    "storage_tank": ['["man_made"="storage_tank"]'],
    "refinery": ['["industrial"="refinery"]'],
    "port": ['["landuse"="port"]', '["harbour"="yes"]'],
    "industrial_zone": ['["landuse"="industrial"]'],
    "parking": ['["amenity"="parking"]["parking"="surface"]'],
}


@dataclass(frozen=True)
class BBox:
    """Bounding box in degrees, EPSG:4326."""

    west: float
    south: float
    east: float
    north: float

    def __post_init__(self) -> None:
        if not (-180 <= self.west < self.east <= 180 and -90 <= self.south < self.north <= 90):
            raise ValueError(f"invalid bbox: {self}")

    def overpass(self) -> str:
        # Overpass expects (south, west, north, east).
        return f"({self.south},{self.west},{self.north},{self.east})"


def build_query(kind: str, bbox: BBox, timeout_s: int = 60) -> str:
    if kind not in KIND_FILTERS:
        raise ValueError(f"unknown kind {kind!r}; choose from {sorted(KIND_FILTERS)}")
    parts = []
    for f in KIND_FILTERS[kind]:
        parts.append(f"  way{f}{bbox.overpass()};")
        parts.append(f"  relation{f}{bbox.overpass()};")
        parts.append(f"  node{f}{bbox.overpass()};")
    body = "\n".join(parts)
    return f"[out:json][timeout:{timeout_s}];\n(\n{body}\n);\nout center tags;"


@dataclass(frozen=True)
class Candidate:
    osm_type: str
    osm_id: int
    lat: float
    lon: float
    tags: dict

    @property
    def source_ref(self) -> str:
        return f"{self.osm_type}/{self.osm_id}"

    @property
    def name(self) -> str:
        return self.tags.get("name") or self.tags.get("operator") or self.source_ref


def parse_elements(payload: dict) -> list[Candidate]:
    out = []
    for el in payload.get("elements", []):
        if el["type"] == "node":
            lat, lon = el.get("lat"), el.get("lon")
        else:
            center = el.get("center") or {}
            lat, lon = center.get("lat"), center.get("lon")
        if lat is None or lon is None:
            continue
        out.append(Candidate(el["type"], el["id"], lat, lon, el.get("tags", {})))
    return out


def discover(
    kind: str,
    bbox: BBox,
    client: httpx.Client | None = None,
    *,
    cache: JsonCache | None = None,
    refresh: bool = False,
) -> list[Candidate]:
    """Query Overpass, unless the same query was answered less than OVERPASS_TTL_S ago."""
    query = build_query(kind, bbox)
    cache = cache if cache is not None else JsonCache(settings.cache_dir / "overpass")
    key = cache.key(settings.overpass_url, query)
    if not refresh and (payload := cache.get(key, OVERPASS_TTL_S)) is not None:
        return parse_elements(payload)

    own_client = client is None
    client = client or httpx.Client(timeout=90, headers={"User-Agent": "sinon-eo (github.com/Younety/sinon)"})
    try:
        resp = polite_request(client, "POST", settings.overpass_url, data={"data": query},
                              throttle=_THROTTLE)
        payload = resp.json()
    finally:
        if own_client:
            client.close()
    cache.set(key, payload)
    return parse_elements(payload)
