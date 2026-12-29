"""A disk nobody measured in the last hour is unknown, not fixed."""

from __future__ import annotations

from datetime import datetime

from alice import health_report as hr


class Store:
    path = None

    def __init__(self, samples):
        self.samples = samples  # key -> (time, percent)

    def events(self, **kw):
        return []

    def keys(self, pattern, since=0):
        return [k for k, (t, _p) in self.samples.items() if t >= since]

    def last(self, key):
        return self.samples.get(key)


def test_a_full_disk_without_a_fresh_sample_is_not_called_fixed(tmp_path):
    now = datetime(2026, 1, 20, 10).timestamp()
    path = tmp_path / "state.json"
    said = []

    def run(at, samples):
        return hr.report(None, Store(samples), lambda t, b: said.append(b) or True, now=at, path=path,
                         usage={}, doctor_checks=list)

    assert run(now, {"pc.disk.c.percent": (now, 95.0)})
    later = now + 86400
    assert run(later, {"pc.disk.c.percent": (now, 95.0)}) is None  # the sample is a day old
    after = later + 86400
    assert "C" in run(after, {"pc.disk.c.percent": (after, 40.0)})  # measured again, and free
    assert len(said) == 2
