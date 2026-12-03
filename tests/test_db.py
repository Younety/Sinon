import csv
import gzip
import json
from datetime import date

import pytest

pytest.importorskip("shapely")

from sinon.db import Observation, Site, SiteDB, default_path, slugify
from sinon.db.importers import (
    display_name,
    import_spain_reservoirs,
    match_key,
    miteco_keys,
    osm_keys,
    osm_polygons,
)


def square(w, s, size=0.1):
    return {"type": "Polygon", "coordinates": [[[w, s], [w + size, s], [w + size, s + size],
                                                [w, s + size], [w, s]]]}


def test_database_lives_in_settings_path(tmp_path):
    assert default_path() == tmp_path / "sites.db"
    with SiteDB() as db:
        assert db.path.exists()


def test_upsert_is_idempotent_and_keeps_verified_outline(tmp_path):
    with SiteDB() as db:
        site = Site("Embalse Test", "reservoir", square(-3, 40), "osm", country="ES",
                    attributes={"capacity": 100, "capacity_unit": "hm3"})
        a = db.upsert_site(site, source="miteco", source_ref="Test")
        b = db.upsert_site(site, source="miteco", source_ref="Test")
        assert a == b and db.count() == {"reservoir": 1}
        stored = db.get(a)
        assert stored.slug == "embalse-test-es" and stored.tags == ["agriculture", "energy",
                                                                   "water"]
        assert 90 < stored.area_km2 < 100  # 0.1° x 0.1° at 40° N
        db.set_verified(a)
        db.upsert_site(Site("Renamed", "reservoir", square(5, 40), "osm"), source="miteco",
                       source_ref="Test")
        assert db.get(a).name == "Embalse Test"  # a checked site is not overwritten
        assert db.get("miteco:Test").id == a


def test_search_filters_and_bbox():
    with SiteDB() as db:
        db.upsert_site(Site("Lac de Sainte-Croix", "reservoir", square(6.1, 43.7), "osm",
                            country="FR"), source="osm", source_ref="way/1")
        db.upsert_site(Site("Rotterdam crude", "oil_terminal", square(4.0, 51.9), "osm",
                            country="NL"), source="osm", source_ref="way/2")
        assert [s.name for s in db.search(text="sainte croix")] == ["Lac de Sainte-Croix"]
        assert [s.kind for s in db.search(tag="finance")] == ["oil_terminal"]
        assert [s.country for s in db.search(bbox=(3.9, 51.8, 4.5, 52.1))] == ["NL"]
        assert db.search(country="es") == []
        with pytest.raises(ValueError):
            db.upsert_site(Site("x", "spaceport", square(0, 0), "osm"), source="a", source_ref="b")


def test_observations_upsert_and_versioning():
    with SiteDB() as db:
        sid = db.upsert_site(Site("L", "lake", square(0, 0), "user"), source="user",
                             source_ref="l")
        obs = [Observation(sid, "water_area", date(2025, 1, d), 10.0 + d, "km2", "sinon",
                           "0.2.0", method={"mask": "water"}) for d in (1, 2)]
        db.add_observations(obs)
        db.add_observations([Observation(sid, "water_area", date(2025, 1, 1), 99.0, "km2",
                                         "sinon", "0.2.0")])  # same key: replaced
        db.add_observations([Observation(sid, "water_area", date(2025, 1, 1), 50.0, "km2",
                                         "sinon", "0.3.0")])  # new version: added
        rows = db.observations(sid, "water_area", algorithm_version="0.2.0")
        assert [(o.observed_on.day, o.value) for o in rows] == [(1, 99.0), (2, 12.0)]
        assert len(db.observations(sid, "water_area")) == 3
        db.delete_site(sid)
        assert db.observations(sid, "water_area") == []  # cascade


def test_geojson_round_trip(tmp_path):
    with SiteDB() as db:
        db.upsert_site(Site("DC Campus", "datacenter", square(2, 48, 0.01), "user",
                            country="FR", attributes={"power_mw": 120}), source="user",
                       source_ref="dc")
        assert db.export_geojson(tmp_path / "out.geojson") == 1
    feat = json.loads((tmp_path / "out.geojson").read_text(encoding="utf-8"))["features"][0]
    assert feat["properties"]["power_mw"] == 120 and feat["properties"]["kind"] == "datacenter"
    with SiteDB(tmp_path / "other.db") as other:
        assert other.import_geojson(tmp_path / "out.geojson") == 1
        assert other.import_geojson(tmp_path / "out.geojson") == 1  # idempotent
        (site,) = other.search()
        assert site.attributes["power_mw"] == 120 and site.sources[0]["source"] == "user"


def test_reservoir_names_match_between_miteco_and_osm():
    assert match_key("Serena, La") == match_key("Embalse de La Serena") == "serena"
    assert match_key("Buendía") == match_key("Embalse de Buendia") == "buendia"
    assert match_key("Breña II, La") == match_key("Embalse de la Breña II")
    assert display_name("Breña II, La") == "La Breña II"
    assert miteco_keys("Agrio (Aznalcollar)")[:2] == ["agrio", "aznalcollar"]
    assert miteco_keys("Loteta (La)") == ["loteta", "loteta la"]
    assert "nuestra senora de agavanzal" in miteco_keys("Agavanzal, Nª Sª de")
    assert "nuestra senora de" not in miteco_keys("Agavanzal, Nª Sª de")
    assert "mediajo" in miteco_keys("Alsa - Mediajo")
    assert osm_keys({"name": "Ullibarri-Gamboako urtegia",
                     "name:es": "Embalse de Ullíbarri-Gamboa"}) == ["ullibarri gamboa"]
    assert match_key("Pantà de Sau") == match_key("Encoro de Sau") == "sau"
    assert slugify("La Breña II") == "la-brena-ii"


def ring(coords):
    return [{"lon": x, "lat": y} for x, y in coords]


def test_import_spain_reservoirs_merges_split_lakes(tmp_path):
    csv_path = tmp_path / "miteco.csv.gz"
    with gzip.open(csv_path, "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "basin", "reservoir", "capacity_hm3", "volume_hm3", "hydro"])
        w.writerow(["2025-01-01", "Tajo", "Buendía", "1639", "500", "1"])
        w.writerow(["2025-01-08", "Tajo", "Buendía", "1705", "510", "1"])
        w.writerow(["2025-01-08", "Guadiana", "Serena, La", "3219", "2000", "1"])
        w.writerow(["2025-01-08", "Ebro", "Nowhere", "10", "5", "0"])
    a = [(-2.8, 40.4), (-2.7, 40.4), (-2.7, 40.5), (-2.8, 40.5), (-2.8, 40.4)]
    b = [(-2.7, 40.4), (-2.65, 40.4), (-2.65, 40.45), (-2.7, 40.45), (-2.7, 40.4)]
    far = [(1.0, 42.0), (1.01, 42.0), (1.01, 42.01), (1.0, 42.01), (1.0, 42.0)]
    payload = {"elements": [
        {"type": "way", "id": 1, "tags": {"name": "Embalse de Buendía"}, "geometry": ring(a)},
        {"type": "way", "id": 2, "tags": {"name": "Embalse de Buendia"}, "geometry": ring(b)},
        {"type": "way", "id": 3, "tags": {"name": "Embalse de Buendía"}, "geometry": ring(far)},
        {"type": "relation", "id": 9, "tags": {"name": "Embalse de La Serena"}, "members": [
            {"type": "way", "role": "outer", "geometry": ring(a[:3])},
            {"type": "way", "role": "outer", "geometry": ring(a[2:])}]},
    ]}
    assert len(osm_polygons(payload)) == 4
    with SiteDB() as db:
        rep = import_spain_reservoirs(db, csv_path, payload)
        assert rep.unmatched == ["Nowhere"]
        bu = db.get("miteco:Buendía")
        assert bu.attributes["capacity"] == 1705 and bu.attributes["basin"] == "Tajo"
        assert {s["source_ref"] for s in bu.sources} == {"Buendía", "way/1", "way/2"}
        assert bu.geometry["type"] == "Polygon"  # the two touching parts form one outline
        assert db.get("miteco:Serena, La").name == "La Serena"
        import_spain_reservoirs(db, csv_path, payload)
        assert db.count() == {"reservoir": 2}


def test_series_values_are_saved_for_a_site():
    from sinon.analysis.series import SeriesPoint
    from sinon.cli import _store_series

    with SiteDB() as db:
        sid = db.upsert_site(Site("L", "lake", square(0, 0), "user"), source="user",
                             source_ref="l")
        site = db.get(sid)
    pts = [SeriesPoint(date(2025, 3, 1), "S2A_X", 5.0, 0.9, {"water": 10.0}, {"water": 11.0}),
           SeriesPoint(date(2025, 3, 6), "S2A_Y", 5.0, 1.0, {"water": 3.0}, {"water": 3.0},
                       outlier={"water": True})]
    assert _store_series(site, pts, "water", {"resolution_m": 10}) == 2
    with SiteDB() as db:
        filled = db.observations(sid, "water_area")
        observed = db.observations(sid, "water_area_observed")
    assert [o.value for o in filled] == [11.0, 3.0] and [o.value for o in observed] == [10.0, 3.0]
    assert filled[1].quality == "outlier" and filled[0].method["resolution_m"] == 10
