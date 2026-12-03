import pytest

from sinon.config import settings


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    """Each test gets an empty cache, so cached answers never leak between tests."""
    monkeypatch.setattr(settings, "cache_dir", tmp_path / "cache")
    # Same for the site database: never the user's real file.
    monkeypatch.setattr(settings, "db_path", str(tmp_path / "sites.db"))
    return tmp_path / "cache"


@pytest.fixture(autouse=True)
def no_throttle_sleep(monkeypatch):
    """Throttling is tested on its own; elsewhere it would only slow the suite down."""
    monkeypatch.setattr("sinon.cache.Throttle.wait", lambda self: None)


UTM_ORIGIN = (585000, 5760000)  # EPSG:32631, around Rotterdam
TILE_SIZE = 1200  # 10 m pixels -> 12 km, roughly 4.23-4.41 E / 51.87-51.98 N


@pytest.fixture
def make_tile(tmp_path):
    """Factory for synthetic Sentinel-2 tiles. Columns left of `water_until` (a fraction of
    the width) are water, the rest vegetation; `snow_rows` rows at the bottom are snow; a strip
    of cloud covers the top 100 rows. Digital numbers include the 1000 offset."""
    np = pytest.importorskip("numpy")
    rasterio = pytest.importorskip("rasterio")
    from rasterio.transform import from_origin

    counter = {"n": 0}

    def write(name, data):
        counter["n"] += 1
        path = tmp_path / f"{counter['n']}_{name}.tif"
        profile = {"driver": "GTiff", "width": TILE_SIZE, "height": TILE_SIZE,
                   "count": data.shape[0], "dtype": data.dtype, "crs": "EPSG:32631",
                   "transform": from_origin(*UTM_ORIGIN, 10, 10), "nodata": 0}
        with rasterio.open(path, "w", **profile) as dst:
            dst.write(data)
        return str(path)

    def factory(water_until=0.5, snow_rows=0, cloud_rows=100, data_cols=(0.0, 1.0)):
        n, w = TILE_SIZE, int(TILE_SIZE * water_until)
        full = lambda v: np.full((1, n, n), 1000 + v, dtype="uint16")
        blue, green, red, nir = full(500), full(600), full(400), full(3000)
        swir16, swir22 = full(1500), full(800)
        nir[0, :, :w], swir16[0, :, :w], swir22[0, :, :w] = 1200, 1100, 1050  # water
        scl = np.full((1, n, n), 4, dtype="uint8")
        scl[0, :, :w] = 6
        if snow_rows:
            rows = slice(n - snow_rows, n)
            for band, v in ((blue, 9000), (green, 9000), (red, 9000), (nir, 8500),
                            (swir16, 1500), (swir22, 1300)):
                band[0, rows, :] = 1000 + v
            scl[0, rows, :] = 11
        scl[0, :cloud_rows, :] = 9
        # Columns outside `data_cols` hold no data (0), like the edge of a Sentinel-2 tile.
        lo, hi = int(n * data_cols[0]), int(n * data_cols[1])
        for band in (blue, green, red, nir, swir16, swir22, scl):
            band[0, :, :lo] = 0
            band[0, :, hi:] = 0
        rgb = np.zeros((3, n, n), dtype="uint8")
        rgb[0] = np.linspace(1, 255, n, dtype="uint8")[None, :]
        rgb[1], rgb[2] = 120, 90
        return {"visual": write("TCI", rgb), "blue": write("B02", blue),
                "green": write("B03", green), "red": write("B04", red),
                "nir": write("B08", nir), "swir16": write("B11", swir16),
                "swir22": write("B12", swir22), "scl": write("SCL", scl)}

    return factory
