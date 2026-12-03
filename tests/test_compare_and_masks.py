from datetime import datetime, timezone

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("rasterio")
pytest.importorskip("folium")

from typer.testing import CliRunner

from sinon.analysis.compare import compare_masks
from sinon.analysis.indices import MASKS, masks_for
from sinon.aoi import AOI
from sinon.cli import app
from sinon.data.backends import SENTINEL_2_L2A, SceneRef
from sinon.data.backends.stac import EarthSearch
from sinon.data.fetch import Grid, _inside, fetch_clip, fetch_masks
from sinon.data.overpass import BBox
from sinon.report.maps import Overlay, make_compare_map

AREA = BBox(4.30, 51.90, 4.40, 51.95)
LOW = BBox(4.30, 51.875, 4.40, 51.90)  # southern edge of the tile, where snow is drawn


def scene(assets, day):
    return SceneRef(id=f"S2_{day}", collection=SENTINEL_2_L2A, backend="earth-search",
                    acquired_at=datetime(2026, 4, day, 10, 50, tzinfo=timezone.utc),
                    bbox=None, cloud_cover=1.0, assets=assets,
                    properties={"s2:processing_baseline": "05.11"})


def test_every_mask_runs(make_tile, tmp_path):
    results = fetch_masks(scene(make_tile(), 1), EarthSearch(), AREA, list(MASKS), tmp_path)
    assert [r.name for r in results] == list(MASKS)
    by = {r.name: r for r in results}
    assert by["water"].area_km2 > 0 and by["vegetation"].area_km2 > 0


def test_water_ignores_snow(make_tile, tmp_path):
    assets = make_tile(water_until=0.0, snow_rows=400)  # no water at all, a band of snow
    by = {r.name: r for r in fetch_masks(scene(assets, 2), EarthSearch(), LOW,
                                         ["water", "snow"], tmp_path)}
    assert by["snow"].area_km2 > 0
    assert by["water"].area_km2 == 0


def test_masks_for_scenario():
    assert "water" in masks_for("reservoirs")
    assert "burnt" in masks_for("wildfires")


def test_compare_detects_gain_and_ignores_clouds(make_tile, tmp_path):
    a = fetch_masks(scene(make_tile(water_until=0.6), 3), EarthSearch(), AREA, ["water"],
                    tmp_path / "a")[0]
    b = fetch_masks(scene(make_tile(water_until=0.8), 4), EarthSearch(), AREA, ["water"],
                    tmp_path / "b")[0]
    grid = Grid.for_bbox(AREA)
    ch = compare_masks(a, b, grid.pixel_area_km2, int(_inside(AOI.from_bbox(AREA), grid).sum()),
                       tmp_path / "change.png")
    assert ch.gained_km2 > 0 and ch.lost_km2 == 0
    assert ch.net_km2 == pytest.approx(ch.area_b_km2 - ch.area_a_km2)
    assert ch.net_percent > 0


def test_compare_map_has_both_sides(make_tile, tmp_path):
    clip = fetch_clip(scene(make_tile(), 5), EarthSearch(), AREA, tmp_path)
    ov = Overlay(clip.png_path, "S2", clip.bounds)
    html = make_compare_map(AREA, tmp_path / "cmp.html", left=[ov], right=[ov], shared=[ov],
                            left_title="A — 2026-04-05", right_title="B — 2026-08-05")
    text = html.read_text(encoding="utf-8")
    assert "A — 2026-04-05" in text and "B — 2026-08-05" in text
    assert text.count("data:image/png;base64,") >= 3
    assert text.count("Back to the area") == 2  # title and aria-label, on the left map only


def test_masks_command_lists_catalogue():
    result = CliRunner().invoke(app, ["masks", "--use-case", "reservoirs"])
    assert result.exit_code == 0 and "water" in result.stdout


# A lake outline not aligned on anything; its snapped grid is 4.30-4.40 E, 51.90-51.95 N.
LAKE = AOI({"type": "Polygon", "coordinates": [[[4.312, 51.905], [4.388, 51.908],
                                                [4.381, 51.947], [4.318, 51.941],
                                                [4.312, 51.905]]]}, "lake")


def test_snapped_grid_contains_the_area_on_a_fixed_lattice():
    g = Grid.snapped(LAKE.bbox, 20.0)
    assert g.bounds == (4.30, 51.90, 4.40, 51.95)
    assert Grid.snapped(BBox(4.30, 51.90, 4.40, 51.95)).bounds == (4.30, 51.90, 4.40, 51.95)
    assert g.key == "4.3000_51.9000_4.4000_51.9500_20m"


def test_band_cache_survives_an_outline_change(make_tile, tmp_path, monkeypatch):
    from sinon.data import fetch

    reads = []
    real = fetch._read_on_grid
    monkeypatch.setattr(fetch, "_read_on_grid", lambda *a, **k: reads.append(1) or real(*a, **k))
    sc = scene(make_tile(water_until=0.5), 5)
    first = fetch_masks(sc, EarthSearch(), LAKE, ["water"], tmp_path)[0]
    assert reads  # bands downloaded once
    reads.clear()
    grown = LAKE.buffered(150)  # e.g. an outline grown at a record level
    second = fetch_masks(sc, EarthSearch(), grown, ["water"], tmp_path)[0]
    assert reads == []  # same grid: every band comes from the cache
    assert second.area_km2 > first.area_km2  # the polygon still decides what is counted


def test_snapped_grid_measures_the_same_area_as_the_outline_grid(make_tile, tmp_path,
                                                                 monkeypatch):
    from sinon.data import fetch

    sc = scene(make_tile(water_until=0.7), 6)
    new = fetch_masks(sc, EarthSearch(), LAKE, ["water"], tmp_path / "new")[0].area_km2
    # The method before: a grid fitted to the outline's own bounding box.
    monkeypatch.setattr(fetch.Grid, "snapped",
                        classmethod(lambda cls, bbox, res=10.0, step=0.05:
                                    cls.for_bbox(bbox, res)))
    old = fetch_masks(sc, EarthSearch(), LAKE, ["water"], tmp_path / "old")[0].area_km2
    assert new > 5  # the water edge crosses the ~22 km² polygon
    assert abs(new - old) / old < 0.005  # only shore pixels can differ (sub-pixel shift)
