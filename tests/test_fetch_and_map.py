"""Clip, mask and map tests on synthetic GeoTIFFs, so they run offline."""

import json
from datetime import datetime, timezone

import pytest

np = pytest.importorskip("numpy")
rasterio = pytest.importorskip("rasterio")
pytest.importorskip("folium")
pytest.importorskip("PIL")
pytest.importorskip("shapely")

from PIL import Image
from rasterio.transform import from_origin

from sinon.analysis.indices import boa_offset
from sinon.aoi import AOI
from sinon.data.backends import SENTINEL_2_L2A, SceneRef
from sinon.data.backends.stac import EarthSearch
from sinon.data.fetch import coverage, fetch_clip, fetch_masks, pick_scene
from sinon.data.overpass import BBox, Candidate
from sinon.report.maps import Overlay, make_map

AREA = BBox(4.30, 51.90, 4.40, 51.95)  # inside the synthetic tile
UTM = {"crs": "EPSG:32631", "transform": from_origin(585000, 5760000, 10, 10)}
SIZE = 1200  # 12 km tile, roughly 4.23-4.41 E / 51.87-51.98 N


def write_tif(path, data):
    profile = {"driver": "GTiff", "width": SIZE, "height": SIZE, "count": data.shape[0],
               "dtype": data.dtype, **UTM}
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(data)
    return str(path)


@pytest.fixture
def tile(tmp_path):
    """Visual RGB tile + bands: the western half is water, the eastern half vegetation."""
    rgb = np.zeros((3, SIZE, SIZE), dtype="uint8")
    rgb[0] = np.linspace(1, 255, SIZE, dtype="uint8")[None, :]
    rgb[1] = 120
    rgb[2] = 90
    half = SIZE // 2
    green = np.full((1, SIZE, SIZE), 1000 + 600, dtype="uint16")  # offset 1000 included
    nir = np.full((1, SIZE, SIZE), 1000 + 3000, dtype="uint16")
    nir[0, :, :half] = 1000 + 200  # water: NIR much lower than green
    red = np.full((1, SIZE, SIZE), 1000 + 400, dtype="uint16")
    swir = np.full((1, SIZE, SIZE), 1000 + 1500, dtype="uint16")
    swir[0, :, :half] = 1000 + 100  # water absorbs short-wave infrared
    scl = np.full((1, SIZE, SIZE), 4, dtype="uint8")  # 4 = vegetation class, valid
    scl[0, :100, :] = 9  # a strip of high cloud along the top
    assets = {
        "visual": write_tif(tmp_path / "TCI.tif", rgb),
        "green": write_tif(tmp_path / "B03.tif", green),
        "nir": write_tif(tmp_path / "B08.tif", nir),
        "red": write_tif(tmp_path / "B04.tif", red),
        "swir16": write_tif(tmp_path / "B11.tif", swir),
        "scl": write_tif(tmp_path / "SCL.tif", scl),
    }
    return assets


def scene_for(assets, cloud=5.0, day=20, **extra):
    return SceneRef(id=f"S2_TEST_{day}", collection=SENTINEL_2_L2A, backend="earth-search",
                    acquired_at=datetime(2026, 11, day, 10, 50, tzinfo=timezone.utc),
                    bbox=None, cloud_cover=cloud, assets=assets,
                    properties={"s2:processing_baseline": "05.11"}, **extra)


def footprint(w, e):
    return {"type": "Polygon",
            "coordinates": [[[w, 51.0], [e, 51.0], [e, 53.0], [w, 53.0], [w, 51.0]]]}


def test_pick_scene_prefers_full_coverage_then_clear_then_recent(tile):
    partial = scene_for(tile, cloud=0.0, day=25, geometry=footprint(4.35, 6.0))
    full_cloudy = scene_for(tile, cloud=15.0, day=20, geometry=footprint(3.0, 5.0))
    full_clear = scene_for(tile, cloud=2.0, day=10, geometry=footprint(3.0, 5.0))
    assert coverage(partial, AREA) == pytest.approx(0.5)
    assert pick_scene([partial, full_cloudy], AREA).id == full_cloudy.id
    assert pick_scene([partial, full_cloudy, full_clear], AREA).id == full_clear.id
    with pytest.raises(LookupError):
        pick_scene([])


def test_clip_is_wgs84_reused_and_transparent_outside(tile, tmp_path):
    scene = scene_for(tile)
    clip = fetch_clip(scene, EarthSearch(), AREA, tmp_path)
    with rasterio.open(clip.tif_path) as ds:
        assert ds.crs.to_epsg() == 4326 and ds.count == 3
        assert ds.bounds.left == pytest.approx(AREA.west)
        assert ds.read(1).max() > 0
    mtime = clip.tif_path.stat().st_mtime_ns
    fetch_clip(scene, EarthSearch(), AREA, tmp_path)
    assert clip.tif_path.stat().st_mtime_ns == mtime  # not downloaded again

    # An area extending east of the tile: the missing part is transparent, not black.
    edge = BBox(4.38, 51.90, 4.60, 51.95)
    png = Image.open(fetch_clip(scene, EarthSearch(), edge, tmp_path).png_path)
    alpha = np.asarray(png)[..., 3]
    assert alpha[:, 0].max() == 255 and alpha[:, -1].max() == 0


def test_clip_outside_scene_fails(tile, tmp_path):
    with pytest.raises(ValueError):
        fetch_clip(scene_for(tile), EarthSearch(), BBox(10.0, 45.0, 10.1, 45.1), tmp_path)


def test_polygon_aoi_masks_pixels_and_sites(tile, tmp_path):
    # A triangle: its upper-right half of the bounding box is outside.
    tri = AOI({"type": "Polygon", "coordinates": [[[4.30, 51.90], [4.40, 51.90],
                                                   [4.30, 51.95], [4.30, 51.90]]]}, "Tri")
    alpha = np.asarray(Image.open(fetch_clip(scene_for(tile), EarthSearch(), tri,
                                             tmp_path).png_path))[..., 3]
    assert alpha[-1, 0] == 255  # bottom-left corner inside
    assert alpha[0, -1] == 0  # top-right corner outside
    assert tri.contains(4.31, 51.905) and not tri.contains(4.39, 51.945)


def test_water_and_vegetation_masks(tile, tmp_path):
    results = {r.name: r for r in fetch_masks(scene_for(tile), EarthSearch(), AREA,
                                              ["water", "vegetation"], tmp_path)}
    water, veg = results["water"], results["vegetation"]
    # Roughly the western part of the AOI is water, the rest vegetation; the cloud strip at
    # the top of the tile lies north of the AOI, so the AOI is fully cloud-free.
    assert water.area_km2 > 0 and veg.area_km2 > 0
    total = (AREA.east - AREA.west) * 68.9 * (AREA.north - AREA.south) * 111.3
    assert water.area_km2 + veg.area_km2 == pytest.approx(total, rel=0.05)
    assert water.valid_fraction == pytest.approx(1.0, abs=0.01)
    assert Image.open(water.png_path).mode == "RGBA"
    with pytest.raises(ValueError):
        fetch_masks(scene_for(tile), EarthSearch(), AREA, ["lava"], tmp_path)


def test_clouds_are_excluded(tile, tmp_path):
    # This AOI reaches the cloudy strip at the top of the tile.
    north = BBox(4.30, 51.95, 4.40, 51.985)
    (water,) = fetch_masks(scene_for(tile), EarthSearch(), north, ["water"], tmp_path)
    assert water.valid_fraction < 0.95


def test_boa_offset_rules():
    assert boa_offset({"s2:processing_baseline": "05.11"}) == -1000
    assert boa_offset({"s2:processing_baseline": "03.01"}) == 0
    assert boa_offset({"s2:processing_baseline": "05.11",
                       "earthsearch:boa_offset_applied": True}) == 0


def test_aoi_from_geojson_feature_collection(tmp_path):
    path = tmp_path / "aoi.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": [{
        "type": "Feature", "properties": {"name": "Europoort"},
        "geometry": {"type": "Polygon", "coordinates": [[[4.0, 51.9], [4.1, 51.9],
                                                         [4.1, 52.0], [4.0, 51.9]]]}}]}))
    aoi = AOI.from_geojson(path)
    assert aoi.name == "Europoort" and aoi.bbox.east == pytest.approx(4.1)


def test_map_is_self_contained(tile, tmp_path):
    clip = fetch_clip(scene_for(tile), EarthSearch(), AREA, tmp_path / "cache")
    sites = [Candidate("way", 1, 51.92, 4.35, {"name": "Tank farm", "content": "oil"})]
    html = make_map(AOI.from_bbox(AREA, "Test zone"), tmp_path / "map.html",
                    overlays=[Overlay(clip.png_path, "S2", clip.bounds)], sites=sites,
                    legend=["water: 1.00 km²"])
    text = html.read_text(encoding="utf-8")
    assert "data:image/png;base64," in text
    assert "Tank farm" in text and "Test zone" in text and "water: 1.00 km²" in text
