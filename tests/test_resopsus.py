import zipfile

import pytest

from sinon.reference.resopsus import ResOpsUSSource


def _fake_archive(path):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("ResOpsUS/attributes/reservoir_attributes.csv",
                   "﻿DAM_ID,DAM_NAME,STATE,AGENCY_CODE,LONG,LAT,TIME_SERIES_START,"
                   "TIME_SERIES_END,INCONSISTENCIES_NOTED\n"
                   "610,Hoover,Nevada,BOR,-114.73,36.01,1/1/80,12/31/20,NA\n"
                   "99,Cottage Grove,Oregon,USACE,-123.05,43.71,1/1/80,12/31/20,NA\n")
        z.writestr("ResOpsUS/time_series_all/ResOpsUS_610.csv",
                   "date,storage,inflow,outflow,elevation,evaporation\n"
                   "2010-01-01,20000,NA,NA,330,NA\n"  # before Sentinel-2: dropped
                   "2018-05-02,NA,NA,NA,331,NA\n"
                   "2018-05-01,18000.5,NA,NA,330.5,NA\n")
        z.writestr("ResOpsUS/time_series_all/ResOpsUS_99.csv",
                   "date,storage,inflow,outflow,elevation,evaporation\n"
                   "2019-01-01,NA,NA,NA,240.1,NA\n2019-01-02,NA,NA,NA,240.3,NA\n")
        z.writestr("__MACOSX/ResOpsUS/time_series_all/._ResOpsUS_610.csv", "junk")


def test_resopsus_converts_once_and_reads_storage_or_level(tmp_path):
    folder = tmp_path / "reference"
    folder.mkdir()
    _fake_archive(folder / "resopsus_v2.zip")  # already there: no download
    src = ResOpsUSSource(tmp_path)
    assert [h.ref for h in src.find_sites("hoover")] == ["610"]
    assert [h.ref for h in src.find_sites("99")] == ["99"]
    assert src.covers("US") and not src.covers("CA")
    hoover = src.series("610")
    assert [(r.day.isoformat(), r.value, r.unit, r.nature) for r in hoover] == [
        ("2018-05-01", 18000.5, "hm3", "volume")]
    grove = src.series("99")  # no storage reported: elevation instead
    assert [(r.value, r.unit, r.nature) for r in grove] == [(240.1, "m", "level"),
                                                           (240.3, "m", "level")]
    with pytest.raises(LookupError):
        src.series("1")
    # Second instance: the converted table is reused even if the archive is gone.
    (folder / "resopsus_v2.zip").unlink()
    assert len(ResOpsUSSource(tmp_path).series("610")) == 1


def test_resopsus_is_registered():
    from sinon.reference.registry import SOURCES

    assert "resopsus" in SOURCES
