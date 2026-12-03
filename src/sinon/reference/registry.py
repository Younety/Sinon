"""Registered reference sources, and the choice of one for a site.

A site records where it comes from (its sources: "miteco" + reservoir name, "osm" + way
id...). The reference used to validate it is a registered source among those links, so a
site imported from a national database is validated against that database without being
told; `--reference` forces another one.
"""

from __future__ import annotations

from pathlib import Path

from sinon.reference.base import OutsideCoverage, ReferenceSource
from sinon.reference.hydroweb import HydrowebSource
from sinon.reference.miteco import MitecoSource
from sinon.reference.resopsus import ResOpsUSSource
from sinon.reference.rm_bulletin import RMBulletinSource

SOURCES: dict[str, type[ReferenceSource]] = {s.id: s for s in (MitecoSource, ResOpsUSSource, HydrowebSource,
                                                       RMBulletinSource)}


def get_source(source_id: str, cache_dir: Path = Path("cache")) -> ReferenceSource:
    try:
        return SOURCES[source_id](cache_dir)
    except KeyError:
        raise ValueError(f"unknown reference source {source_id!r}; known: "
                         f"{', '.join(sorted(SOURCES))}") from None


def source_for_site(site, cache_dir: Path = Path("cache"),
                    forced: str | None = None) -> tuple[ReferenceSource, str]:
    """(source, identifier of the site in it). With `forced`, that source, which must be
    linked to the site and cover its country. Raises OutsideCoverage with a message that
    says why no source applies."""
    links = {s["source"]: s["source_ref"] for s in site.sources}
    candidates = [forced] if forced else [sid for sid in SOURCES if sid in links]
    if forced:
        get_source(forced, cache_dir)  # unknown name: ValueError with the list
    for sid in candidates:
        source = get_source(sid, cache_dir)
        if not source.covers(site.country):
            raise OutsideCoverage(
                f"{source.name} covers {source.coverage_label()}; site {site.slug} is in "
                f"{site.country or 'an unknown country'}")
        if sid in links:
            return source, links[sid]
        raise OutsideCoverage(f"site {site.slug} is not linked to {source.name}: no "
                              "identifier to look up (import it from that source first)")
    known = ", ".join(f"{s.id} ({s.coverage_label()})" for s in
                      (cls(cache_dir) for cls in SOURCES.values()))
    raise OutsideCoverage(f"no reference source for site {site.slug} "
                          f"({site.country or 'unknown country'}); sources known: {known}")
