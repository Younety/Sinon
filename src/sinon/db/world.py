"""Worldwide reservoir inventory from the Global Dam Watch database (GDW v1.0, Lehner et al.
2024), the successor of GRanD v1.3: 35 295 reservoirs with a polygon, a storage capacity
(hm³), the country, the river and the main use; names for about a third of them (GRanD,
national registers), the rest found on imagery (GOODD) without a name.

Why GDW and not GeoDAR v1.1 (evaluated 2026-12-03): GeoDAR's 21 515 reservoir polygons carry
no names (its dam attributes come from ICOLD's World Register of Dams, not released) and a
capacity for one in three; 7 280 of its 8 263 reservoirs above 1 km² fall inside a GDW
polygon, and of the 983 others only 16 have a capacity.

Licence: CC BY 4.0. The authors ask that the database is not redistributed whole in its
original format: SinoN downloads it from figshare on the user's machine (70 MB, once, kept in
cache/sites) and never commits it.

GDW polygons are mostly traced at one water level (SRTM water bodies of February 2000, or
JRC Global Surface Water): like OSM outlines, they are the base the JRC maximum extent grows
from on first use (see db/outlines.py).

Lehner, B. et al. (2024). The Global Dam Watch database of river barrier and reservoir
information for large-scale applications. Scientific Data 11, 1069.
https://doi.org/10.1038/s41597-024-03752-9 — data: https://doi.org/10.6084/m9.figshare.25988293
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from sinon.cache import polite_request
from sinon.db import Site, SiteDB
from sinon.db.countries import iso2

FIGSHARE_ARTICLE = "https://api.figshare.com/v2/articles/25988293"
ZIP_NAME = "GDW_v1_0_shp.zip"
LAYER = "GDW_v1_0_shp/GDW_reservoirs_v1_0.shp"
SOURCE = "gdw"
LICENCE = "CC BY 4.0"
URL = "https://doi.org/10.6084/m9.figshare.25988293"
ATTRIBUTION = "Global Dam Watch v1.0 (Lehner et al. 2024), CC BY 4.0"
USER_AGENT = "sinon-eo (github.com/Younety/sinon)"
COLUMNS = ["GDW_ID", "RES_NAME", "DAM_NAME", "LAKE_CTRL", "RIVER", "COUNTRY", "ADMIN_UNIT",
           "YEAR_DAM", "REM_YEAR", "DAM_HGT_M", "AREA_SKM", "CAP_MCM", "MAIN_USE",
           "POLY_SRC", "GRAND_ID", "HYLAK_ID"]
# A known site (OSM, MITECO...) is the same lake when the smaller of the two outlines
# lies this much inside the other.
SAME_LAKE_SHARE = 0.5
SIMPLIFY_DEG = 1e-4  # ~11 m
PRECISION_DEG = 1e-5  # ~1 m


def download(folder: Path, client: httpx.Client | None = None) -> Path:
    """The shapefile archive, fetched once from figshare (a copy already in `folder` is
    used as is)."""
    dest = folder / ZIP_NAME
    if dest.exists():
        return dest
    folder.mkdir(parents=True, exist_ok=True)
    own = client is None
    client = client or httpx.Client(timeout=600, follow_redirects=True,
                                    headers={"User-Agent": USER_AGENT})
    try:
        files = polite_request(client, "GET", FIGSHARE_ARTICLE).json()["files"]
        url = next(f["download_url"] for f in files if f["name"] == ZIP_NAME)
        part = dest.with_suffix(".part")
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            with part.open("wb") as f:
                for chunk in resp.iter_bytes():
                    f.write(chunk)
        part.replace(dest)
        return dest
    finally:
        if own:
            client.close()


def _sql_text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def read_gdw(path: Path, *, min_area_km2: float = 0.0, countries: list[str] | None = None,
             layer: str = LAYER) -> list[dict]:
    """Rows of the GDW reservoir layer (attributes + shapely geometry), filtered by surface
    and country (English names as in GDW, e.g. 'Spain'). `path`: the zip or a .shp."""
    import pyogrio
    import shapely

    source = f"/vsizip/{Path(path).as_posix()}/{layer}" if str(path).endswith(".zip") \
        else str(path)
    where = [f"AREA_SKM >= {float(min_area_km2)}"] if min_area_km2 > 0 else []
    if countries:
        where.append(f"COUNTRY IN ({', '.join(_sql_text(c) for c in countries)})")
    meta, _, geoms, values = pyogrio.raw.read(source, columns=COLUMNS,
                                              where=" AND ".join(where) or None)
    names = list(meta["fields"])
    rows = []
    for i, wkb in enumerate(geoms):
        row = {n: values[j][i] for j, n in enumerate(names)}
        row["geometry"] = shapely.from_wkb(wkb)
        rows.append(row)
    return rows


def _num(value) -> float | None:
    """GDW writes -99 for unknown numbers."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) or v < 0 else v


def _text(value) -> str | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    return str(value).strip() or None


def _light(geom):
    """GDW polygons follow every 30 m pixel edge: 400 MB in the database for 11 000 lakes.
    Simplified to ~10 m and rounded to ~1 m they weigh a tenth, which changes nothing here:
    the outline only seeds the JRC maximum extent and its 250 m margin."""
    import shapely

    geom = shapely.set_precision(geom.simplify(SIMPLIFY_DEG, preserve_topology=True),
                                 PRECISION_DEG)
    return geom if geom.is_valid else geom.buffer(0)


def to_site(row: dict) -> Site:
    from shapely.geometry import mapping

    gdw_id = int(row["GDW_ID"])
    res, dam = _text(row.get("RES_NAME")), _text(row.get("DAM_NAME"))
    country = iso2(_text(row.get("COUNTRY")))
    name = res or dam or f"Reservoir GDW {gdw_id}"
    attrs = {"gdw_id": gdw_id, "capacity": _num(row.get("CAP_MCM")), "capacity_unit": "hm3",
             "river": _text(row.get("RIVER")), "use": _text(row.get("MAIN_USE")),
             "dam_name": dam, "dam_height_m": _num(row.get("DAM_HGT_M")),
             "gdw_area_km2": _num(row.get("AREA_SKM")),  # as mapped, one level
             "gdw_polygon_source": _text(row.get("POLY_SRC"))}
    year, removed = _num(row.get("YEAR_DAM")), _num(row.get("REM_YEAR"))
    if year:
        attrs["start_year"] = int(year)
    attrs["status"] = "removed" if removed else "operating"
    for key, col in (("grand_id", "GRAND_ID"), ("hydrolakes_id", "HYLAK_ID")):
        v = _num(row.get(col))
        if v:
            attrs[key] = int(v)
    kind = "lake" if _text(row.get("LAKE_CTRL")) == "Yes" else "reservoir"  # regulated lake
    geom = _light(row["geometry"])
    return Site(name=name, kind=kind, geometry=mapping(geom), outline_source=SOURCE,
                country=country, region=_text(row.get("ADMIN_UNIT")),
                attributes={k: v for k, v in attrs.items() if v is not None},
                slug=None if res or dam else f"reservoir-gdw-{gdw_id}")


@dataclass
class WorldReport:
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    linked: list[tuple[str, str]] = field(default_factory=list)  # (GDW name, existing slug)
    outline_replaced: list[str] = field(default_factory=list)  # slugs
    skipped: list[str] = field(default_factory=list)


def _pairs(new: list[tuple[str, Site]], others: list[Site]) -> dict[str, tuple[Site, float]]:
    """GDW record → the known site it describes. Outlines are compared as imported (an
    outline grown to the JRC maximum extent can swallow the next reservoir upstream). The
    overlap is counted on the smaller of the two outlines, so a lake mapped only in part
    (OSM traced one arm) still matches; each site takes one record at most, best first."""
    from shapely import STRtree
    from shapely.geometry import shape

    if not others or not new:
        return {}
    bases = [shape(st.base_geometry or st.geometry) for st in others]
    tree = STRtree(bases)
    candidates = []
    for ref, site in new:
        geom = shape(site.geometry)
        for i in tree.query(geom, predicate="intersects"):
            inter = bases[i].intersection(geom).area
            share = inter / max(min(bases[i].area, geom.area), 1e-12)
            if share >= SAME_LAKE_SHARE:
                candidates.append((round(share, 1), inter, ref, i, bases[i].area / geom.area))
    out, used = {}, set()
    for _, _, ref, i, ratio in sorted(candidates, reverse=True):
        if ref not in out and i not in used:
            out[ref] = (others[i], ratio)
            used.add(i)
    return out


def import_world(db: SiteDB, rows: list[dict]) -> WorldReport:
    """Add GDW reservoirs as sites; idempotent by (gdw, GDW_ID). A reservoir already in the
    database from another source (an OSM lake, a MITECO reservoir) gets the GDW record as one
    more source and GDW's attributes where it had none, instead of a second site; its name
    stays. Its outline is replaced by GDW's only when far smaller (under half: OSM traced one
    arm of the lake) and not verified by hand."""
    from shapely.geometry import shape

    rep = WorldReport()
    known = {r["source_ref"]: r["site_id"] for r in db.con.execute(
        "SELECT source_ref, site_id FROM site_sources WHERE source=?", (SOURCE,))}
    # Sites that came from another source and only carry a GDW link: never renamed.
    borrowed = {r["site_id"] for r in db.con.execute(
        "SELECT DISTINCT site_id FROM site_sources WHERE source<>?", (SOURCE,))}
    sites = []
    for row in rows:
        try:
            site = to_site(row)
        except (ValueError, TypeError, KeyError) as exc:
            rep.skipped.append(f"{row.get('GDW_ID')}: {exc}")
            continue
        sites.append((str(site.attributes["gdw_id"]), site))
    others = [st for kind in ("reservoir", "lake") for st in db.search(kind=kind, limit=10**7)
              if not any(s["source"] == SOURCE for s in st.sources)]
    pairs = _pairs([(ref, st) for ref, st in sites if ref not in known], others)
    for ref, site in sites:
        if known.get(ref) in borrowed:
            current = db.get(known[ref])
            db.set_attributes(current.id, {k: v for k, v in site.attributes.items()
                                           if k not in current.attributes})
            rep.updated.append(ref)
            continue
        if ref in pairs:
            best, ratio = pairs[ref]
            db.add_source(best.id, source=SOURCE, source_ref=ref, licence=LICENCE, url=URL)
            db.set_attributes(best.id, {k: v for k, v in site.attributes.items()
                                        if k not in best.attributes})
            if ratio < 0.5 and not best.verified and shape(site.geometry).is_valid:
                db.set_outline(best.id, site.geometry, SOURCE, base=True)
                rep.outline_replaced.append(best.slug)
            rep.linked.append((site.name, best.slug))
            known[ref] = best.id
            continue
        try:
            site_id = db.upsert_site(site, source=SOURCE, source_ref=ref, licence=LICENCE,
                                     url=URL)
        except ValueError as exc:  # empty or non-polygon outline
            rep.skipped.append(f"{ref}: {exc}")
            continue
        (rep.updated if ref in known else rep.added).append(ref)
        known[ref] = site_id
    return rep
