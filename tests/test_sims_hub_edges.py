"""SimHub's quieter paths: failures that must not break a flight, cockpit refusals and fuel alerts."""

from __future__ import annotations

import contextlib
import time
from types import SimpleNamespace

import pytest

from alice.sims import dcs, hub
from alice.sims.flight import Debrief, FlightState
from alice.sims.hub import SimHub


class Store:
    def __init__(self):
        self.events = []

    def series(self, *a):
        return []

    def last(self, key):
        return None

    def add_event(self, *a):
        self.events.append(a)

    def events_since(self, *a, **kw):
        return []


class Notifier:
    def __init__(self):
        self.sent = []

    def send(self, n):
        self.sent.append(n)


@pytest.fixture
def h(monkeypatch):
    monkeypatch.setattr(hub, "ACTIVE", None)
    hb = SimHub({}, Store(), Notifier())
    yield hb
    hb.stop()


def flying(hb, **kw):
    c = hb.companion("dcs")
    c.phase = "air"
    c.last_state = FlightState(t=1, source="dcs", wall=time.time(), **kw)
    return c


# ------------------------------------------------------------------------------ failures that stay quiet
def test_debrief_survives_cruise_learning_failure(h, monkeypatch, tmp_path):
    from alice.sims import flight

    monkeypatch.setattr(hub, "save_debrief", lambda d, series: tmp_path / "f.html")
    monkeypatch.setattr(flight, "learn_cruise", lambda folder: (_ for _ in ()).throw(OSError("disk full")))
    d = Debrief("F-16C", "dcs", 10.0, 20.0, 600, 5.0, 400, 20000, None, None, None, None, None, None, None)
    h._debrief(d)
    assert h.last_debrief == (d, str(tmp_path / "f.html")) and h.store.events[-1][0] == "flight"


def test_coaching_failure_leaves_the_companion_alone(h, monkeypatch):
    from alice.sims import coach

    comp = h.companion("dcs")
    comp.coach_flags = {"before"}
    monkeypatch.setattr(coach, "load_flights", lambda limit=40: (_ for _ in ()).throw(ValueError("bad flight file")))
    h._after_death(comp, now=1000.0)
    assert comp.coach_flags == {"before"} and h.notifier.sent == []


@contextlib.contextmanager
def _screen(height):
    yield SimpleNamespace(monitors=[{}, {"height": height}])


@pytest.mark.parametrize("capture, expected_h", [(lambda: _screen(1440), 1440), (None, 1080)])
def test_missile_vision_defaults_to_the_screen_height(h, monkeypatch, capture, expected_h):
    from alice.sims import vision
    from alice.tools import imaging

    made = {}

    class Watcher:
        def __init__(self, region, cfg):
            made.update(region=region, cfg=cfg)

        def stop(self):
            made["stopped"] = True

    monkeypatch.setattr(vision, "MissileWatcher", Watcher)
    monkeypatch.setattr(vision, "region_of", lambda cfg: None)
    if capture is None:
        monkeypatch.setattr(imaging, "screen_capture", lambda: (_ for _ in ()).throw(OSError("no display")))
    else:
        monkeypatch.setattr(imaging, "screen_capture", capture)
    h.cfg = {"missile_vision": True, "vision": {"every": 1}}
    w = h._missile_vision()
    assert isinstance(w, Watcher) and w in h._parts
    assert made == {"region": vision.default_region(expected_h), "cfg": {"every": 1}}
    h.stop()
    assert made["stopped"] is True


# ------------------------------------------------------------------------------ cockpit
def test_cockpit_refusals(h, monkeypatch):
    sent = []
    monkeypatch.setattr(dcs, "send_command", lambda kind, arg, port=dcs.PORT: sent.append((kind, arg)) or 1)
    flying(h, gear=0.0)
    assert h.cockpit("radio") == "not done: a frequency (MHz) is needed"
    assert h.cockpit("eject") == "not done: unknown command eject"
    assert sent == []


def test_cockpit_without_an_ack(h, monkeypatch):
    monkeypatch.setattr(dcs, "send_command", lambda kind, arg, port=dcs.PORT: 7)
    monkeypatch.setattr(hub.time, "sleep", lambda s: None)
    c = flying(h, gear=1.0)
    c.last_state.extra["ack"] = "6|ok|flare"                    # an older command's answer does not count
    assert h.cockpit("flare", wait=0.05).startswith("sent but DCS did not confirm")


def test_cockpit_reports_a_refused_command(h, monkeypatch):
    c = flying(h, gear=1.0)

    def send(kind, arg, port=dcs.PORT):
        c.last_state.extra["ack"] = "9|err|no hook on this module"
        return 9

    monkeypatch.setattr(dcs, "send_command", send)
    assert h.cockpit("hook") == "not done: no hook on this module"


# ------------------------------------------------------------------------------ fuel alerts
def test_fuel_alert(h):
    assert h.alert_fuel(500) == "not set: you are not flying right now"
    c = flying(h, fuel_kg=None)
    assert h.alert_fuel(500) == "not set: the game doesn't give the fuel amount"
    c.last_state = FlightState(t=2, source="dcs", fuel_kg=400.0, wall=time.time())
    assert h.alert_fuel("500") == "not set: fuel is already 400 kg, below 500 kg"
    c.last_state = FlightState(t=3, source="dcs", fuel_kg=2000.0, wall=time.time())
    assert h.alert_fuel(500) == "set: will be said aloud when fuel drops to 500 kg" and c.fuel_alert_kg == 500.0
    assert h.clear_alerts() == "1 alerts removed" and c.fuel_alert_kg is None
