"""Common interface for reference data: official or independent measurements of a site,
used to validate what the satellite sees.

Every source, national (MITECO for Spain) or global (altimetry), answers the same three
questions: is it up to date (`update`), which of its sites match a name (`find_sites`), and
what did it measure on one of them (`series`). A reading carries its nature, because a
source may give a stored volume, a water level, a fill ratio or a water area: all of them
rise and fall with the water area, none in proportion to it, so validation compares ranks
(Spearman) and the gap to a monotone curve, never raw values.

Rules every source follows: downloads go through sinon.cache (cache with a lifetime,
Throttle, polite_request), nothing is committed to the repository, and its licence and
attribution are shown with every result.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import ClassVar

VOLUME, LEVEL, FILL_RATIO, AREA = "volume", "level", "fill_ratio", "area"
NATURES = (VOLUME, LEVEL, FILL_RATIO, AREA)


@dataclass(frozen=True)
class RefReading:
    day: date
    value: float
    unit: str  # "hm3", "m", "%", "km2"...
    nature: str  # one of NATURES


@dataclass(frozen=True)
class RefSite:
    """A site as the reference source knows it: `ref` is its identifier there."""

    source: str
    ref: str
    name: str
    details: dict = field(default_factory=dict)  # capacity, basin, country... as given


class OutsideCoverage(LookupError):
    """The site is not in the area a source covers: a message for the user, not a bug."""


class ReferenceSource(ABC):
    id: ClassVar[str]  # short name, also the `source` of the site links it validates
    name: ClassVar[str]
    licence: ClassVar[str]
    attribution: ClassVar[str]  # shown on every chart and JSON
    # ISO 3166-1 alpha-2 codes of the countries covered; None = the whole world.
    coverage: ClassVar[tuple[str, ...] | None] = None
    natures: ClassVar[tuple[str, ...]] = ()  # what `series` returns

    def __init__(self, cache_dir: Path = Path("cache")) -> None:
        self.cache_dir = cache_dir

    def covers(self, country: str | None) -> bool:
        """Whether a site in `country` can be in this source (None: unknown country,
        only a global source can say yes)."""
        if self.coverage is None:
            return True
        return country is not None and country.upper() in self.coverage

    def coverage_label(self) -> str:
        return "worldwide" if self.coverage is None else ", ".join(self.coverage)

    def place_query(self, ref: str) -> str:
        """What to search on OpenStreetMap when the site has no stored outline."""
        return ref

    @abstractmethod
    def update(self, *, refresh: bool = False) -> None:
        """Make the local copy current, downloading only when needed (politely)."""

    @abstractmethod
    def find_sites(self, query: str) -> list[RefSite]:
        """Sites whose name matches `query`, best match first."""

    @abstractmethod
    def series(self, ref: str) -> list[RefReading]:
        """Readings of one site, oldest first. LookupError if `ref` is unknown."""
