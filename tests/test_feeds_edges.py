"""Feeds: what a busy list remembers, the connector call, and the rarer paths. No network access."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice.core import feeds as F

ONE = """
[[feed]]
name = "liste"
connector = "github"
action = "issues"
every_minutes = 5
id_field = "id"
title = "{title}"
"""

WATCH = ONE + 'mode = "change"\nwatch = ["state"]\n'


@pytest.fixture
def ffile(tmp_path, monkeypatch):
    p = tmp_path / "feeds.toml"
    p.write_text(ONE, encoding="utf-8")
    monkeypatch.setattr(F, "feeds_path", lambda: p)
    monkeypatch.setattr(F, "state_path", lambda: tmp_path / "feeds-state.json")
    return p


def item(i, **kw):
    return {"id": str(i), "title": f"konu {i}", **kw}


def rounds(seq, **kw):
    """A monitor whose connector returns the next list on each poll; poll() runs one round, due or not."""
    seq = list(seq)
    m = F.FeedMonitor(fetch=lambda _f: seq.pop(0) if seq else [], **kw)

    def poll():
        for row in m.state.values():
            row["last"] = 0
        return m.collect()

    return m, poll


# ------------------------------------------------------------------------------ what a busy list remembers
def test_item_that_stays_on_a_busy_list_is_not_notified_again(ffile):
    sent = []
    pinned = item("pinned")
    churn = [[pinned, *(item(f"{r}-{k}") for k in range(60))] for r in range(5)]   # 300 new ids, pinned stays
    m, poll = rounds([[pinned], *churn], notify=sent.append)
    for _ in range(6):
        poll()
    assert "pinned" in m.state["liste"]["seen"] and len(m.state["liste"]["seen"]) == F.MAX_SEEN
    assert not any(n.title == "konu pinned" for n in sent)


def test_an_id_listed_twice_in_one_round_is_notified_once(ffile):
    sent = []
    m, poll = rounds([[item(1)], [item(1), item(2), item(2)]], notify=sent.append)
    poll()
    poll()
    assert [n.title for n in sent] == ["konu 2"]
    assert m.state["liste"]["seen"] == ["1", "2"]


def test_watched_item_that_stays_keeps_its_snapshot_through_the_trim(ffile):
    ffile.write_text(WATCH, encoding="utf-8")
    sent = []
    keep = item("keep", state="open")
    churn = [[keep, *(item(f"{r}-{k}") for k in range(80))] for r in range(3)]   # 241 watched ids after the last
    closed = [dict(keep, state="closed")]
    m, poll = rounds([[keep], *churn, closed], notify=sent.append)
    for _ in range(4):
        poll()
    assert "keep" in m.state["liste"]["snap"]                # the trim dropped ids that left, not one still listed
    poll()
    assert [n.title for n in sent] == ["konu keep"]          # the change was caught, not lost to the trim


# ------------------------------------------------------------------------------ the connector call
def _connect(monkeypatch, manifests, ready=(True, ""), data=None, pick=None):
    from alice.connect import manifest, runner

    calls = []
    monkeypatch.setattr(manifest, "discover", lambda cfg: (manifests, []))
    monkeypatch.setattr(runner, "ready", lambda m: ready)
    monkeypatch.setattr(runner, "call", lambda m, act, args, cache=True: calls.append((act, args, cache)) or data)
    if pick is not None:
        monkeypatch.setattr(runner, "pick", pick)
    return calls


def _manifest(pick=""):
    return SimpleNamespace(label="GitHub", actions={"issues": SimpleNamespace(pick=pick)})


def test_connector_call_wants_fresh_data_and_picks_rows(ffile, monkeypatch):
    calls = _connect(monkeypatch, {"github": _manifest("items")}, data={"items": [item(1)]})
    m = F.FeedMonitor()
    assert m._call_connector(m.feeds[0]) == [item(1)]
    assert calls[0][2] is False                                # the cache must not hold on to new items


def test_connector_single_object_becomes_one_row(ffile, monkeypatch):
    _connect(monkeypatch, {"github": _manifest()}, data=item(1))
    m = F.FeedMonitor()
    assert m._call_connector(m.feeds[0]) == [item(1)]
    _connect(monkeypatch, {"github": _manifest()}, data=None)
    assert m._call_connector(m.feeds[0]) == []


@pytest.mark.parametrize("manifests, ready, match", [
    ({}, (True, ""), "no such connection: github"),
    ({"github": SimpleNamespace(label="GitHub", actions={})}, (True, ""), "issues"),
    ({"github": _manifest()}, (False, "token yok"), "GitHub: token yok"),
])
def test_connector_problems_are_errors(ffile, monkeypatch, manifests, ready, match):
    from alice.connect.runner import ConnectError

    _connect(monkeypatch, manifests, ready=ready)
    m = F.FeedMonitor()
    with pytest.raises(ConnectError, match=match):
        m._call_connector(m.feeds[0])


# ------------------------------------------------------------------------------ reading and writing
def test_broken_file_and_odd_entries(tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text("[[feed]\nname = 1", encoding="utf-8")
    feeds, errors = F.load_feeds(bad)
    assert feeds == [] and len(errors) == 1 and errors[0].startswith("bad.toml: ")
    odd = tmp_path / "odd.toml"
    odd.write_text("feed = [1, 2]\n", encoding="utf-8")
    assert F.load_feeds(odd) == ([], [])


def test_reload_reports_new_errors(ffile):
    emitted = []
    m = F.FeedMonitor(emit=emitted.append)
    ffile.write_text(ONE + 'mode = "sometimes"\n', encoding="utf-8")
    m._mtime = -1
    assert m.reload_if_changed()
    assert m.feeds == [] and any("mode must be new or change" in e for e in emitted)


def test_state_write_failure_is_quiet(tmp_path, monkeypatch):
    wall = tmp_path / "file"
    wall.write_text("x", encoding="utf-8")
    monkeypatch.setattr(F, "state_path", lambda: wall / "feeds-state.json")
    F._write_state({"a": 1})                                     # no exception: saved again on the next poll


@pytest.mark.parametrize("quiet", ["24:00-08:00", "23:00-08:60"])
def test_quiet_hours_out_of_range(quiet):
    with pytest.raises(ValueError, match="invalid quiet hours"):
        F._parse_quiet(quiet)


def test_describe_lists_the_less_common_settings():
    from alice.core.conditions import parse_condition

    text = F.Feed("x", "steam", "recent", cooldown_minutes=15, agent="özetle", quiet="23:00-08:00",
                  digest_minutes=30, escalate=parse_condition({"any": ["acil"]}, "x.escalate")).describe()
    assert "cooldown 15 min" in text and "wakes ALICE" in text and "quiet 23:00-08:00" in text
    assert "acil: " in text


def test_files_live_under_alice_home(isolated_home):
    assert F.feeds_path().parent == F.state_path().parent
    assert F.feeds_path().name == "feeds.toml" and F.state_path().name == "feeds-state.json"


def test_flush_with_nothing_held_only_resets_the_clock(ffile):
    sent = []
    m = F.FeedMonitor(notify=sent.append)
    row = {"held": [], "held_since": 5}
    m._flush(m.feeds[0], row, 100.0)
    assert sent == [] and row == {"held": [], "last_flush": 100.0, "last_sent": 100.0}
