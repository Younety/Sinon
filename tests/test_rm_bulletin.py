from datetime import date

import httpx
import pytest

from sinon.reference import rm_bulletin as rm

T2015 = """Situation des retenues
Serre-Ponçon 1 029 900 000 50,3 05 SAVINES-LE-LAC 960 067 6 380 158 Durance
Sainte-Croix 301 000 000 88,3 04 SAINTE-CROIX-DE-VERDON
Situation au 1er avril 2015"""
T2019 = """Vouglans 83,00 39 MAISOD Ain multi usages
Castillon 88,58
Serre-Pon�on 65,19 05 SAVINES-LE-LAC Durance multi usages
Situation au 1  er f�vrier 2019"""


def test_parse_both_table_layouts():
    day, v = rm.parse_table(T2015)
    assert day == date(2015, 4, 1) and v["Serre-Ponçon"] == 50.3 and v["Sainte-Croix"] == 88.3
    day, v = rm.parse_table(T2019)  # accents lost in the PDF text
    assert day == date(2019, 2, 1)
    assert v == {"Serre-Ponçon": 65.19, "Castillon": 88.58, "Vouglans": 83.0}
    assert rm.parse_table("no table here") is None


def test_index_and_month_pages():
    index = ('<a href="/sobriete-x/situation-hydrologique-sur-le-bassin-rhone/mai-2019">BSH&nbsp;'
             'Mai 2019 : pas d\'embellie</a><a href="/node/257">BSH Juin 2018 : favorable</a>'
             '<a href="/autre">Données 2022</a>')
    assert rm.month_links(index) == [
        "/sobriete-x/situation-hydrologique-sur-le-bassin-rhone/mai-2019", "/node/257"]
    month = ('<a href="/f/20190601_Cartes_tableau_barrages_site.pdf">x</a>'
             '<a href="/f/20190601_Cartes_pluviometrie_site.pdf">y</a>'
             '<a href="/f/06_-juin_2022_-_retenues.pdf">z</a>')
    assert rm.table_pdfs(month) == ["/f/20190601_Cartes_tableau_barrages_site.pdf",
                                    "/f/06_-juin_2022_-_retenues.pdf"]


def test_source_walks_the_site_once(tmp_path, monkeypatch):
    calls = []
    pages = {
        "/bsh": '<a href="/s/situation-hydrologique/mai-2019">Mai 2019 : x</a>',
        "/s/situation-hydrologique/mai-2019": '<a href="/f/20190601_barrages.pdf">t</a>',
    }

    def handler(request):
        path = request.url.path + (f"?{request.url.query.decode()}" if request.url.query
                                   else "")
        calls.append(path)
        if path.endswith(".pdf"):
            return httpx.Response(200, content=b"%PDF fake")
        return httpx.Response(200, text=pages.get(path, ""))

    monkeypatch.setattr(rm, "pdf_text", lambda data: T2019.replace("f�vrier", "juin"))
    src = rm.RMBulletinSource(tmp_path, client=httpx.Client(
        transport=httpx.MockTransport(handler)))
    r = src.series("Serre-Ponçon")
    assert [(x.day, x.value, x.unit, x.nature) for x in r] == [
        (date(2019, 6, 1), 65.19, "%", "fill_ratio")]
    assert [s.ref for s in src.find_sites("vouglans")] == ["Vouglans"]
    n = len(calls)
    rm.RMBulletinSource(tmp_path).series("Castillon")  # from the cache: no request
    assert len(calls) == n
    with pytest.raises(LookupError):
        src.series("Nowhere")
