import pytest

from sinon.config import settings


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    """Each test gets an empty cache, so cached answers never leak between tests."""
    monkeypatch.setattr(settings, "cache_dir", tmp_path / "cache")
    return tmp_path / "cache"


@pytest.fixture(autouse=True)
def no_throttle_sleep(monkeypatch):
    """Throttling is tested on its own; elsewhere it would only slow the suite down."""
    monkeypatch.setattr("sinon.cache.Throttle.wait", lambda self: None)
