"""ResOpsUS: daily operations of 679 large US reservoirs (Steyaert et al. 2022), CC BY 4.0.

Storage in million cubic metres (= hm³) and water elevation in metres, gathered from the
reservoir operators, up to 2020. The dataset is frozen: it is downloaded once from Zenodo
(about 300 MB), then only the rows from 2015 on (the Sentinel-2 era) are kept in a small
compressed table under cache/reference; nothing is committed.

Steyaert, J.C., Condon, L.E., Turner, S.W.D., Voisin, N. (2022). ResOpsUS, a dataset of
historical reservoir operations in the contiguous United States. Scientific Data 9, 34.
https://doi.org/10.1038/s41597-022-01134-7 — data: https://doi.org/10.5281/zenodo.5367383
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import math
import unicodedata
import zipfile
from datetime import date
from pathlib import Path

import httpx

from sinon.cache import polite_request
from sinon.reference.base import LEVEL, VOLUME, ReferenceSource, RefReading, RefSite

ZENODO_RECORD = "https://zenodo.org/api/records/6612040"  # latest version (v2, 2021-09-01)
FIRST_DAY = date(2015, 1, 1)  # rows before Sentinel-2 are dropped
USER_AGENT = "sinon-eo (github.com/Younety/sinon)"


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower().strip()


def _num(text: str) -> float | None:
    try:
        v = float(text)
    except ValueError:  # "NA"
        return None
    return None if math.isnan(v) else v


def convert(zip_path: Path, out_csv: Path, out_sites: Path) -> None:
    """Keep date, dam id, storage and elevation from 2015 on, plus the dam list."""
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if not n.startswith("__MACOSX")]
        attrs = next(n for n in names if n.endswith("attributes/reservoir_attributes.csv"))
        sites = {}
        for row in csv.DictReader(io.StringIO(z.read(attrs).decode("utf-8-sig"))):
            sites[row["DAM_ID"]] = {"name": row["DAM_NAME"], "state": row["STATE"],
                                    "lon": _num(row["LONG"]), "lat": _num(row["LAT"])}
        tmp = out_csv.with_suffix(".tmp")
        with gzip.open(tmp, "wt", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["dam_id", "date", "storage_hm3", "elevation_m"])
            for n in names:
                if "/time_series_all/" not in n or not n.endswith(".csv"):
                    continue
                dam = Path(n).stem.rsplit("_", 1)[-1]
                for row in csv.DictReader(io.StringIO(z.read(n).decode("utf-8-sig"))):
                    if row["date"] < FIRST_DAY.isoformat():
                        continue
                    s, e = _num(row["storage"]), _num(row["elevation"])
                    if s is not None or e is not None:
                        w.writerow([dam, row["date"], "" if s is None else s,
                                    "" if e is None else e])
    tmp.replace(out_csv)
    out_sites.write_text(json.dumps(sites, ensure_ascii=False), encoding="utf-8")


def download(folder: Path, client: httpx.Client | None = None) -> Path:
    """The archive of the latest Zenodo version, fetched once (a copy left in the cache
    folder, e.g. resopsus_v2.zip, is used instead)."""
    for p in sorted(folder.glob("resopsus*.zip")):
        return p
    own = client is None
    client = client or httpx.Client(timeout=600, follow_redirects=True,
                                    headers={"User-Agent": USER_AGENT})
    try:
        record = polite_request(client, "GET", ZENODO_RECORD).json()
        files = sorted(record["files"], key=lambda f: f["key"])
        url = files[-1]["links"]["self"]  # "ResOpsUS 2.zip" after "ResOpsUS.zip"
        dest = folder / "resopsus_v2.zip"
        part = dest.with_suffix(".part")
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            with part.open("wb") as f:
                for chunk in resp.iter_bytes():
                    f.write(chunk)
        part.replace(dest)
        return dest
    finally:
        if own:
            client.close()


class ResOpsUSSource(ReferenceSource):
    id = "resopsus"
    name = "ResOpsUS"
    licence = "CC BY 4.0"
    attribution = ("ResOpsUS, Steyaert et al. 2022 (Scientific Data), CC BY 4.0, "
                   "data from US reservoir operators")
    coverage = ("US",)
    natures = (VOLUME, LEVEL)

    def __init__(self, cache_dir: Path = Path("cache")) -> None:
        super().__init__(cache_dir)
        self.folder = cache_dir / "reference"
        self._sites: dict | None = None
        self._rows: dict[str, list] | None = None

    @property
    def _csv(self) -> Path:
        return self.folder / "resopsus.csv.gz"

    @property
    def _sites_file(self) -> Path:
        return self.folder / "resopsus_sites.json"

    def update(self, *, refresh: bool = False) -> None:
        """Frozen dataset: download and convert only if the table is missing."""
        if self._csv.exists() and self._sites_file.exists() and not refresh:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        zip_path = download(self.folder)
        convert(zip_path, self._csv, self._sites_file)
        self._sites = self._rows = None

    def sites(self) -> dict:
        if self._sites is None:
            self.update()
            self._sites = json.loads(self._sites_file.read_text(encoding="utf-8"))
        return self._sites

    def _data(self) -> dict[str, list]:
        if self._rows is None:
            self.update()
            rows: dict[str, list] = {}
            with gzip.open(self._csv, "rt", encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    rows.setdefault(r["dam_id"], []).append(r)
            self._rows = rows
        return self._rows

    def find_sites(self, query: str) -> list[RefSite]:
        q = _fold(query)
        sites = self.sites()
        if q in sites:
            hits = [q]
        else:
            exact = [k for k, s in sites.items() if _fold(s["name"]) == q]
            hits = exact or [k for k, s in sites.items() if q in _fold(s["name"])]
        return [RefSite(self.id, k, sites[k]["name"], dict(sites[k])) for k in hits]

    def place_query(self, ref: str) -> str:
        return f"{self.sites()[ref]['name']} Dam"

    def series(self, ref: str) -> list[RefReading]:
        """Storage (hm³) when the dam reports it, otherwise water elevation (m)."""
        if ref not in self.sites():
            raise LookupError(f"no dam {ref!r} in ResOpsUS (ids are GRanD DAM_ID numbers)")
        rows = self._data().get(ref, [])
        stor = [(r["date"], r["storage_hm3"]) for r in rows if r["storage_hm3"]]
        if stor:
            return [RefReading(date.fromisoformat(d), float(v), "hm3", VOLUME)
                    for d, v in sorted(stor)]
        elev = [(r["date"], r["elevation_m"]) for r in rows if r["elevation_m"]]
        return [RefReading(date.fromisoformat(d), float(v), "m", LEVEL) for d, v in sorted(elev)]

