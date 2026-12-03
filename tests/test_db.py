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
    loose_key,
    manual_matches,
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
    # Galician and Catalan plural connectors, abbreviations without a dot, "A ó B" names.
    assert match_key("Encoro das Portas") == match_key("Portas, Las") == "portas"
    assert match_key("Pantà dels Guiamets") == "guiamets"
    assert miteco_keys("Sta Uxia") == ["santa uxia"]
    assert miteco_keys("San. Estevo") == ["santo estevo"]
    assert {"tremp", "talarn"} <= set(miteco_keys("Tremp ó Talárn"))
    assert miteco_keys("Breña II, La") == ["brena ii", "brena"]  # numeral dropped last


def test_loose_key_folds_spelling_variants():
    assert loose_key("riba roja") == loose_key("ribarroja")
    assert loose_key("conde del guadalhorce") == loose_key("conde guadalhorce")
    assert loose_key("ullivarri") == loose_key("ulibarri")
    assert loose_key("torre de abraham") == loose_key("torre de abrahan")
    assert loose_key("rio covo") == loose_key("riocobo")
    assert loose_key("serena") != loose_key("sereno")


def test_manual_matches_file_is_shipped_and_readable():
    manual = manual_matches()
    assert manual["Castro"] != manual["Castro, El"]  # homonyms in two basins
    assert all(r.startswith(("way/", "relation/")) for refs in manual.values() for r in refs)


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


def _miteco_csv(path, rows):
    with gzip.open(path, "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "basin", "reservoir", "capacity_hm3", "volume_hm3", "hydro"])
        w.writerows(rows)
    return path


def _lake(osm_id, name, west):
    sq = [(west, 40.0), (west + 0.05, 40.0), (west + 0.05, 40.05), (west, 40.05), (west, 40.0)]
    return {"type": "way", "id": osm_id, "tags": {"name": name}, "geometry": ring(sq)}


def test_one_lake_never_goes_to_two_reservoirs(tmp_path):
    csv_path = _miteco_csv(tmp_path / "m.csv.gz", [
        # A dam replaced by a higher one: the old series stops, the lake is the new one's.
        ["2009-12-22", "Guadalquivir", "Breña, La", "103", "50", "1"],
        ["2025-01-08", "Guadalquivir", "Breña II, La", "823", "400", "1"],
        # Homonyms still reported in two basins: neither gets a lake by name alone.
        ["2025-01-08", "Duero", "Castro", "27", "10", "1"],
        ["2025-01-08", "Tajo", "Castro, El", "8", "4", "1"],
        # Loose spelling match.
        ["2025-01-08", "Ebro", "Ribarroja", "210", "100", "1"],
    ])
    payload = {"elements": [_lake(1, "Embalse de la Breña", -5.0), _lake(2, "Embalse de Castro", -6.1),
                            _lake(3, "Pantà de Riba-roja", 0.3)]}
    with SiteDB() as db:
        rep = import_spain_reservoirs(db, csv_path, payload, manual={})
        assert sorted(rep.unmatched) == ["Breña, La", "Castro", "Castro, El"]
        assert {s["source_ref"] for s in db.get("miteco:Breña II, La").sources} >= {"way/1"}
        assert {s["source_ref"] for s in db.get("miteco:Ribarroja").sources} >= {"way/3"}
        # The hand-checked list settles the homonyms.
        rep = import_spain_reservoirs(db, csv_path, payload, manual={"Castro": ["way/2"]})
        assert sorted(rep.unmatched) == ["Breña, La", "Castro, El"]
        assert {s["source_ref"] for s in db.get("miteco:Castro").sources} >= {"way/2"}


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


def test_lake_outline_covers_max_extent_but_not_nearby_ponds():
    import numpy as np
    from shapely.geometry import shape

    from sinon.aoi import AOI
    from sinon.data.fetch import Grid
    from sinon.data.overpass import BBox
    from sinon.db.outlines import lake_outline

    grid = Grid.for_bbox(BBox(-3.0, 40.0, -2.8, 40.15), 30.0)
    water = np.zeros((grid.height, grid.width), dtype=bool)
    h, w = water.shape
    water[h // 4: 3 * h // 4, w // 5: 3 * w // 5] = True  # lake at its record level
    water[h // 2 - 5: h // 2 + 5, w // 3: w // 3 + 10] = False  # island: never water
    water[10:20, -20:-10] = True  # a pond nearby, not connected
    # OSM traced the lake at a low level: a small polygon inside the maximum extent.
    osm = AOI(square(-2.95, 40.06, 0.03), "Embalse")
    res = lake_outline(osm, margin_m=250, extent=(water, grid))
    outline = shape(res.geometry)
    assert outline.contains(shape(osm.geometry))
    lon_pond = grid.west + (w - 15) * (grid.east - grid.west) / w
    lat_pond = grid.north - 15 * (grid.north - grid.south) / h
    from shapely.geometry import Point

    assert not outline.contains(Point(lon_pond, lat_pond))  # pond left out
    assert outline.geom_type == "Polygon" and not list(outline.interiors)  # island filled
    assert res.area_km2 > res.jrc_area_km2 > AOI(osm.geometry).area_km2
    assert res.source == "jrc_gsw_max_extent+osm+250m"


def test_edge_contact_flags_a_lake_larger_than_its_outline():
    import numpy as np

    from sinon.analysis.series import SeriesPoint, _edge_contact, touching_edge
    from sinon.aoi import AOI
    from sinon.data.fetch import Grid, MaskResult
    from sinon.data.overpass import BBox

    aoi = AOI.from_bbox(BBox(4.30, 51.90, 4.32, 51.91))
    grid = Grid.for_bbox(aoi.bbox, 10.0)
    shape_ = (grid.height, grid.width)
    inner = np.zeros(shape_, bool)
    inner[5:-5, 5:-5] = True  # lake well inside its outline
    full = np.ones(shape_, bool)  # record level: water up to the edge everywhere

    def pr(day, mask):
        return (SeriesPoint(date(2025, 1, day), "s", 0, 1.0, {"water": 1.0}),
                [MaskResult("water", None, 0, 1, grid.bounds, mask=mask, valid=full)])

    pairs = [pr(1, inner), pr(2, full)]
    _edge_contact(pairs, aoi, grid)
    points = [p for p, _ in pairs]
    assert points[0].edge_contact["water"] == 0.0
    assert points[1].edge_contact["water"] > 0.9
    assert touching_edge(points, "water") == [points[1]]


def test_jrc_extent_reads_the_extent_layer(tmp_path):
    """The download path itself, with a fake catalogue serving a local file."""
    import numpy as np
    import rasterio
    from rasterio.transform import from_bounds

    from sinon.data.backends import JRC_GSW, SceneRef
    from sinon.data.overpass import BBox
    from sinon.db.outlines import jrc_extent

    path = tmp_path / "extent.tif"
    data = np.zeros((1, 200, 200), dtype="uint8")
    data[0, 50:150, 50:150] = 1
    data[0, :10, :] = 255  # no data
    with rasterio.open(path, "w", driver="GTiff", width=200, height=200, count=1,
                       dtype="uint8", crs="EPSG:4326",
                       transform=from_bounds(-3.0, 40.0, -2.9, 40.1, 200, 200)) as dst:
        dst.write(data)

    class FakePC:
        def search(self, collection, bbox, start, end, limit=10):
            assert collection == JRC_GSW
            return [SceneRef(id="jrc", collection=JRC_GSW, backend="pc", acquired_at=None,
                             bbox=None, cloud_cover=None, assets={"extent": str(path)})]

        def sign(self, href, collection):
            return href

    water, _grid = jrc_extent(BBox(-3.0, 40.0, -2.9, 40.1), FakePC())
    assert 0.2 < water.mean() < 0.3  # the 100 x 100 block of a 200 x 200 tile


def test_extensions_keep_the_imported_outline_as_base(tmp_path):
    with SiteDB() as db:
        sid = db.upsert_site(Site("Lake", "lake", square(1, 40), "osm"), source="osm",
                             source_ref="way/9")
        db.set_outline(sid, square(1, 40, 0.2), "jrc_gsw_max_extent+osm+250m")
        st = db.get(sid)
        assert st.geometry == square(1, 40, 0.2)
        assert st.base_aoi().shape.equals(Site("x", "lake", square(1, 40), "osm").to_aoi().shape)
        db.set_outline(sid, square(2, 40), "user", base=True)  # the user's own outline
        assert db.get(sid).base_aoi().shape.bounds[0] == 2


def test_export_is_compact_rounded_and_can_be_simplified(tmp_path):
    import math

    # A circle with 2000 vertices, 1 km radius: simplified at 10 m it keeps a few dozen.
    ring_pts = [(1 + 0.009 * math.cos(t), 40 + 0.009 * math.sin(t))
                for t in (2 * math.pi * i / 2000 for i in range(2000))]
    circle = {"type": "Polygon", "coordinates": [[*ring_pts, ring_pts[0]]]}
    with SiteDB() as db:
        db.upsert_site(Site("Round", "lake", circle, "osm"), source="osm", source_ref="way/1")
        full, light = tmp_path / "full.geojson", tmp_path / "light.geojson"
        db.export_geojson(full)
        db.export_geojson(light, simplify_m=10)
    text = full.read_text(encoding="utf-8")
    assert "\n" not in text  # compact
    x = json.loads(text)["features"][0]["geometry"]["coordinates"][0][1][0]
    assert x == round(x, 6)
    n_light = len(json.loads(light.read_text(encoding="utf-8"))["features"][0]["geometry"]
                  ["coordinates"][0])
    assert 10 < n_light < 200


def test_reimport_keeps_an_extended_outline_unless_the_import_changed(tmp_path):
    with SiteDB() as db:
        lake = Site("Lake", "lake", square(1, 40), "osm", attributes={"capacity": 5})
        sid = db.upsert_site(lake, source="osm", source_ref="way/9")
        db.set_outline(sid, square(1, 40, 0.2), "jrc_gsw_max_extent+osm+250m")
        lake.attributes = {"capacity": 6}
        db.upsert_site(lake, source="osm", source_ref="way/9")  # same OSM outline
        st = db.get(sid)
        assert st.geometry == square(1, 40, 0.2) and st.outline_source.startswith("jrc")
        assert st.attributes["capacity"] == 6  # attributes still refreshed
        db.upsert_site(Site("Lake", "lake", square(1, 40, 0.15), "osm"), source="osm",
                       source_ref="way/9")  # OSM outline edited: start again from it
        st = db.get(sid)
        assert st.outline_source == "osm" and st.geometry == square(1, 40, 0.15)


def test_version_1_database_gets_base_outlines(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    with SiteDB(path) as db:
        a = db.upsert_site(Site("A", "lake", square(1, 40), "osm"), source="osm", source_ref="1")
        b = db.upsert_site(Site("B", "lake", square(3, 40), "osm"), source="osm", source_ref="2")
        db.set_outline(b, square(3, 40, 0.2), "jrc_gsw_max_extent+osm+250m")
    con = sqlite3.connect(path)  # back to the version 1 layout
    con.execute("ALTER TABLE sites DROP COLUMN base_geometry")
    con.commit()
    con.close()
    with SiteDB(path) as db:
        assert db.get(a).base_geometry is not None  # still as imported: it is the base
        assert db.get(b).base_geometry is None  # extended: the base is unknown


def test_max_extent_is_stored_with_the_outline(tmp_path):
    with SiteDB() as db:
        sid = db.upsert_site(Site("Lake", "lake", square(1, 40), "osm"), source="osm",
                             source_ref="way/10")
        assert db.get(sid).max_extent_aoi() is None
        db.set_outline(sid, square(1, 40, 0.2), "jrc", max_extent=square(1, 40, 0.15))
        assert db.get(sid).max_extent_aoi().shape.bounds[2] == pytest.approx(1.15)


def test_base_outline_stored_only_once_extended():
    from shapely.geometry import box, mapping

    from sinon.db import Site, SiteDB

    with SiteDB() as db:
        sid = db.upsert_site(Site("Lake", "lake", mapping(box(0, 0, 1, 1)), "osm"),
                             source="osm", source_ref="way/9")
        row = db.con.execute("SELECT base_geometry FROM sites WHERE id=?", (sid,)).fetchone()
        assert row["base_geometry"] is None  # same as the outline: not stored twice
        assert db.get(sid).base_aoi().shape.equals(box(0, 0, 1, 1))
        db.set_outline(sid, mapping(box(0, 0, 2, 2)), "jrc")  # an extension...
        db.set_outline(sid, mapping(box(0, 0, 3, 3)), "jrc")  # ...and another one
        assert db.get(sid).base_aoi().shape.equals(box(0, 0, 1, 1))  # base kept
        # Re-importing the same outline keeps the extension.
        db.upsert_site(Site("Lake", "lake", mapping(box(0, 0, 1, 1)), "osm"),
                       source="osm", source_ref="way/9")
        assert db.get(sid).to_aoi().shape.equals(box(0, 0, 3, 3))
