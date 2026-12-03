from datetime import date

import pytest

from sinon import benchmark as bm

LIST = """
lakes:
  - id: a-es
    name: A
    country: es
    continent: Europe
    hemisphere: N
    site: a-es
    reference: {source: miteco, ref: "A"}
    difficulties: [small]
  - id: b-zm
    name: B
    country: ZM
    continent: Africa
    hemisphere: S
    place: Lake B
    reference: {source: hydroweb, ref: null}
    difficulties: [huge]
  - id: c-es
    name: C
    country: ES
    continent: Europe
    hemisphere: N
    site: c-es
    reference: {source: miteco, ref: "C"}
"""


@pytest.fixture
def lakes(tmp_path):
    p = tmp_path / "lakes.yaml"
    p.write_text(LIST, encoding="utf-8")
    return bm.load_lakes(p)


def test_the_real_list_is_balanced():
    lakes = bm.load_lakes(bm.DEFAULT_LIST)
    assert len(lakes) >= 25
    assert {lk.continent for lk in lakes} >= {"Europe", "Africa", "Asia", "North America",
                                              "South America", "Oceania"}
    assert {lk.hemisphere for lk in lakes} == {"N", "S"}
    tags = {t for lk in lakes for t in lk.difficulties}
    assert tags >= {"snow-ice", "haze", "turbid", "relief-shadows", "multi-tile", "small",
                    "huge", "indented-shore"}


def test_list_checks(lakes, tmp_path):
    assert lakes[0].country == "ES" and lakes[1].reference_ref is None
    bad = tmp_path / "bad.yaml"
    bad.write_text(LIST.replace("id: c-es", "id: a-es"), encoding="utf-8")
    with pytest.raises(ValueError, match="twice"):
        bm.load_lakes(bad)


def _ok(lake):
    return bm.Result(lake.id, bm.classify(25), "", n=25, spearman=0.9, pearson=0.8,
                     monotone_gap_pct=1.5, area_min_km2=1.0, area_max_km2=2.0)


def test_run_resumes_records_failures_and_pending(lakes, tmp_path):
    store = bm.RunStore(tmp_path / "runs", "r1")
    calls = []

    def flaky(lake):
        calls.append(lake.id)
        if lake.id == "c-es":
            raise RuntimeError("no outline")
        return _ok(lake)

    res = bm.run(lakes, flaky, store, "k1", {"miteco"}, echo=lambda s: None)
    assert [r.status for r in res] == [bm.VALIDATED, bm.PENDING, bm.FAILED]
    assert "no outline" in res[2].cause and "hydroweb" in res[1].cause
    assert calls == ["a-es", "c-es"]  # nothing run for the pending lake
    # Same settings: done lakes are kept, failed ones too (rerun to retry).
    calls.clear()
    bm.run(lakes, flaky, store, "k1", {"miteco"}, echo=lambda s: None)
    assert calls == []
    # New settings (e.g. new algorithm version): everything runs again.
    bm.run(lakes, flaky, store, "k2", {"miteco"}, echo=lambda s: None)
    assert calls == ["a-es", "c-es"]
    assert store.load("a-es").settings_key == "k2"


def test_settings_key_changes_with_version_and_period():
    k = bm.settings_key(date(2024, 1, 1), date(2025, 12, 31), "0.2.0", min_clear=0.7)
    assert k == bm.settings_key(date(2024, 1, 1), date(2025, 12, 31), "0.2.0", min_clear=0.7)
    assert k != bm.settings_key(date(2024, 1, 1), date(2025, 12, 31), "0.3.0", min_clear=0.7)
    assert k != bm.settings_key(date(2023, 1, 1), date(2025, 12, 31), "0.2.0", min_clear=0.7)


def test_report_has_summary_rows_failures_and_delta(lakes, tmp_path):
    results = {"a-es": _ok(lakes[0]),
               "b-zm": bm.Result("b-zm", bm.PENDING, "k", cause="no source"),
               "c-es": bm.Result("c-es", bm.INSUFFICIENT, "k", n=8, spearman=0.5,
                                 cause="only 8 matched")}
    old = {"a-es": bm.Result("a-es", bm.VALIDATED, "k0", n=25, spearman=0.85)}
    path = bm.write_report(tmp_path / "B.md", lakes, results, run_name="new",
                           start=date(2024, 1, 1), end=date(2025, 12, 31), previous=old,
                           previous_name="old")
    text = path.read_text(encoding="utf-8")
    assert "1 validated, 1 with too few matched dates, 0 failed, 1 waiting" in text
    assert "Median Spearman ρ of validated lakes: 0.900" in text
    assert "+0.050" in text and "only 8 matched" in text
    assert "`hydroweb`: B" in text and "Copernicus Sentinel" in text
    s = bm.summary(list(results.values()))
    assert s["distribution"]["0.90–0.95"] == 1 and s["counts"][bm.PENDING] == 1


def test_code_revision_outside_git_is_empty(tmp_path):
    assert bm.code_revision(tmp_path) == ""


def test_period_is_campaign_cut_to_the_reference():
    from sinon.reference.base import RefReading

    refs = [RefReading(date(2017, 3, 1), 1.0, "hm3", "volume"),
            RefReading(date(2020, 12, 31), 2.0, "hm3", "volume")]
    assert bm.overlap(date(2017, 1, 1), date(2025, 12, 31), refs) == (date(2017, 3, 1),
                                                                      date(2020, 12, 31))
    assert bm.overlap(date(2024, 1, 1), date(2025, 12, 31), refs) is None
    assert bm.overlap(date(2024, 1, 1), date(2025, 12, 31), []) is None


def test_period_keeps_only_the_latest_years():
    from sinon.reference.base import RefReading

    refs = [RefReading(date(2015, 1, 1), 1.0, "hm3", "volume"),
            RefReading(date(2025, 12, 31), 2.0, "hm3", "volume")]
    lo, hi = bm.overlap(date(2017, 1, 1), date(2025, 12, 31), refs, years=3)
    assert hi == date(2025, 12, 31) and lo == date(2022, 12, 31)
