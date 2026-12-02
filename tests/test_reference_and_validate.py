import gzip
import io
import json
import zipfile
from datetime import date, timedelta

import httpx
import pytest

from sinon.analysis.series import SeriesPoint
from sinon.analysis.validate import match, score
from sinon.reference import miteco

TABLE = {
    "FECHA": ["2025-01-07 00:00:00", "2025-01-14 00:00:00", "2025-01-07 00:00:00", None],
    "AMBITO_NOMBRE": ["Tajo", "Tajo", "Guadiana", "Tajo"],
    "EMBALSE_NOMBRE": ["Buendía", "Buendía", "Breña II, La", "X"],
    "AGUA_TOTAL": ["1.705,00", "1.705,00", "823,00", "1,00"],
    "AGUA_ACTUAL": ["807,00", "815,50", "400,00", "1,00"],
    "ELECTRICO_FLAG": ["1.", "1.", "0.", "0."],
}


def fake_importer(_mdb, out_csv):
    rows = miteco.rows_from_table(TABLE)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(out_csv, "wt", newline="", encoding="utf-8") as f:
        import csv
        w = csv.writer(f)
        w.writerow(miteco.COLUMNS)
        w.writerows(rows)
    return out_csv


def zipped_mdb() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("BD-Embalses.mdb", b"not a real access file")
    return buf.getvalue()


def test_rows_parse_spanish_numbers_and_skip_incomplete():
    rows = miteco.rows_from_table(TABLE)
    assert rows[0] == ["2025-01-07", "Tajo", "Buendía", 1705.0, 807.0, 1]
    assert rows[1][4] == 815.5
    assert len(rows) == 3  # the row without a date is dropped


def test_update_downloads_once_then_uses_cache_and_304(tmp_path):
    calls = []

    def handler(request):
        calls.append(dict(request.headers))
        if "if-none-match" in request.headers:
            return httpx.Response(304)
        return httpx.Response(200, content=zipped_mdb(), headers={"ETag": '"v1"'})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    path = miteco.update(tmp_path, client=client, importer=fake_importer)
    data = miteco.load(path)
    assert [r.volume_hm3 for r in data["Buendía"]] == [807.0, 815.5]
    miteco.update(tmp_path, client=client, importer=fake_importer)
    assert len(calls) == 1  # checked less than a week ago: no request at all
    miteco.update(tmp_path, client=client, importer=fake_importer, refresh=True)
    assert len(calls) == 2
    meta = json.loads((tmp_path / "reference" / "miteco_embalses.json").read_text())
    assert meta["etag"] == '"v1"'


def test_search_ignores_accents_case_and_article_order(tmp_path):
    data = miteco.load(fake_importer(None, tmp_path / "r.csv.gz"))
    assert miteco.search(data, "buendia") == ["Buendía"]
    assert miteco.search(data, "Embalse de Buendía") == ["Buendía"]
    assert miteco.search(data, "La Breña II") == ["Breña II, La"]


def test_match_and_scores():
    start = date(2025, 1, 1)
    readings = [miteco.Reading(start + timedelta(days=7 * i), 500 + 20 * i, 1700)
                for i in range(20)]
    points = [SeriesPoint(start + timedelta(days=7 * i + 2), f"s{i}", 0, 1.0,
                          {"water": 40 + i}, {"water": 40 + i**0.9}) for i in range(20)]
    points[5].outlier["water"] = True
    pairs = match(points, readings)
    assert len(pairs) == 19 and all(p.gap_days == 2 for p in pairs)
    s = score(pairs)
    assert s.spearman == pytest.approx(1.0) and s.pearson > 0.99
    far = [SeriesPoint(start + timedelta(days=400), "x", 0, 1.0, {"water": 1}, {"water": 1})]
    assert match(far, readings) == []
