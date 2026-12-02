import json
from datetime import date

import httpx
import pytest

from sinon.data.backends import (
    SENTINEL_1_GRD,
    SENTINEL_2_L2A,
    SENTINEL_5P_NO2,
    choose_backend,
    get_backend,
)
from sinon.data.backends.stac import EarthSearch, PlanetaryComputer
from sinon.data.overpass import BBox

ROTTERDAM = BBox(4.0, 51.85, 4.5, 52.0)

FEATURE = {
    "id": "S2B_31UET_20261120_0_L2A",
    "bbox": [3.9, 51.3, 5.5, 52.3],
    "properties": {"datetime": "2026-11-20T10:57:21.024000Z", "eo:cloud_cover": 12.5},
    "assets": {"visual": {"href": "https://sentinel-cogs.s3.amazonaws.com/x/TCI.tif"}},
}


def mock_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_free_backend_chosen_by_default():
    assert choose_backend(SENTINEL_2_L2A).name == "earth-search"
    # Earth Search's Sentinel-1 is requester-pays, so the free choice is Planetary Computer.
    assert choose_backend(SENTINEL_1_GRD).name == "planetary-computer"
    assert choose_backend(SENTINEL_5P_NO2).name == "planetary-computer"


def test_paid_and_account_backends_only_on_request():
    assert choose_backend(SENTINEL_1_GRD, allow_paid=True).name == "earth-search"
    with pytest.raises(LookupError):
        choose_backend("landsat-9")


def test_unknown_backend_name():
    with pytest.raises(ValueError):
        get_backend("google-earth")


def test_earth_search_request_and_parsing():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"features": [FEATURE]})

    backend = EarthSearch(client=mock_client(handler))
    scenes = backend.search(SENTINEL_2_L2A, ROTTERDAM, date(2026, 11, 1), date(2026, 11, 30),
                            max_cloud_cover=30)

    assert seen["url"].endswith("/v1/search")
    body = seen["body"]
    assert body["collections"] == ["sentinel-2-l2a"]
    assert body["bbox"] == [4.0, 51.85, 4.5, 52.0]
    assert body["datetime"] == "2026-11-01T00:00:00Z/2026-11-30T23:59:59Z"
    assert body["filter"]["args"][1] == 30

    (scene,) = scenes
    assert scene.backend == "earth-search" and scene.collection == SENTINEL_2_L2A
    assert scene.cloud_cover == 12.5
    assert scene.acquired_at.year == 2026 and scene.acquired_at.tzinfo is not None
    assert scene.assets["visual"].endswith("TCI.tif")


def test_no2_filter_and_no_cloud_filter():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"features": []})

    backend = PlanetaryComputer(client=mock_client(handler))
    backend.search(SENTINEL_5P_NO2, ROTTERDAM, date(2026, 11, 1), date(2026, 11, 2),
                   max_cloud_cover=10)
    body = seen["body"]
    assert body["collections"] == ["sentinel-5p-l2-netcdf"]
    # Cloud cover does not apply to S5P; only the product filter remains.
    assert body["filter"] == {"op": "=", "args": [{"property": "s5p:product_name"}, "no2"]}


def test_planetary_computer_signs_and_caches_token():
    calls = {"token": 0}

    def handler(request):
        if "/sas/v1/token/" in str(request.url):
            calls["token"] += 1
            return httpx.Response(200, json={"token": "sv=abc&sig=xyz",
                                             "msft:expiry": "2099-01-01T00:00:00Z"})
        return httpx.Response(404)

    backend = PlanetaryComputer(client=mock_client(handler))
    href = "https://sentinel2l2a01.blob.core.windows.net/sentinel2-l2/x/B04.tif"
    assert backend.sign(href, SENTINEL_2_L2A) == href + "?sv=abc&sig=xyz"
    backend.sign(href, SENTINEL_2_L2A)
    assert calls["token"] == 1
    # Non-Azure URLs are returned untouched.
    assert backend.sign("https://example.com/a.tif", SENTINEL_2_L2A) == "https://example.com/a.tif"


def test_invalid_requests_rejected():
    backend = EarthSearch(client=mock_client(lambda r: httpx.Response(200, json={})))
    with pytest.raises(ValueError):
        backend.search(SENTINEL_5P_NO2, ROTTERDAM, date(2026, 1, 1), date(2026, 1, 2))
    with pytest.raises(ValueError):
        backend.search(SENTINEL_2_L2A, ROTTERDAM, date(2026, 1, 2), date(2026, 1, 1))
