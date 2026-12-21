"""ALICE Live's hold-to-talk key (#1554): held in any app, the bar opens if it is closed and listens until the key is
let go; one bar, never two."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice.app import live
from alice.app.server import AppState
from alice.config import default_config_dict

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
JS = (STATIC / "live.js").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def fresh_bar(monkeypatch):
    monkeypatch.setitem(live._bar, "seen", 0.0)
    monkeypatch.setitem(live._bar, "talk", False)


def test_off_by_default():
    assert default_config_dict()["live"]["talk_key"] == ""
    assert live.talk_key(SimpleNamespace(data={})) == ""
    assert live.talk_key(SimpleNamespace(data={"live": {"talk_key": " <f9> "}})) == "<f9>"


def test_settings_offer_single_keys_only():
    assert AppState.ASSISTANT_SETTINGS[("live", "talk_key")] == ("", "<f9>", "<f10>", "<pause>", "<scroll_lock>")
    js = (STATIC / "settings-alice.js").read_text(encoding="utf-8")
    page = js[js.index("SX_DRAW.computer"):js.index("/* ================================================================== Tools")]
    assert 'sxSet("live", "talk_key", x' in page


def test_a_closed_bar_opens_listening_and_an_open_one_just_listens():
    events, opened = [], []
    live.talk(True, events.append, lambda: opened.append(1))
    assert events == [{"type": "live", "talk": True}] and opened == [1] and live.talking()
    live.talk(False, events.append, lambda: opened.append(1))
    assert events[-1] == {"type": "live", "talk": False} and not live.talking() and opened == [1]
    live.mark_seen()
    assert live.bar_open()
    live.talk(True, events.append, lambda: opened.append(1))
    assert opened == [1]  # open already: no second bar


def test_the_bar_counts_as_closed_after_it_stops_reading(monkeypatch):
    live.mark_seen()
    t = time.monotonic()
    monkeypatch.setattr(live.time, "monotonic", lambda: t + live.SEEN_FOR + 1)
    assert not live.bar_open()


def test_the_state_tells_a_new_bar_the_key_is_held():
    st = SimpleNamespace(cfg=SimpleNamespace(data={"live": {"talk_key": "<f9>"}}), ctx=SimpleNamespace(state={}),
                         agent=SimpleNamespace(busy=False), live=None)
    assert live.live_state(st)["talk"] is False and live.live_state(st)["talk_key"] == "<f9>"
    live.talk(True, lambda ev: None, lambda: None)
    assert live.live_state(st)["talk"] is True


def test_the_key_reports_one_change_per_press(monkeypatch):
    import alice.hotkeys as hk

    class Poller:
        def __init__(self, key, down, up):
            self.down, self.up = down, up

        def start(self):
            pass

        def stop(self):
            pass

    monkeypatch.setattr(hk, "IS_WIN", True)
    monkeypatch.setattr(hk, "KeyPoller", Poller)
    seen = []
    key = live.TalkKey("<f9>", seen.append)
    key._listener.down()
    key._listener.down()  # a held key repeats
    key._listener.up()
    assert seen == [True, False]


def test_quick_bar_opens_one_bar_and_starts_the_key(monkeypatch):
    from alice.app.quick import QuickBar

    qb = QuickBar.__new__(QuickBar)
    qb.cfg = SimpleNamespace(data={"live": {"talk_key": "<f9>"}})
    launched = []
    qb.live_launcher = launched.append
    qb.server = SimpleNamespace(httpd=SimpleNamespace(server_address=("127.0.0.1", 9)))
    qb.state = SimpleNamespace(token="tok", bus=SimpleNamespace(publish=lambda ev: None))
    qb.open_live()
    live.mark_seen()
    qb.open_live()
    assert launched == ["http://127.0.0.1:9/live?t=tok"]  # the second press didn't open another bar
    monkeypatch.setitem(live._bar, "seen", 0.0)
    qb.live_talk(True)
    assert launched[-1].endswith("&talk=1")
    started = []
    monkeypatch.setattr(live, "TalkKey", lambda key, cb: SimpleNamespace(start=lambda: started.append(key), stop=lambda: None))
    qb.hotkey_problem = ""
    qb._start_talk_key()
    assert started == ["<f9>"] and qb.hotkey_problem == ""


def test_the_page_listens_while_the_key_is_held():
    assert "if (ev.talk === true) startRec();" in JS and "else if (ev.talk === false) stopRec();" in JS
    assert '"/api/live/state?bar=1"' in JS and "if (ls && ls.talk) startRec();" in JS
    # let go while the microphone was still opening: it stops right after it opens
    assert "if (!wantRec) stopRec();" in JS and "wantRec = false;" in JS
