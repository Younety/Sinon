"""Common interface for imagery backends.

Analysis modules ask for a canonical collection ("sentinel-2-l2a", ...) and never know
which catalogue served it. Each backend maps canonical names to its own collection ids.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import ClassVar

from sinon.data.overpass import BBox

# Canonical collections understood by SinoN.
SENTINEL_1_GRD = "sentinel-1-grd"
SENTINEL_2_L2A = "sentinel-2-l2a"
SENTINEL_5P_NO2 = "sentinel-5p-no2"
# Not imagery but a reference layer: where water was seen between 1984 and 2020 (Landsat).
JRC_GSW = "jrc-gsw"
CANONICAL_COLLECTIONS = (SENTINEL_1_GRD, SENTINEL_2_L2A, SENTINEL_5P_NO2)


@dataclass(frozen=True)
class SceneRef:
    """A scene found in a catalogue, before any download."""

    id: str
    collection: str  # canonical name
    backend: str
    acquired_at: datetime
    bbox: tuple[float, float, float, float] | None
    cloud_cover: float | None
    assets: dict[str, str] = field(default_factory=dict)  # asset key -> href
    geometry: dict | None = None  # GeoJSON footprint of valid data (EPSG:4326)
    properties: dict = field(default_factory=dict)  # raw STAC properties
    requester_pays: bool = False


@dataclass(frozen=True)
class CollectionSpec:
    """How one backend serves one canonical collection."""

    native_id: str
    requester_pays: bool = False
    # Extra CQL2-JSON filter, e.g. to select one Sentinel-5P product inside a mixed collection.
    cql2_filter: dict | None = None
    supports_cloud_cover: bool = False


class DataBackend(ABC):
    name: str
    requires_account: bool
    collections: ClassVar[dict[str, CollectionSpec]]

    def supports(self, collection: str, *, allow_paid: bool = False) -> bool:
        spec = self.collections.get(collection)
        return spec is not None and (allow_paid or not spec.requester_pays)

    @abstractmethod
    def search(
        self,
        collection: str,
        bbox: BBox,
        start: date,
        end: date,
        *,
        max_cloud_cover: float | None = None,
        limit: int = 50,
    ) -> list[SceneRef]:
        """Return scenes intersecting bbox between start and end (inclusive), newest first."""

    def sign(self, href: str, collection: str) -> str:
        """Return a readable URL for an asset. Default: the href is already public."""
        return href
