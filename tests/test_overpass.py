import httpx
import pytest

from sinon.data.overpass import BBox, build_query, discover, parse_elements


def test_bbox_rejects_inverted_coordinates():
    with pytest.raises(ValueError):
        BBox(5.0, 52.0, 4.0, 51.0)


def test_query_uses_overpass_axis_order():
    q = build_query("oil_tank", BBox(4.0, 51.85, 4.5, 52.0))
    assert "(51.85,4.0,52.0,4.5)" in q
    assert '"man_made"="storage_tank"' in q
    assert q.rstrip().endswith("out center tags;")


def test_unknown_kind_is_rejected():
    with pytest.raises(ValueError):
        build_query("spaceport", BBox(0, 0, 1, 1))


def test_parse_elements_handles_nodes_and_ways():
    payload = {
        "elements": [
            {"type": "node", "id": 1, "lat": 51.9, "lon": 4.1, "tags": {"name": "Tank A"}},
            {"type": "way", "id": 2, "center": {"lat": 51.95, "lon": 4.2}, "tags": {}},
            {"type": "way", "id": 3, "tags": {}},  # no center: skipped
        ]
    }
    cands = parse_elements(payload)
    assert [c.source_ref for c in cands] == ["node/1", "way/2"]
    assert cands[0].name == "Tank A"
    assert cands[1].name == "way/2"


def test_discover_with_mocked_api():
    def handler(request: httpx.Request) -> httpx.Response:
        assert b"storage_tank" in request.content
        return httpx.Response(200, json={"elements": [
            {"type": "way", "id": 42, "center": {"lat": 51.9, "lon": 4.3}, "tags": {"content": "oil"}}
        ]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cands = discover("oil_tank", BBox(4.0, 51.85, 4.5, 52.0), client=client)
    assert len(cands) == 1 and cands[0].tags["content"] == "oil"
