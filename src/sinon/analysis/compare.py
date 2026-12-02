"""Compare one mask between two dates: what appeared, what disappeared, net change."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

GAINED = (46, 204, 64)  # present at date B only
LOST = (230, 57, 70)  # present at date A only


@dataclass(frozen=True)
class Change:
    name: str
    area_a_km2: float
    area_b_km2: float
    gained_km2: float
    lost_km2: float
    comparable_fraction: float  # share of the AOI cloud-free on both dates
    png_path: Path

    @property
    def net_km2(self) -> float:
        return self.gained_km2 - self.lost_km2

    @property
    def net_percent(self) -> float | None:
        return None if self.area_a_km2 == 0 else 100 * self.net_km2 / self.area_a_km2


def compare_masks(a, b, pixel_area_km2: float, inside_count: int, out_png: Path) -> Change:
    """`a` and `b` are MaskResult objects on the same grid. Only pixels judged on both
    dates count, so a cloud on one date cannot pass for a change."""
    from PIL import Image

    both = a.valid & b.valid
    ma, mb = a.mask & both, b.mask & both
    gained, lost = mb & ~ma, ma & ~mb

    rgba = np.zeros((*both.shape, 4), dtype="uint8")
    rgba[gained] = (*GAINED, 200)
    rgba[lost] = (*LOST, 200)
    Image.fromarray(rgba, mode="RGBA").save(out_png)

    return Change(
        name=a.name,
        area_a_km2=float(ma.sum()) * pixel_area_km2,
        area_b_km2=float(mb.sum()) * pixel_area_km2,
        gained_km2=float(gained.sum()) * pixel_area_km2,
        lost_km2=float(lost.sum()) * pixel_area_km2,
        comparable_fraction=float(both.sum() / max(inside_count, 1)),
        png_path=out_png,
    )
