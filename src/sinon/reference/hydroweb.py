"""Hydroweb (Theia / CNES, LEGOS, CLS): water level of about 400 large lakes and reservoirs
worldwide, measured by satellite radar altimetry, updated a few days after each pass.
Licence Etalab 2.0 (Licence Ouverte).

Downloading needs a free hydroweb.next account and its API key (SINON_HYDROWEB_API_KEY in
.env). Only the water level is used for validation: it is measured independently of any
image. Hydroweb's area column comes from a level-area relation, so it is not an independent
check of what Sentinel-2 sees.

Privacy: the catalogue's answers embed a token that carries the account's e-mail address.
Nothing raw is stored: only the station list (name, place, file path without token) and the
time series files themselves.

Crétaux J.-F. et al. (2011). SOLS: a lake database to monitor in near real time water level
and storage variations from remote sensing data. Advances in Space Research 47, 1497-1507.
https://doi.org/10.24400/329360/HYDROWEB_WATER_LEVEL
"""

from __future__ import annotations

import unicodedata
from datetime import date
from pathlib import Path

import httpx

from sinon.cache import JsonCache, Throttle, polite_request
from sinon.reference.base import LEVEL, ReferenceSource, RefReading, RefSite

API = "https://hydroweb.next.theia-land.fr/api/v1/rs-catalog"
COLLECTION = "HYDROWEB_LAKES_OPE"
USER_AGENT = "sinon-eo (github.com/Younety/sinon)"
STATIONS_TTL_S = 30 * 86400
SERIES_TTL_S = 3 * 86400  # operational lakes are updated a few days after each pass
_THROTTLE = Throttle(1.0)


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return " ".join(text.replace("_", " ").replace("-", " ").split())


def parse_series(text: str) -> list[RefReading]:
    """Hydroweb lake file: '#' header, then 'decimal year ; yyyy/mm/dd ; hh:mm ; height (m) ;
    std (m) ; area ; volume ; mission' per line. Returns the heights."""
    out = []
    for line in text.splitlines():
        if not line.strip() or line.startswith(("#", "lake=")):
            continue
        parts = [p.strip() for p in line.split(";")]
        if len(parts) < 4:
            continue
        try:
            y, m, d = (int(x) for x in parts[1].split("/"))
            out.append(RefReading(date(y, m, d), float(parts[3]), "m", LEVEL))
        except ValueError:
            continue
    return sorted(out, key=lambda r: r.day)


def stations_from_search(features: list[dict]) -> list[dict]:
    """Keep only what SinoN needs from catalogue items; file paths lose their token."""
    out = []
    for f in features:
        name = f["id"].split("@")[0]
        name = name.removeprefix("L_")
        assets = list((f.get("assets") or {}).values())
        if not assets:
            continue
        lon, lat = f["geometry"]["coordinates"][:2]
        out.append({"ref": name, "lon": lon, "lat": lat,
                    "file": assets[0]["href"].split("?", 1)[0],
                    "end": f.get("properties", {}).get("end_datetime")})
    return sorted(out, key=lambda s: s["ref"])


class HydrowebSource(ReferenceSource):
    id = "hydroweb"
    name = "Hydroweb (Theia/CNES)"
    licence = "Etalab 2.0 (Licence Ouverte)"
    attribution = ("Hydroweb, Theia/CNES - LEGOS - CLS, satellite altimetry, "
                   "doi:10.24400/329360/HYDROWEB_WATER_LEVEL, Etalab 2.0")
    coverage = None  # worldwide
    natures = (LEVEL,)

    def __init__(self, cache_dir: Path = Path("cache"), api_key: str | None = None,
                 client: httpx.Client | None = None) -> None:
        super().__init__(cache_dir)
        if api_key is None:
            from sinon.config import settings

            api_key = settings.hydroweb_api_key
        self.api_key = api_key
        self._client = client
        self.cache = JsonCache(cache_dir / "reference" / "hydroweb")

    def _http(self) -> httpx.Client:
        if not self.api_key:
            raise LookupError("Hydroweb needs a free account: create one on "
                              "hydroweb.next.theia-land.fr and put its API key in .env as "
                              "SINON_HYDROWEB_API_KEY")
        if self._client is None:
            self._client = httpx.Client(timeout=120, follow_redirects=True, headers={
                "User-Agent": USER_AGENT, "X-API-Key": self.api_key})
        return self._client

    def stations(self, *, refresh: bool = False) -> list[dict]:
        key = JsonCache.key("stations", COLLECTION)
        cached = None if refresh else self.cache.get(key, STATIONS_TTL_S)
        if cached is not None:
            return cached
        _THROTTLE.wait()
        resp = polite_request(self._http(), "POST", f"{API}/stac/search",
                              json={"collections": [COLLECTION], "limit": 1000})
        resp.raise_for_status()
        stations = stations_from_search(resp.json()["features"])
        self.cache.set(key, stations)
        return stations

    def update(self, *, refresh: bool = False) -> None:
        self.stations(refresh=refresh)

    def find_sites(self, query: str) -> list[RefSite]:
        q = _fold(query)
        st = self.stations()
        exact = [s for s in st if _fold(s["ref"]) == q]
        hits = exact or [s for s in st if q in _fold(s["ref"])]
        return [RefSite(self.id, s["ref"], s["ref"].replace("_", " ").title(),
                        {"lon": s["lon"], "lat": s["lat"], "last_reading": s["end"]})
                for s in hits]

    def series(self, ref: str) -> list[RefReading]:
        station = next((s for s in self.stations() if s["ref"] == ref), None)
        if station is None:
            raise LookupError(f"no lake {ref!r} in Hydroweb's operational lakes "
                              "(`sinon reference search --source hydroweb NAME`)")
        key = JsonCache.key("series", ref)
        text = self.cache.get(key, SERIES_TTL_S)
        if text is None:
            _THROTTLE.wait()
            resp = polite_request(self._http(), "GET", station["file"])
            resp.raise_for_status()
            text = resp.text
            self.cache.set(key, text)
        return parse_series(text)

