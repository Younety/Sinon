"""On-disk cache and polite throttling for remote APIs.

Public catalogues (STAC, Overpass) are free services run by others: SinoN must never send
the same request twice in a short time, and must back off when a server says it is busy.
This file cache is the first layer; the PostGIS database (v0.2) stores long-lived results.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any

import httpx

HOUR = 3600
DAY = 24 * HOUR


class JsonCache:
    """Key -> JSON value, one file per entry, with a time-to-live checked on read."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    @staticmethod
    def key(*parts: Any) -> str:
        raw = json.dumps(parts, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode()).hexdigest()

    def _path(self, key: str) -> Path:
        return self.directory / key[:2] / f"{key}.json"

    def get(self, key: str, ttl_s: float) -> Any | None:
        path = self._path(key)
        if not path.exists() or time.time() - path.stat().st_mtime > ttl_s:
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:  # half-written file from an interrupted run
            return None

    def set(self, key: str, value: Any) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(value), encoding="utf-8")
        tmp.replace(path)  # atomic: readers never see a partial file


class Throttle:
    """At most one request every `min_interval_s` seconds to a given service."""

    def __init__(self, min_interval_s: float) -> None:
        self.min_interval_s = min_interval_s
        self._last = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            delay = self._last + self.min_interval_s - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self._last = time.monotonic()


RETRY_STATUS = {429, 502, 503, 504}


def polite_request(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    throttle: Throttle | None = None,
    max_attempts: int = 4,
    base_delay_s: float = 2.0,
    sleep=time.sleep,
    **kwargs,
) -> httpx.Response:
    """Send a request; on 429/5xx wait (Retry-After if given, else exponential backoff)."""
    for attempt in range(1, max_attempts + 1):
        if throttle:
            throttle.wait()
        resp = client.request(method, url, **kwargs)
        if resp.status_code not in RETRY_STATUS or attempt == max_attempts:
            resp.raise_for_status()
            return resp
        retry_after = resp.headers.get("Retry-After")
        delay = float(retry_after) if retry_after and retry_after.isdigit() else (
            base_delay_s * 2 ** (attempt - 1))
        sleep(min(delay, 120))
    raise AssertionError("unreachable")  # pragma: no cover


def search_ttl(end_date_age_days: float) -> float:
    """Recent periods can still receive new scenes; old periods barely change."""
    return 6 * HOUR if end_date_age_days < 10 else 30 * DAY
