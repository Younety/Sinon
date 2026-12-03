import httpx
import pytest

from sinon.reference.hydroweb import HydrowebSource, parse_series, stations_from_search

FILE = """lake=brokopondo;country=Suriname;lat=4.7;lon=-55;type=operational
#
# (4): heigth above surface of ref (m)
#
2010.58029871 ; 2010/07/31 ; 19:25 ;    47.37 ;      0.1 ;  1359.47 ;     0.00 ;  ;
2026.91389460 ; 2026/11/30 ; 13:43 ;     43.8 ;      0.2 ;  1055.53 ;    -4.30 ; s3B ;
bad line ; x ; y ; z
"""

SEARCH = {"features": [{
    "id": "L_brokopondo@hysope2:abc:V1",
    "geometry": {"type": "Point", "coordinates": [-55.0, 4.7]},
    "properties": {"end_datetime": "2026-11-30T13:43:00Z"},
    "assets": {"hydroprd_L_brokopondo.txt": {
        "href": "https://hydroweb.example/files/1?token=SECRET-WITH-EMAIL"}}}]}


def test_parse_keeps_dated_heights():
    r = parse_series(FILE)
    assert [(x.day.isoformat(), x.value, x.unit, x.nature) for x in r] == [
        ("2010-07-31", 47.37, "m", "level"), ("2026-11-30", 43.8, "m", "level")]


def test_station_list_drops_the_token():
    (st,) = stations_from_search(SEARCH["features"])
    assert st["ref"] == "brokopondo" and st["file"] == "https://hydroweb.example/files/1"
    assert "SECRET" not in str(st)


def test_source_uses_the_key_header_and_caches(tmp_path):
    seen = []

    def handler(request):
        seen.append((request.method, str(request.url), request.headers.get("X-API-Key")))
        if request.url.path.endswith("/search"):
            return httpx.Response(200, json=SEARCH)
        return httpx.Response(200, text=FILE)

    client = httpx.Client(transport=httpx.MockTransport(handler),
                          headers={"X-API-Key": "k"})
    src = HydrowebSource(tmp_path, api_key="k", client=client)
    assert [h.ref for h in src.find_sites("Brokopondo")] == ["brokopondo"]
    assert len(src.series("brokopondo")) == 2
    assert len(src.series("brokopondo")) == 2  # second call from the cache
    assert [m for m, _, _ in seen] == ["POST", "GET"] and all(k == "k" for *_, k in seen)
    cached = "".join(p.read_text(encoding="utf-8") for p in tmp_path.rglob("*.json"))
    assert "SECRET" not in cached
    with pytest.raises(LookupError):
        src.series("nowhere")


def test_without_key_the_message_says_how_to_get_one(tmp_path):
    with pytest.raises(LookupError, match="SINON_HYDROWEB_API_KEY"):
        HydrowebSource(tmp_path, api_key="").stations()
