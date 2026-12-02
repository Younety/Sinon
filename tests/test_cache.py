import json
from datetime import date

import httpx
import pytest

from sinon.cache import JsonCache, polite_request, search_ttl
from sinon.data.backends import SENTINEL_2_L2A
from sinon.data.backends.stac import EarthSearch
from sinon.data.overpass import BBox, discover

AREA = BBox(4.0, 51.85, 4.5, 52.0)


def counting_client(payload):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=payload)

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


def test_json_cache_roundtrip_and_ttl(tmp_path, monkeypatch):
    cache = JsonCache(tmp_path)
    key = cache.key("a", {"b": 1})
    assert key == cache.key("a", {"b": 1})  # stable
    cache.set(key, {"x": 1})
    assert cache.get(key, ttl_s=60) == {"x": 1}
    import time
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 3600)
    assert cache.get(key, ttl_s=60) is None  # expired


def test_same_overpass_query_hits_server_once():
    client, calls = counting_client({"elements": []})
    discover("oil_tank", AREA, client=client)
    discover("oil_tank", AREA, client=client)
    assert calls["n"] == 1
    discover("oil_tank", AREA, client=client, refresh=True)
    assert calls["n"] == 2


def test_same_stac_search_hits_server_once():
    client, calls = counting_client({"features": []})
    backend = EarthSearch(client=client)
    for _ in range(3):
        backend.search(SENTINEL_2_L2A, AREA, date(2025, 1, 1), date(2025, 1, 31))
    assert calls["n"] == 1
    # A different request is not served from the cache.
    backend.search(SENTINEL_2_L2A, AREA, date(2025, 2, 1), date(2025, 2, 28))
    assert calls["n"] == 2


def test_backs_off_on_429_then_succeeds():
    responses = [httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(503),
                 httpx.Response(200, json={"ok": True})]
    client = httpx.Client(transport=httpx.MockTransport(lambda r: responses.pop(0)))
    waits = []
    resp = polite_request(client, "GET", "https://example.org", sleep=waits.append)
    assert resp.json() == {"ok": True}
    assert waits == [3.0, 4.0]  # Retry-After honoured, then exponential backoff


def test_gives_up_after_max_attempts():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    with pytest.raises(httpx.HTTPStatusError):
        polite_request(client, "GET", "https://example.org", max_attempts=2, sleep=lambda s: None)


def test_recent_periods_expire_sooner():
    assert search_ttl(2) < search_ttl(60)


def test_cache_files_are_plain_json(isolated_cache):
    client, _ = counting_client({"elements": [{"type": "node", "id": 1, "lat": 1, "lon": 2}]})
    discover("oil_tank", AREA, client=client)
    (path,) = (isolated_cache / "overpass").rglob("*.json")
    assert json.loads(path.read_text())["elements"][0]["id"] == 1
