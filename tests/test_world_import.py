import pytest

shapely = pytest.importorskip("shapely")
from shapely.geometry import box, mapping

from sinon.db import Site, SiteDB, world
from sinon.db.countries import iso2


def row(gdw_id, geom, **kw):
    base = {"GDW_ID": gdw_id, "RES_NAME": None, "DAM_NAME": None, "LAKE_CTRL": None,
            "RIVER": "Tajo", "COUNTRY": "Spain", "ADMIN_UNIT": "Castilla", "YEAR_DAM": 1958,
            "REM_YEAR": -99, "DAM_HGT_M": -99, "AREA_SKM": 32.5, "CAP_MCM": 1638.7,
            "MAIN_USE": "Irrigation", "POLY_SRC": "SWBD", "GRAND_ID": 2769, "HYLAK_ID": -99,
            "geometry": geom}
    base.update(kw)
    return base


def test_country_codes():
    assert iso2("Spain") == "ES" and iso2("United States") == "US"
    assert iso2("Cote d'Ivoire") == "CI" and iso2("fr") == "FR" and iso2("Atlantis") is None


def test_gdw_row_to_site():
    st = world.to_site(row(1483, box(0, 0, 1, 1), RES_NAME="Buendia"))
    assert (st.name, st.kind, st.country, st.outline_source) == ("Buendia", "reservoir",
                                                                 "ES", "gdw")
    a = st.attributes
    assert a["capacity"] == 1638.7 and a["capacity_unit"] == "hm3" and a["grand_id"] == 2769
    assert a["start_year"] == 1958 and a["status"] == "operating"
    assert "dam_height_m" not in a and "hydrolakes_id" not in a  # -99 = unknown
    unnamed = world.to_site(row(9, box(0, 0, 1, 1), GRAND_ID=-99, REM_YEAR=2015))
    assert unnamed.name == "Reservoir GDW 9" and unnamed.slug == "reservoir-gdw-9"
    assert unnamed.attributes["status"] == "removed"
    assert world.to_site(row(1, box(0, 0, 1, 1), DAM_NAME="Jenpeg", LAKE_CTRL="Yes")).kind \
        == "lake"


def test_import_links_known_lakes_and_is_idempotent():
    with SiteDB() as db:
        osm = db.upsert_site(Site("Embalse de Buendía", "reservoir",
                                  mapping(box(-2.80, 40.30, -2.55, 40.46)), "osm",
                                  country="ES"), source="osm", source_ref="way/1")
        rows = [row(1483, box(-2.78, 40.32, -2.57, 40.45), RES_NAME="Buendia"),
                row(5950, box(-1.0, 43.0, -0.99, 43.01), DAM_NAME="Irabia", CAP_MCM=13.6)]
        rep = world.import_world(db, rows)
        assert rep.linked == [("Buendia", db.get(osm).slug)] and len(rep.added) == 1
        buendia = db.get(osm)
        assert buendia.name == "Embalse de Buendía"  # the known site keeps its name...
        assert buendia.attributes["gdw_id"] == 1483  # ...and gains GDW's attributes
        assert {s["source"] for s in buendia.sources} == {"osm", "gdw"}
        n = sum(db.count().values())
        again = world.import_world(db, rows)
        assert again.added == [] and len(again.updated) == 2 and again.linked == []
        assert sum(db.count().values()) == n
        assert db.get(osm).name == "Embalse de Buendía"  # a linked site is never rewritten
        assert db.get(osm).outline_source == "osm"
        assert db.get("irabia-es").outline_source == "gdw"


def test_read_gdw_filters_by_area_and_country(tmp_path):
    pyogrio = pytest.importorskip("pyogrio")
    np = pytest.importorskip("numpy")
    path = tmp_path / "gdw.shp"
    geoms = np.array([shapely.to_wkb(box(0, 0, 1, 1)), shapely.to_wkb(box(2, 2, 3, 3)),
                      shapely.to_wkb(box(4, 4, 5, 5))], dtype=object)
    fields = {c: np.array([None] * 3, dtype=object) for c in world.COLUMNS}
    fields["GDW_ID"] = np.array([1, 2, 3])
    fields["COUNTRY"] = np.array(["Spain", "Spain", "France"], dtype=object)
    fields["AREA_SKM"] = np.array([0.4, 5.0, 9.0])
    for c in ("YEAR_DAM", "REM_YEAR", "DAM_HGT_M", "CAP_MCM", "GRAND_ID", "HYLAK_ID"):
        fields[c] = np.array([-99.0] * 3)
    pyogrio.raw.write(str(path), geoms, list(fields.values()), list(fields), crs="EPSG:4326",
                      geometry_type="Polygon", driver="ESRI Shapefile")
    rows = world.read_gdw(path, min_area_km2=1, countries=["Spain"])
    assert [int(r["GDW_ID"]) for r in rows] == [2]
    assert rows[0]["geometry"].equals(box(2, 2, 3, 3))


def test_partial_outline_is_replaced_and_neighbours_are_not_swallowed():
    with SiteDB() as db:
        # OSM traced one arm only (a tenth of the lake): same lake, outline replaced.
        arm = db.upsert_site(Site("Embalse de Pedrezuela", "reservoir",
                                  mapping(box(0, 0, 0.1, 0.1)), "osm", country="ES"),
                             source="osm", source_ref="way/2")
        # A site whose outline grew (JRC) over the next reservoir upstream: matched on its
        # imported outline, so the upstream reservoir becomes its own site.
        big = db.upsert_site(Site("Alcántara", "reservoir", mapping(box(5, 5, 6, 6)), "osm",
                                  country="ES"), source="osm", source_ref="way/3")
        db.set_outline(big, mapping(box(5, 5, 7, 6)), "jrc_gsw_max_extent+osm+250m")
        rep = world.import_world(db, [
            row(1, box(0, 0, 0.32, 0.32), DAM_NAME="Pedrezuela"),
            row(2, box(5.1, 5.1, 5.9, 5.9), DAM_NAME="Alcantara 2"),
            row(3, box(6.2, 5.2, 6.8, 5.8), DAM_NAME="Torrejon Tajo")])
        assert rep.outline_replaced == [db.get(arm).slug]
        assert db.get(arm).outline_source == "gdw" and db.get(arm).area_km2 > 1000
        assert [s for _, s in rep.linked] == [db.get(arm).slug, db.get(big).slug]
        assert db.get(big).outline_source.startswith("jrc")  # comparable size: kept
        assert db.get("torrejon-tajo-es").outline_source == "gdw"
