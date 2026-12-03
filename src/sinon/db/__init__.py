"""Site database: sites of interest, where they come from, and what was measured on them.

One SQLite file, no server: it ships with Python, works the same on Windows, macOS and
Linux, and can be copied or shared as is. The file lives in the user's data folder, the
usual place for an application's own data (on Windows %LOCALAPPDATA%\\sinon, on Linux
~/.local/share/sinon, on macOS ~/Library/Application Support/sinon); SINON_DB_PATH moves it.
Downloaded imagery stays in the cache folder: it can be deleted at any time, the
database cannot.

The code only uses plain SQL and GeoJSON text, so moving to PostgreSQL/PostGIS for a
shared server later means changing this module, not its callers.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from importlib import resources
from pathlib import Path

from sinon.db.kinds import COMMON_ATTRIBUTES, check_kind

SCHEMA_VERSION = 2


def default_path() -> Path:
    from sinon.config import settings

    if settings.db_path:
        return Path(settings.db_path)
    from platformdirs import user_data_dir

    return Path(user_data_dir("sinon", appauthor=False)) / "sinon.db"


def slugify(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", folded.lower()).strip("-") or "site"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Site:
    name: str
    kind: str
    geometry: dict  # GeoJSON Polygon or MultiPolygon, EPSG:4326
    outline_source: str
    country: str | None = None
    region: str | None = None
    attributes: dict = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    verified: bool = False
    slug: str | None = None
    id: int | None = None
    area_km2: float | None = None
    sources: list[dict] = field(default_factory=list)
    base_geometry: dict | None = None  # outline before automatic extensions
    max_extent_geometry: dict | None = None  # water bodies: JRC maximum extent, no margin

    def to_aoi(self):
        from sinon.aoi import AOI

        return AOI(self.geometry, self.name)

    def base_aoi(self):
        """The outline as imported or drawn (the current one if none was kept)."""
        from sinon.aoi import AOI

        return AOI(self.base_geometry or self.geometry, self.name)

    def max_extent_aoi(self):
        from sinon.aoi import AOI

        return AOI(self.max_extent_geometry, self.name) if self.max_extent_geometry else None

    def to_feature(self) -> dict:
        return {"type": "Feature", "geometry": self.geometry, "properties": {
            "slug": self.slug, "name": self.name, "kind": self.kind, "country": self.country,
            "region": self.region, "outline_source": self.outline_source,
            "area_km2": self.area_km2, "verified": self.verified, "tags": self.tags,
            "sources": self.sources, **self.attributes}}


@dataclass(frozen=True)
class Observation:
    site_id: int
    metric: str
    observed_on: date
    value: float
    unit: str
    source: str
    algorithm_version: str
    quality: str = "ok"
    uncertainty: float | None = None
    method: dict = field(default_factory=dict)
    scene_ids: str | None = None
    valid_fraction: float | None = None


class SiteDB:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else default_path()
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(self.path))
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA foreign_keys = ON")
        self._migrate()

    def close(self) -> None:
        self.con.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _migrate(self) -> None:
        schema = resources.files("sinon.db").joinpath("schema.sql").read_text(encoding="utf-8")
        with self.con:
            self.con.executescript(schema)
            cols = {r["name"] for r in self.con.execute("PRAGMA table_info(sites)")}
            if "max_extent_geometry" not in cols:
                self.con.execute("ALTER TABLE sites ADD COLUMN max_extent_geometry TEXT")
            if "base_geometry" not in cols:  # database made by version 1 of the schema
                self.con.execute("ALTER TABLE sites ADD COLUMN base_geometry TEXT")
                # Only outlines still as imported are known to be the base.
                self.con.execute("UPDATE sites SET base_geometry=geometry "
                                 "WHERE outline_source IN ('osm', 'user', 'bbox')")
                self.con.execute("UPDATE meta SET value=? WHERE key='schema_version'",
                                 (str(SCHEMA_VERSION),))
            self.con.execute("INSERT OR IGNORE INTO meta VALUES ('schema_version', ?)",
                             (str(SCHEMA_VERSION),))

    # --- sites -----------------------------------------------------------------------

    def upsert_site(self, site: Site, *, source: str, source_ref: str,
                    licence: str | None = None, url: str | None = None) -> int:
        """Insert a site, or update the one already known by (source, source_ref).
        Returns its id. A manual edit (verified site) keeps its outline and name. An outline
        extended since the import (JRC maximum extent, record level) is kept as long as the
        imported outline is unchanged; a new imported outline replaces it (to be extended
        again)."""
        from shapely.geometry import mapping, shape

        check_kind(site.kind)
        geom = shape(site.geometry)
        if geom.is_empty or geom.geom_type not in ("Polygon", "MultiPolygon"):
            raise ValueError(f"{site.name}: outline must be a Polygon or MultiPolygon")
        if not geom.is_valid:
            geom = geom.buffer(0)  # fixes self-intersections from hand-drawn outlines
        from sinon.aoi import AOI

        area = AOI(mapping(geom)).area_km2
        point = geom.representative_point()
        w, s, e, n = geom.bounds
        now = _now()
        row = self.con.execute("SELECT site_id FROM site_sources WHERE source=? AND source_ref=?",
                               (source, source_ref)).fetchone()
        with self.con:
            if row:
                site_id = row["site_id"]
                current = self.con.execute(
                    "SELECT verified, base_geometry, geometry FROM sites WHERE id=?",
                    (site_id,)).fetchone()
                # No base stored = the base is the outline itself (never extended).
                base = current["base_geometry"] or current["geometry"]
                same_base = shape(json.loads(base)).equals(geom)
                if not current["verified"] and same_base:
                    self.con.execute(
                        "UPDATE sites SET name=?, kind=?, country=?, region=?, "
                        "attributes=json_patch(attributes, ?), updated_at=? WHERE id=?",
                        (site.name, site.kind, site.country, site.region,
                         json.dumps(site.attributes), now, site_id))
                elif not current["verified"]:
                    self.con.execute(
                        "UPDATE sites SET name=?, kind=?, country=?, region=?, lon=?, lat=?, "
                        "west=?, south=?, east=?, north=?, geometry=?, base_geometry=NULL, "
                        "outline_source=?, area_km2=?, attributes=json_patch(attributes, ?), "
                        "updated_at=? WHERE id=?",
                        (site.name, site.kind, site.country, site.region, point.x, point.y,
                         w, s, e, n, json.dumps(mapping(geom)),
                         site.outline_source, area, json.dumps(site.attributes), now, site_id))
            else:
                slug = self._free_slug(site.slug or slugify(
                    f"{site.name}-{site.country}" if site.country else site.name))
                cur = self.con.execute(
                    "INSERT INTO sites (slug, name, kind, country, region, lon, lat, west, "
                    "south, east, north, geometry, base_geometry, outline_source, area_km2, "
                    "attributes, verified, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (slug, site.name, site.kind, site.country, site.region, point.x, point.y,
                     w, s, e, n, json.dumps(mapping(geom)),
                     # Stored only when it differs: the outline is often the whole weight
                     # of a row, and most sites are never extended.
                     None if site.base_geometry is None or shape(site.base_geometry).equals(geom)
                     else json.dumps(site.base_geometry),
                     site.outline_source, area,
                     json.dumps(site.attributes), int(site.verified), now, now))
                site_id = cur.lastrowid
            self.con.execute(
                "INSERT INTO site_sources VALUES (?,?,?,?,?,?) ON CONFLICT (source, source_ref) "
                "DO UPDATE SET licence=excluded.licence, url=excluded.url, "
                "retrieved_at=excluded.retrieved_at",
                (site_id, source, source_ref, licence, url, now))
            self.con.executemany("INSERT OR IGNORE INTO site_tags VALUES (?,?)",
                                 [(site_id, t) for t in (site.tags or check_kind(site.kind).tags)])
        return site_id

    def add_source(self, site_id: int, *, source: str, source_ref: str,
                   licence: str | None = None, url: str | None = None) -> None:
        """Record one more source for an existing site (e.g. the OSM ways forming a lake
        already known by its MITECO name)."""
        with self.con:
            self.con.execute(
                "INSERT INTO site_sources VALUES (?,?,?,?,?,?) ON CONFLICT (source, source_ref) "
                "DO UPDATE SET site_id=excluded.site_id, licence=excluded.licence, "
                "url=excluded.url, retrieved_at=excluded.retrieved_at",
                (site_id, source, source_ref, licence, url, _now()))

    def _free_slug(self, base: str) -> str:
        slug, i = base, 2
        while self.con.execute("SELECT 1 FROM sites WHERE slug=?", (slug,)).fetchone():
            slug, i = f"{base}-{i}", i + 1
        return slug

    def set_outline(self, site_id: int, geometry: dict, outline_source: str, *,
                    base: bool = False, max_extent: dict | None = None) -> None:
        """`base`: the new outline is also the one later extensions start from (a user's
        own outline, a fresh import), not an extension of it."""
        from shapely.geometry import mapping, shape

        from sinon.aoi import AOI

        geom = shape(geometry)
        point = geom.representative_point()
        w, s, e, n = geom.bounds
        with self.con:
            if not base:  # an extension: keep what it extends, if not stored yet
                self.con.execute("UPDATE sites SET base_geometry=COALESCE(base_geometry, "
                                 "geometry) WHERE id=?", (site_id,))
            self.con.execute(
                "UPDATE sites SET geometry=?, outline_source=?, area_km2=?, lon=?, lat=?, "
                "west=?, south=?, east=?, north=?, updated_at=? WHERE id=?",
                (json.dumps(mapping(geom)), outline_source, AOI(mapping(geom)).area_km2,
                 point.x, point.y, w, s, e, n, _now(), site_id))
            if base:
                self.con.execute("UPDATE sites SET base_geometry=NULL WHERE id=?", (site_id,))
            if max_extent is not None:
                self.con.execute("UPDATE sites SET max_extent_geometry=? WHERE id=?",
                                 (json.dumps(max_extent), site_id))

    def set_verified(self, site_id: int, verified: bool = True) -> None:
        with self.con:
            self.con.execute("UPDATE sites SET verified=?, updated_at=? WHERE id=?",
                             (int(verified), _now(), site_id))

    def set_attributes(self, site_id: int, attributes: dict) -> None:
        with self.con:
            self.con.execute("UPDATE sites SET attributes=json_patch(attributes, ?), "
                             "updated_at=? WHERE id=?",
                             (json.dumps(attributes), _now(), site_id))

    def delete_site(self, site_id: int) -> None:
        with self.con:
            self.con.execute("DELETE FROM sites WHERE id=?", (site_id,))

    def _site(self, row: sqlite3.Row) -> Site:
        sid = row["id"]
        tags = [r["tag"] for r in self.con.execute(
            "SELECT tag FROM site_tags WHERE site_id=? ORDER BY tag", (sid,))]
        sources = [dict(r) for r in self.con.execute(
            "SELECT source, source_ref, licence, url, retrieved_at FROM site_sources "
            "WHERE site_id=? ORDER BY source", (sid,))]
        return Site(name=row["name"], kind=row["kind"], geometry=json.loads(row["geometry"]),
                    outline_source=row["outline_source"], country=row["country"],
                    region=row["region"], attributes=json.loads(row["attributes"]), tags=tags,
                    verified=bool(row["verified"]), slug=row["slug"], id=sid,
                    area_km2=row["area_km2"], sources=sources,
                    base_geometry=json.loads(row["base_geometry"]) if row["base_geometry"]
                    else None,
                    max_extent_geometry=json.loads(row["max_extent_geometry"])
                    if row["max_extent_geometry"] else None)

    def get(self, key: int | str) -> Site | None:
        """By id, slug, or (source, ref) written 'source:ref'."""
        if isinstance(key, int) or str(key).isdigit():
            row = self.con.execute("SELECT * FROM sites WHERE id=?", (int(key),)).fetchone()
        elif ":" in str(key) and not self.con.execute(
                "SELECT 1 FROM sites WHERE slug=?", (key,)).fetchone():
            source, ref = str(key).split(":", 1)
            row = self.con.execute(
                "SELECT s.* FROM sites s JOIN site_sources r ON r.site_id=s.id "
                "WHERE r.source=? AND r.source_ref=?", (source, ref)).fetchone()
        else:
            row = self.con.execute("SELECT * FROM sites WHERE slug=?", (key,)).fetchone()
        return self._site(row) if row else None

    def search(self, *, text: str | None = None, kind: str | None = None,
               country: str | None = None, tag: str | None = None,
               bbox: tuple[float, float, float, float] | None = None,
               limit: int = 50) -> list[Site]:
        """Sites matching every filter given. `text` ignores case and accents; `bbox`
        (west, south, east, north) keeps sites whose box intersects it."""
        sql, args = ["SELECT DISTINCT s.* FROM sites s"], []
        where = []
        if tag:
            sql.append("JOIN site_tags t ON t.site_id = s.id")
            where.append("t.tag = ?")
            args.append(tag)
        if kind:
            where.append("s.kind = ?")
            args.append(kind)
        if country:
            where.append("s.country = ?")
            args.append(country.upper())
        if bbox:
            w, s_, e, n = bbox
            where.append("s.east >= ? AND s.west <= ? AND s.north >= ? AND s.south <= ?")
            args += [w, e, s_, n]
        if where:
            sql.append("WHERE " + " AND ".join(where))
        sql.append("ORDER BY s.name")
        rows = self.con.execute(" ".join(sql), args).fetchall()
        sites = [self._site(r) for r in rows]
        if text:
            q = slugify(text)
            sites = [s for s in sites if q in slugify(s.name) or q in (s.slug or "")]
        return sites[:limit]

    def count(self) -> dict[str, int]:
        return {r["kind"]: r["n"] for r in self.con.execute(
            "SELECT kind, COUNT(*) AS n FROM sites GROUP BY kind ORDER BY kind")}

    # --- observations ----------------------------------------------------------------

    def add_observations(self, observations: Iterable[Observation]) -> int:
        """Insert or replace (same site, metric, date, source and version). Returns count."""
        rows = [(o.site_id, o.metric, o.observed_on.isoformat(), o.value, o.unit,
                 o.uncertainty, o.quality, o.source, o.algorithm_version,
                 json.dumps(o.method, sort_keys=True), o.scene_ids, o.valid_fraction, _now())
                for o in observations]
        with self.con:
            self.con.executemany(
                "INSERT INTO observations (site_id, metric, observed_on, value, unit, "
                "uncertainty, quality, source, algorithm_version, method, scene_ids, "
                "valid_fraction, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT (site_id, metric, observed_on, source, algorithm_version) "
                "DO UPDATE SET value=excluded.value, unit=excluded.unit, "
                "uncertainty=excluded.uncertainty, quality=excluded.quality, "
                "method=excluded.method, scene_ids=excluded.scene_ids, "
                "valid_fraction=excluded.valid_fraction, created_at=excluded.created_at", rows)
        return len(rows)

    def observations(self, site_id: int, metric: str, *, source: str | None = None,
                     start: date | None = None, end: date | None = None,
                     algorithm_version: str | None = None) -> list[Observation]:
        sql = ["SELECT * FROM observations WHERE site_id=? AND metric=?"]
        args: list = [site_id, metric]
        for col, op, val in (("source", "=", source), ("observed_on", ">=", start),
                             ("observed_on", "<=", end),
                             ("algorithm_version", "=", algorithm_version)):
            if val is not None:
                sql.append(f"AND {col} {op} ?")
                args.append(val.isoformat() if isinstance(val, date) else val)
        sql.append("ORDER BY observed_on, source, algorithm_version")
        return [Observation(r["site_id"], r["metric"], date.fromisoformat(r["observed_on"]),
                            r["value"], r["unit"], r["source"], r["algorithm_version"],
                            r["quality"], r["uncertainty"], json.loads(r["method"]),
                            r["scene_ids"], r["valid_fraction"])
                for r in self.con.execute(" ".join(sql), args)]

    def observation_counts(self, site_id: int) -> list[dict]:
        return [dict(r) for r in self.con.execute(
            "SELECT metric, source, algorithm_version, COUNT(*) AS n, MIN(observed_on) AS first, "
            "MAX(observed_on) AS last FROM observations WHERE site_id=? "
            "GROUP BY metric, source, algorithm_version ORDER BY metric, source", (site_id,))]

    # --- exchange --------------------------------------------------------------------

    def export_geojson(self, path: Path, *, simplify_m: float = 0.0, **filters) -> int:
        """Compact GeoJSON, coordinates rounded to 6 decimals (~0.1 m). `simplify_m` > 0
        simplifies outlines to that tolerance in metres (Douglas-Peucker, topology kept):
        a file to share or commit, not the reference geometry (re-import for that)."""
        from shapely import set_precision
        from shapely.geometry import mapping, shape

        sites = self.search(limit=10**9, **filters)
        features = []
        for s in sites:
            feat = s.to_feature()
            geom = shape(feat["geometry"])
            if simplify_m > 0:
                geom = geom.simplify(simplify_m / 111_320, preserve_topology=True)
            feat["geometry"] = mapping(set_precision(geom, 1e-6))
            features.append(feat)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"type": "FeatureCollection", "features": features},
                                   ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        return len(sites)

    def import_geojson(self, path: Path, *, default_kind: str | None = None,
                       source: str = "file") -> int:
        """Load sites from a GeoJSON FeatureCollection (e.g. an export, or outlines drawn
        on geojson.io). Properties named like the columns fill them; the rest become
        attributes. Each feature's `sources` (from an export) are kept; otherwise the
        file name and feature index identify it."""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        feats = data["features"] if data.get("type") == "FeatureCollection" else [data]
        known = {"slug", "name", "kind", "country", "region", "outline_source", "area_km2",
                 "verified", "tags", "sources"}
        n = 0
        for i, f in enumerate(feats):
            p = dict(f.get("properties") or {})
            kind = p.get("kind") or default_kind
            if not kind:
                raise ValueError(f"feature {i}: no kind (use --kind)")
            site = Site(name=p.get("name") or f"{Path(path).stem} {i + 1}", kind=kind,
                        geometry=f["geometry"], outline_source=p.get("outline_source", "user"),
                        country=p.get("country"), region=p.get("region"),
                        attributes={k: v for k, v in p.items() if k not in known},
                        tags=list(p.get("tags") or []), verified=bool(p.get("verified")),
                        slug=p.get("slug"))
            refs = p.get("sources") or [{"source": source, "source_ref": f"{Path(path).name}#{i}"}]
            site_id = None
            for r in refs:
                site_id = self.upsert_site(site, source=r["source"], source_ref=r["source_ref"],
                                           licence=r.get("licence"), url=r.get("url"))
            if site.verified and site_id:
                self.set_verified(site_id)
            n += 1
        return n


__all__ = ["COMMON_ATTRIBUTES", "Observation", "Site", "SiteDB", "default_path", "slugify"]
