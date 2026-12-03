"""Backends built on STAC APIs (SpatioTemporal Asset Catalog).

Plain HTTP calls through httpx rather than pystac-client: the /search endpoint is a
standard, and keeping the dependency list short makes SinoN easier to install.
"""

from __future__ import annotations

import time
from datetime import date, datetime, timezone
from typing import ClassVar

import httpx

from sinon.cache import JsonCache, Throttle, polite_request, search_ttl
from sinon.config import settings
from sinon.data.backends.base import (
    JRC_GSW,
    SENTINEL_1_GRD,
    SENTINEL_2_L2A,
    SENTINEL_5P_NO2,
    CollectionSpec,
    DataBackend,
    SceneRef,
)
from sinon.data.overpass import BBox

USER_AGENT = "sinon-eo (github.com/Younety/sinon)"
PAGE_SIZE = 100


def _parse_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class StacBackend(DataBackend):
    url: str
    # One request every 0.5 s per catalogue at most.
    min_interval_s: float = 0.5

    def __init__(self, client: httpx.Client | None = None, *, cache: JsonCache | None = None,
                 refresh: bool = False) -> None:
        self._client = client or httpx.Client(timeout=60, headers={"User-Agent": USER_AGENT})
        self._cache = cache if cache is not None else JsonCache(settings.cache_dir / "stac")
        self._refresh = refresh
        self._throttle = Throttle(self.min_interval_s)

    def _search_body(self, spec: CollectionSpec, bbox: BBox, start: date, end: date,
                     max_cloud_cover: float | None, limit: int) -> dict:
        body: dict = {
            "collections": [spec.native_id],
            "bbox": [bbox.west, bbox.south, bbox.east, bbox.north],
            "datetime": f"{start.isoformat()}T00:00:00Z/{end.isoformat()}T23:59:59Z",
            "limit": limit,
            "sortby": [{"field": "properties.datetime", "direction": "desc"}],
        }
        filters = []
        if spec.cql2_filter:
            filters.append(spec.cql2_filter)
        if max_cloud_cover is not None and spec.supports_cloud_cover:
            filters.append({"op": "<=", "args": [{"property": "eo:cloud_cover"}, max_cloud_cover]})
        if filters:
            body["filter-lang"] = "cql2-json"
            body["filter"] = filters[0] if len(filters) == 1 else {"op": "and", "args": filters}
        return body

    def search(self, collection, bbox, start, end, *, max_cloud_cover=None, limit=50):
        if collection not in self.collections:
            raise ValueError(f"{self.name} does not serve {collection!r}")
        if end < start:
            raise ValueError("end date is before start date")
        spec = self.collections[collection]
        # Catalogues cap a page at about 100 items: follow the "next" links until `limit`
        # scenes are collected, one cached request per page.
        body = self._search_body(spec, bbox, start, end, max_cloud_cover, min(limit, PAGE_SIZE))
        age_days = (datetime.now(timezone.utc).date() - end).days
        method, url = "POST", f"{self.url}/search"
        features: list[dict] = []
        while True:
            key = self._cache.key(url, body)
            payload = None if self._refresh else self._cache.get(key, search_ttl(age_days))
            if payload is None:
                kwargs = {"json": body} if method == "POST" else {}
                resp = polite_request(self._client, method, url, throttle=self._throttle, **kwargs)
                payload = resp.json()
                self._cache.set(key, payload)
            page = payload.get("features", [])
            features.extend(page)
            nxt = next((ln for ln in payload.get("links", []) if ln.get("rel") == "next"), None)
            if not page or nxt is None or len(features) >= limit:
                break
            method = nxt.get("method", "GET").upper()
            url = nxt["href"]
            if method == "POST":
                body = {**body, **nxt["body"]} if nxt.get("merge") else nxt.get("body", body)
            else:
                body = {"next": url}  # only used as the cache key
        payload = {"features": features[:limit]}
        scenes = []
        for feat in payload.get("features", []):
            props = feat.get("properties", {})
            scenes.append(
                SceneRef(
                    id=feat["id"],
                    collection=collection,
                    backend=self.name,
                    # Multi-year products (e.g. JRC GSW) give a range instead of a date.
                    acquired_at=_parse_datetime(props.get("datetime")
                                                or props.get("end_datetime")
                                                or props["start_datetime"]),
                    bbox=tuple(feat["bbox"]) if feat.get("bbox") else None,
                    cloud_cover=props.get("eo:cloud_cover"),
                    assets={k: a["href"] for k, a in feat.get("assets", {}).items() if "href" in a},
                    requester_pays=spec.requester_pays,
                    geometry=feat.get("geometry"),
                    properties=props,
                )
            )
        return scenes


class EarthSearch(StacBackend):
    """Element 84 Earth Search on AWS Open Data. No account needed."""

    name = "earth-search"
    url = "https://earth-search.aws.element84.com/v1"
    requires_account = False
    collections: ClassVar[dict[str, CollectionSpec]] = {
        SENTINEL_2_L2A: CollectionSpec("sentinel-2-l2a", supports_cloud_cover=True),
        # Sentinel-1 GRD sits in a requester-pays bucket: skipped unless allow_paid=True.
        SENTINEL_1_GRD: CollectionSpec("sentinel-1-grd", requester_pays=True),
    }


class PlanetaryComputer(StacBackend):
    """Microsoft Planetary Computer. Search is open; asset reads need a short-lived SAS
    token, which the public token endpoint issues without an account for most collections."""

    name = "planetary-computer"
    url = "https://planetarycomputer.microsoft.com/api/stac/v1"
    token_url = "https://planetarycomputer.microsoft.com/api/sas/v1/token"
    requires_account = False
    collections: ClassVar[dict[str, CollectionSpec]] = {
        SENTINEL_2_L2A: CollectionSpec("sentinel-2-l2a", supports_cloud_cover=True),
        SENTINEL_1_GRD: CollectionSpec("sentinel-1-grd"),
        SENTINEL_5P_NO2: CollectionSpec(
            "sentinel-5p-l2-netcdf",
            cql2_filter={"op": "=", "args": [{"property": "s5p:product_name"}, "no2"]},
        ),
        JRC_GSW: CollectionSpec("jrc-gsw"),
    }

    def __init__(self, client: httpx.Client | None = None, **kwargs) -> None:
        super().__init__(client, **kwargs)
        self._tokens: dict[str, tuple[str, float]] = {}

    def _token(self, native_id: str) -> str:
        cached = self._tokens.get(native_id)
        # Renew a minute early so a token never expires halfway through a download.
        if cached and cached[1] - 60 > time.time():
            return cached[0]
        resp = polite_request(self._client, "GET", f"{self.token_url}/{native_id}",
                              throttle=self._throttle)
        data = resp.json()
        expiry = _parse_datetime(data["msft:expiry"]).timestamp()
        self._tokens[native_id] = (data["token"], expiry)
        return data["token"]

    def sign(self, href: str, collection: str) -> str:
        if "blob.core.windows.net" not in href:
            return href
        token = self._token(self.collections[collection].native_id)
        return f"{href}{'&' if '?' in href else '?'}{token}"


class CopernicusDataSpace(StacBackend):
    """Official Copernicus Data Space Ecosystem catalogue. Downloads need a (free) account;
    used as a fallback and for openEO processing (see sinon.data.cdse)."""

    name = "cdse"
    url = "https://stac.dataspace.copernicus.eu/v1"
    requires_account = True
    collections: ClassVar[dict[str, CollectionSpec]] = {
        SENTINEL_2_L2A: CollectionSpec("sentinel-2-l2a", supports_cloud_cover=True),
        SENTINEL_1_GRD: CollectionSpec("sentinel-1-grd"),
    }
