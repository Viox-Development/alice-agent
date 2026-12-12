"""Edge paths of alice/core/conditions.py, alice/core/watchdogs.py and alice/core/clipwatch.py."""

from __future__ import annotations

import json
import sys
import threading
import time
import types

import pytest

from alice.core import clipwatch, watchdogs
from alice.core.conditions import Condition, haystack, parse_condition


# ------------------------------------------------------------------- conditions
def test_summary_lists_every_part():
    c = Condition(any=["a"], all=["b", "c"], none=["d"], regex="x+", fields={"f": ["1", "2"]},
                  min={"n": 3}, max={"m": 4.5}, ask="urgent?")
    assert c.summary() == ("any of: a; all of: b, c; none of: d; regex: x+; f = 1 | 2; n ≥ 3; m ≤ 4.5; "
                           "soru: urgent?")
    assert Condition().summary() == "no condition"


@pytest.mark.parametrize("raw, msg", [
    ("text", "must be a table"),
    ({"colour": 1}, "colour"),
    ({"min": [1]}, "min: must be a table"),
    ({"max": {"a": "lots"}}, "must be numbers"),
    ({"fields": ["x"]}, "fields: must be a table"),
])
def test_parse_condition_errors(raw, msg):
    with pytest.raises(ValueError, match=msg):
        parse_condition(raw, "feed.when")


def test_parse_condition_singletons_become_lists():
    c = parse_condition({"any": "alice", "fields": {"author": "ahmet"}, "min": {"views": "10"}})
    assert c.any == ["alice"] and c.fields == {"author": ["ahmet"]} and c.min == {"views": 10.0}


def test_haystack_limits_depth_and_size():
    deep: dict = {"v": "bottom"}
    for _ in range(8):
        deep = {"d": deep}
    assert "bottom" not in haystack(deep)
    big = {"items": [f"w{i}" for i in range(80)]}
    text = haystack(big, "ALICE İSTANBUL")
    assert text.startswith("alıce istanbul") and "w49" in text and "w50" not in text
    many = [[f"x{i}-{j}" for j in range(50)] for i in range(20)]
    assert len(haystack(many).splitlines()) < 460


# -------------------------------------------------------------------- watchdogs
def test_online_tries_the_next_host(monkeypatch):
    calls = []

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def connect(host, timeout):
        calls.append(host)
        if host[0] == "bad":
            raise OSError("unreachable")
        return Conn()

    monkeypatch.setattr(watchdogs.socket, "create_connection", connect)
    assert watchdogs._online(hosts=(("bad", 1), ("good", 2))) >= 0
    assert calls == [("bad", 1), ("good", 2)]
    assert watchdogs._online(hosts=(("bad", 1),)) is None


def test_netwatch_background_probe():
    gate = threading.Event()

    def probe():
        gate.wait(5)
        return 12.0

    w = watchdogs.NetWatch(store=None, notify=lambda n: True, probe=probe, clock=lambda: 100.0)
    assert w.collect() == []  # the first probe is still running
    gate.set()
    w._thread.join(5)
    assert w.collect() == [("net.online", 1.0, None), ("net.latency_ms", 12.0, None)]


# -------------------------------------------------------------------- clipwatch
@pytest.mark.parametrize("content", ['{"ts": 1}', '[1, "x", {"ts": "soon", "text": "a"}, {"ts": 1, "text": 5}]'])
def test_corrupt_history_is_ignored(tmp_path, content):
    p = tmp_path / "h.json"
    p.write_text(content, encoding="utf-8")
    now = time.time()
    assert clipwatch.load(p, now) == []
    # It used to raise here, which ended the watcher thread for good.
    assert clipwatch.add("hello there", p, now) is True
    assert [i["text"] for i in json.loads(p.read_text(encoding="utf-8"))] == ["hello there"]


def test_add_reports_a_write_error(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    assert clipwatch.add("hello there", blocker / "sub" / "h.json") is False


def test_history_path_is_under_alice_home(monkeypatch, tmp_path):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    assert clipwatch.history_path() == tmp_path / "clipboard-history.json"


def test_step_handles_read_errors_and_repeats(monkeypatch, tmp_path):
    saved = []
    monkeypatch.setattr(clipwatch, "add", lambda text: saved.append(text) or True)
    values = iter(["old", "old", "new"])

    def read():
        v = next(values, None)
        if v is None:
            raise RuntimeError("clipboard busy")
        return v

    w = clipwatch.ClipWatch(read=read)
    assert w.step() is False  # startup value is not saved
    assert w.step() is False  # unchanged
    assert w.step() is True and saved == ["new"]
    assert w.step() is False  # read error


def test_default_reader_uses_pyperclip(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyperclip", types.SimpleNamespace(paste=lambda: None))
    assert clipwatch.ClipWatch._paste() == ""
    assert clipwatch.ClipWatch().read == clipwatch.ClipWatch._paste


def test_start_and_stop():
    seen = threading.Event()

    def read():
        seen.set()
        return "x"

    w = clipwatch.ClipWatch(read=read, every=0.01).start()
    assert seen.wait(5)
    w.stop()
    assert w._stop.is_set()
