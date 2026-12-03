"""Rhône-Méditerranée monthly hydrological bulletins (DREAL coordinating the basin): fill
ratio on the 1st of the month of about 30 reservoirs (Serre-Ponçon, Sainte-Croix,
Castillon, Vouglans...), figures from their operators (EDF's in red in the tables).

Only the bulletins whose reservoir table is text can be read: August 2017 to December 2019
and some months of 2022 (`*_BSHRMed_Retenues.pdf`, `*_Cartes_tableau_barrages_site.pdf`,
`*retenues*.pdf`). From 2023 the tables are pictures and are skipped; 2020-2021 have no page
on the site. The site has no file list: SinoN walks the bulletin index pages (`/bsh` and
the archive), then each month's page, and keeps the PDFs whose name says "retenues" or
"barrages". Past bulletins never change, so each PDF is read once and its figures kept.

Licence: none stated on the documents (French public information, reusable with the
source cited). Attribution: "DREAL, Délégation de bassin Rhône-Méditerranée, bulletin de
situation hydrologique; data from the reservoir operators".
"""

from __future__ import annotations

import io
import re
import unicodedata
from datetime import date
from pathlib import Path
from urllib.parse import urljoin

import httpx

from sinon.cache import JsonCache, Throttle, polite_request
from sinon.reference.base import FILL_RATIO, ReferenceSource, RefReading, RefSite

BASE = "https://www.rhone-mediterranee.eaufrance.fr"
INDEXES = ("/bsh",
           ("/sobriete-des-usages-et-partage-de-la-ressourcesituation-hydrologique-sur-le-"
           "bassin-rhone/bulletins"))
USER_AGENT = "sinon-eo (github.com/Younety/sinon)"
INDEX_TTL_S = 30 * 86400
FOREVER_S = 100 * 365 * 86400
TABLE_FILE = re.compile(r"retenue|barrage", re.IGNORECASE)
MONTHS = {"janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
          "juillet": 7, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
          "decembre": 12}
# Reservoirs of the tables, as printed (accents may be lost in the PDF text).
RESERVOIRS = ("Serre-Ponçon", "Sainte-Croix", "Castillon", "Saint-Cassien", "Vouglans",
              "Salagou", "Avène", "Les Olivettes", "Galaube", "Ganguise", "Agly", "Caramany",
              "Matemale", "Puyvalador", "Villeneuve de la Raho", "Vinça", "Les Bouillouses",
              "Grandes Pâtures", "Senechas", "Ste Cecile d'Andorge", "Groupe du Chassezac",
              "Chazilly", "Panthier", "Canal du Centre")
_THROTTLE = Throttle(1.0)


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return " ".join(text.split())


def _name_pattern(name: str) -> str:
    """Regex for a name whose accented letters may come out of the PDF as anything."""
    return "".join("." if ord(ch) > 127 else re.escape(ch) for ch in name)


_ROW = {name: re.compile(rf"^\s*{_name_pattern(name)}\s+(?:\d{{1,3}}(?: \d{{3}})+\s+)?"
                         r"(\d{1,3}(?:,\d+)?)(?!\d)", re.MULTILINE) for name in RESERVOIRS}
_DAY = re.compile(r"Situation au\s+1\s*er\s+([^\s\d]+)\s+(20\d\d)", re.IGNORECASE)


def parse_table(text: str) -> tuple[date, dict[str, float]] | None:
    """(1st of the month, {reservoir: fill %}) from a table's text, or None."""
    m = _DAY.search(text)
    if not m:
        return None
    raw = m.group(1).lower()
    # "février" may come out as "f?vrier" or "f�vrier": a lost letter matches any.
    pattern = "".join("." if not ch.isascii() or ch == "?" else re.escape(ch) for ch in raw)
    month = MONTHS.get(_fold(raw)) or next(
        (v for k, v in MONTHS.items() if re.fullmatch(pattern, k)), None)
    if month is None:
        return None
    values = {}
    for name, rx in _ROW.items():
        hit = rx.search(text)
        if hit:
            v = float(hit.group(1).replace(",", "."))
            if 0 <= v <= 110:
                values[name] = v
    return (date(int(m.group(2)), month, 1), values) if values else None


def pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def month_links(html: str) -> list[str]:
    """Links of an index page that lead to one month's bulletin."""
    out = []
    for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.DOTALL):
        text = _fold(re.sub(r"<[^>]+>|&nbsp;", " ", m.group(2)))
        if re.search(r"\b(" + "|".join(MONTHS) + r")\b.*\b20[12]\d\b", text) and \
                ("situation-hydrologique" in m.group(1) or m.group(1).startswith("/node/")):
            out.append(m.group(1))
    return list(dict.fromkeys(out))


def table_pdfs(html: str) -> list[str]:
    pdfs = re.findall(r'href="([^"]+\.pdf)"', html, re.IGNORECASE)
    return list(dict.fromkeys(p for p in pdfs if TABLE_FILE.search(p.rsplit("/", 1)[-1])))


class RMBulletinSource(ReferenceSource):
    id = "rm-bulletin"
    name = "Rhône-Méditerranée hydrological bulletins"
    licence = "French public information (no licence stated; reuse citing the source)"
    attribution = ("DREAL, Délégation de bassin Rhône-Méditerranée, bulletin de situation "
                   "hydrologique; data from the reservoir operators (EDF...)")
    coverage = ("FR",)
    natures = (FILL_RATIO,)

    def __init__(self, cache_dir: Path = Path("cache"),
                 client: httpx.Client | None = None) -> None:
        super().__init__(cache_dir)
        self.cache = JsonCache(cache_dir / "reference" / "rm_bulletin")
        self._client = client
        self._tables: dict | None = None

    def _http(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=120, follow_redirects=True,
                                        headers={"User-Agent": USER_AGENT})
        return self._client

    def _get(self, url: str) -> httpx.Response:
        _THROTTLE.wait()
        resp = polite_request(self._http(), "GET", url)
        resp.raise_for_status()
        return resp

    def _page(self, path: str, ttl_s: float) -> str:
        key = JsonCache.key("page", path)
        html = self.cache.get(key, ttl_s)
        if html is None:
            html = self._get(urljoin(BASE, path)).text
            self.cache.set(key, html)
        return html

    def _months(self, refresh: bool) -> list[str]:
        months: list[str] = []
        for index in INDEXES:
            for page in range(20):  # the pager: ?page=1, 2... until nothing new
                path = index if page == 0 else f"{index}?page={page}"
                html = self._page(path, 0 if refresh else INDEX_TTL_S)
                new = [m for m in month_links(html) if m not in months]
                if not new:
                    break
                months += new
        return months

    def update(self, *, refresh: bool = False) -> None:
        """Walk the index pages (monthly), read every table PDF not read yet."""
        tables = self.cache.get("tables", FOREVER_S) or {}
        checked = self.cache.get("checked", INDEX_TTL_S)
        if checked is not None and not refresh:
            self._tables = tables
            return
        for month in self._months(refresh):
            html = self._page(month, FOREVER_S)
            for pdf in table_pdfs(html):
                if pdf in tables:
                    continue
                try:
                    parsed = parse_table(pdf_text(self._get(urljoin(BASE, pdf)).content))
                except Exception:  # noqa: BLE001 - one unreadable PDF must not stop the rest
                    parsed = None
                tables[pdf] = None if parsed is None else {
                    "day": parsed[0].isoformat(), "values": parsed[1]}
                self.cache.set("tables", tables)
        self.cache.set("checked", True)
        self._tables = tables

    def _data(self) -> dict:
        if self._tables is None:
            self.update()
        return self._tables or {}

    def find_sites(self, query: str) -> list[RefSite]:
        q = _fold(query)
        names = sorted({n for t in self._data().values() if t for n in t["values"]})
        exact = [n for n in names if _fold(n) == q]
        hits = exact or [n for n in names if q in _fold(n)]
        return [RefSite(self.id, n, n, {}) for n in hits]

    def place_query(self, ref: str) -> str:
        return f"Lac de {ref}"

    def series(self, ref: str) -> list[RefReading]:
        by_day = {}
        for t in self._data().values():
            if t and ref in t["values"]:
                by_day[t["day"]] = t["values"][ref]
        if not by_day:
            raise LookupError(f"no reservoir {ref!r} in the Rhône-Méditerranée bulletins; "
                              f"known: {', '.join(RESERVOIRS)}")
        return [RefReading(date.fromisoformat(d), v, "%", FILL_RATIO)
                for d, v in sorted(by_day.items())]
