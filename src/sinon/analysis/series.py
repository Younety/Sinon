"""Time series: one or more masks measured on every usable satellite pass over a period.

Three safeguards make the series trustworthy:

1. A pass is kept only if its scenes cover the whole area (adjacent tiles of the same pass
   are merged when the area straddles a tile edge) and enough of it can be judged
   (cloud-free, not snow-covered for the water mask). Rejected passes are listed with the
   reason, so the series can be audited.
2. Gaps (clouds, ice) inside kept passes are filled from the series itself: each pixel's
   water frequency over all passes ("occurrence") tells how a hidden pixel most likely
   behaves. For each date, hidden pixels take the wet share of visible pixels with the same
   occurrence. This is the approach of the reservoir gap-filling literature (Zhao & Gao 2018;
   Mullen et al. 2021); without it, a cloud over 20 % of a lake reads as a 20 % drop.
3. Pixels missed by a mask's rule on one date but flagged by ESA's scene classification
   (e.g. a lake under haze or sun glint) are accepted where the pixel belongs to the mask on
   many other dates; isolated look-alikes (dark forest classified as water) are not.
4. Remaining outliers are flagged (not deleted) with a Hampel filter: a value further than
   3 scaled median absolute deviations from the median of its neighbours.
"""

from __future__ import annotations

import csv
import math
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np

from sinon.aoi import AOI
from sinon.data.backends.base import SENTINEL_2_L2A, DataBackend, SceneRef
from sinon.data.fetch import aoi_cloud_free_fraction, coverage, fetch_masks

OCCURRENCE_BINS = np.linspace(0.0, 1.0, 11)  # 10 classes of water frequency
HAMPEL_WINDOW = 3  # neighbours on each side
HAMPEL_K = 3.0


@dataclass
class SeriesPoint:
    day: date
    scene_id: str
    cloud_cover: float | None  # whole tile, from the catalogue
    valid_fraction: float  # judgeable share of the AOI (first non-cloud mask)
    areas_km2: dict[str, float] = field(default_factory=dict)  # observed pixels only
    filled_km2: dict[str, float] = field(default_factory=dict)  # gaps estimated
    outlier: dict[str, bool] = field(default_factory=dict)
    frames: dict[str, Path] = field(default_factory=dict)  # mask image of each pass
    scenes: list = field(default_factory=list, repr=False)  # tiles of the pass
    # Share of the outline's edge covered by the mask: a lake reaching its outline is
    # bigger than the outline (record level, outline too tight) and its area is cut.
    edge_contact: dict[str, float] = field(default_factory=dict)
    # Mask area inside the lake's maximum extent 1984-2020 (JRC), when it is known: water
    # beyond it on a low-water date is more likely shadows or wet fields than lake.
    in_max_extent_km2: dict[str, float] = field(default_factory=dict)
    doubtful: dict[str, bool] = field(default_factory=dict)  # see cli._check_edge


@dataclass(frozen=True)
class Rejected:
    day: date
    scene_id: str
    reason: str


def best_per_day(scenes: list[SceneRef], aoi: AOI) -> list[SceneRef]:
    """Keep one scene per day (overlapping tiles), the one covering most, then clearest."""
    def rank(s: SceneRef):
        return (coverage(s, aoi), -(s.cloud_cover if s.cloud_cover is not None else 100))

    by_day: dict[date, SceneRef] = {}
    for s in scenes:
        d = s.acquired_at.date()
        if d not in by_day or rank(s) > rank(by_day[d]):
            by_day[d] = s
    return [by_day[d] for d in sorted(by_day)]


def passes_per_day(scenes: list[SceneRef], aoi: AOI, full: float = 0.99) -> list[list[SceneRef]]:
    """One pass per day: the scene covering most of the area, plus, when that is not all of
    it, the other tiles of that day that add coverage (a large lake often straddles two
    Sentinel-2 tiles, 110 km wide, so no single tile ever covers it)."""
    def rank(s: SceneRef):
        return (coverage(s, aoi), -(s.cloud_cover if s.cloud_cover is not None else 100))

    by_day: dict[date, list[SceneRef]] = {}
    for s in scenes:
        by_day.setdefault(s.acquired_at.date(), []).append(s)
    passes = []
    for d in sorted(by_day):
        pool = sorted(by_day[d], key=rank, reverse=True)
        chosen = [pool[0]]
        for s in pool[1:]:
            current = coverage(chosen, aoi)
            if current >= full:
                break
            if coverage([*chosen, s], aoi) > current + 0.005:
                chosen.append(s)
        passes.append(chosen)
    return passes


def _process(scenes, backend, aoi, masks, cache_dir, min_valid, refresh, resolution_m):
    scene = scenes[0]
    d = scene.acquired_at.date()
    ids = "+".join(s.id for s in scenes)
    cov = coverage(scenes, aoi)
    if cov < 0.99:
        return Rejected(d, ids, f"covers only {cov:.0%} of the area"), None
    # Cheap check first: the classification band alone tells whether the area is clear.
    clear = aoi_cloud_free_fraction(scenes, backend, aoi, cache_dir, refresh=refresh,
                                    resolution_m=resolution_m)
    if clear is not None and clear < min_valid:
        return Rejected(d, ids, f"only {clear:.0%} of the area cloud-free"), None
    results = fetch_masks(scenes, backend, aoi, masks, cache_dir, refresh=refresh,
                          resolution_m=resolution_m)
    main = next((r for r in results if r.name != "clouds"), results[0])
    if main.valid_fraction < min_valid:
        return Rejected(d, ids, f"only {main.valid_fraction:.0%} of the area judgeable "
                                     f"for {main.name} (clouds, snow or ice)"), None
    clouds = [s.cloud_cover for s in scenes if s.cloud_cover is not None]
    point = SeriesPoint(d, ids, sum(clouds) / len(clouds) if clouds else None,
                        main.valid_fraction,
                        {r.name: r.area_km2 for r in results},
                        frames={r.name: r.png_path for r in results}, scenes=list(scenes))
    return point, results


RESCUE_MIN_OCCURRENCE = 0.25
# ... and the main rule alone must have seen it on this share of its dates: a pixel MNDWI
# never calls water in two years (dark forest ESA calls water every day) is not a lake.
RESCUE_MIN_MAIN = 0.05


def rescue(point_results: list[tuple[SeriesPoint, list]], pixel_area_km2: float,
           min_occurrence: float = RESCUE_MIN_OCCURRENCE,
           min_main: float = RESCUE_MIN_MAIN) -> None:
    """Accept a mask's "maybe" pixels where the pixel is in the mask or "maybe" on at least
    `min_occurrence` of the dates it was seen, and in the mask itself on at least
    `min_main` of them. For water: a lake under haze or glint, still classified as water by
    ESA, is kept; a look-alike the main rule never confirms (dark forest classified as water
    by ESA) is not. In place, before fill_gaps.

    The occurrence counts "maybe" dates too: counting the main rule alone missed land
    flooded recently and often hidden from MNDWI. La Serena, 2025: from March the lake
    covered new ground, MNDWI failed there on many dates (summer glint or haze, winter
    over-corrected green), the occurrence stayed below 25 % and 17.5 km² of water were
    lost on 9 July. Validation 2024-2025: mean gap to the monotone area-volume curve
    1.08 -> 0.40 km² on La Serena (0.49 without `min_main`), unchanged on Buendía
    (0.13 km²); `min_main` at 2 %, 5 %, 10 %: 0.36, 0.40, 0.53 km²."""
    if not point_results:
        return
    for i, first in enumerate(point_results[0][1]):
        if first.maybe is None:
            continue
        masks = [res[i] for _, res in point_results]
        seen = sum(m.valid.astype("uint16") for m in masks)
        main = sum(m.mask.astype("uint16") for m in masks)
        wet = sum((m.mask | m.maybe).astype("uint16") for m in masks)
        with np.errstate(invalid="ignore", divide="ignore"):
            often = ((np.where(seen > 0, wet / seen, 0) >= min_occurrence)
                     & (np.where(seen > 0, main / seen, 0) >= min_main))
        for (p, _), m in zip(point_results, masks, strict=True):
            add = m.maybe & often
            if add.any():
                m.mask[add] = True
                p.areas_km2[first.name] += float(add.sum()) * pixel_area_km2


EDGE_CONTACT_LIMIT = 0.05  # rivers entering a lake touch a few % of its edge, no more


def _edge_contact(point_results, aoi: AOI, grid) -> None:
    """Share of the outline's edge pixels covered by each mask, per pass. In place."""
    from sinon.data.fetch import _inside

    if not point_results:
        return
    inside = _inside(aoi, grid)
    core = inside.copy()
    core[1:, :] &= inside[:-1, :]
    core[:-1, :] &= inside[1:, :]
    core[:, 1:] &= inside[:, :-1]
    core[:, :-1] &= inside[:, 1:]
    core[0, :] = core[-1, :] = False  # beyond the grid is outside the outline too
    core[:, 0] = core[:, -1] = False
    edge = inside & ~core
    n_edge = max(int(edge.sum()), 1)
    for p, results in point_results:
        for r in results:
            if r.name != "clouds" and r.mask is not None:
                p.edge_contact[r.name] = float((r.mask & edge).sum()) / n_edge


def touching_edge(points, mask: str, limit: float = EDGE_CONTACT_LIMIT) -> list:
    """Passes where the mask covers more than `limit` of the outline's edge."""
    return [p for p in points if p.edge_contact.get(mask, 0.0) > limit]


# A pass reaching the outline's edge counts as a record level only if the lake also fills
# at least this share of its maximum extent: dark land taken for water reaches the edge
# without filling the lake. On Buendía, 6 Feb 2025 (580 hm³), a radiometric error (offset
# removed twice, since fixed) made dark slopes "water": 32 % of the edge, 82-86 % of the
# extent; real high water (May-June 2025, 920-930 hm³) filled 93-99 %.
RECORD_SHARE = 0.9


def record_levels(points, mask: str, max_extent_km2: float | None) -> tuple[list, list]:
    """Split the passes touching the edge into (record levels, doubtful). A record level
    is not an outlier and fills RECORD_SHARE of the maximum extent: measured inside the
    extent when it was given to build_series, else on the whole area. Without a known
    maximum extent, every non-outlier touching pass counts as a record level."""
    record, doubtful = [], []
    for p in touching_edge(points, mask):
        area = p.in_max_extent_km2.get(mask, p.areas_km2.get(mask, 0.0))
        ok = not p.outlier.get(mask) and (
            max_extent_km2 is None or area >= RECORD_SHARE * max_extent_km2)
        (record if ok else doubtful).append(p)
    return record, doubtful


def _in_max_extent(point_results, extent: AOI, grid) -> None:
    """Mask area inside the maximum extent, per pass. In place."""
    from sinon.data.fetch import _inside

    zone = _inside(extent, grid)
    for p, results in point_results:
        for r in results:
            if r.name != "clouds" and r.mask is not None:
                p.in_max_extent_km2[r.name] = float((r.mask & zone).sum()) * grid.pixel_area_km2


def _paler(colour: tuple[int, int, int]) -> tuple[int, int, int]:
    return tuple(int(c + (255 - c) * 0.6) for c in colour)


def fill_gaps(point_results: list[tuple[SeriesPoint, list]], pixel_area_km2: float,
              frames: bool = True) -> None:
    """Fill hidden pixels from per-pixel occurrence (see module docstring). In place.
    With `frames`, also writes for each pass an image where the hidden pixels estimated as
    wet are drawn in a paler colour (the area figures do not depend on it)."""
    from sinon.analysis.indices import MASKS, mask_rgba
    from sinon.data.fetch import _save_png

    if not point_results:
        return
    names = [r.name for r in point_results[0][1]]
    for i, name in enumerate(names):
        masks = [res[i] for _, res in point_results]
        if masks[0].name == "clouds":
            for p, _ in point_results:
                p.filled_km2[name] = p.areas_km2[name]
            continue
        seen = np.zeros(masks[0].mask.shape, dtype="uint16")
        wet = np.zeros_like(seen)
        for m in masks:
            seen += m.valid
            wet += m.mask
        with np.errstate(invalid="ignore", divide="ignore"):
            occurrence = np.where(seen > 0, wet / seen, np.nan)
        # Pixels never seen clear (inside the AOI) get occurrence 0: they cannot be filled.
        bins = np.clip(np.digitize(np.nan_to_num(occurrence), OCCURRENCE_BINS[1:-1]), 0, 9)
        inside = np.zeros_like(seen, dtype=bool)
        for m in masks:
            inside |= m.valid
        spec = MASKS[name]
        for (p, _), m in zip(point_results, masks, strict=True):
            hidden = inside & ~m.valid
            estimate = float(m.mask.sum())
            likely = np.zeros_like(hidden)  # hidden pixels more likely wet than not, for display
            for b in range(10):
                in_b = hidden & (bins == b)
                hidden_b = int(in_b.sum())
                if not hidden_b:
                    continue
                visible_b = m.valid & (bins == b)
                n = int(visible_b.sum())
                share = (m.mask & visible_b).sum() / n if n else (b + 0.5) / 10
                estimate += hidden_b * float(share)
                if share >= 0.5:
                    likely |= in_b
            p.filled_km2[name] = estimate * pixel_area_km2
            if frames and name in p.frames:
                # Observed pixels in the mask colour, estimated ones (under clouds) paler.
                # Islands stay dry: pixels never or rarely wet have a low occurrence.
                rgba = mask_rgba(m.mask, spec.colour)
                rgba[likely] = (*_paler(spec.colour), 150)
                path = p.frames[name].with_name(p.frames[name].stem + "_filled.png")
                _save_png(rgba, path)
                p.frames[f"{name}_filled"] = path


def flag_outliers(points: list[SeriesPoint], name: str) -> None:
    values = [p.filled_km2.get(name, p.areas_km2[name]) for p in points]
    for i, p in enumerate(points):
        lo, hi = max(0, i - HAMPEL_WINDOW), min(len(values), i + HAMPEL_WINDOW + 1)
        neighbours = values[lo:i] + values[i + 1:hi]
        if len(neighbours) < 3:
            p.outlier[name] = False
            continue
        med = float(np.median(neighbours))
        mad = 1.4826 * float(np.median(np.abs(np.asarray(neighbours) - med)))
        p.outlier[name] = bool(mad > 0 and abs(values[i] - med) > HAMPEL_K * mad)


def search_by_year(backend: DataBackend, aoi: AOI, start: date, end: date,
                   max_cloud: float | None, max_scenes: int) -> tuple[list[SceneRef], bool]:
    """Scenes over the period, one catalogue query per calendar year, each capped at
    `max_scenes`; `truncated` if any year reached its cap. A large area straddles several
    tiles: La Serena touches 6, giving 480 scenes in 2024 and 632 in 2025 (Sentinel-2C
    joined), so one capped two-year query lost the oldest passes, the catalogue sorting
    newest first. Per year, the query stays bounded and a past year stays cached for a
    month (see cache.search_ttl) while the current one is refreshed."""
    scenes: list[SceneRef] = []
    truncated = False
    for year in range(start.year, end.year + 1):
        found = backend.search(SENTINEL_2_L2A, aoi.bbox, max(start, date(year, 1, 1)),
                               min(end, date(year, 12, 31)), max_cloud_cover=max_cloud,
                               limit=max_scenes)
        truncated |= len(found) >= max_scenes
        scenes += found
    return scenes, truncated


def build_series(backend: DataBackend, aoi: AOI, start: date, end: date, masks: list[str],
                 cache_dir: Path, *, max_cloud: float = 60.0, min_valid: float = 0.7,
                 max_scenes: int = 1000, refresh: bool = False, workers: int = 4,
                 progress=None, resolution_m: float | None = None,
                 max_extent: AOI | None = None) -> tuple[list[SeriesPoint], list[Rejected], bool]:
    """Returns (points, rejected, truncated). `truncated` means the catalogue returned
    `max_scenes` results for one calendar year (see search_by_year), so passes of that year
    may be missing: raise it.
    `resolution_m` None picks it from the size of the area (see fetch.auto_resolution).
    `max_extent`: the lake's maximum extent (JRC), to tell record levels from false
    detections at the outline's edge (see record_levels).

    Passes are processed `workers` at a time: the time goes into waiting for remote reads,
    not into computing, so a few parallel downloads divide the duration accordingly. Four is
    a modest load for cloud object stores (S3, Azure) built for many concurrent readers.
    """
    from sinon.data.fetch import Grid, auto_resolution

    res = resolution_m or auto_resolution(aoi.bbox)

    scenes, truncated = search_by_year(backend, aoi, start, end, max_cloud, max_scenes)
    candidates = passes_per_day(scenes, aoi)
    kept, rejected = [], []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(_process, s, backend, aoi, masks, cache_dir, min_valid,
                               refresh, res): s for s in candidates}
        for i, fut in enumerate(as_completed(futures), 1):
            outcome, results = fut.result()
            if progress:
                progress(i, len(candidates), futures[fut][0], outcome)
            if results is None:
                rejected.append(outcome)
            else:
                kept.append((outcome, results))
    kept.sort(key=lambda pr: pr[0].day)
    rejected.sort(key=lambda r: r.day)

    grid = Grid.snapped(aoi.bbox, res)  # the grid fetch_masks used
    pixel_area = grid.pixel_area_km2
    rescue(kept, pixel_area)
    fill_gaps(kept, pixel_area)
    _edge_contact(kept, aoi, grid)
    if max_extent is not None and kept:
        _in_max_extent(kept, max_extent, grid)
    points = [p for p, _ in kept]
    for name in masks:
        flag_outliers(points, name)
    return points, rejected, truncated


def write_csv(points: list[SeriesPoint], masks: list[str], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        cols = []
        for m in masks:
            cols += [f"{m}_observed_km2", f"{m}_filled_km2", f"{m}_outlier"]
        w.writerow(["date", "scene_id", "tile_cloud_cover_pct", "aoi_judgeable_fraction",
                    *cols])
        for p in points:
            row = [p.day.isoformat(), p.scene_id,
                   "" if p.cloud_cover is None else round(p.cloud_cover, 2),
                   round(p.valid_fraction, 4)]
            for m in masks:
                row += [round(p.areas_km2.get(m, math.nan), 4),
                        round(p.filled_km2.get(m, math.nan), 4), int(p.outlier.get(m, False))]
            w.writerow(row)
    return path


def plot(points: list[SeriesPoint], masks: list[str], path: Path, title: str) -> Path:
    import matplotlib

    matplotlib.use("Agg")  # no display needed
    import matplotlib.pyplot as plt

    from sinon.analysis.indices import MASKS

    fig, ax = plt.subplots(figsize=(10, 4.5), dpi=120)
    for m in masks:
        colour = tuple(c / 255 for c in MASKS[m].colour)
        good = [p for p in points if not p.outlier.get(m)]
        bad = [p for p in points if p.outlier.get(m)]
        ax.plot([p.day for p in good], [p.filled_km2.get(m, p.areas_km2[m]) for p in good],
                marker="o", ms=4, lw=1.5, color=colour, label=f"{m} (gaps filled)")
        ax.scatter([p.day for p in good], [p.areas_km2[m] for p in good], s=8,
                   color=colour, alpha=0.35, label=f"{m} (observed pixels only)")
        if bad:
            ax.scatter([p.day for p in bad], [p.filled_km2.get(m, p.areas_km2[m]) for p in bad],
                       marker="x", s=40, color="#e63946", label=f"{m} outlier (flagged)")
    ax.set_ylabel("Area (km²)")
    ax.set_title(title, loc="left", fontsize=11)
    ax.grid(alpha=0.3)
    ax.legend(frameon=False, fontsize=8)
    ax.spines[["top", "right"]].set_visible(False)
    fig.text(0.01, 0.01, "Contains modified Copernicus Sentinel data — SinoN",
             fontsize=7, color="grey")
    fig.autofmt_xdate()
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    plt.close(fig)
    return path
