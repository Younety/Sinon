from datetime import date, datetime, timezone
from typing import ClassVar

import httpx
import pytest

from sinon.geocode import geocode

LAKE = {
    "display_name": "Lac de Serre-Ponçon, Hautes-Alpes, France",
    "category": "natural", "type": "water", "osm_type": "relation", "osm_id": 42,
    "boundingbox": ["44.47", "44.56", "6.25", "6.40"],
    "geojson": {"type": "Polygon", "coordinates": [[[6.25, 44.47], [6.40, 44.47],
                                                     [6.40, 44.56], [6.25, 44.47]]]},
}
TOWN = {
    "display_name": "Embrun, Hautes-Alpes, France", "category": "place", "type": "town",
    "osm_type": "node", "osm_id": 7, "boundingbox": ["44.56", "44.56", "6.49", "6.49"],
    "geojson": {"type": "Point", "coordinates": [6.49, 44.56]},
}


def nominatim(payload, calls):
    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=payload)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_geocode_returns_outline_and_is_cached():
    calls = []
    client = nominatim([LAKE, TOWN], calls)
    places = geocode("Lac de Serre-Ponçon", client=client)
    assert places[0].category == "natural/water" and places[0].osm_ref == "relation/42"
    aoi = places[0].to_aoi()
    assert aoi.geometry["type"] == "Polygon" and aoi.bbox.east == pytest.approx(6.40)
    assert calls[0].url.params["polygon_geojson"] == "1"
    geocode("Lac de Serre-Ponçon", client=client)
    assert len(calls) == 1  # second lookup served from cache


def test_point_place_becomes_a_square():
    places = geocode("Embrun", client=nominatim([TOWN], []))
    b = places[0].to_aoi().bbox
    assert 0.04 < b.east - b.west < 0.07 and 0.03 < b.north - b.south < 0.05


def test_empty_query_rejected():
    with pytest.raises(ValueError):
        geocode("   ")


# --- series ---------------------------------------------------------------------------

np = pytest.importorskip("numpy")
pytest.importorskip("rasterio")
pytest.importorskip("matplotlib")

from sinon.analysis.series import best_per_day, build_series, plot, write_csv
from sinon.aoi import AOI
from sinon.data.backends import SENTINEL_2_L2A, SceneRef
from sinon.data.backends.base import CollectionSpec, DataBackend
from sinon.data.overpass import BBox

AREA = AOI.from_bbox(BBox(4.30, 51.90, 4.40, 51.95), "Test lake")


def s2(assets, day, cloud=5.0, sid=None, geometry=None):
    return SceneRef(id=sid or f"S2_{day}", collection=SENTINEL_2_L2A, backend="earth-search",
                    acquired_at=datetime(2026, 5, day, 10, 50, tzinfo=timezone.utc), bbox=None,
                    cloud_cover=cloud, assets=assets, geometry=geometry,
                    properties={"s2:processing_baseline": "05.11"})


class FakeBackend(DataBackend):
    name = "earth-search"
    requires_account = False
    collections: ClassVar[dict] = {SENTINEL_2_L2A: CollectionSpec("sentinel-2-l2a")}

    def __init__(self, scenes):
        self.scenes = scenes

    def search(self, collection, bbox, start, end, *, max_cloud_cover=None, limit=50):
        return self.scenes[:limit]


def test_series_keeps_clear_passes_and_explains_rejections(make_tile, tmp_path):
    scenes = [s2(make_tile(water_until=0.6), 2), s2(make_tile(water_until=0.8), 12),
              s2(make_tile(cloud_rows=1200), 7)]  # fully cloudy pass
    points, rejected, truncated = build_series(FakeBackend(scenes), AREA, date(2026, 5, 1),
                                               date(2026, 5, 31), ["water"], tmp_path)
    assert [p.day.day for p in points] == [2, 12]  # chronological
    assert points[1].areas_km2["water"] > points[0].areas_km2["water"]
    assert len(rejected) == 1 and "cloud-free" in rejected[0].reason
    assert not truncated

    csv_path = write_csv(points, ["water"], tmp_path / "s.csv")
    lines = csv_path.read_text().splitlines()
    assert lines[0].startswith("date,scene_id") and len(lines) == 3
    assert plot(points, ["water"], tmp_path / "s.png", "test").stat().st_size > 0


def test_one_scene_per_day_prefers_full_coverage(make_tile):
    assets = make_tile()
    full = {"type": "Polygon", "coordinates": [[[3, 51], [5, 51], [5, 53], [3, 53], [3, 51]]]}
    part = {"type": "Polygon", "coordinates": [[[4.35, 51], [5, 51], [5, 53], [4.35, 53],
                                                [4.35, 51]]]}
    a = s2(assets, 3, cloud=0.0, sid="partial", geometry=part)
    b = s2(assets, 3, cloud=9.0, sid="full", geometry=full)
    (kept,) = best_per_day([a, b], AREA)
    assert kept.id == "full"


def test_cloudy_pass_rejected_before_downloading_other_bands(make_tile, tmp_path):
    cloudy = s2(make_tile(cloud_rows=1200), 7, sid="CLOUDY")
    clear = s2(make_tile(), 8, sid="CLEAR")
    points, rejected, _ = build_series(FakeBackend([cloudy, clear]), AREA, date(2026, 5, 1),
                                       date(2026, 5, 31), ["water"], tmp_path, workers=2)
    assert [p.scene_id for p in points] == ["CLEAR"]
    assert [r.scene_id for r in rejected] == ["CLOUDY"]
    downloaded = {f.name for f in tmp_path.glob("CLOUDY_*")}
    assert any(n.endswith("_scl.tif") for n in downloaded)
    assert not any(n.endswith("_green.tif") for n in downloaded)  # never fetched


def test_gap_filling_recovers_area_hidden_by_clouds(make_tile, tmp_path):
    clear = [s2(make_tile(water_until=0.7), d, sid=f"CLEAR{d}") for d in (2, 12, 22)]
    half_cloudy = s2(make_tile(water_until=0.7, cloud_rows=600), 17, sid="HALF")
    points, rejected, _ = build_series(FakeBackend(clear + [half_cloudy]), AREA,
                                       date(2026, 5, 1), date(2026, 5, 31), ["water"],
                                       tmp_path, min_valid=0.3)
    assert not rejected
    by = {p.scene_id: p for p in points}
    reference = by["CLEAR2"].filled_km2["water"]
    assert by["HALF"].areas_km2["water"] < 0.8 * reference  # raw value drops under the cloud
    assert by["HALF"].filled_km2["water"] == pytest.approx(reference, rel=0.03)


def test_snow_on_the_lake_is_a_gap_not_dry_land(make_tile, tmp_path):
    from sinon.data.backends.stac import EarthSearch
    from sinon.data.fetch import fetch_masks

    low = BBox(4.30, 51.875, 4.40, 51.90)
    lake = make_tile(water_until=1.0)
    frozen = make_tile(water_until=1.0, snow_rows=150)
    (w_lake,) = fetch_masks(s2(lake, 3), EarthSearch(), low, ["water"], tmp_path / "a")
    (w_frozen,) = fetch_masks(s2(frozen, 4), EarthSearch(), low, ["water"], tmp_path / "b")
    assert w_frozen.valid_fraction < w_lake.valid_fraction  # snow pixels are not judged
    assert w_frozen.area_km2 < w_lake.area_km2


def test_outliers_are_flagged_not_removed():
    from sinon.analysis.series import SeriesPoint, flag_outliers

    values = [25, 25.2, 24.9, 25.1, 5.0, 25.0, 24.8, 25.3]
    pts = [SeriesPoint(date(2026, 1, i + 1), f"s{i}", 0, 1.0, {"water": v}, {"water": v})
           for i, v in enumerate(values)]
    flag_outliers(pts, "water")
    assert [p.outlier["water"] for p in pts] == [False] * 4 + [True] + [False] * 3
    assert len(pts) == len(values)


def test_area_across_two_tiles_is_merged(make_tile, tmp_path):
    whole = make_tile(water_until=0.7)
    # Same pass, two adjacent tiles: each holds data on one side of x = 4.35.
    west_tile = make_tile(water_until=0.7, data_cols=(0.0, 0.5))
    east_tile = make_tile(water_until=0.7, data_cols=(0.5, 1.0))
    edge = _tile_column_lon(0.5)
    west_fp = {"type": "Polygon", "coordinates": [[[3, 51], [edge, 51], [edge, 53], [3, 53],
                                                   [3, 51]]]}
    east_fp = {"type": "Polygon", "coordinates": [[[edge, 51], [6, 51], [6, 53], [edge, 53],
                                                   [edge, 51]]]}
    w = s2(west_tile, 9, sid="WEST", geometry=west_fp)
    e = s2(east_tile, 9, sid="EAST", geometry=east_fp)
    ref = s2(whole, 19, sid="WHOLE")
    points, rejected, _ = build_series(FakeBackend([w, e, ref]), AREA, date(2026, 5, 1),
                                       date(2026, 5, 31), ["water"], tmp_path)
    assert not rejected
    merged, single = points
    assert set(merged.scene_id.split("+")) == {"WEST", "EAST"}
    assert merged.areas_km2["water"] == pytest.approx(single.areas_km2["water"], rel=0.01)
    assert merged.valid_fraction == pytest.approx(single.valid_fraction, rel=0.01)


def _tile_column_lon(frac):
    """Longitude of a column of the synthetic tile, at the latitude of AREA."""
    from rasterio.warp import transform

    x = 585000 + frac * 1200 * 10  # UTM_ORIGIN and TILE_SIZE of conftest.make_tile
    (lon,), _ = transform("EPSG:32631", "EPSG:4326", [x], [5760000 - 5000])
    return lon


def test_timeline_page_lists_every_kept_pass(make_tile, tmp_path):
    import json as _json

    from sinon.data.fetch import Grid
    from sinon.reference.base import RefReading
    from sinon.report.timeline import make_timeline

    scenes = [s2(make_tile(water_until=f), d) for f, d in ((0.5, 2), (0.6, 12), (0.8, 22))]
    points, _, _ = build_series(FakeBackend(scenes), AREA, date(2026, 5, 1), date(2026, 5, 31),
                                ["water"], tmp_path / "clips")
    page = make_timeline(points, "water", AREA, Grid.for_bbox(AREA.bbox).bounds, tmp_path,
                         "series_test", "test", backend=FakeBackend(scenes),
                         cache_dir=tmp_path / "clips", reference=[
                             RefReading(date(2026, 3, 1), 1.0, "hm3", "volume"),  # too early
                             RefReading(date(2026, 4, 28), 10.0, "hm3", "volume"),
                             RefReading(date(2026, 5, 19), 12.5, "hm3", "volume")],
                         reference_label="Stored volume (hm³)")
    html = page.read_text(encoding="utf-8")
    ref = _json.loads(html.split("const REF = ")[1].split(", REF_LABEL =")[0])
    assert ref == [{"date": "2026-04-28", "value": 10.0}, {"date": "2026-05-19", "value": 12.5}]
    assert _json.dumps("Stored volume (hm\u00b3)") in html and "Water area (km²)" in html
    data = _json.loads(html.split("const DATA = ")[1].split(", AOI =")[0])
    assert [d["date"] for d in data] == ["2026-05-02", "2026-05-12", "2026-05-22"]
    assert data[2]["filled"] > data[0]["filled"]
    assert all((tmp_path / d["frame"]).exists() for d in data)
    assert all(d["photo"] and (tmp_path / d["photo"]).exists() for d in data)
    assert "Back to the area" in html


def test_estimated_pixels_drawn_paler_islands_stay_dry(make_tile, tmp_path):
    from PIL import Image

    clear = [s2(make_tile(water_until=0.7), d, sid=f"CLEAR{d}") for d in (2, 12, 22)]
    half_cloudy = s2(make_tile(water_until=0.7, cloud_rows=600), 17, sid="HALF")
    points, _, _ = build_series(FakeBackend(clear + [half_cloudy]), AREA, date(2026, 5, 1),
                                date(2026, 5, 31), ["water"], tmp_path, min_valid=0.3)
    half = next(p for p in points if p.scene_id == "HALF")
    img = np.asarray(Image.open(half.frames["water_filled"]))
    alpha = img[..., 3]
    assert (alpha == 150).any()  # pale, estimated water under the cloud
    assert (alpha == 170).any()  # observed water
    assert (alpha == 0).any()  # dry land (east side, never wet) left empty


def test_rescue_keeps_hazy_lake_not_dark_forest():
    from pathlib import Path

    from sinon.analysis.series import SeriesPoint, rescue
    from sinon.data.fetch import MaskResult

    lake = np.zeros((4, 4), bool)
    lake[:, :2] = True  # west half is the lake
    forest = np.zeros((4, 4), bool)
    forest[:, 3] = True  # east column: dark forest, classified as water by ESA every day
    valid = np.ones((4, 4), bool)

    def result(mask, maybe):
        return MaskResult("water", Path("x.png"), 0.0, 1.0, (0, 0, 1, 1), mask=mask.copy(),
                          valid=valid, maybe=maybe)

    clear = [result(lake, forest) for _ in range(3)]
    hazy = result(np.zeros((4, 4), bool), lake | forest)  # MNDWI fails over the lake
    pairs = [(SeriesPoint(date(2026, 5, i + 1), f"s{i}", 0, 1.0,
                          {"water": float(r.mask.sum())}), [r])
             for i, r in enumerate([*clear, hazy])]
    rescue(pairs, pixel_area_km2=1.0)
    assert pairs[3][0].areas_km2["water"] == 8  # the lake is back
    assert not hazy.mask[:, 3].any()  # the forest is not
    assert all(p.areas_km2["water"] == 8 for p, _ in pairs[:3])


def test_record_level_needs_the_lake_near_its_maximum_extent():
    from sinon.analysis.series import SeriesPoint, record_levels

    def pt(day, area, in_extent, edge, outlier=False):
        return SeriesPoint(date(2025, 1, day), "s", 0.0, 1.0, {"water": area},
                           outlier={"water": outlier}, edge_contact={"water": edge},
                           in_max_extent_km2={"water": in_extent})

    shadows = pt(6, 47.0, 34.7, 0.32)  # Buendía, 6 Feb 2025: big area, extent not filled
    high = pt(7, 47.9, 40.2, 0.08)  # real high water: extent filled
    spike = pt(8, 47.9, 40.2, 0.08, outlier=True)
    calm = pt(9, 35.0, 34.0, 0.0)  # not touching the edge at all
    record, doubtful = record_levels([shadows, high, spike, calm], "water", 40.54)
    assert record == [high] and doubtful == [shadows, spike]
    # Without a known maximum extent, only outliers are set aside.
    record, doubtful = record_levels([shadows, spike], "water", None)
    assert record == [shadows] and doubtful == [spike]


def test_series_measures_water_inside_the_maximum_extent(make_tile, tmp_path):
    scenes = [s2(make_tile(water_until=0.6), 2)]
    west = AOI.from_bbox(BBox(4.30, 51.90, 4.32, 51.95))  # western fifth of AREA
    points, _, _ = build_series(FakeBackend(scenes), AREA, date(2026, 5, 1),
                                date(2026, 5, 31), ["water"], tmp_path, max_extent=west)
    p = points[0]
    assert 0 < p.in_max_extent_km2["water"] < p.areas_km2["water"]


def test_catalogue_searched_one_calendar_year_at_a_time():
    from sinon.analysis.series import search_by_year

    class Recorder(FakeBackend):
        def search(self, collection, bbox, start, end, *, max_cloud_cover=None, limit=50):
            calls.append((start, end))
            return self.scenes[:limit]

    calls = []
    scenes, truncated = search_by_year(Recorder([s2({}, 1)]), AREA, date(2024, 3, 5),
                                       date(2026, 2, 1), 60, 1000)
    assert calls == [(date(2024, 3, 5), date(2024, 12, 31)), (date(2025, 1, 1), date(2025, 12, 31)),
                     (date(2026, 1, 1), date(2026, 2, 1))]
    assert len(scenes) == 3 and not truncated
    # A year reaching the cap is reported, even if the others do not.
    _, truncated = search_by_year(Recorder([s2({}, 1), s2({}, 2)]), AREA, date(2025, 1, 1),
                                  date(2025, 12, 31), 60, 2)
    assert truncated


def test_rescue_counts_maybe_dates_for_newly_flooded_land():
    # Ground flooded recently: MNDWI sees water there on 1 date of 8 (glint or haze on the
    # others), ESA's classification on 2 more. Main rule alone: 12.5 % < 25 %, lost; with
    # the "maybe" dates: 37.5 %, and the main rule did confirm it once (≥ 5 %): kept.
    from pathlib import Path

    from sinon.analysis.series import SeriesPoint, rescue
    from sinon.data.fetch import MaskResult

    shore = np.zeros((2, 2), bool)
    shore[0, 0] = True
    none = np.zeros((2, 2), bool)
    valid = np.ones((2, 2), bool)
    masks = [(shore, none)] + [(none, shore)] * 2 + [(none, none)] * 5
    pairs = [(SeriesPoint(date(2026, 5, i + 1), f"s{i}", 0, 1.0, {"water": float(m.sum())}),
              [MaskResult("water", Path("x.png"), 0.0, 1.0, (0, 0, 1, 1), mask=m.copy(),
                          valid=valid, maybe=mb)])
             for i, (m, mb) in enumerate(masks)]
    rescue(pairs, pixel_area_km2=1.0)
    assert [p.areas_km2["water"] for p, _ in pairs[:3]] == [1, 1, 1]


def test_monotone_gap_ignores_curve_shape_and_catches_scatter():
    from sinon.analysis.validate import Pair, isotonic, score

    assert isotonic(np.array([1.0, 3.0, 2.0, 4.0])).tolist() == [1.0, 2.5, 2.5, 4.0]
    # A curved but monotonic relation has no gap; Spearman cannot tell the plateau case.
    curved = [Pair(date(2025, 1, i + 1), float(np.sqrt(v)), v, 0)
              for i, v in enumerate([100.0, 400.0, 900.0, 1600.0])]
    assert score(curved).monotone_gap_km2 == pytest.approx(0.0)
    noisy = [Pair(date(2025, 1, i + 1), a, v, 0)
             for i, (a, v) in enumerate([(10.0, 1.0), (12.0, 2.0), (11.0, 3.0), (13.0, 4.0)])]
    s = score(noisy)
    assert s.monotone_gap_km2 == pytest.approx(0.25)
    assert s.monotone_gap_pct == pytest.approx(100 * 0.25 / 11.5)
