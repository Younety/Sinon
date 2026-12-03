"""Official weekly storage of Spanish reservoirs (MITECO Boletín Hidrológico), as ground truth.

The ministry publishes one Access database with every reservoir above 5 hm³, weekly since
1988, at a fixed URL. SinoN downloads it at most once a week (and not at all when the server
says it has not changed), converts it to a compressed CSV in the cache, and never commits it
to the repository. Data are provisional and subject to revision, as the ministry states.
"""

from __future__ import annotations

import csv
import gzip
import json
import tempfile
import time
import unicodedata
import zipfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx

from sinon.cache import DAY
from sinon.reference.base import FILL_RATIO, VOLUME, ReferenceSource, RefReading, RefSite

URL = ("https://www.miteco.gob.es/content/dam/miteco/es/agua/temas/"
       "evaluacion-de-los-recursos-hidricos/boletin-hidrologico/Historico-de-embalses/"
       "BD-Embalses.zip")
TABLE_PREFIX = "T_Datos Embalses"
MAX_AGE_S = 7 * DAY  # the bulletin is weekly
USER_AGENT = "sinon-eo (github.com/Younety/sinon)"
COLUMNS = ["date", "basin", "reservoir", "capacity_hm3", "volume_hm3", "hydro"]


@dataclass(frozen=True)
class Reading:
    day: date
    volume_hm3: float
    capacity_hm3: float

    @property
    def fill_ratio(self) -> float:
        return self.volume_hm3 / self.capacity_hm3 if self.capacity_hm3 else float("nan")


def _num(text) -> float | None:
    if text in (None, ""):
        return None
    try:
        return float(str(text).replace(".", "").replace(",", ".")) if "," in str(text) \
            else float(text)
    except ValueError:
        return None


def rows_from_table(table: dict[str, list]) -> list[list]:
    """Access table (column -> values) to clean rows; Spanish decimal commas handled."""
    out = []
    for fecha, ambito, nombre, total, actual, flag in zip(
            table["FECHA"], table["AMBITO_NOMBRE"], table["EMBALSE_NOMBRE"],
            table["AGUA_TOTAL"], table["AGUA_ACTUAL"], table["ELECTRICO_FLAG"], strict=True):
        cap, vol = _num(total), _num(actual)
        if fecha is None or nombre is None or cap is None or vol is None:
            continue
        day = str(fecha)[:10]
        out.append([day, (ambito or "").strip(), nombre.strip(), cap, vol,
                    int(str(flag).strip(". ") == "1")])
    return out


def import_mdb(mdb_path: Path, out_csv: Path) -> Path:
    """Convert the ministry's Access file to the cached CSV (about 30 s, done once a week)."""
    from access_parser import AccessParser

    db = AccessParser(str(mdb_path))
    table_name = next(t for t in db.catalog if t.startswith(TABLE_PREFIX))
    rows = rows_from_table(db.parse_table(table_name))
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_csv.with_suffix(".tmp")
    with gzip.open(tmp, "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        w.writerows(rows)
    tmp.replace(out_csv)
    return out_csv


def update(cache_dir: Path, *, refresh: bool = False, client: httpx.Client | None = None,
           mdb_file: Path | None = None, importer=import_mdb) -> Path:
    """Return the path of an up-to-date CSV, downloading only when needed."""
    folder = cache_dir / "reference"
    folder.mkdir(parents=True, exist_ok=True)
    out_csv, meta_path = folder / "miteco_embalses.csv.gz", folder / "miteco_embalses.json"
    try:
        meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    except ValueError:
        meta = {}  # damaged: behave as if never checked

    if mdb_file is not None:  # manual import of a file the user already has
        importer(mdb_file, out_csv)
        meta.update(source=str(mdb_file), checked_at=time.time())
        _write_meta(meta_path, meta)
        return out_csv
    if (not refresh and out_csv.exists()
            and time.time() - meta.get("checked_at", 0) < MAX_AGE_S):
        return out_csv

    headers = {"User-Agent": USER_AGENT}
    if out_csv.exists() and not refresh:
        if meta.get("etag"):
            headers["If-None-Match"] = meta["etag"]
        if meta.get("last_modified"):
            headers["If-Modified-Since"] = meta["last_modified"]
    own = client is None
    client = client or httpx.Client(timeout=300, follow_redirects=True)
    try:
        with client.stream("GET", URL, headers=headers) as resp:
            if resp.status_code == 304:  # unchanged since last download
                meta["checked_at"] = time.time()
                _write_meta(meta_path, meta)
                return out_csv
            resp.raise_for_status()
            with tempfile.TemporaryDirectory() as tmp:
                zip_path = Path(tmp) / "BD-Embalses.zip"
                with zip_path.open("wb") as f:
                    for chunk in resp.iter_bytes():
                        f.write(chunk)
                with zipfile.ZipFile(zip_path) as z:
                    member = next(n for n in z.namelist() if n.lower().endswith(".mdb"))
                    z.extract(member, tmp)
                importer(Path(tmp) / member, out_csv)
            meta.update(etag=resp.headers.get("ETag"),
                        last_modified=resp.headers.get("Last-Modified"),
                        checked_at=time.time(), source=URL)
    finally:
        if own:
            client.close()
    _write_meta(meta_path, meta)
    return out_csv


def _write_meta(path: Path, meta: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta))
    tmp.replace(path)


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold())
                   if not unicodedata.combining(c))


def load(csv_path: Path) -> dict[str, list[Reading]]:
    data: dict[str, list[Reading]] = {}
    with gzip.open(csv_path, "rt", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            data.setdefault(row["reservoir"], []).append(Reading(
                date.fromisoformat(row["date"]),
                float(row["volume_hm3"]), float(row["capacity_hm3"])))
    for readings in data.values():
        readings.sort(key=lambda r: r.day)
    return data


def search(data: dict[str, list[Reading]], name: str) -> list[str]:
    """Reservoir names matching `name`, accents and case ignored; exact match first.
    Names like 'Breña II, La' are also matched as 'La Breña II'."""
    q = _fold(name).replace("embalse de ", "").strip()

    def variants(n: str) -> list[str]:
        f = _fold(n)
        if ", " in f:
            base, article = f.rsplit(", ", 1)
            return [f, f"{article} {base}"]
        return [f]

    exact = [n for n in data if q in variants(n)]
    partial = [n for n in data if n not in exact and any(q in v for v in variants(n))]
    return exact + sorted(partial)


class MitecoSource(ReferenceSource):
    """MITECO Boletín Hidrológico behind the common interface: the functions above, unchanged,
    with the reservoir name as identifier (the `source_ref` of imported Spanish sites)."""

    id = "miteco"
    name = "MITECO Boletín Hidrológico"
    licence = "Public data (MITECO), provisional"
    attribution = "MITECO Boletín Hidrológico (provisional data)"
    coverage = ("ES",)
    natures = (VOLUME, FILL_RATIO)

    def __init__(self, cache_dir: Path = Path("cache")) -> None:
        super().__init__(cache_dir)
        self._data: dict[str, list[Reading]] | None = None

    def update(self, *, refresh: bool = False, mdb_file: Path | None = None) -> None:
        self._data = load(update(self.cache_dir, refresh=refresh, mdb_file=mdb_file))

    def data(self) -> dict[str, list[Reading]]:
        if self._data is None:
            self.update()
        return self._data

    def place_query(self, ref: str) -> str:
        return f"Embalse de {ref}"

    def find_sites(self, query: str) -> list[RefSite]:
        data = self.data()
        return [RefSite(self.id, n, n, {"capacity_hm3": data[n][-1].capacity_hm3})
                for n in search(data, query)]

    def series(self, ref: str) -> list[RefReading]:
        try:
            readings = self.data()[ref]
        except KeyError:
            raise LookupError(f"{ref!r} is not in the MITECO database") from None
        return [RefReading(r.day, r.volume_hm3, "hm3", VOLUME) for r in readings]
