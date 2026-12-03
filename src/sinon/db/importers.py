"""Fill the site database from open sources.

Spanish reservoirs: the names and capacities come from the ministry's database (MITECO),
the outlines from OpenStreetMap, fetched in one Overpass request for the whole country
(one large query is far kinder to the server than hundreds of small ones), cached 30 days.
"""

from __future__ import annotations

import csv
import gzip
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import httpx

from sinon.cache import JsonCache, polite_request
from sinon.config import settings
from sinon.data.overpass import _THROTTLE, OVERPASS_TTL_S
from sinon.db import Site, SiteDB

OSM_LICENCE = "ODbL-1.0"
MITECO_URL = ("https://www.miteco.gob.es/es/agua/temas/evaluacion-de-los-recursos-hidricos/"
              "boletin-hidrologico.html")

# Named reservoirs in Spain. "out geom" returns the coordinates of every way, so the
# outlines can be rebuilt without further requests.
# Words that start (or, in Basque, end) the name of a reservoir or lake in the languages of
# Spain: Spanish, Catalan, Galician, Basque, Aragonese. Searched in `name` and `name:es`.
_NAME_RE = ("^(embalse|pantano|presa|lago|laguna|ibon|ibón|estany|pantà|panta|embassament|"
            "encoro|lac|balsa)|urtegia$")
_FILTERS = ('["natural"="water"]', '["landuse"="reservoir"]')
SPAIN_RESERVOIRS_QUERY = (
    '[out:json][timeout:300];\narea["ISO3166-1"="ES"][admin_level=2]->.es;\n(\n'
    + "".join(f'  {t}{f}["{tag}"~"{_NAME_RE}",i](area.es);\n'
              for f in _FILTERS for tag in ("name", "name:es") for t in ("way", "relation"))
    + ");\nout body geom;")

# Connectors after the prefix, Galician and Catalan plurals included ("Encoro das Portas",
# "Encoro dos Peares", "Pantà dels Guiamets").
_PREFIX = re.compile(r"^(embalse|pantano|presa|lago|laguna|ibon|estany|panta|embassament|"
                     r"encoro|lac|balsa)( de| del| d'| da| do| das| dos| dels| de les| des)?\s+")
_SUFFIX = re.compile(r"\s*(ko)?\s*urtegia$")
_ARTICLE = re.compile(r"^(la|el|los|las|l'|lo|a|o|os|as)\s+")
_ABBREV = {"nª sª": "nuestra señora", "ntra. sra.": "nuestra señora", "pto.": "puerto",
           "sta.": "santa", "sto.": "santo", "san.": "santo", "s.": "san"}
_ABBREV_WORDS = {"sta": "santa", "sto": "santo", "pto": "puerto"}  # without the dot
_ROMAN = re.compile(r"\s+(i|ii|iii|iv)$")
# Words left out of the loose key: connectors and articles of the languages of Spain.
_STOPWORDS = {"de", "del", "la", "el", "los", "las", "lo", "d", "da", "do", "das", "dos",
              "dels", "les", "des", "l"}


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]+", " ", t)).strip()


def _clean(name: str) -> str:
    t = _fold(name)
    t = _SUFFIX.sub("", _PREFIX.sub("", t))
    return _ARTICLE.sub("", t).strip()


def match_key(name: str) -> str:
    """Comparable form of a reservoir name: 'Embalse de La Serena' and MITECO's
    'Serena, La' both give 'serena'."""
    raw = name.strip()
    if ", " in raw:  # MITECO writes the article last: "Breña II, La"
        base, article = raw.rsplit(", ", 1)
        raw = f"{article} {base}"
    return _clean(raw)


def miteco_keys(name: str) -> list[str]:
    """Every plausible OSM spelling of a MITECO name, most likely first. MITECO packs
    extra information in its names: 'Agrio (Aznalcollar)', 'Alsa - Mediajo',
    'Loteta (La)', 'Bachimaña (Lago)', 'Agavanzal, Nª Sª de'."""
    raw = name.strip()
    low = raw.lower()
    for abbr, full in _ABBREV.items():
        if abbr in low:
            i = low.index(abbr)
            raw = raw[:i] + full + raw[i + len(abbr):]
            low = raw.lower()
    keys = []

    def add(text: str) -> None:
        k = match_key(text)
        # Fragments like "nuestra senora de" would match unrelated lakes.
        if k and k not in keys and not k.endswith(" de") and len(k) > 2:
            keys.append(k)

    m = re.match(r"^(.*?)\s*\(\s*(.*?)\s*\)\s*$", raw)
    if m:
        main, inner = m.group(1).rstrip(" -,"), m.group(2)
        if _fold(inner) in ("la", "el", "los", "las"):
            add(f"{inner} {main}")
        elif _fold(inner) in ("lago", "lagos"):
            add(main)
        else:
            add(main)
            add(inner)
            add(f"{main} {inner}")
    words = raw.split()
    if any(_fold(w) in _ABBREV_WORDS for w in words):
        raw = " ".join(_ABBREV_WORDS.get(_fold(w), w) for w in words)
    if ", " in raw and raw.rstrip().endswith(" de"):  # "Agavanzal, Nuestra Señora de"
        base, rest = raw.rsplit(", ", 1)
        add(f"{rest} {base}")
    add(raw)
    for part in re.split(r"\s*-\s*|,|\s+[oó]\s+", re.sub(r"\(.*?\)", "", raw)):
        if len(_fold(part)) > 2:
            add(part)
    # Last resort: without a trailing number. MITECO names the reservoir after its current
    # dam ("Breña II", "Guadalcacín II"), OSM after the lake ("Embalse de La Breña").
    for k in list(keys):
        base = _ROMAN.sub("", k)
        if base != k and len(base) > 2 and base not in keys:
            keys.append(base)
    return keys


def loose_key(key: str) -> str:
    """A match key with spelling variants folded away, for a second chance: connectors
    dropped and words joined ("riba roja" = "ribarroja", "conde del guadalhorce" = "conde
    guadalhorce"), b = v and silent h, doubled letters single ("ulibarri" = "ullivarri"),
    final m = n ("abraham" = "abrahan")."""
    t = "".join(w for w in key.split() if w not in _STOPWORDS)
    t = t.replace("b", "v").replace("h", "")
    t = re.sub(r"(.)\1+", r"\1", t)
    return re.sub(r"m$", "n", t)


def osm_keys(tags: dict) -> list[str]:
    keys = []
    for tag in ("name", "name:es", "alt_name", "official_name", "old_name", "short_name"):
        for value in (tags.get(tag) or "").split(";"):
            k = match_key(value) if value.strip() else ""
            if k and k not in keys:
                keys.append(k)
    return keys


def display_name(miteco_name: str) -> str:
    """'Breña II, La' → 'La Breña II'."""
    if ", " in miteco_name:
        base, article = miteco_name.rsplit(", ", 1)
        if len(article) <= 4:
            return f"{article} {base}"
    return miteco_name


@dataclass
class OsmWater:
    ref: str  # "way/123" or "relation/456"
    name: str
    geometry: object  # shapely Polygon/MultiPolygon
    keys: tuple[str, ...] = ()


def _ring(points: list[dict]) -> list[tuple[float, float]]:
    return [(p["lon"], p["lat"]) for p in points]


def osm_polygons(payload: dict) -> list[OsmWater]:
    """Rebuild polygons from an Overpass 'out geom' answer: closed ways directly,
    multipolygon relations by joining their outer (minus inner) member ways."""
    from shapely.geometry import LineString, Polygon
    from shapely.ops import linemerge, polygonize, unary_union

    out = []
    for el in payload.get("elements", []):
        name = (el.get("tags") or {}).get("name")
        if not name:
            continue
        try:
            if el["type"] == "way":
                pts = _ring(el.get("geometry") or [])
                if len(pts) < 4 or pts[0] != pts[-1]:
                    continue
                geom = Polygon(pts)
            elif el["type"] == "relation":
                lines = {"outer": [], "inner": []}
                for m in el.get("members", []):
                    if m.get("type") == "way" and m.get("geometry"):
                        role = "inner" if m.get("role") == "inner" else "outer"
                        lines[role].append(LineString(_ring(m["geometry"])))
                if not lines["outer"]:
                    continue
                outer = unary_union(list(polygonize(linemerge(lines["outer"]))))
                inner = (unary_union(list(polygonize(linemerge(lines["inner"]))))
                         if lines["inner"] else None)
                geom = outer.difference(inner) if inner is not None else outer
            else:
                continue
        except (ValueError, TypeError):  # broken geometry in OSM: skip this object
            continue
        if not geom.is_valid:
            geom = geom.buffer(0)
        if geom.is_empty or geom.geom_type not in ("Polygon", "MultiPolygon"):
            continue
        out.append(OsmWater(f"{el['type']}/{el['id']}", name, geom,
                            tuple(osm_keys(el.get("tags") or {}))))
    return out


def fetch_spain_reservoirs(client: httpx.Client | None = None, *,
                           cache: JsonCache | None = None, refresh: bool = False) -> dict:
    cache = cache if cache is not None else JsonCache(settings.cache_dir / "overpass")
    key = cache.key(settings.overpass_url, SPAIN_RESERVOIRS_QUERY)
    if not refresh and (payload := cache.get(key, OVERPASS_TTL_S)) is not None:
        return payload
    own = client is None
    client = client or httpx.Client(timeout=360,
                                    headers={"User-Agent": "sinon-eo (github.com/Younety/sinon)"})
    try:
        resp = polite_request(client, "POST", settings.overpass_url,
                              data={"data": SPAIN_RESERVOIRS_QUERY}, throttle=_THROTTLE)
        payload = resp.json()
    finally:
        if own:
            client.close()
    cache.set(key, payload)
    return payload


def _miteco_rows(csv_path: Path) -> dict[str, dict]:
    """Latest capacity and the basin of each MITECO reservoir."""
    out: dict[str, dict] = {}
    with gzip.open(csv_path, "rt", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            cur = out.get(row["reservoir"])
            if cur is None or row["date"] > cur["date"]:
                out[row["reservoir"]] = row
    return out


MANUAL_MATCHES = Path(__file__).with_name("miteco_osm_es.csv")


def manual_matches(path: Path = MANUAL_MATCHES) -> dict[str, list[str]]:
    """MITECO name -> OSM refs, checked by hand (place and basin), for names no rule can
    match safely: homonyms in different basins ("Castro", Duero, and "Castro, El", Tajo),
    or OSM names that only contain MITECO's ("Castrelo" = "Castrelo de Miño")."""
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as f:
        return {r["miteco_name"]: r["osm_refs"].split() for r in csv.DictReader(f)}


@dataclass
class ImportReport:
    added_or_updated: list[str]
    unmatched: list[str]


def import_spain_reservoirs(db: SiteDB, miteco_csv: Path, osm_payload: dict,
                            *, join_km: float = 25.0,
                            manual: dict[str, list[str]] | None = None) -> ImportReport:
    """One site per MITECO reservoir found in OpenStreetMap. OSM often splits a large
    reservoir into several polygons (one per arm or per province): the parts with the
    same name within `join_km` of the largest are merged into one outline.

    Matching, in order: the hand-checked list (`manual`, default `manual_matches()`), exact
    name keys, then loose keys (see loose_key) for a single unused lake. An OSM lake never
    goes to two MITECO names."""
    from shapely.geometry import mapping
    from shapely.ops import unary_union

    by_key: dict[str, list[OsmWater]] = {}
    by_loose: dict[str, list[OsmWater]] = {}
    by_ref: dict[str, OsmWater] = {}
    waters = osm_polygons(osm_payload)
    for w in waters:
        by_ref[w.ref] = w
    for w in waters:
        for k in w.keys or (match_key(w.name),):
            by_key.setdefault(k, []).append(w)
            by_loose.setdefault(loose_key(k), []).append(w)

    rows = _miteco_rows(miteco_csv)
    manual = manual_matches() if manual is None else manual
    pinned = {n: [by_ref[r] for r in refs if r in by_ref]
              for n, refs in manual.items() if n in rows}
    pinned = {n: parts for n, parts in pinned.items() if parts}
    taken = {w.ref for parts in pinned.values() for w in parts}
    found: dict[str, list[OsmWater]] = {}
    for name in sorted(set(rows) - set(pinned)):
        parts = next((by_key[k] for k in miteco_keys(name) if k in by_key), None)
        parts = [w for w in parts or [] if w.ref not in taken]
        if parts:
            found[name] = parts
    # One OSM lake, several MITECO names: a dam replaced by a higher one keeps its old
    # series ("Breña, La" 1988-2009 then "Breña II, La", same lake): the lake goes to the
    # name reported last. Two names still reported are homonyms ("Pena" and "Peña, La",
    # 100 km apart): neither gets it, the hand-checked list must say which lake is which.
    claims: dict[str, list[str]] = {}
    for name, parts in found.items():
        for w in parts:
            claims.setdefault(w.ref, []).append(name)
    ambiguous: set[str] = set()
    contested: set[str] = set()
    for ref, names in claims.items():
        if len(names) > 1:
            latest = max(rows[n]["date"] for n in names)
            winners = [n for n in names if rows[n]["date"] == latest]
            if len(winners) > 1:  # homonyms: kept out of the loose pass below too
                ambiguous |= set(names)
                contested.add(ref)
            for n in names:
                if n not in winners or len(winners) > 1:
                    found.pop(n, None)
    found.update(pinned)
    # Second chance with loose keys, only for a single lake (one OSM name, possibly split
    # in parts) that no exactly matched reservoir already uses.
    used = {w.ref for parts in found.values() for w in parts} | contested
    for name in sorted(set(rows) - set(found) - ambiguous):
        for k in miteco_keys(name):
            parts = [w for w in by_loose.get(loose_key(k), []) if w.ref not in used]
            if parts and len({match_key(w.name) for w in parts}) == 1:
                found[name] = parts
                used |= {w.ref for w in parts}
                break

    done, unmatched = [], []
    for name, row in sorted(rows.items()):
        parts = found.get(name)
        if not parts:
            unmatched.append(name)
            continue
        parts.sort(key=lambda w: w.geometry.area, reverse=True)
        main = parts[0].geometry
        reach = join_km / 111.0  # degrees, close enough for this purpose
        kept = [w for w in parts if w.geometry.distance(main) <= reach]
        outline = unary_union([w.geometry for w in kept])
        capacity = float(row["capacity_hm3"]) if row.get("capacity_hm3") else None
        site = Site(name=display_name(name), kind="reservoir", geometry=mapping(outline),
                    outline_source="osm", country="ES",
                    attributes={"capacity": capacity, "capacity_unit": "hm3",
                                "basin": row.get("basin") or None, "miteco_name": name,
                                # Dropped in 0.3: MITECO's flag is not "has a power plant".
                                "hydropower": None})
        site_id = db.upsert_site(site, source="miteco", source_ref=name, url=MITECO_URL,
                                 licence="Public data (MITECO), provisional")
        for w in kept:
            db.add_source(site_id, source="osm", source_ref=w.ref, licence=OSM_LICENCE,
                          url=f"https://www.openstreetmap.org/{w.ref}")
        done.append(name)
    return ImportReport(done, unmatched)
