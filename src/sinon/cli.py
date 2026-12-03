import json
import math
from datetime import datetime
from pathlib import Path

import httpx
import typer

from sinon.data.backends import BACKENDS, CANONICAL_COLLECTIONS, choose_backend, get_backend
from sinon.data.overpass import KIND_FILTERS, BBox, discover

app = typer.Typer(help="SinoN — macro indicators from open Earth-observation data.")
sites_app = typer.Typer(help="Manage sites of interest.")
app.add_typer(sites_app, name="sites")

PLACE_HELP = "Name of a place, e.g. 'Lac de Serre-Ponçon' (OpenStreetMap / Nominatim)"


@sites_app.command("discover")
def sites_discover(
    bbox: tuple[float, float, float, float] = typer.Option(
        ..., help="west south east north, in degrees"
    ),
    kind: str = typer.Option("oil_tank", help=f"One of: {', '.join(sorted(KIND_FILTERS))}"),
    as_json: bool = typer.Option(False, "--json", help="Print GeoJSON instead of a table"),
) -> None:
    """List candidate sites from OpenStreetMap in a bounding box."""
    candidates = discover(kind, BBox(*bbox))
    if as_json:
        features = [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [c.lon, c.lat]},
                "properties": {"name": c.name, "source": "osm", "source_ref": c.source_ref,
                               "licence": "ODbL-1.0", "verified": False, **c.tags},
            }
            for c in candidates
        ]
        typer.echo(json.dumps({"type": "FeatureCollection", "features": features}, indent=2))
        return
    typer.echo(f"{len(candidates)} candidate(s) — © OpenStreetMap contributors (ODbL)")
    for c in candidates:
        typer.echo(f"{c.source_ref:<22} {c.lat:9.5f} {c.lon:10.5f}  {c.name}")


@sites_app.command("kinds")
def sites_kinds() -> None:
    """List the kinds of sites, what can be measured on each and their attributes."""
    from sinon.db.kinds import COMMON_ATTRIBUTES, KINDS

    for k in KINDS.values():
        extra = f"  attributes: {', '.join(k.attributes)}" if k.attributes else ""
        typer.echo(f"{k.name:<18} {k.description}")
        typer.echo(f"{'':<18} metrics: {', '.join(k.metrics) or '-'}; "
                   f"tags: {', '.join(k.tags) or '-'}{extra}")
    typer.echo(f"\nAttributes any site can carry: {', '.join(COMMON_ATTRIBUTES)}")


@sites_app.command("list")
def sites_list(
    text: str = typer.Argument(None, help="Part of the name, accents and case ignored"),
    kind: str = typer.Option(None, help="See `sinon sites kinds`"),
    country: str = typer.Option(None, help="ISO code, e.g. ES"),
    tag: str = typer.Option(None, help="Scenario tag, e.g. water, energy"),
    bbox: tuple[float, float, float, float] = typer.Option(
        None, help="Only sites in this box: west south east north"),
    limit: int = typer.Option(50),
) -> None:
    """Sites stored in the database."""
    from sinon.db import SiteDB

    with SiteDB() as db:
        sites = db.search(text=text, kind=kind, country=country, tag=tag, bbox=bbox,
                          limit=limit)
        if not sites:
            total = sum(db.count().values())
            typer.echo("No site found." + ("" if total else
                       " The database is empty: try `sinon sites import reservoirs-es`."))
            return
        for st in sites:
            cap = st.attributes.get("capacity")
            cap_txt = f"{cap:g} {st.attributes.get('capacity_unit', '')}" if cap else ""
            typer.echo(f"{st.slug:<32} {st.kind:<14} {st.country or '':<3} "
                       f"{st.area_km2:9.2f} km²  {cap_txt:<12} {st.name}")
        if len(sites) == limit:
            typer.echo(f"(first {limit}; --limit to see more)")


@sites_app.command("show")
def sites_show(key: str = typer.Argument(..., help="Slug, id or source:ref")) -> None:
    """Everything known about one site: attributes, sources, stored observations."""
    from sinon.db import SiteDB

    st = _site(key)
    typer.echo(f"{st.name}  [{st.slug}, id {st.id}]")
    typer.echo(f"  kind {st.kind}, country {st.country or '-'}, "
               f"{'verified' if st.verified else 'not verified'}")
    typer.echo(f"  outline: {st.outline_source}, {st.area_km2:.2f} km²")
    for k, v in st.attributes.items():
        if v not in (None, ""):
            typer.echo(f"  {k}: {v}")
    typer.echo(f"  tags: {', '.join(st.tags) or '-'}")
    for src in st.sources:
        typer.echo(f"  source {src['source']}: {src['source_ref']}"
                   f"{' (' + src['licence'] + ')' if src['licence'] else ''}")
    with SiteDB() as db:
        for row in db.observation_counts(st.id):
            typer.echo(f"  observations {row['metric']} ({row['source']} "
                       f"{row['algorithm_version']}): {row['n']} from {row['first']} "
                       f"to {row['last']}")


@sites_app.command("add")
def sites_add(
    name: str = typer.Option(...),
    kind: str = typer.Option(..., help="See `sinon sites kinds`"),
    bbox: tuple[float, float, float, float] = typer.Option(
        None, help="west south east north, in degrees"),
    aoi_file: Path = typer.Option(None, "--aoi", help="GeoJSON polygon of the site"),
    place: str = typer.Option(None, help=PLACE_HELP),
    place_index: int = typer.Option(0, help="Which match to use when a name is ambiguous"),
    country: str = typer.Option(None, help="ISO code, e.g. FR"),
    attr: list[str] = typer.Option([], help="key=value, repeat for several (capacity=120)"),
    tag: list[str] = typer.Option([], help="Scenario tag; repeat for several"),
) -> None:
    """Add a site by hand (checked by you, so marked verified)."""
    from sinon.db import Site, SiteDB, slugify

    aoi = _resolve_aoi(bbox, aoi_file, place, place_index)
    attributes = {}
    for item in attr:
        k, _, v = item.partition("=")
        try:
            attributes[k.strip()] = float(v) if v.strip().replace(".", "", 1).isdigit() else v
        except ValueError:
            attributes[k.strip()] = v
    outline = "user" if aoi_file else ("osm" if place else "bbox")
    with SiteDB() as db:
        site_id = db.upsert_site(
            Site(name=name, kind=kind, geometry=aoi.geometry, outline_source=outline,
                 country=country.upper() if country else None, attributes=attributes,
                 tags=tag, verified=True),
            source="user", source_ref=slugify(f"{name}-{country or ''}"))
        st = db.get(site_id)
    typer.echo(f"Saved: {st.slug} ({st.kind}, {st.area_km2:.2f} km²)")


@sites_app.command("import")
def sites_import(
    what: str = typer.Argument(
        ..., help="'reservoirs-es', 'reservoirs-world', or a GeoJSON file"),
    kind: str = typer.Option(None, help="Kind for GeoJSON features without one"),
    refresh: bool = typer.Option(False, help="Ignore cached downloads"),
    min_area: float = typer.Option(
        1.0, help="reservoirs-world: smallest surface kept (km², as mapped in GDW)"),
    country: list[str] = typer.Option(
        [], help="reservoirs-world: only these countries, English names as in GDW "
                 "('Spain', 'United States'; repeat)"),
) -> None:
    """Fill the database: Spanish reservoirs (MITECO names and capacities, OpenStreetMap
    outlines), reservoirs worldwide (Global Dam Watch, successor of GRanD), or any GeoJSON
    file (an export, outlines drawn on geojson.io...)."""
    from sinon.db import SiteDB

    if what == "reservoirs-world":
        from sinon.db import world

        typer.echo("Global Dam Watch v1.0: one download from figshare (70 MB, kept in "
                   "cache/sites)...")
        if refresh:
            (Path("cache") / "sites" / world.ZIP_NAME).unlink(missing_ok=True)
        rows = world.read_gdw(world.download(Path("cache") / "sites"),
                              min_area_km2=min_area, countries=country or None)
        typer.echo(f"{len(rows)} reservoir(s) of at least {min_area:g} km²; saving...")
        with SiteDB() as db:
            rep = world.import_world(db, rows)
        typer.echo(f"{len(rep.added)} added, {len(rep.updated)} updated, {len(rep.linked)} "
                   f"already known from another source (GDW record linked to them; "
                   f"{len(rep.outline_replaced)} outline(s) far too small replaced by GDW's), "
                   f"{len(rep.skipped)} skipped.")
        if rep.outline_replaced:
            typer.echo("Outlines replaced: " + ", ".join(rep.outline_replaced[:20])
                       + (" ..." if len(rep.outline_replaced) > 20 else ""))
        typer.echo(world.ATTRIBUTION + ".")
        return

    if what == "reservoirs-es":
        from sinon.db.importers import fetch_spain_reservoirs, import_spain_reservoirs
        from sinon.reference.miteco import update

        csv_path = update(Path("cache"), refresh=refresh)
        typer.echo("OpenStreetMap: one request for every named reservoir in Spain "
                   "(cached 30 days; can take a minute)...")
        payload = fetch_spain_reservoirs(refresh=refresh)
        with SiteDB() as db:
            rep = import_spain_reservoirs(db, csv_path, payload)
        typer.echo(f"{len(rep.added_or_updated)} reservoir(s) added or updated; "
                   f"{len(rep.unmatched)} MITECO name(s) not found in OpenStreetMap"
                   + (": " + ", ".join(rep.unmatched[:15]) + (" ..." if len(rep.unmatched) > 15
                                                               else "")
                      if rep.unmatched else ""))
        typer.echo("© OpenStreetMap contributors (ODbL); MITECO Boletín Hidrológico.")
        return
    path = Path(what)
    if not path.exists():
        raise typer.BadParameter(
            f"{what!r}: neither 'reservoirs-es', 'reservoirs-world' nor an existing file")
    with SiteDB() as db:
        n = db.import_geojson(path, default_kind=kind)
    typer.echo(f"{n} site(s) imported from {path}")


@sites_app.command("export")
def sites_export(
    out: Path = typer.Argument(..., help="GeoJSON file to write"),
    kind: str = typer.Option(None),
    country: str = typer.Option(None),
    simplify: float = typer.Option(
        0.0, help="Simplify outlines to this tolerance in metres (smaller file; 0 = as stored)"),
) -> None:
    """Write sites (outline, attributes, sources) to a GeoJSON file."""
    from sinon.db import SiteDB

    with SiteDB() as db:
        n = db.export_geojson(out, kind=kind, country=country, simplify_m=simplify)
    typer.echo(f"{n} site(s) written to {out}. Sites from OpenStreetMap: ODbL, "
               "© OpenStreetMap contributors.")


@sites_app.command("verify")
def sites_verify(key: str = typer.Argument(...),
                 undo: bool = typer.Option(False, help="Mark as not verified")) -> None:
    """Mark a site as checked by hand: later imports no longer change its outline."""
    from sinon.db import SiteDB

    st = _site(key)
    with SiteDB() as db:
        db.set_verified(st.id, not undo)
    typer.echo(f"{st.slug}: {'not verified' if undo else 'verified'}")


@sites_app.command("outline")
def sites_outline(
    key: str = typer.Argument(None, help="Slug, id or source:ref (or --all)"),
    aoi_file: Path = typer.Option(None, "--aoi", help="New outline (GeoJSON polygon)"),
    buffer: float = typer.Option(0.0, help="Grow the current outline by this many metres"),
    jrc: bool = typer.Option(False, "--jrc", help="Water bodies: extend the outline to every "
                             "level seen since 1984 (JRC Global Surface Water) plus --margin"),
    margin: float = typer.Option(250.0, help="With --jrc: metres added around the maximum"),
    all_osm: bool = typer.Option(False, "--all", help="With --jrc: every reservoir and lake "
                                 "whose outline still comes from OpenStreetMap alone"),
) -> None:
    """Replace a site's outline: a GeoJSON polygon, a margin, or its maximum water extent."""
    from sinon.aoi import AOI
    from sinon.db import SiteDB

    if all_osm:
        if not jrc:
            raise typer.BadParameter("--all goes with --jrc")
        with SiteDB() as db:
            todo = [st for kind in ("reservoir", "lake")
                    for st in db.search(kind=kind, limit=10**6)
                    if st.outline_source in IMPORTED_OUTLINES]
        typer.echo(f"{len(todo)} site(s) to extend; one small read per site...")
        for i, st in enumerate(todo, 1):
            try:
                _jrc_outline(st, margin, quiet=True)
            except (LookupError, ValueError, OSError) as exc:
                typer.echo(f"  {st.slug}: skipped ({exc})", err=True)
            if i % 20 == 0 or i == len(todo):
                typer.echo(f"  {i}/{len(todo)}")
        return
    if key is None:
        raise typer.BadParameter("give a site, or --jrc --all")
    st = _site(key)
    if jrc:
        _jrc_outline(st, margin)
        return
    if aoi_file:
        geom, src, base = AOI.from_geojson(aoi_file).geometry, "user", True
    elif buffer > 0:
        geom, src = st.to_aoi().buffered(buffer).geometry, f"{st.outline_source}+{buffer:g}m"
        base = False
    else:
        raise typer.BadParameter("give --aoi, --buffer or --jrc")
    with SiteDB() as db:
        db.set_outline(st.id, geom, src, base=base)
        st = db.get(st.id)
    typer.echo(f"{st.slug}: outline {st.outline_source}, {st.area_km2:.2f} km²")


WATER_KINDS = ("reservoir", "lake")
# Outlines as imported, traced at one water level: grown to the JRC maximum extent first.
IMPORTED_OUTLINES = ("osm", "gdw")


def _base_label(st) -> str:
    """Where the site's base outline came from: 'osm', 'gdw'... also read back from an
    extended outline's label ('jrc_gsw_max_extent+gdw+250m')."""
    if st.outline_source in IMPORTED_OUTLINES:
        return st.outline_source
    parts = st.outline_source.split("+")
    return parts[1] if len(parts) > 1 and parts[1] in IMPORTED_OUTLINES else "osm"


def _jrc_outline(st, margin: float = 250.0, quiet: bool = False):
    """Extend a water body's outline to its maximum extent (JRC) and save it."""
    from sinon.db import SiteDB
    from sinon.db.outlines import lake_outline

    # From the outline as imported, not the current one: running this twice must give the
    # same outline, not one grown by the margin each time.
    res = lake_outline(st.base_aoi(), margin_m=margin, base_label=_base_label(st))
    with SiteDB() as db:
        db.set_outline(st.id, res.geometry, res.source, max_extent=res.jrc_geometry)
        db.set_attributes(st.id, {"max_water_extent_km2_1984_2020": round(res.jrc_area_km2, 2)})
        st = db.get(st.id)
    if not quiet:
        typer.echo(f"{st.slug}: outline ({_base_label(st)}) extended to the maximum "
                   f"water extent "
                   f"1984-2020 ({res.jrc_area_km2:.1f} km², JRC Global Surface Water) "
                   f"+ {margin:g} m = {st.area_km2:.1f} km²")
    return st


def _auto_jrc(st):
    """A water body still outlined by OSM alone gets its maximum extent first (once)."""
    if st.kind not in WATER_KINDS or st.outline_source not in IMPORTED_OUTLINES:
        return st
    try:
        return _jrc_outline(st)
    except (LookupError, ValueError, OSError) as exc:
        typer.echo(f"Maximum water extent unavailable ({exc}); keeping the OSM outline.",
                   err=True)
        return st


def _max_extent(db_site):
    """(geometry as AOI or None, area km² or None) of a site's JRC maximum extent."""
    if db_site is None:
        return None, None
    return db_site.max_extent_aoi(), db_site.attributes.get("max_water_extent_km2_1984_2020")


def _check_edge(points, mask: str, db_site) -> None:
    """Warn when the water reaches the outline. A record level (see
    series.record_levels) grows a stored site's outline so the next run measures the whole
    lake; other passes touching the edge (terrain shadows, wet fields) are only marked
    doubtful, and the outline is left alone."""
    from sinon.analysis.series import record_levels

    _, extent_km2 = _max_extent(db_site)
    hits, doubtful = record_levels(points, mask, extent_km2)
    for p in doubtful:
        p.doubtful[mask] = True
    if doubtful:
        typer.echo(f"Doubtful: on {len(doubtful)} pass(es) the {mask} reaches the outline's "
                   f"edge while the lake is not near its maximum extent "
                   f"({', '.join(str(p.day) for p in doubtful[:8])}"
                   f"{' ...' if len(doubtful) > 8 else ''}): probably shadows or wet ground, "
                   "not lake; marked doubtful, outline unchanged.", err=True)
    if not hits:
        return
    worst = max(hits, key=lambda p: p.edge_contact[mask])
    typer.echo(f"Warning: on {len(hits)} pass(es) the {mask} reaches the outline's edge "
               f"(up to {worst.edge_contact[mask]:.0%} of it, {worst.day}): the lake is larger "
               "than its outline there, so those areas are underestimated.", err=True)
    if db_site is not None:
        from sinon.db import SiteDB

        with SiteDB() as db:
            grown = db_site.to_aoi().buffered(500)
            db.set_outline(db_site.id, grown.geometry, f"{db_site.outline_source}+500m")
        typer.echo(f"  Outline of {db_site.slug} grown by 500 m and saved: run the command "
                   "again to measure those dates in full.", err=True)
    else:
        typer.echo("  Retry with --buffer 500 or a wider --aoi.", err=True)


db_app = typer.Typer(help="Site database file.")
app.add_typer(db_app, name="db")


@db_app.command("path")
def db_path() -> None:
    """Where the database file is (SINON_DB_PATH to move it), and what it holds."""
    from sinon.db import SiteDB

    with SiteDB() as db:
        counts = db.count()
        typer.echo(str(db.path))
    typer.echo(", ".join(f"{k}: {n}" for k, n in counts.items()) or "empty")


def _site(key: str):
    from sinon.db import SiteDB

    with SiteDB() as db:
        site = db.get(key)
        if site is None:
            hits = db.search(text=key, limit=5)
            hint = ("; did you mean: " + ", ".join(h.slug for h in hits)) if hits else ""
            raise typer.BadParameter(f"no site {key!r} in the database{hint}")
        return site


def _known_site(key: str):
    """Site recorded under `key` ('source:ref'), or None; never an error."""
    from sinon.db import SiteDB

    with SiteDB() as db:
        return db.get(key)


def _store_series(site, points, mask: str, method: dict) -> int:
    """Save a series' values in the database: observed and gap-filled area of each pass."""
    from sinon import __version__
    from sinon.db import Observation, SiteDB

    rows = []
    for p in points:
        common = {"site_id": site.id, "observed_on": p.day, "unit": "km2", "source": "sinon",
                  "algorithm_version": __version__, "scene_ids": p.scene_id,
                  "valid_fraction": p.valid_fraction,
                  "quality": "outlier" if p.outlier.get(mask)
                  else "doubtful" if p.doubtful.get(mask) else "ok"}
        rows.append(Observation(metric=f"{mask}_area",
                                value=p.filled_km2.get(mask, p.areas_km2[mask]),
                                method={**method, "mask": mask, "gaps": "filled"}, **common))
        rows.append(Observation(metric=f"{mask}_area_observed", value=p.areas_km2[mask],
                                method={**method, "mask": mask, "gaps": "none"}, **common))
    with SiteDB() as db:
        return db.add_observations(rows) // 2


def _resolve_aoi(bbox, aoi_file, place, place_index, site=None):
    """Exactly one of --bbox, --aoi, --place or --site defines the area of interest."""
    from sinon.aoi import AOI

    given = [x is not None for x in (bbox, aoi_file, place, site)]
    if sum(given) != 1:
        raise typer.BadParameter("give exactly one of --bbox, --aoi, --place or --site")
    if site is not None:
        s = _auto_jrc(_site(site))
        typer.echo(f"Site: {s.name} ({s.kind}, outline from {s.outline_source}, "
                   f"{s.area_km2:.1f} km²)")
        return s.to_aoi()
    if bbox is not None:
        return AOI.from_bbox(BBox(*bbox))
    if aoi_file is not None:
        return AOI.from_geojson(aoi_file)
    from sinon.geocode import geocode

    places = geocode(place)
    if not places:
        raise typer.BadParameter(f"no place found for {place!r}; try `sinon place {place!r}`")
    if place_index >= len(places):
        raise typer.BadParameter(f"only {len(places)} result(s); see `sinon place {place!r}`")
    chosen = places[place_index]
    outline = "outline" if chosen.geometry and chosen.geometry.get("type") != "Point" else "box"
    typer.echo(f"Place: {chosen.name} ({chosen.category}, {outline} from OpenStreetMap)")
    if len(places) > 1 and place_index == 0:
        typer.echo(f"  {len(places) - 1} other match(es): `sinon place {place!r}` to list them, "
                   f"then --place-index N", err=True)
    return chosen.to_aoi()




scenes_app = typer.Typer(help="Search satellite scenes in open catalogues.")
app.add_typer(scenes_app, name="scenes")


@scenes_app.command("search")
def scenes_search(
    collection: str = typer.Option(..., help=f"One of: {', '.join(CANONICAL_COLLECTIONS)}"),
    bbox: tuple[float, float, float, float] = typer.Option(
        ..., help="west south east north, in degrees"
    ),
    start: datetime = typer.Option(..., formats=["%Y-%m-%d"], help="YYYY-MM-DD"),
    end: datetime = typer.Option(..., formats=["%Y-%m-%d"], help="YYYY-MM-DD"),
    backend: str = typer.Option(None, help=f"Force a backend: {', '.join(sorted(BACKENDS))}"),
    max_cloud: float = typer.Option(None, help="Max cloud cover in % (optical only)"),
    limit: int = typer.Option(20),
    allow_account: bool = typer.Option(False, help="Allow backends that need an account"),
) -> None:
    """List scenes over an area, from the first free backend that serves the collection."""
    be = get_backend(backend) if backend else choose_backend(collection, allow_account=allow_account)
    scenes = be.search(collection, BBox(*bbox), start.date(), end.date(),
                       max_cloud_cover=max_cloud, limit=limit)
    typer.echo(f"{len(scenes)} scene(s) from {be.name}")
    for s in scenes:
        cloud = "" if s.cloud_cover is None else f"{s.cloud_cover:5.1f}% cloud"
        typer.echo(f"{s.acquired_at:%Y-%m-%d %H:%M}  {s.id:<45} {cloud}")


@app.command()
def fetch(
    start: datetime = typer.Option(..., formats=["%Y-%m-%d"], help="YYYY-MM-DD"),
    end: datetime = typer.Option(..., formats=["%Y-%m-%d"], help="YYYY-MM-DD"),
    bbox: tuple[float, float, float, float] = typer.Option(
        None, help="west south east north, in degrees (or use --aoi)"
    ),
    aoi_file: Path = typer.Option(
        None, "--aoi", help="GeoJSON polygon of the area of interest (draw it on geojson.io)"
    ),
    place: str = typer.Option(None, help=PLACE_HELP),
    place_index: int = typer.Option(0, help="Which match to use when a name is ambiguous"),
    site: str = typer.Option(None, help="Site from the database (slug or id), see `sinon sites list`"),
    mask: list[str] = typer.Option(
        [], help="Mask(s) to compute; see `sinon masks`. Repeat for several."
    ),
    collection: str = typer.Option("sentinel-2-l2a", help="Only sentinel-2-l2a has a preview yet"),
    max_cloud: float = typer.Option(20.0, help="Max cloud cover of the whole tile, in %"),
    backend: str = typer.Option(None, help=f"Force a backend: {', '.join(sorted(BACKENDS))}"),
    sites: str = typer.Option("oil_tank", help="OSM site kind to show on the map, or 'none'"),
    cache_dir: Path = typer.Option(Path("cache"), help="Local cache (searches, OSM, clips)"),
    out_dir: Path = typer.Option(Path("outputs"), help="Where previews, maps and stats go"),
    open_map: bool = typer.Option(True, "--open/--no-open", help="Open the map in a browser"),
    refresh: bool = typer.Option(False, help="Ignore the local cache and query servers again"),
) -> None:
    """Clip the best scene over an area, compute masks and build an interactive map.

    Searches, OSM lookups and clips are cached in cache/: running the same command twice
    sends no new request to any server.
    """
    from sinon.data.fetch import coverage, fetch_clip, fetch_masks, pick_scene
    from sinon.report.maps import Overlay, make_map

    aoi = _resolve_aoi(bbox, aoi_file, place, place_index, site)
    area = aoi.bbox

    be = (get_backend(backend, refresh=refresh) if backend
          else choose_backend(collection, refresh=refresh))
    scenes = be.search(collection, area, start.date(), end.date(), max_cloud_cover=max_cloud)
    typer.echo(f"{len(scenes)} scene(s) from {be.name}")
    scene = pick_scene(scenes, aoi)
    cloud = "?" if scene.cloud_cover is None else f"{scene.cloud_cover:.1f}%"
    cov = coverage(scene, aoi)
    typer.echo(f"Using {scene.id} ({scene.acquired_at:%Y-%m-%d}, {cloud} cloud, "
               f"{cov:.0%} of the area covered)")
    if cov < 0.99:
        typer.echo("No scene covers the whole area in this period: part of the map stays empty. "
                   "Widen the dates or raise --max-cloud.", err=True)

    clips_dir = cache_dir / "clips"
    clip = fetch_clip(scene, be, aoi, clips_dir, refresh=refresh)
    date_label = f"{scene.acquired_at:%Y-%m-%d}"
    overlays = [Overlay(clip.png_path, f"Sentinel-2 {date_label}", clip.bounds)]
    legend = [f"Sentinel-2 L2A, {date_label}, {cloud} cloud (tile)"]

    stats = {"scene": scene.id, "date": date_label, "aoi": aoi.name, "masks": {}}
    if mask:
        results = fetch_masks(scene, be, aoi, mask, clips_dir, refresh=refresh)
        for r in results:
            overlays.append(Overlay(r.png_path, f"Mask: {r.name}", r.bounds))
            legend.append(f"{r.name}: {r.area_km2:.2f} km² (cloud-free {r.valid_fraction:.0%})")
            stats["masks"][r.name] = {"area_km2": round(r.area_km2, 4),
                                      "valid_fraction": round(r.valid_fraction, 4)}
            typer.echo(f"Mask {r.name:<11} {r.area_km2:9.2f} km²  "
                       f"(cloud-free part of the area: {r.valid_fraction:.0%})")

    candidates = []
    if sites != "none":
        try:
            found = discover(sites, area, refresh=refresh)
        except httpx.HTTPError as exc:  # the map is still useful without OSM sites
            typer.echo(f"OSM lookup failed ({exc}); map built without sites", err=True)
            found = []
        # Overpass returns objects that merely touch the box; keep those whose centre is inside.
        candidates = [c for c in found if aoi.contains(c.lon, c.lat)]
        typer.echo(f"{len(candidates)} OSM site(s) inside the area "
                   f"({len(found) - len(candidates)} outside discarded)")

    out_dir.mkdir(parents=True, exist_ok=True)
    stem = clip.png_path.stem
    preview = out_dir / f"{stem}.png"
    preview.write_bytes(clip.png_path.read_bytes())
    (out_dir / f"{stem}.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    html = make_map(aoi, out_dir / f"{stem}.html", overlays=overlays, sites=candidates,
                    legend=legend, title=f"SinoN — {aoi.name}")
    typer.echo(f"Preview : {preview}\nStats   : {out_dir / (stem + '.json')}\nMap     : {html}")
    if open_map:
        import webbrowser

        webbrowser.open(html.resolve().as_uri())


@app.command("masks")
def list_masks(use_case: str = typer.Option(None, help="Only masks tagged for this scenario")) -> None:
    """List available masks, their method and the scenarios they suit."""
    from sinon.analysis.indices import MASKS, masks_for

    names = masks_for(use_case) if use_case else list(MASKS)
    for name in names:
        m = MASKS[name]
        typer.echo(f"{m.name:<18} {m.description}")
        typer.echo(f"{'':<18} scenarios: {', '.join(m.use_cases)} — ref. {m.reference}")


def _period_scene(be, collection, aoi, start, end, max_cloud):
    from sinon.data.fetch import coverage, pick_scene

    scenes = be.search(collection, aoi.bbox, start, end, max_cloud_cover=max_cloud)
    scene = pick_scene(scenes, aoi)
    cov = coverage(scene, aoi)
    cloud = "?" if scene.cloud_cover is None else f"{scene.cloud_cover:.1f}%"
    typer.echo(f"  {start} → {end}: {len(scenes)} scene(s), using {scene.id} "
               f"({scene.acquired_at:%Y-%m-%d}, {cloud} cloud, {cov:.0%} covered)")
    return scene


@app.command()
def compare(
    a_start: datetime = typer.Option(..., formats=["%Y-%m-%d"], help="Period A start"),
    a_end: datetime = typer.Option(..., formats=["%Y-%m-%d"], help="Period A end"),
    b_start: datetime = typer.Option(..., formats=["%Y-%m-%d"], help="Period B start"),
    b_end: datetime = typer.Option(..., formats=["%Y-%m-%d"], help="Period B end"),
    bbox: tuple[float, float, float, float] = typer.Option(
        None, help="west south east north, in degrees (or use --aoi)"
    ),
    aoi_file: Path = typer.Option(None, "--aoi", help="GeoJSON polygon of the area"),
    place: str = typer.Option(None, help=PLACE_HELP),
    place_index: int = typer.Option(0, help="Which match to use when a name is ambiguous"),
    site: str = typer.Option(None, help="Site from the database (slug or id), see `sinon sites list`"),
    mask: list[str] = typer.Option(
        ["water"], help="Mask(s) to compare; see `sinon masks`. Repeat for several."
    ),
    max_cloud: float = typer.Option(20.0, help="Max cloud cover of the whole tile, in %"),
    backend: str = typer.Option(None, help=f"Force a backend: {', '.join(sorted(BACKENDS))}"),
    cache_dir: Path = typer.Option(Path("cache"), help="Local cache"),
    out_dir: Path = typer.Option(Path("outputs"), help="Where the comparison goes"),
    open_map: bool = typer.Option(True, "--open/--no-open", help="Open the map in a browser"),
    refresh: bool = typer.Option(False, help="Ignore the local cache"),
) -> None:
    """Compare two periods on one HTML file: synchronised maps side by side, plus a change
    layer (green = appeared in B, red = disappeared) and areas in km²."""
    from sinon.analysis.compare import compare_masks
    from sinon.data.backends import SENTINEL_2_L2A
    from sinon.data.fetch import Grid, _inside, fetch_clip, fetch_masks
    from sinon.report.maps import Overlay, make_compare_map

    aoi = _resolve_aoi(bbox, aoi_file, place, place_index, site)
    be = (get_backend(backend, refresh=refresh) if backend
          else choose_backend(SENTINEL_2_L2A, refresh=refresh))
    clips_dir = cache_dir / "clips"

    typer.echo(f"Searching {be.name}:")
    sides = {}
    for key, start, end in (("A", a_start, a_end), ("B", b_start, b_end)):
        scene = _period_scene(be, SENTINEL_2_L2A, aoi, start.date(), end.date(), max_cloud)
        clip = fetch_clip(scene, be, aoi, clips_dir, refresh=refresh)
        results = fetch_masks(scene, be, aoi, mask, clips_dir, refresh=refresh)
        sides[key] = (scene, clip, results)

    grid = Grid.snapped(aoi.bbox)  # the grid fetch_masks used
    inside_count = int(_inside(aoi, grid).sum())
    (sa, ca, ra), (sb, cb, rb) = sides["A"], sides["B"]
    da, db = f"{sa.acquired_at:%Y-%m-%d}", f"{sb.acquired_at:%Y-%m-%d}"
    stem = f"compare_{ca.png_path.stem}_{sb.id}"

    left = [Overlay(ca.png_path, f"Sentinel-2 {da}", ca.bounds)]
    right = [Overlay(cb.png_path, f"Sentinel-2 {db}", cb.bounds)]
    shared, legend, stats = [], [], {"aoi": aoi.name, "date_a": da, "date_b": db, "masks": {}}
    for res_a, res_b in zip(ra, rb, strict=True):
        left.append(Overlay(res_a.png_path, f"Mask {res_a.name} ({da})", res_a.bounds, show=False))
        right.append(Overlay(res_b.png_path, f"Mask {res_b.name} ({db})", res_b.bounds,
                             show=False))
        ch = compare_masks(res_a, res_b, grid.pixel_area_km2, inside_count,
                           clips_dir / f"{stem}_{res_a.name}_change.png")
        shared.append(Overlay(ch.png_path, f"Change: {ch.name}", res_a.bounds))
        pct = "" if ch.net_percent is None else f" ({ch.net_percent:+.1f} %)"
        line = (f"{ch.name}: {ch.area_a_km2:.2f} → {ch.area_b_km2:.2f} km², net "
                f"{ch.net_km2:+.2f} km²{pct}; comparable area {ch.comparable_fraction:.0%}")
        legend.append(line)
        typer.echo(line)
        stats["masks"][ch.name] = {
            "area_a_km2": round(ch.area_a_km2, 4), "area_b_km2": round(ch.area_b_km2, 4),
            "gained_km2": round(ch.gained_km2, 4), "lost_km2": round(ch.lost_km2, 4),
            "comparable_fraction": round(ch.comparable_fraction, 4),
        }
    legend.append('<span style="color:#2ecc40">■</span> appeared in B &nbsp; '
                  '<span style="color:#e63946">■</span> disappeared')

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{stem}.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    html = make_compare_map(aoi, out_dir / f"{stem}.html", left=left, right=right,
                            shared=shared, left_title=f"A — {da}", right_title=f"B — {db}",
                            legend=legend, title=f"SinoN — {aoi.name}")
    typer.echo(f"Stats : {out_dir / (stem + '.json')}\nMap   : {html}")
    if open_map:
        import webbrowser

        webbrowser.open(html.resolve().as_uri())


@app.command("place")
def place_search(
    name: str = typer.Argument(..., help="Place name, e.g. 'Lac de Serre-Ponçon'"),
    save: Path = typer.Option(None, help="Save the chosen match as a GeoJSON AOI file"),
    index: int = typer.Option(0, help="Match to save with --save"),
) -> None:
    """Look a place up by name (OpenStreetMap) and list the matches."""
    from sinon.geocode import geocode

    places = geocode(name)
    if not places:
        typer.echo("No match. Try a more precise or a local-language name.")
        raise typer.Exit(1)
    for i, p in enumerate(places):
        shape = p.geometry.get("type") if p.geometry else "box"
        typer.echo(f"[{i}] {p.name}\n    {p.category}, {shape}, {p.osm_ref}")
    typer.echo("Data © OpenStreetMap contributors (ODbL), via Nominatim")
    if save:
        aoi = places[index].to_aoi()
        feature = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"name": aoi.name, "source": places[index].osm_ref,
                                               "licence": "ODbL-1.0"},
             "geometry": aoi.geometry}]}
        save.parent.mkdir(parents=True, exist_ok=True)
        save.write_text(json.dumps(feature), encoding="utf-8")
        typer.echo(f"Saved [{index}] to {save} (use it with --aoi)")


@app.command()
def series(
    start: datetime = typer.Option(..., formats=["%Y-%m-%d"], help="YYYY-MM-DD"),
    end: datetime = typer.Option(..., formats=["%Y-%m-%d"], help="YYYY-MM-DD"),
    bbox: tuple[float, float, float, float] = typer.Option(
        None, help="west south east north, in degrees"
    ),
    aoi_file: Path = typer.Option(None, "--aoi", help="GeoJSON polygon of the area"),
    place: str = typer.Option(None, help=PLACE_HELP),
    place_index: int = typer.Option(0, help="Which match to use when a name is ambiguous"),
    site: str = typer.Option(None, help="Site from the database (slug or id), see `sinon sites list`"),
    mask: list[str] = typer.Option(
        ["water"], help="Mask(s) to measure; see `sinon masks`. Repeat for several."
    ),
    max_cloud: float = typer.Option(
        60.0, help="Max cloud cover of the whole tile (%); the AOI itself is checked separately"
    ),
    min_clear: float = typer.Option(
        0.7, help="Min share of the AOI that must be visible (no cloud, snow or ice) to keep a pass; "
        "the hidden rest is estimated from the series"
    ),
    resolution: float = typer.Option(
        0.0, help="Pixel size in metres (10, 20, 40...); 0 = automatic from the area size"
    ),
    max_scenes: int = typer.Option(
        1000, help="Max scenes requested from the catalogue per calendar year"),
    workers: int = typer.Option(4, help="Passes downloaded in parallel (1 to 8)"),
    backend: str = typer.Option(None, help=f"Force a backend: {', '.join(sorted(BACKENDS))}"),
    cache_dir: Path = typer.Option(Path("cache"), help="Local cache"),
    out_dir: Path = typer.Option(Path("outputs"), help="Where CSV, chart and JSON go"),
    open_chart: bool = typer.Option(True, "--open/--no-open", help="Open the result"),
    timeline: bool = typer.Option(
        True, "--timeline/--no-timeline", help="Map with a date slider (first mask)"
    ),
    refresh: bool = typer.Option(False, help="Ignore the local cache"),
) -> None:
    """Measure mask areas on every usable pass over a period: CSV + chart + JSON, and a map
    with a slider to watch the first mask change over time.

    Each new pass downloads only the bands of the area (a few MB); passes already
    processed come from the cache, so extending a series only fetches the new dates.
    """
    from sinon.analysis.series import build_series, plot, write_csv
    from sinon.data.backends import SENTINEL_2_L2A

    aoi = _resolve_aoi(bbox, aoi_file, place, place_index, site)
    be = (get_backend(backend, refresh=refresh) if backend
          else choose_backend(SENTINEL_2_L2A, refresh=refresh))

    from sinon.analysis.series import SeriesPoint

    def progress(i, n, scene, outcome):
        status = "ok" if isinstance(outcome, SeriesPoint) else f"skipped: {outcome.reason}"
        typer.echo(f"  [{i}/{n}] {scene.acquired_at:%Y-%m-%d} {status}")

    from sinon.data.fetch import auto_resolution

    res = resolution or auto_resolution(aoi.bbox)
    typer.echo(f"Scenes from {be.name}, {start:%Y-%m-%d} → {end:%Y-%m-%d}, {res:g} m pixels:")
    points, rejected, truncated = build_series(
        be, aoi, start.date(), end.date(), mask, cache_dir / "clips", max_cloud=max_cloud,
        min_valid=min_clear, max_scenes=max_scenes, refresh=refresh,
        workers=min(max(workers, 1), 8), progress=progress, resolution_m=res,
        max_extent=_max_extent(_site(site) if site else None)[0])
    if truncated:
        typer.echo(f"The catalogue returned {max_scenes} scenes for one year: passes of that "
                   "year may be missing. Raise --max-scenes.", err=True)
    typer.echo(f"{len(points)} pass(es) kept, {len(rejected)} rejected (details in the JSON)")
    if not points:
        typer.echo("No usable pass: widen the period, or lower --min-clear.")
        raise typer.Exit(1)

    if "water" in mask:
        _check_edge(points, "water", _site(site) if site else None)
    if site:
        stored = _site(site)
        n = sum(_store_series(stored, points, m, {"command": "series", "resolution_m": res,
                                                  "min_clear": min_clear}) for m in mask)
        typer.echo(f"{n} observation(s) saved for site {stored.slug}")
    for m in mask:
        values = [p.filled_km2.get(m, p.areas_km2[m]) for p in points if not p.outlier.get(m)]
        n_out = sum(p.outlier.get(m, False) for p in points)
        typer.echo(f"{m:<18} min {min(values):8.2f}  max {max(values):8.2f}  "
                   f"last {values[-1]:8.2f} km² (gaps filled; {n_out} outlier(s) flagged)")

    short_name = aoi.name.split(",")[0].strip()
    slug = "".join(ch if ch.isalnum() else "_" for ch in short_name)[:40].strip("_")
    stem = f"series_{slug}_{start:%Y%m%d}_{end:%Y%m%d}"
    csv_path = write_csv(points, mask, out_dir / f"{stem}.csv")
    try:
        png_path = plot(points, mask, out_dir / f"{stem}.png",
                        f"SinoN — {short_name} — {start:%Y-%m-%d} → {end:%Y-%m-%d}")
    except ImportError:
        png_path = None
        typer.echo('matplotlib is missing, chart skipped: run  pip install -e ".[dev]"',
                   err=True)
    (out_dir / f"{stem}.json").write_text(json.dumps({
        "aoi": aoi.name, "aoi_geometry": aoi.geometry, "masks": mask,
        "method": "observed = visible pixels only; filled = hidden pixels estimated from "
                  "per-pixel water occurrence over the series; outliers flagged by a Hampel "
                  "filter (window 3, 3 scaled MAD)",
        "points": [{"date": p.day.isoformat(), "scene": p.scene_id,
                    "judgeable": round(p.valid_fraction, 4),
                    **{f"{k}_observed_km2": round(v, 4) for k, v in p.areas_km2.items()},
                    **{f"{k}_filled_km2": round(v, 4) for k, v in p.filled_km2.items()},
                    **{f"{k}_outlier": v for k, v in p.outlier.items()}}
                   for p in points],
        "rejected": [{"date": r.day.isoformat(), "scene": r.scene_id, "reason": r.reason}
                     for r in rejected],
    }, indent=2), encoding="utf-8")
    page = None
    if timeline:
        from sinon.data.fetch import Grid
        from sinon.report.timeline import make_timeline

        typer.echo("Timeline: downloading a small photo of each kept pass...")
        page = make_timeline(points, mask[0], aoi, Grid.snapped(aoi.bbox).bounds, out_dir,
                             stem, f"SinoN — {short_name} — {mask[0]}", backend=be,
                             cache_dir=cache_dir / "clips", workers=min(max(workers, 1), 8))
    typer.echo(f"CSV   : {csv_path}\nChart : {png_path or '-'}\n"
               f"JSON  : {out_dir / (stem + '.json')}\nMap   : {page or '-'}")
    to_open = page or png_path
    if open_chart and to_open:
        import webbrowser

        webbrowser.open(to_open.resolve().as_uri())


reference_app = typer.Typer(help="Official reference data used to validate SinoN.")
app.add_typer(reference_app, name="reference")


@reference_app.command("sources")
def reference_sources(cache_dir: Path = typer.Option(Path("cache"), help="Local cache")) -> None:
    """Reference sources SinoN can validate against: coverage, what they measure, licence."""
    from sinon.reference.registry import SOURCES

    for cls in SOURCES.values():
        src = cls(cache_dir)
        typer.echo(f"{src.id:<10} {src.name} — {src.coverage_label()} — "
                   f"{', '.join(src.natures)} — {src.licence}")


@reference_app.command("update")
def reference_update(
    file: Path = typer.Option(None, help="Import a BD-Embalses.mdb you already have"),
    cache_dir: Path = typer.Option(Path("cache"), help="Local cache"),
    refresh: bool = typer.Option(False, help="Download even if checked less than a week ago"),
) -> None:
    """Download (at most weekly) the official storage of Spanish reservoirs (MITECO)."""
    from sinon.reference.miteco import load, update

    typer.echo("Checking MITECO reservoir database (downloads only if it changed)...")
    path = update(cache_dir, refresh=refresh, mdb_file=file)
    data = load(path)
    last = max(r[-1].day for r in data.values())
    typer.echo(f"{len(data)} reservoirs, data up to {last} — {path}")


@reference_app.command("search")
def reference_search(
    name: str = typer.Argument(..., help="Reservoir name, e.g. 'Buendía'"),
    cache_dir: Path = typer.Option(Path("cache"), help="Local cache"),
) -> None:
    """Find a Spanish reservoir in the official database."""
    from sinon.reference.miteco import load, search, update

    data = load(update(cache_dir))
    hits = search(data, name)
    if not hits:
        typer.echo("No reservoir found.")
        raise typer.Exit(1)
    for h in hits[:15]:
        last = data[h][-1]
        typer.echo(f"{h:<30} capacity {last.capacity_hm3:8.0f} hm³   "
                   f"last {last.day}: {last.volume_hm3:7.0f} hm³ ({last.fill_ratio:.0%})")


def _summarise_rejections(rejected) -> None:
    """Reasons for rejected passes, grouped (e.g. 'covers only … of the area: 12')."""
    import re
    from collections import Counter

    if not rejected:
        return
    counts = Counter(re.sub(r"\d+%", "…", r.reason) for r in rejected)
    typer.echo("Rejected passes: " + "; ".join(f"{k} ×{n}" for k, n in counts.most_common()))


@app.command()
def validate(
    reservoir: str = typer.Option(
        None, help="Name in the reference source, e.g. 'Buendía' (MITECO by default)"),
    start: datetime = typer.Option(..., formats=["%Y-%m-%d"], help="YYYY-MM-DD"),
    end: datetime = typer.Option(..., formats=["%Y-%m-%d"], help="YYYY-MM-DD"),
    place: str = typer.Option(
        None, help="Override the place searched on OpenStreetMap (default: 'Embalse de <name>')"
    ),
    place_index: int = typer.Option(0, help="Which match to use when a name is ambiguous"),
    site: str = typer.Option(None, help="Site from the database (slug or id), see `sinon sites list`"),
    reference: str = typer.Option(
        None, help="Force the reference source (default: the one linked to the site; "
        "`sinon reference sources` lists them)"),
    aoi_file: Path = typer.Option(None, "--aoi", help="GeoJSON polygon of the reservoir"),
    min_clear: float = typer.Option(0.7, help="Min visible share of the reservoir per pass"),
    buffer: float = typer.Option(
        0.0, help="Grow the outline by this many metres (mapped shore below the full level)"
    ),
    resolution: float = typer.Option(
        0.0, help="Pixel size in metres (10, 20, 40...); 0 = automatic from the area size"
    ),
    max_scenes: int = typer.Option(
        1000, help="Max scenes requested from the catalogue per calendar year"),
    workers: int = typer.Option(4, help="Passes downloaded in parallel (1 to 8)"),
    cache_dir: Path = typer.Option(Path("cache"), help="Local cache"),
    out_dir: Path = typer.Option(Path("outputs"), help="Where chart and JSON go"),
    open_chart: bool = typer.Option(True, "--open/--no-open", help="Open the chart"),
    timeline: bool = typer.Option(
        True, "--timeline/--no-timeline", help="Map with a date slider and daily photos"
    ),
) -> None:
    """Compare the satellite water area of a site with a reference series (stored volume,
    level, fill ratio or area): overlay chart, scatter plot, Spearman (main score), Pearson
    and the gap to the monotone curve.

    With --site, the reference is the source linked to the site (e.g. MITECO for an
    imported Spanish reservoir); --reference forces one; --reservoir looks a name up in the
    reference source (MITECO when none is given)."""
    from sinon.analysis.series import build_series
    from sinon.analysis.validate import match, plot_validation, reference_label, score
    from sinon.aoi import AOI
    from sinon.data.backends import SENTINEL_2_L2A
    from sinon.geocode import geocode
    from sinon.reference.base import OutsideCoverage
    from sinon.reference.registry import get_source, source_for_site

    if (site is None) == (reservoir is None):
        raise typer.BadParameter("give exactly one of --site or --reservoir")
    db_site = _site(site) if site else None
    try:
        if db_site is not None:
            source, ref = source_for_site(db_site, cache_dir, forced=reference)
        else:
            source = get_source(reference or "miteco", cache_dir)
            hits = source.find_sites(reservoir)
            if not hits:
                raise typer.BadParameter(f"{reservoir!r} not in {source.name}; "
                                         f"try `sinon reference search --source {source.id}`")
            ref = hits[0].ref
            db_site = _known_site(f"{source.id}:{ref}")
        readings = source.series(ref)
    except (OutsideCoverage, ValueError, LookupError) as exc:
        typer.echo(f"No validation possible: {exc}", err=True)
        raise typer.Exit(1) from None
    name = ref
    typer.echo(f"Reference: {ref} ({source.name}, {len(readings)} readings, "
               f"{readings[0].nature if readings else '?'})")
    if aoi_file:
        aoi = AOI.from_geojson(aoi_file)
    elif db_site is not None and not place:
        db_site = _auto_jrc(db_site)
        typer.echo(f"Outline: site {db_site.slug} from the database ({db_site.outline_source})")
        aoi = db_site.to_aoi()
    else:
        query = place or source.place_query(ref)
        country = source.coverage[0].lower() if source.coverage and len(source.coverage) == 1             else None
        places = geocode(query, country=country)
        water = [p for p in places if p.category.split("/")[0] in ("natural", "water", "landuse")
                 and p.geometry and p.geometry.get("type") != "Point"]
        pool = water or places
        if not pool:
            raise typer.BadParameter(f"no outline found for {query!r}; use --place or --aoi")
        chosen = pool[min(place_index, len(pool) - 1)]
        typer.echo(f"Outline: {chosen.name} ({chosen.category}, OpenStreetMap)")
        aoi = chosen.to_aoi()
    aoi = aoi.buffered(buffer)
    typer.echo(f"Outline area: {aoi.area_km2:.1f} km²")

    from sinon.data.fetch import auto_resolution

    res = resolution or auto_resolution(aoi.bbox)
    be = choose_backend(SENTINEL_2_L2A)
    typer.echo(f"Satellite series from {be.name}, {res:g} m pixels...")

    def progress(i, n, scene, outcome):
        if i % 10 == 0 or i == n:
            typer.echo(f"  {i}/{n} passes processed")

    points, rejected, truncated = build_series(
        be, aoi, start.date(), end.date(), ["water"], cache_dir / "clips", min_valid=min_clear,
        max_scenes=max_scenes, workers=min(max(workers, 1), 8), progress=progress,
        resolution_m=res, max_extent=_max_extent(db_site)[0])
    if truncated:
        typer.echo("Catalogue limit reached for one year: raise --max-scenes.", err=True)
    _summarise_rejections(rejected)
    pairs = match(points, readings)
    sc = score(pairs)
    _check_edge(points, "water", db_site)  # first: it marks doubtful passes before saving
    if db_site is not None:
        n = _store_series(db_site, points, "water", {"command": "validate", "buffer_m": buffer,
                                                     "resolution_m": res,
                                                     "min_clear": min_clear})
        typer.echo(f"{n} observation(s) saved for site {db_site.slug}")
    typer.echo(f"{len(points)} passes kept, {len(rejected)} rejected, {sc.n} matched with a "
               f"reference reading (≤ 4 days apart)")
    typer.echo(f"Spearman ρ = {sc.spearman:.3f}   Pearson r = {sc.pearson:.3f}   "
               f"gap to monotone curve {sc.monotone_gap_km2:.2f} km² "
               f"({sc.monotone_gap_pct:.1f} % of median area)")
    if sc.n < 10:
        typer.echo("Fewer than 10 matched dates: the scores are not meaningful yet; "
                   "widen the period.", err=True)

    slug = "".join(ch if ch.isalnum() else "_" for ch in name)[:40].strip("_")
    stem = f"validate_{slug}_{start:%Y%m%d}_{end:%Y%m%d}"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{stem}.json").write_text(json.dumps({
        "reservoir": name, "reference": source.attribution, "reference_source": source.id,
        "reference_licence": source.licence,
        "reference_nature": readings[0].nature if readings else None,
        "reference_unit": readings[0].unit if readings else None,
        "site": db_site.slug if db_site else None,
        "aoi": aoi.name, "n": sc.n, "spearman": sc.spearman, "pearson": sc.pearson,
        "monotone_gap_km2": sc.monotone_gap_km2, "monotone_gap_pct": sc.monotone_gap_pct,
        "pairs": [{"date": p.day.isoformat(), "area_km2": round(p.area_km2, 4),
                   "reference_value": p.reference, "gap_days": p.gap_days} for p in pairs],
    }, indent=2), encoding="utf-8")
    try:
        png = plot_validation(points, readings, pairs, sc, out_dir / f"{stem}.png",
                              f"SinoN validation — {name} — {start:%Y-%m-%d} → {end:%Y-%m-%d}",
                              attribution=source.attribution)
    except ImportError:
        png = None
        typer.echo('matplotlib is missing, chart skipped: pip install -e ".[dev]"', err=True)
    page = None
    if timeline and points:
        from sinon.data.fetch import Grid
        from sinon.report.timeline import make_timeline

        typer.echo("Timeline: downloading a small photo of each kept pass...")
        page = make_timeline(points, "water", aoi, Grid.snapped(aoi.bbox).bounds, out_dir,
                             stem, f"SinoN — {name} — water", backend=be,
                             cache_dir=cache_dir / "clips", workers=min(max(workers, 1), 8),
                             reference=readings, reference_label=reference_label(readings))
    typer.echo(f"Chart : {png or '-'}\nJSON  : {out_dir / (stem + '.json')}\n"
               f"Map   : {page or '-'}")
    # Open the HTML page in the browser: on Windows a PNG goes to the Photos app instead.
    to_open = page or png
    if open_chart and to_open:
        import webbrowser

        webbrowser.open(to_open.resolve().as_uri())


def _benchmark_site(lake, cache_dir: Path):
    """The site of a benchmark lake: from the database, or created once from OpenStreetMap
    (source "benchmark", ref = lake id, so a second run finds it again)."""
    from sinon.db import Site, SiteDB
    from sinon.geocode import geocode

    if lake.site:
        return _site(lake.site)
    known = _known_site(f"benchmark:{lake.id}")
    if known is not None:
        return known
    places = geocode(lake.place, country=lake.country.lower())
    water = [p for p in places if p.category.split("/")[0] in ("natural", "water", "landuse")
             and p.geometry and p.geometry.get("type") != "Point"]
    if not water:
        raise LookupError(f"no lake outline on OpenStreetMap for {lake.place!r}")
    with SiteDB() as db:
        site_id = db.upsert_site(
            Site(name=lake.name, kind=lake.kind, geometry=water[0].geometry,
                 outline_source="osm", country=lake.country),
            source="benchmark", source_ref=lake.id)
        if lake.reference_source and lake.reference_ref:
            db.add_source(site_id, source=lake.reference_source,
                          source_ref=lake.reference_ref)
        return db.get(site_id)


@app.command()
def benchmark(
    start: datetime = typer.Option(
        datetime(2017, 1, 1), formats=["%Y-%m-%d"],
        help="Campaign start, YYYY-MM-DD; each lake keeps the part its reference covers"),
    end: datetime = typer.Option(datetime(2025, 12, 31), formats=["%Y-%m-%d"],
                                 help="Campaign end, YYYY-MM-DD"),
    lakes_file: Path = typer.Option(Path("data/benchmark/reservoirs.yaml"), "--lakes",
                                    help="Benchmark list"),
    only: list[str] = typer.Option([], help="Run only these lake ids (repeat)"),
    years: float = typer.Option(
        3.0, help="Keep the latest N years of each lake's period (0 = all of it)"),
    run_name: str = typer.Option(
        None, "--run", help="Run name (folder in outputs/benchmark); default: version and "
        "git commit, e.g. v0.2.0-0b1ac00"),
    compare_to: str = typer.Option(None, help="Earlier run to compare with (Δρ column)"),
    rerun: bool = typer.Option(False, help="Recompute lakes already done in this run"),
    min_clear: float = typer.Option(0.7, help="Min visible share of the lake per pass"),
    max_scenes: int = typer.Option(
        3000, help="Max scenes per calendar year (lakes on many tiles need more)"),
    workers: int = typer.Option(4, help="Passes downloaded in parallel (1 to 8)"),
    cache_dir: Path = typer.Option(Path("cache"), help="Local cache (shared with validate)"),
    out_dir: Path = typer.Option(Path("outputs/benchmark"), help="Run folders"),
    report: Path = typer.Option(Path("docs/BENCHMARK.md"), help="Markdown report"),
) -> None:
    """Validate every lake of the worldwide benchmark list and write docs/BENCHMARK.md.

    Resumable: a lake already done in this run with the same settings is kept (--rerun to
    redo it). Lakes whose reference source is not in SinoN yet are listed as pending and
    nothing is downloaded for them. Compare a method change with --compare-to OLD_RUN."""
    from sinon import __version__
    from sinon import benchmark as bm
    from sinon.analysis.series import build_series
    from sinon.analysis.validate import match, score
    from sinon.data.backends import SENTINEL_2_L2A
    from sinon.data.fetch import auto_resolution
    from sinon.reference.registry import SOURCES, get_source, source_for_site

    lakes = bm.load_lakes(lakes_file)
    if only:
        unknown = set(only) - {lk.id for lk in lakes}
        if unknown:
            raise typer.BadParameter(f"not in the list: {', '.join(sorted(unknown))}")
        lakes = [lk for lk in lakes if lk.id in only]
    rev = bm.code_revision()
    run_name = run_name or f"v{__version__}" + (f"-{rev}" if rev else "")
    key = bm.settings_key(start.date(), end.date(), __version__, min_clear=min_clear,
                          revision=rev, years=years, max_scenes=max_scenes)
    store = bm.RunStore(out_dir, run_name)
    be = choose_backend(SENTINEL_2_L2A)

    def validate_one(lake):
        st = _auto_jrc(_benchmark_site(lake, cache_dir))
        links = {s["source"] for s in st.sources}
        if lake.reference_source in links:
            source, ref = source_for_site(st, cache_dir, forced=lake.reference_source)
        else:
            source, ref = get_source(lake.reference_source, cache_dir), lake.reference_ref
        readings = source.series(ref)
        period = bm.overlap(start.date(), end.date(), readings, years or None)
        if period is None:
            span = (f"{readings[0].day} → {readings[-1].day}" if readings else "no readings")
            return bm.Result(lake.id, bm.INSUFFICIENT, key, cause=f"reference {source.id}:{ref} "
                             f"covers {span}, outside the campaign {start:%Y-%m-%d} → "
                             f"{end:%Y-%m-%d}", algorithm_version=__version__)
        lo, hi = period
        readings = [r for r in readings if lo <= r.day <= hi]
        aoi = st.to_aoi()
        res = auto_resolution(aoi.bbox)
        typer.echo(f"  {st.slug}: {aoi.area_km2:.1f} km² ({st.outline_source}), {res:g} m, "
                   f"{lo} → {hi}, reference {source.id}:{ref} ({len(readings)} readings)")
        points, rejected, truncated = build_series(
            be, aoi, lo, hi, ["water"], cache_dir / "clips",
            min_valid=min_clear, max_scenes=max_scenes, workers=min(max(workers, 1), 8),
            resolution_m=res, max_extent=_max_extent(st)[0])
        _check_edge(points, "water", st)
        pairs = match(points, readings)
        sc = score(pairs)
        areas = [p.area_km2 for p in pairs]
        nature = f"{readings[0].nature}, {readings[0].unit}" if readings else "?"
        status = bm.classify(sc.n)
        cause = ""
        if truncated:
            cause = "catalogue limit reached for one year (raise --max-scenes). "
        if status == bm.INSUFFICIENT:
            cause += (f"{len(points)} passes kept, {len(rejected)} rejected, only {sc.n} "
                      "within 4 days of a reference reading")
        nan = math.isnan(sc.spearman)
        return bm.Result(
            lake.id, status, key, n=sc.n,
            spearman=None if nan else round(sc.spearman, 4),
            pearson=None if nan else round(sc.pearson, 4),
            monotone_gap_km2=None if nan else round(sc.monotone_gap_km2, 3),
            monotone_gap_pct=None if nan else round(sc.monotone_gap_pct, 2),
            area_min_km2=round(min(areas), 3) if areas else None,
            area_max_km2=round(max(areas), 3) if areas else None,
            resolution_m=res, outline=st.outline_source, passes_kept=len(points),
            passes_rejected=len(rejected), reference=f"{source.id}: {ref} ({nature})",
            cause=cause.strip(), algorithm_version=__version__,
            extra={"site": st.slug, "outline_km2": round(aoi.area_km2, 2),
                   "period": [lo.isoformat(), hi.isoformat()]})

    bm.run(lakes, validate_one, store, key, set(SOURCES), rerun=rerun, echo=typer.echo)
    everything = store.all()
    previous = bm.RunStore(out_dir, compare_to).all() if compare_to else None
    path = bm.write_report(report, bm.load_lakes(lakes_file), everything, run_name=run_name,
                           start=start.date(), end=end.date(), previous=previous,
                           previous_name=compare_to)
    s = bm.summary(list(everything.values()))
    typer.echo(f"Run {run_name}: {s['counts']}; median ρ "
               f"{bm._fmt(s['median_spearman'], 3)}. Report: {path}")


@app.command()
def version() -> None:
    from sinon import __version__

    typer.echo(__version__)


if __name__ == "__main__":
    app()
