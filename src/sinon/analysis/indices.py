"""Spectral-index masks on Sentinel-2 L2A: water, snow, vegetation, plus cloud screening.

Each mask turns reflectances into a yes/no map, so the quantity of interest becomes a
number (an area in km²) that can be tracked over time and compared with official data.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# Sentinel-2 Scene Classification (SCL) values that make a pixel unusable:
# 0 no data, 1 saturated/defective, 3 cloud shadow, 8 cloud medium, 9 cloud high, 10 cirrus.
SCL_INVALID = (0, 1, 3, 8, 9, 10)


@dataclass(frozen=True)
class MaskSpec:
    name: str
    bands: tuple[str, str]  # (a, b) in the normalised difference (a - b) / (a + b)
    threshold: float
    colour: tuple[int, int, int]
    reference: str


# Thresholds are the usual literature values; they are a starting point to be tuned per site.
MASKS: dict[str, MaskSpec] = {
    # MNDWI (Xu 2006): green vs short-wave infrared. Preferred over NDWI (green vs NIR),
    # which mistakes bright roofs and built-up areas for water - visible on tank farms.
    "water": MaskSpec("water", ("green", "swir16"), 0.0, (30, 136, 229), "Xu 2006"),
    # NDSI: snow is bright in green, dark in short-wave infrared (separates it from clouds).
    "snow": MaskSpec("snow", ("green", "swir16"), 0.4, (0, 229, 255), "Dozier 1989"),
    # NDVI: healthy vegetation reflects near infrared, absorbs red.
    "vegetation": MaskSpec("vegetation", ("nir", "red"), 0.4, (46, 204, 64), "Tucker 1979"),
}


def reflectance(dn: np.ndarray, offset: float = 0.0) -> np.ndarray:
    """Digital numbers to surface reflectance (0-1). Since processing baseline 04.00
    (January 2022) L2A products carry an offset of -1000 to apply before scaling."""
    out = (dn.astype("float32") + offset) / 10000.0
    out[dn == 0] = np.nan  # 0 is the no-data value
    return out


def normalised_difference(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        return (a - b) / (a + b)


def valid_pixels(scl: np.ndarray | None, shape: tuple[int, int]) -> np.ndarray:
    if scl is None:
        return np.ones(shape, dtype=bool)
    return ~np.isin(scl, SCL_INVALID)


def compute_mask(spec: MaskSpec, bands: dict[str, np.ndarray],
                 valid: np.ndarray) -> np.ndarray:
    index = normalised_difference(bands[spec.bands[0]], bands[spec.bands[1]])
    return (index > spec.threshold) & valid & np.isfinite(index)


def boa_offset(properties: dict) -> float:
    """Offset to add to digital numbers, read from STAC properties."""
    if properties.get("earthsearch:boa_offset_applied"):
        return 0.0
    baseline = str(properties.get("s2:processing_baseline", "0"))
    try:
        return -1000.0 if float(baseline) >= 4.0 else 0.0
    except ValueError:
        return 0.0


def mask_rgba(mask: np.ndarray, colour: tuple[int, int, int], opacity: int = 170) -> np.ndarray:
    rgba = np.zeros((*mask.shape, 4), dtype="uint8")
    rgba[mask] = (*colour, opacity)
    return rgba
