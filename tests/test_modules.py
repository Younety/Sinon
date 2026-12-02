from datetime import date

import pytest

from sinon.modules import AnalysisModule, Observation, Site, available_modules, register


def test_register_and_run_dummy_module():
    @register
    class Dummy(AnalysisModule):
        name = "dummy_test"
        signal = "dummy"
        sensor = "none"
        version = "0.0.1"
        site_kinds = ("oil_terminal",)

        def run(self, site, start, end):
            return [Observation(site.id, self.signal, start, 1.0, 0.1, "ok", self.version)]

    site = Site(1, "Test terminal", "oil_terminal", {"type": "Point", "coordinates": [4.1, 51.9]})
    mod = available_modules()["dummy_test"]()
    assert mod.supports(site)
    obs = mod.run(site, date(2026, 1, 1), date(2026, 1, 31))
    assert obs[0].value == 1.0 and obs[0].algorithm_version == "0.0.1"

    with pytest.raises(ValueError):
        register(Dummy)
