"""Mask catalogue on Sentinel-2 L2A: spectral indices plus scene-classification rules.

Each mask turns reflectances into a yes/no map, so the quantity of interest becomes a number
(an area in km²) that can be tracked over time. Every mask declares the scenarios it suits;
the agent (v0.5) uses those tags to highlight the most useful masks for a question, and a
free-browsing user simply gets the full list.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

# Sentinel-2 Scene Classification (SCL) classes.
SCL_NO_DATA, SCL_SATURATED, SCL_SHADOW = 0, 1, 3
SCL_WATER, SCL_CLOUD_MEDIUM, SCL_CLOUD_HIGH, SCL_CIRRUS, SCL_SNOW = 6, 8, 9, 10, 11
SCL_INVALID = (SCL_NO_DATA, SCL_SATURATED, SCL_SHADOW, SCL_CLOUD_MEDIUM, SCL_CLOUD_HIGH,
               SCL_CIRRUS)


def nd(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Normalised difference (a - b) / (a + b)."""
    with np.errstate(divide="ignore", invalid="ignore"):
        return (a - b) / (a + b)


normalised_difference = nd  # explicit alias for readers outside this module


@dataclass(frozen=True)
class MaskSpec:
    name: str
    description: str
    bands: tuple[str, ...]
    rule: Callable[[dict[str, np.ndarray], np.ndarray | None], np.ndarray]
    colour: tuple[int, int, int]
    reference: str
    use_cases: tuple[str, ...]
    # Cloud masks look at the clouds themselves, so they must not drop cloudy pixels first.
    keeps_invalid: bool = False
    # Pixels that cannot be judged for this mask, beyond clouds: e.g. a snow- or ice-covered
    # lake is neither water nor dry land for the water mask. They count as gaps, not as zeros.
    unknown: Callable[[dict[str, np.ndarray], np.ndarray | None], np.ndarray] | None = None
    # Pixels the rule misses but that may belong to the mask: kept aside, and accepted by a
    # time series only where the mask is often present on other dates (see series.rescue).
    maybe: Callable[[dict[str, np.ndarray], np.ndarray | None], np.ndarray] | None = None


def _scl_is(scl: np.ndarray | None, *classes: int) -> np.ndarray | bool:
    return False if scl is None else np.isin(scl, classes)


def _water(b, scl):
    # MNDWI > 0 alone also fires on snow and very bright roofs: those reflect strongly in
    # near infrared, water does not; snow is also excluded through its SCL class.
    return (nd(b["green"], b["swir16"]) > 0) & (b["nir"] < 0.15) & ~_scl_is(scl, SCL_SNOW)


def _maybe_water(b, scl):
    # Haze, thin cloud or sun glint brighten all bands evenly and can push MNDWI below 0
    # over a lake, while ESA's own scene classification still says "water". On land, the
    # same class also fires on dark forest and shadows, hence "maybe": only trusted where
    # the pixel is water on other dates.
    return _scl_is(scl, SCL_WATER) & (b["nir"] < 0.15)


def _snow(b, scl):
    # Classic NDSI rule with a near-infrared floor that removes dark water (Hall et al.).
    return (nd(b["green"], b["swir16"]) > 0.4) & (b["nir"] > 0.11)


def _vegetation(b, scl):
    return nd(b["nir"], b["red"]) > 0.4


def _sparse_vegetation(b, scl):
    v = nd(b["nir"], b["red"])
    return (v > 0.2) & (v <= 0.4)


def _built_up(b, scl):
    return (nd(b["swir16"], b["nir"]) > 0) & (nd(b["nir"], b["red"]) < 0.2) & ~_water(b, scl)


def _bare_soil(b, scl):
    bsi = nd(b["swir16"] + b["red"], b["nir"] + b["blue"])
    return (bsi > 0.1) & (nd(b["nir"], b["red"]) < 0.2) & ~_water(b, scl)


def _burnt(b, scl):
    # Single-date proxy; the reference burn-severity metric (dNBR) compares two dates and is
    # computed by `sinon compare`.
    return (nd(b["nir"], b["swir22"]) < -0.1) & ~_water(b, scl)


def _moisture(b, scl):
    return nd(b["nir"], b["swir16"]) > 0.3


def _clouds(b, scl):
    return _scl_is(scl, SCL_CLOUD_MEDIUM, SCL_CLOUD_HIGH, SCL_CIRRUS)


MASKS: dict[str, MaskSpec] = {m.name: m for m in (
    MaskSpec("water", "Open water (MNDWI, snow and bright surfaces removed)",
             ("green", "swir16", "nir"), _water, (30, 136, 229), "Xu 2006",
             ("reservoirs", "floods", "drought", "ports"),
             unknown=lambda b, scl: _scl_is(scl, SCL_SNOW) | _snow(b, scl),
             maybe=_maybe_water),
    MaskSpec("snow", "Snow and ice (NDSI)", ("green", "swir16", "nir"), _snow,
             (0, 229, 255), "Dozier 1989; Hall et al. 1995",
             ("snow", "hydropower", "mountains")),
    MaskSpec("vegetation", "Dense green vegetation (NDVI > 0.4)", ("nir", "red"),
             _vegetation, (46, 204, 64), "Tucker 1979",
             ("agriculture", "deforestation", "urban green")),
    MaskSpec("sparse_vegetation", "Sparse or stressed vegetation (0.2 < NDVI ≤ 0.4)",
             ("nir", "red"), _sparse_vegetation, (186, 214, 75), "Tucker 1979",
             ("drought", "agriculture", "fire recovery")),
    MaskSpec("built_up", "Built-up surfaces (NDBI)", ("swir16", "nir", "red", "green"),
             _built_up, (231, 76, 60), "Zha et al. 2003",
             ("urban growth", "industrial sites", "construction")),
    MaskSpec("bare_soil", "Bare soil (BSI)", ("swir16", "red", "nir", "blue", "green"),
             _bare_soil, (160, 110, 60), "Rikimaru et al. 2002",
             ("construction", "mining", "agriculture", "deforestation")),
    MaskSpec("burnt", "Recently burnt area, single date (NBR < -0.1)",
             ("nir", "swir22", "green", "swir16"), _burnt, (90, 30, 30), "Key & Benson 2006",
             ("wildfires",)),
    MaskSpec("moisture", "High vegetation water content (NDMI > 0.3)", ("nir", "swir16"),
             _moisture, (0, 150, 136), "Gao 1996", ("drought", "agriculture")),
    MaskSpec("clouds", "Clouds and cirrus (scene classification)", (), _clouds,
             (200, 200, 200), "ESA Sen2Cor SCL", ("data quality",), keeps_invalid=True),
)}


def masks_for(use_case: str) -> list[str]:
    """Masks tagged for a scenario, e.g. masks_for('reservoirs') -> ['water']."""
    return [m.name for m in MASKS.values() if use_case in m.use_cases]


def reflectance(dn: np.ndarray, offset: float = 0.0) -> np.ndarray:
    """Digital numbers to surface reflectance (0-1). Since processing baseline 04.00
    (January 2022) L2A products carry an offset of -1000 to apply before scaling."""
    out = (dn.astype("float32") + offset) / 10000.0
    out[dn == 0] = np.nan  # 0 is the no-data value
    return out


def valid_pixels(scl: np.ndarray | None, shape: tuple[int, int]) -> np.ndarray:
    if scl is None:
        return np.ones(shape, dtype=bool)
    return ~np.isin(scl, SCL_INVALID)


def judgeable(spec: MaskSpec, bands: dict[str, np.ndarray], scl: np.ndarray | None,
              usable: np.ndarray) -> np.ndarray:
    """Pixels where this mask can say yes or no: inside the AOI, with data, cloud-free
    (unless the mask is about clouds), and not in the mask's own unknown class."""
    keep = usable if spec.keeps_invalid else usable & valid_pixels(scl, usable.shape)
    if spec.unknown is not None:
        with np.errstate(invalid="ignore"):
            keep = keep & ~np.asarray(spec.unknown(bands, scl), dtype=bool)
    return keep


def compute_mask(spec: MaskSpec, bands: dict[str, np.ndarray], scl: np.ndarray | None,
                 usable: np.ndarray) -> np.ndarray:
    """`usable` = inside the AOI and with data."""
    with np.errstate(invalid="ignore"):
        result = np.asarray(spec.rule(bands, scl), dtype=bool)
    return result & judgeable(spec, bands, scl, usable)


# With the -1000 offset still in the data, a digital number below 1000 is a negative
# reflectance: only noise on the darkest pixels, 0.15 % of the pixels on Buendía (raw file,
# Planetary Computer, 6 Feb 2025). Once the offset is removed, water and shadows sit below
# 1000: at least 10 % of the pixels on 90 Earth Search passes over Buendía (2024-2025).
OFFSET_REMOVED_SHARE = 0.02


def boa_offset(properties: dict, sample=None) -> float:
    """Offset to add to digital numbers, read from STAC properties, checked against the
    data when a `sample` (raw digital numbers of a visible band of the same file) is given.

    The check exists because metadata can be wrong: Earth Search marks two Sentinel-2C
    passes over Buendía (6 and 26 February 2025) `boa_offset_applied: False` while their
    files are already corrected; removing 1000 again made the lake negative and dark
    slopes "water". The data only ever cancel the offset, never add one: when in doubt
    (e.g. an area entirely bright, where few pixels fall below 1000), the metadata win.
    """
    if properties.get("earthsearch:boa_offset_applied"):
        return 0.0
    baseline = str(properties.get("s2:processing_baseline", "0"))
    try:
        offset = -1000.0 if float(baseline) >= 4.0 else 0.0
    except ValueError:
        return 0.0
    if offset and sample is not None:
        data = np.asarray(sample)
        data = data[data > 0]  # 0 = no data
        if data.size and float((data < 1000).mean()) > OFFSET_REMOVED_SHARE:
            return 0.0
    return offset


def mask_rgba(mask: np.ndarray, colour: tuple[int, int, int], opacity: int = 170) -> np.ndarray:
    rgba = np.zeros((*mask.shape, 4), dtype="uint8")
    rgba[mask] = (*colour, opacity)
    return rgba
