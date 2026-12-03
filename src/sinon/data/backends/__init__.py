"""Imagery backends: where scenes come from (Earth Search, Planetary Computer, CDSE)."""

from sinon.data.backends.base import (
    CANONICAL_COLLECTIONS,
    JRC_GSW,
    SENTINEL_1_GRD,
    SENTINEL_2_L2A,
    SENTINEL_5P_NO2,
    DataBackend,
    SceneRef,
)
from sinon.data.backends.registry import BACKENDS, choose_backend, get_backend

__all__ = [
    "BACKENDS",
    "CANONICAL_COLLECTIONS",
    "JRC_GSW",
    "SENTINEL_1_GRD",
    "SENTINEL_2_L2A",
    "SENTINEL_5P_NO2",
    "DataBackend",
    "SceneRef",
    "choose_backend",
    "get_backend",
]
