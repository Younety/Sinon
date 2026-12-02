"""Common interface for analysis modules.

Every module takes a site and a period and returns observations with an explicit
uncertainty and quality flag. Adding a new signal means adding one subclass; the
agent discovers it through the registry and never needs to change.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Site:
    id: int
    name: str
    kind: str
    geometry: dict  # GeoJSON geometry, EPSG:4326


@dataclass(frozen=True)
class Observation:
    site_id: int
    signal: str
    observed_at: date
    value: float
    uncertainty: float | None
    quality: str
    algorithm_version: str
    scene_id: str | None = None


class AnalysisModule(ABC):
    name: str
    signal: str
    sensor: str
    version: str
    site_kinds: tuple[str, ...]

    def supports(self, site: Site) -> bool:
        return site.kind in self.site_kinds

    @abstractmethod
    def run(self, site: Site, start: date, end: date) -> list[Observation]:
        """Compute observations for dates in [start, end] that are not cached yet."""


_REGISTRY: dict[str, type[AnalysisModule]] = {}


def register(cls: type[AnalysisModule]) -> type[AnalysisModule]:
    if cls.name in _REGISTRY:
        raise ValueError(f"module {cls.name!r} already registered")
    _REGISTRY[cls.name] = cls
    return cls


def available_modules() -> dict[str, type[AnalysisModule]]:
    return dict(_REGISTRY)
