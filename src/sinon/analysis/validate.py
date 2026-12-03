"""Compare a satellite series with an official reference series.

Water area and stored volume are not linearly related (a reservoir is wider at the top), so
the main score is Spearman's rank correlation: does the area go up and down when the volume
does? Pearson's correlation is reported too, plus the number of matched dates.

Spearman has a blind spot: on a plateau (volume nearly constant for months) the ranks
inside the plateau are noise, and an area drifting wrongly with a slight volume drift scores
*better* than a flat, correct one (La Serena 2025: a measurement error raised ρ). Hence a
third score, the gap to the monotone curve: the mean distance (km², and % of the median
area) between each point and the best non-decreasing curve area = f(volume), found by
isotonic regression. It needs no assumption on the curve's shape, only that a fuller
reservoir is never smaller, and it measures scatter in the unit of the result.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np

from sinon.analysis.series import SeriesPoint

# Axis labels per nature of the reference (see sinon.reference.base).
NATURE_LABELS = {"volume": "Stored volume", "level": "Water level",
                 "fill_ratio": "Fill ratio", "area": "Water area"}


def _value(reading) -> float:
    """Value of a reference reading: RefReading.value, or a MITECO Reading's volume."""
    return reading.value if hasattr(reading, "value") else reading.volume_hm3


def reference_label(readings) -> str:
    """'Stored volume (hm³)', 'Water level (m)'... for the first reading's nature."""
    if not readings:
        return "Reference"
    r = readings[0]
    nature, unit = getattr(r, "nature", "volume"), getattr(r, "unit", "hm3")
    unit = {"hm3": "hm³", "km2": "km²"}.get(unit, unit)
    return f"{NATURE_LABELS.get(nature, nature)} ({unit})"


@dataclass(frozen=True)
class Pair:
    day: date
    area_km2: float
    reference: float
    gap_days: int


@dataclass(frozen=True)
class Scores:
    n: int
    pearson: float
    spearman: float
    monotone_gap_km2: float = float("nan")  # mean |area - monotone fit|
    monotone_gap_pct: float = float("nan")  # the same, % of the median area


def match(points: list[SeriesPoint], readings: list, mask: str = "water",
          max_gap_days: int = 4) -> list[Pair]:
    """Pair each satellite pass with the closest weekly reading (at most `max_gap_days`
    apart); outliers flagged in the series are left out. `readings`: RefReading (any
    source) or MITECO Reading, sorted by date."""
    days = np.array([r.day.toordinal() for r in readings])
    pairs = []
    for p in points:
        if p.outlier.get(mask) or len(days) == 0:
            continue
        i = int(np.argmin(np.abs(days - p.day.toordinal())))
        gap = abs(int(days[i]) - p.day.toordinal())
        if gap <= max_gap_days:
            pairs.append(Pair(p.day, p.filled_km2.get(mask, p.areas_km2[mask]),
                              _value(readings[i]), gap))
    return pairs


def _ranks(x: np.ndarray) -> np.ndarray:
    order = np.argsort(x, kind="mergesort")
    ranks = np.empty(len(x))
    ranks[order] = np.arange(len(x))
    for v in np.unique(x):  # average ranks for ties
        same = x == v
        ranks[same] = ranks[same].mean()
    return ranks


def isotonic(y: np.ndarray) -> np.ndarray:
    """Least-squares non-decreasing fit of `y` (pool adjacent violators): neighbouring
    values that go down are replaced by their mean until the sequence never decreases."""
    blocks: list[list[float]] = []  # [mean, weight]
    for v in np.asarray(y, dtype=float):
        blocks.append([v, 1.0])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            v2, w2 = blocks.pop()
            v1, w1 = blocks.pop()
            blocks.append([(v1 * w1 + v2 * w2) / (w1 + w2), w1 + w2])
    return np.concatenate([np.full(int(w), v) for v, w in blocks]) if blocks else np.array([])


def score(pairs: list[Pair]) -> Scores:
    if len(pairs) < 3:
        return Scores(len(pairs), float("nan"), float("nan"))
    a = np.array([p.area_km2 for p in pairs])
    v = np.array([p.reference for p in pairs])
    pearson = float(np.corrcoef(a, v)[0, 1])
    spearman = float(np.corrcoef(_ranks(a), _ranks(v))[0, 1])
    by_volume = a[np.argsort(v, kind="mergesort")]
    gap = float(np.mean(np.abs(by_volume - isotonic(by_volume))))
    return Scores(len(pairs), pearson, spearman, gap, 100 * gap / float(np.median(a)))


def plot_validation(points: list[SeriesPoint], readings: list, pairs: list[Pair],
                    scores: Scores, path: Path, title: str, mask: str = "water",
                    attribution: str = "MITECO Boletín Hidrológico (provisional data)") -> Path:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, (ax, ax_sc) = plt.subplots(1, 2, figsize=(13, 4.5), dpi=120,
                                    gridspec_kw={"width_ratios": [2.3, 1]})
    good = [p for p in points if not p.outlier.get(mask)]
    ax.plot([p.day for p in good], [p.filled_km2.get(mask, p.areas_km2[mask]) for p in good],
            marker="o", ms=3.5, lw=1.4, color="#1e88e5", label="Water area, Sentinel-2 (km²)")
    ax.set_ylabel("Water area (km²)", color="#1e88e5")
    ax2 = ax.twinx()
    if good:
        lo, hi = good[0].day, good[-1].day
        ref = [r for r in readings if lo <= r.day <= hi]
        ax2.plot([r.day for r in ref], [_value(r) for r in ref], color="#444", lw=1.2,
                 label=f"{reference_label(readings)}, reference")
    ax2.set_ylabel(reference_label(readings), color="#444")
    ax.set_title(title, loc="left", fontsize=11)
    ax.grid(alpha=0.3)
    h1, l1 = ax.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax.legend(h1 + h2, l1 + l2, frameon=False, fontsize=8, loc="lower left")
    fig.autofmt_xdate()

    ax_sc.scatter([p.reference for p in pairs], [p.area_km2 for p in pairs], s=14,
                  color="#1e88e5")
    ax_sc.set_xlabel(f"Reference: {reference_label(readings)}")
    ax_sc.set_ylabel("Satellite water area (km²)")
    ax_sc.set_title(f"n = {scores.n}   Spearman ρ = {scores.spearman:.2f}   "
                    f"Pearson r = {scores.pearson:.2f}\ngap to monotone curve "
                    f"{scores.monotone_gap_km2:.2f} km² ({scores.monotone_gap_pct:.1f} %)",
                    fontsize=9)
    ax_sc.grid(alpha=0.3)
    for a in (ax, ax_sc):
        a.spines[["top"]].set_visible(False)
    fig.text(0.01, 0.01, f"Contains modified Copernicus Sentinel data. Reference: "
             f"{attribution}. SinoN", fontsize=7, color="grey")
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    plt.close(fig)
    return path
