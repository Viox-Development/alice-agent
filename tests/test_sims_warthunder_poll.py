"""WarThunderPoller.poll_once and _loop against a fake local game server (no network, no real clock)."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import httpx
import pytest

from alice.sims import warthunder
from alice.sims.warthunder import WarThunderPoller

FLYING_STATE = {"valid": True, "IAS, km/h": 720, "TAS, km/h": 800, "H, m": 3000, "Ny": 2.0, "AoA, deg": 4.0,
                "Vy, m/s": 5, "Mfuel, kg": 1200, "Mfuel0, kg": 2400, "gear, %": 0}
FLYING_INDICATORS = {"valid": True, "type": "f_16a", "compass": 0.0}
# A 10 km square map: the player in the middle flying north, an enemy MiG 1 km ahead.
MAP_OBJS = [
    {"type": "aircraft", "icon": "Player", "color": "#faC81E", "x": 0.5, "y": 0.5, "dx": 0.0, "dy": -1.0},
    {"type": "aircraft", "icon": "Fighter", "color": "#f40C00", "x": 0.5, "y": 0.4, "dx": 0.0, "dy": 1.0},
]
MAP_INFO = {"valid": True, "map_min": [0, 0], "map_max": [10000, 10000]}


class Clock:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


class FakeGame:
    """The game's local web server: every path answers from `pages`; `down` refuses connections like a closed game."""

    def __init__(self):
        self.pages: dict[str, object] = {"/state": FLYING_STATE, "/indicators": FLYING_INDICATORS,
                                         "/map_obj.json": MAP_OBJS, "/map_info.json": MAP_INFO,
                                         "/hudmsg": {"events": [], "damage": []}}
        self.down = False
        self.broken: set[str] = set()  # paths that answer with something that is not JSON
        self.calls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url.path)
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        if request.url.path in self.broken:
            return httpx.Response(200, text="<html>loading</html>")
        return httpx.Response(200, json=self.pages[request.url.path])

    def client(self) -> httpx.Client:
        return httpx.Client(base_url="http://wt.test", transport=httpx.MockTransport(self.handler))


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(warthunder, "time", SimpleNamespace(monotonic=c))
    return c


@pytest.fixture
def game():
    return FakeGame()


def poller(game, **kw):
    got = SimpleNamespace(states=[], ends=0, metrics=[])

    def on_end():
        got.ends += 1

    p = WarThunderPoller(got.states.append, on_end=on_end, on_metrics=got.metrics.extend, client=game.client(), **kw)
    return p, got


# ------------------------------------------------------------------ poll_once


def test_flight_in_progress_builds_a_sample_with_map_contacts_and_metrics(clock, game):
    p, got = poller(game)
    clock.t += 2.5
    s = p.poll_once()

    assert s is got.states[0] and p.active
    assert s.source == "warthunder" and s.aircraft == "f_16a" and s.t == pytest.approx(2.5)
    assert s.ias == pytest.approx(200) and s.alt == 3000 and s.fuel_kg == 1200 and s.heading == 0
    assert s.extra["fuel_pct"] == pytest.approx(50)
    [enemy] = s.extra["contacts"]
    assert enemy["kind"] == "aircraft" and enemy["clock"] == 12 and enemy["dist_m"] == pytest.approx(1000)
    assert enemy["aspect"] == pytest.approx(0)  # its nose points at the player
    assert "hud" not in s.extra
    assert dict((k, v) for k, v, _ in got.metrics) == {"wt.ias_kmh": pytest.approx(720), "wt.alt_m": 3000,
                                                       "wt.g": 2.0, "wt.fuel.kg": 1200}
    assert game.calls == ["/state", "/indicators", "/map_obj.json", "/map_info.json", "/hudmsg"]


def test_map_hud_and_metrics_are_read_at_most_once_a_second(clock, game):
    p, got = poller(game)
    p.poll_once()
    game.calls.clear()
    game.pages["/map_obj.json"] = MAP_OBJS[:1]  # the enemy left; not seen until the next map read

    clock.t += 0.2
    s = p.poll_once()
    assert game.calls == ["/state", "/indicators"]
    assert len(s.extra["contacts"]) == 1  # the last map read is reused
    assert len(got.metrics) == 4

    clock.t += 1.0
    game.calls.clear()
    s = p.poll_once()
    assert game.calls == ["/state", "/indicators", "/map_obj.json", "/hudmsg"]  # map info is cached
    assert s.extra["contacts"] == [] and len(got.metrics) == 8


def test_map_info_is_read_again_after_a_minute(clock, game):
    p, _ = poller(game)
    p.poll_once()
    clock.t += 61
    game.calls.clear()
    p.poll_once()
    assert "/map_info.json" in game.calls


def test_unreadable_map_and_combat_log_still_give_a_sample(clock, game):
    game.broken = {"/map_obj.json", "/hudmsg"}
    p, got = poller(game)
    s = p.poll_once()
    assert s is not None and s.extra["contacts"] == [] and got.states == [s]
    assert p._hud_last is None  # the log is read as "first" again once it answers


def test_combat_log_is_announced_only_after_the_first_read(clock, game):
    old = {"id": 1, "msg": "Ace1 (F-16A) shot down Bot1 (MiG-29)"}
    game.pages["/hudmsg"] = {"damage": [old]}
    p, _ = poller(game, nick="Ace1")
    assert "hud" not in p.poll_once().extra  # what happened before ALICE started is not read out

    game.pages["/hudmsg"] = {"damage": [old, {"id": 2, "msg": "Ace1 (F-16A) shot down Bot2 (Su-27)"}]}
    clock.t += 1.0
    assert p.poll_once().extra["hud"] == [("kill", "Su-27")]
    clock.t += 0.2
    assert "hud" not in p.poll_once().extra  # each event once


def test_hangar_without_a_flight_gives_nothing_and_does_not_end_anything(clock, game):
    game.pages["/state"] = {"valid": False}
    p, got = poller(game)
    assert p.poll_once() is None
    assert not p.active and got.ends == 0 and got.states == [] and got.metrics == []
    assert game.calls == ["/state", "/indicators"]


def test_back_in_the_hangar_after_a_flight_ends_it_once(clock, game):
    p, got = poller(game)
    p.poll_once()
    game.pages["/state"] = {"valid": False}
    clock.t += 0.2
    assert p.poll_once() is None and not p.active and got.ends == 1
    assert p.poll_once() is None and got.ends == 1


def test_death_learns_the_players_name_from_the_combat_log(clock, game, isolated_home):
    isolated_home.mkdir(parents=True, exist_ok=True)
    p, got = poller(game)
    p.poll_once()
    assert p.nick == ""

    game.pages["/state"] = {"valid": False}
    game.pages["/hudmsg"] = {"damage": [{"id": 7, "msg": "Bot3 (MiG-29) shot down Ace1 (F-16A)"}]}
    clock.t += 0.2
    p.poll_once()
    assert got.ends == 1 and p.nick == "Ace1"
    assert warthunder.load_nick() == "Ace1"  # saved under ALICE_HOME for the next start


def test_a_configured_name_is_not_replaced_by_a_learned_one(clock, game, isolated_home):
    p, _ = poller(game, nick="configured")
    p.poll_once()
    game.pages["/state"] = {"valid": False}
    game.pages["/hudmsg"] = {"damage": [{"id": 7, "msg": "Bot3 (MiG-29) shot down Ace1 (F-16A)"}]}
    game.calls.clear()
    clock.t += 0.2
    p.poll_once()
    assert p.nick == "configured"
    assert not (isolated_home / "warthunder.json").exists()


def test_saving_the_name_fails_quietly(monkeypatch, tmp_path):
    monkeypatch.setattr(warthunder, "_nick_path", lambda: tmp_path / "missing" / "warthunder.json")
    warthunder.save_nick("Ace1")  # no folder: no error, the name is learned again next time
    assert warthunder.load_nick() == ""


def test_closed_game_refuses_the_connection(clock, game):
    game.down = True
    p, got = poller(game)
    assert p.poll_once() is None and got.ends == 0 and not p.active


def test_game_closing_mid_flight_ends_the_flight_once(clock, game):
    p, got = poller(game)
    p.poll_once()
    game.down = True
    clock.t += 0.2
    assert p.poll_once() is None and not p.active and got.ends == 1
    assert p.poll_once() is None and got.ends == 1


def test_a_reply_that_is_not_json_counts_as_no_game(clock, game):
    p, got = poller(game)
    p.poll_once()
    game.broken = {"/indicators"}
    assert p.poll_once() is None and got.ends == 1


# ---------------------------------------------------------------------- _loop


class StopAfter:
    """Stands in for the poller's stop flag: records every wait and stops the loop after `n` of them."""

    def __init__(self, n: int):
        self.n = n
        self.waits: list[float] = []

    def is_set(self) -> bool:
        return len(self.waits) >= self.n

    def wait(self, timeout: float) -> bool:
        self.waits.append(timeout)
        return self.is_set()

    def set(self) -> None:
        self.n = 0


def test_loop_polls_at_the_configured_rate_while_the_game_runs(clock, game):
    p, got = poller(game, hz=4)
    p._stop = StopAfter(2)
    p._loop()
    assert p._stop.waits == [0.25, 0.25]
    assert len(got.states) == 2


def test_loop_does_not_poll_or_spin_while_the_game_is_closed(clock, game):
    p, got = poller(game, running=lambda: False)
    p._stop = StopAfter(3)
    p._loop()
    assert game.calls == []  # not even a refused connection every 200 ms
    assert p._stop.waits == [5, 5, 5] and got.ends == 0


def test_loop_ends_the_flight_when_the_game_process_goes_away(clock, game):
    open_ = [True]
    p, got = poller(game, running=lambda: open_[0])
    p._stop = StopAfter(1)
    p._loop()
    assert p.active and got.ends == 0

    open_[0] = False
    p._stop = StopAfter(2)
    p._loop()
    assert not p.active and got.ends == 1 and p._stop.waits == [5, 5]


def test_loop_ends_right_away_when_stopped(clock, game):
    p, got = poller(game)
    p.stop()
    p._loop()
    assert game.calls == [] and got.states == []


def test_start_runs_the_loop_in_a_background_thread_until_stopped(game):
    polled = threading.Event()
    p, _ = poller(game, running=lambda: polled.set() or False)
    before = set(threading.enumerate())
    assert p.start() is p
    assert polled.wait(5)
    p.stop()
    [t] = [t for t in set(threading.enumerate()) - before if t.name == "alice-warthunder"]
    assert t.daemon
    t.join(5)
    assert not t.is_alive()


# ------------------------------------------------------------------ combat log around a death and a restart

DOWNED = {"id": 7, "msg": "Rival (MiG-29) shot down Pilot (F-16A)"}


def test_who_shot_you_down_is_said_at_the_death_not_at_the_next_spawn(game, clock):
    told = []
    p, got = poller(game, nick="Pilot")
    p.on_hud = told.extend
    p.poll_once()
    game.pages["/hudmsg"] = {"damage": [DOWNED]}
    game.pages["/state"] = {"valid": False}
    clock.t += 0.2
    p.poll_once()
    assert told == [("killed", "MiG-29")]
    game.pages["/state"] = FLYING_STATE
    clock.t += 120
    p.poll_once()
    assert "hud" not in got.states[-1].extra


def test_the_combat_log_is_read_from_the_start_after_the_game_was_closed(game, clock):
    running = [True]
    p, got = poller(game, nick="Pilot", running=lambda: running[0])
    game.pages["/hudmsg"] = {"damage": [{"id": 500, "msg": "Ace (MiG-29) shot down Other (F-5E)"}]}
    p.poll_once()
    running[0] = False
    p._stop = SimpleNamespace(is_set=iter([False, True]).__next__, wait=lambda _s: None)
    p._loop()
    running[0] = True
    game.pages["/hudmsg"] = {"damage": []}
    clock.t += 5
    p.poll_once()
    game.pages["/hudmsg"] = {"damage": [{"id": 3, "msg": "Pilot (F-16A) shot down Rival (MiG-29)"}]}
    clock.t += 5
    p.poll_once()
    assert got.states[-1].extra.get("hud") == [("kill", "MiG-29")]


def test_one_failed_poll_does_not_end_the_poller(game, clock):
    seen = []

    def on_state(s):
        seen.append(s)
        if len(seen) == 1:
            raise RuntimeError("database is locked")

    p = WarThunderPoller(on_state, client=game.client())
    p._stop = SimpleNamespace(is_set=iter([False, False, True]).__next__, wait=lambda _s: None)
    p._loop()
    assert len(seen) == 2
