"""Worldwide benchmark: one validation per lake of data/benchmark/reservoirs.yaml, results
kept per run, summary written to docs/BENCHMARK.md.

A method change (water mask, gap filling, outline) is adopted only if it holds up on this
list, not on one lake. The module holds what can be tested offline: reading the list,
deciding what to run, storing and resuming results, summarising and writing the report.
The validation itself (download, series, scores) is passed in as a function by the CLI.

Statuses of a lake in a run:
  validated     scores with n >= MIN_N matched dates
  insufficient  ran, but fewer than MIN_N matched dates: scores shown, not counted
  failed        an error stopped it; the cause is recorded
  pending       its reference source is not available in SinoN yet: nothing downloaded
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

MIN_N = 20  # matched dates needed to call a lake validated (README rule)
DEFAULT_LIST = Path("data/benchmark/reservoirs.yaml")
VALIDATED, INSUFFICIENT, FAILED, PENDING = "validated", "insufficient", "failed", "pending"


@dataclass(frozen=True)
class Lake:
    id: str
    name: str
    country: str
    continent: str
    hemisphere: str
    kind: str = "reservoir"
    site: str | None = None
    place: str | None = None
    reference_source: str | None = None
    reference_ref: str | None = None
    difficulties: tuple[str, ...] = ()
    note: str = ""


def load_lakes(path: Path = DEFAULT_LIST) -> list[Lake]:
    import yaml

    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))["lakes"]
    lakes, seen = [], set()
    for item in raw:
        ref = item.get("reference") or {}
        lake = Lake(id=item["id"], name=item["name"], country=item["country"].upper(),
                    continent=item["continent"], hemisphere=item["hemisphere"],
                    kind=item.get("kind", "reservoir"), site=item.get("site"),
                    place=item.get("place"), reference_source=ref.get("source"),
                    reference_ref=ref.get("ref"),
                    difficulties=tuple(item.get("difficulties", ())),
                    note=item.get("note", ""))
        if lake.id in seen:
            raise ValueError(f"benchmark list: id {lake.id!r} appears twice")
        if not (lake.site or lake.place):
            raise ValueError(f"benchmark list: {lake.id} needs a site or a place")
        seen.add(lake.id)
        lakes.append(lake)
    return lakes


@dataclass
class Result:
    lake: str
    status: str
    settings_key: str
    n: int = 0
    spearman: float | None = None
    pearson: float | None = None
    monotone_gap_km2: float | None = None
    monotone_gap_pct: float | None = None
    area_min_km2: float | None = None
    area_max_km2: float | None = None
    resolution_m: float | None = None
    outline: str | None = None
    passes_kept: int = 0
    passes_rejected: int = 0
    reference: str | None = None  # "miteco: Buendía (volume, hm3)"
    cause: str = ""  # failed / pending / insufficient: why
    algorithm_version: str = ""
    finished: str = ""
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_json(cls, data: dict) -> Result:
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)


def code_revision(repo: Path = Path(".")) -> str:
    """Short git commit of the code, '+dirty' when files changed since; '' outside git.
    Part of the run name and settings key: a method change committed (or edited) between
    two runs never reuses old results."""
    import subprocess

    try:
        rev = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=repo,
                             capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no",
                                "--", "src"], cwd=repo, capture_output=True, text=True,
                               check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""
    return rev + ("+dirty" if dirty else "")


def settings_key(start: date, end: date, version: str, **settings) -> str:
    """Short hash of what decides a result: period, algorithm version and options. A stored
    result with the same key is reused when resuming."""
    blob = json.dumps({"start": start.isoformat(), "end": end.isoformat(), "version": version,
                       **settings}, sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()[:12]


class RunStore:
    """One folder per run (outputs/benchmark/<run>/), one JSON file per lake, written
    atomically so an interrupted run resumes where it stopped."""

    def __init__(self, root: Path, run: str) -> None:
        self.dir = Path(root) / run
        self.run = run

    def path(self, lake_id: str) -> Path:
        return self.dir / f"{lake_id}.json"

    def load(self, lake_id: str) -> Result | None:
        p = self.path(lake_id)
        if not p.exists():
            return None
        return Result.from_json(json.loads(p.read_text(encoding="utf-8")))

    def save(self, result: Result) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path(result.lake).with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(result), indent=2, ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(self.path(result.lake))

    def all(self) -> dict[str, Result]:
        if not self.dir.exists():
            return {}
        return {p.stem: Result.from_json(json.loads(p.read_text(encoding="utf-8")))
                for p in sorted(self.dir.glob("*.json"))}


def overlap(start: date, end: date, readings, years: float | None = None
            ) -> tuple[date, date] | None:
    """Period of one lake: the campaign's, cut to the dates its reference covers (ResOpsUS
    ends in 2020, some MITECO series stopped years ago). None when they do not meet; the
    lake is then reported without downloading anything."""
    if not readings:
        return None
    first = min(r.day for r in readings)
    last = max(r.day for r in readings)
    lo, hi = max(start, first), min(end, last)
    if years:  # only the latest years: enough for a trend, kinder to the servers
        lo = max(lo, date.fromordinal(hi.toordinal() - round(365.25 * years)))
    return (lo, hi) if lo <= hi else None


def classify(n: int) -> str:
    return VALIDATED if n >= MIN_N else INSUFFICIENT


def run(lakes: list[Lake], validate_one: Callable[[Lake], Result], store: RunStore,
        key: str, available_sources: set[str], *, rerun: bool = False,
        echo: Callable[[str], None] = print) -> list[Result]:
    """Run every lake not already done with the same settings key. `validate_one` does the
    real work and returns a Result (status set by `classify`); any exception it raises is
    recorded as a failure with its message, and the run goes on with the next lake."""
    results = []
    for i, lake in enumerate(lakes, 1):
        old = store.load(lake.id)
        if old is not None and old.settings_key == key and not rerun \
                and old.status != PENDING:
            echo(f"[{i}/{len(lakes)}] {lake.id}: kept from an earlier run ({old.status})")
            results.append(old)
            continue
        if lake.reference_source not in available_sources:
            res = Result(lake.id, PENDING, key, cause=f"reference source "
                         f"{lake.reference_source or 'none'!r} not available in SinoN yet")
        elif lake.reference_ref is None and lake.site is None:
            res = Result(lake.id, PENDING, key, cause="lake not looked up in its reference "
                         f"source ({lake.reference_source}) yet")
        else:
            echo(f"[{i}/{len(lakes)}] {lake.id}: running")
            try:
                res = validate_one(lake)
            except KeyboardInterrupt:
                raise
            except Exception as exc:  # noqa: BLE001 - recorded, never fatal for the run
                res = Result(lake.id, FAILED, key, cause=f"{type(exc).__name__}: {exc}")
            res.settings_key = key
        res.finished = datetime.now(timezone.utc).isoformat(timespec="seconds")
        store.save(res)
        if res.status != PENDING:
            echo(f"[{i}/{len(lakes)}] {lake.id}: {res.status}"
                 + (f", n = {res.n}, ρ = {res.spearman:.3f}" if res.spearman is not None
                    else f" ({res.cause})" if res.cause else ""))
        results.append(res)
    return results


def _fmt(x: float | None, digits: int = 2) -> str:
    return "–" if x is None or math.isnan(x) else f"{x:.{digits}f}"


def _period(r: Result) -> str:
    p = r.extra.get("period") if r.extra else None
    return f"{p[0][:7]} → {p[1][:7]}" if p else "–"


def summary(results: list[Result]) -> dict:
    ok = [r for r in results if r.status == VALIDATED and r.spearman is not None]
    rho = [r.spearman for r in ok]
    bins = {"≥ 0.95": 0, "0.90–0.95": 0, "0.80–0.90": 0, "0.60–0.80": 0, "< 0.60": 0}
    for v in rho:
        k = ("≥ 0.95" if v >= 0.95 else "0.90–0.95" if v >= 0.9 else "0.80–0.90" if v >= 0.8
             else "0.60–0.80" if v >= 0.6 else "< 0.60")
        bins[k] += 1
    counts = {s: sum(r.status == s for r in results)
              for s in (VALIDATED, INSUFFICIENT, FAILED, PENDING)}
    return {"counts": counts, "median_spearman": statistics.median(rho) if rho else None,
            "median_gap_pct": statistics.median([r.monotone_gap_pct for r in ok
                                                 if r.monotone_gap_pct is not None])
            if ok else None, "distribution": bins}


def write_report(path: Path, lakes: list[Lake], results: dict[str, Result], *, run_name: str,
                 start: date, end: date, previous: dict[str, Result] | None = None,
                 previous_name: str | None = None) -> Path:
    """docs/BENCHMARK.md: settings, summary, one row per lake, failures and pending lakes.
    With `previous`, a Δρ column compares with another run (the adoption rule)."""
    rows = [results[lk.id] for lk in lakes if lk.id in results]
    s = summary(rows)
    by_id = {lk.id: lk for lk in lakes}
    versions = sorted({r.algorithm_version for r in rows if r.algorithm_version})
    lines = [
        "# SinoN benchmark",
        "",
        ("Generated by `sinon benchmark`; do not edit by hand. Lakes and why they are there: "
        "`data/benchmark/reservoirs.yaml`. Satellite water area (Sentinel-2 L2A) against a "
        "reference series per lake; Spearman ρ is the main score, with the gap to the "
        "monotone curve (mean distance to the best never-decreasing area = f(reference), % of "
        "the median area). A lake counts as validated with at least "
        f"{MIN_N} matched dates (reading ≤ 4 days from the pass)."),
        "",
        (f"Run `{run_name}`, campaign {start} → {end} (each lake: the part its reference "
        f"covers), SinoN {', '.join(versions) or '?'}."),
        "",
        "## Summary",
        "",
        (f"- {len(rows)} lakes: {s['counts'][VALIDATED]} validated, "
        f"{s['counts'][INSUFFICIENT]} with too few matched dates, {s['counts'][FAILED]} "
        f"failed, {s['counts'][PENDING]} waiting for their reference source."),
        (f"- Median Spearman ρ of validated lakes: {_fmt(s['median_spearman'], 3)}; median gap "
        f"to the monotone curve: {_fmt(s['median_gap_pct'], 1)} % of the median area."),
        "- Distribution of ρ (validated lakes): "
        + ", ".join(f"{k}: {v}" for k, v in s["distribution"].items()) + ".",
        "",
        "## Lakes",
        "",
    ]
    head = ("| Lake | Country | Difficulties | Status | Period | n | ρ | r | Gap (% median) "
            "| Area range (km²) | Pixel (m) | Outline | Reference |")
    sep = "|---|---|---|---|---|---|---|---|---|---|---|---|---|"
    if previous is not None:
        head += f" Δρ vs `{previous_name}` |"
        sep += "---|"
    lines += [head, sep]
    for r in rows:
        lk = by_id[r.lake]
        area = (f"{r.area_min_km2:.2f}–{r.area_max_km2:.2f}"
                if r.area_min_km2 is not None and r.area_max_km2 is not None else "–")
        line = (f"| {lk.name} | {lk.country} ({lk.hemisphere}) | {', '.join(lk.difficulties)} "
                f"| {r.status} | {_period(r)} | {r.n or '–'} | {_fmt(r.spearman, 3)} | {_fmt(r.pearson, 3)} "
                f"| {_fmt(r.monotone_gap_pct, 1)} | {area} | {_fmt(r.resolution_m, 0)} "
                f"| {r.outline or '–'} | {r.reference or lk.reference_source or '–'} |")
        if previous is not None:
            old = previous.get(r.lake)
            delta = (r.spearman - old.spearman if old and old.spearman is not None
                     and r.spearman is not None else None)
            line += f" {'–' if delta is None else f'{delta:+.3f}'} |"
        lines.append(line)
    trouble = [r for r in rows if r.status in (FAILED, INSUFFICIENT)]
    lines += ["", "## Failures and short series", ""]
    lines += [f"- **{by_id[r.lake].name}** ({r.status}): {r.cause or 'see the run log'}"
              for r in trouble] or ["None."]
    pending = [r for r in rows if r.status == PENDING]
    lines += ["", "## Waiting for a reference source", ""]
    by_source: dict[str, list[str]] = {}
    for r in pending:
        by_source.setdefault(by_id[r.lake].reference_source or "none", []).append(
            by_id[r.lake].name)
    lines += [f"- `{src}`: {', '.join(names)}" for src, names in sorted(by_source.items())] \
        or ["None."]
    lines += ["", ("Contains modified Copernicus Sentinel data. Reference data: see "
              "`DATA_SOURCES.md` and each source's attribution (`sinon reference sources`)."), ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
