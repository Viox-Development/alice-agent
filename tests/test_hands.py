"""ALICE's hands (alice/tools/hands.py): points she sees become the right input, in order and in time, and every step
passes the same gates as any other input. scripts/hands_check.py does it on a real desktop."""

from __future__ import annotations

import contextlib
import math
import threading
import time
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from alice.modes import drive, policy
from alice.reflex.close_up import Region
from alice.safety import privacy
from alice.safety.killswitch import global_kill_switch, held_tracker
from alice.tools import computer, hands, imaging
from alice.tools.base import COMPUTER, ToolContext, ToolError
from tests.conftest import make_config


class Mouse:
    """pyautogui as far as the hands use it."""

    class FailSafeException(Exception):
        pass

    def __init__(self):
        self.calls: list[tuple] = []
        self.at = (400, 300)
        self.down = False
        self.on_call = lambda name: None

    def _note(self, name, *what):
        self.calls.append((name, *what))
        self.on_call(name)

    def moveTo(self, x, y, _pause=True):
        self.at = (x, y)
        self._note("move", x, y)

    def dragTo(self, x, y, button="left", mouseDownUp=True, _pause=True):
        assert self.down and mouseDownUp is False
        self.at = (x, y)
        self._note("drag", x, y)

    def mouseDown(self, button="left", _pause=True):
        self.down = True
        self._note("down", button)

    def mouseUp(self, button="left", _pause=True):
        self.down = False
        self._note("up", button)

    def click(self, x, y, clicks=1, button="left", interval=0.0, _pause=True):
        self._note("click", x, y, clicks, button)

    def scroll(self, n, _pause=True):
        self._note("scroll", n)

    def position(self):
        return self.at


@pytest.fixture
def desk(monkeypatch, tmp_path):
    """A second monitor left of the main one, 1000x500, so that a point's numbers are easy to read."""
    pg = Mouse()
    keys: list[tuple] = []
    typed: list[str] = []
    names: dict[tuple[int, int], tuple[str, str]] = {}
    monkeypatch.setattr(computer, "_pyautogui", lambda: pg)
    monkeypatch.setattr(computer, "unpark_mouse", lambda x, y: False)
    monkeypatch.setattr(computer, "_screen_signature", lambda monitor=1: None)
    monkeypatch.setattr(computer, "settle_screen", lambda monitor=1, max_wait=0, react=0.3: (0.0, None))
    monkeypatch.setattr(computer, "mouse_position", lambda: pg.at)
    monkeypatch.setattr(hands, "the_screen", lambda: (Region(-1000, 0, 1000, 500), 2))
    monkeypatch.setattr(hands, "under", lambda x, y: names.get((x, y), ("", "")))
    monkeypatch.setattr(hands, "typing_into", lambda: names.get("keyboard", ("", "")))
    monkeypatch.setattr(hands, "_key", lambda ctx, k, s: keys.append((k, s, time.monotonic())))
    monkeypatch.setattr(hands, "type_out", typed.append)
    monkeypatch.setattr(hands.sys, "platform", "linux")
    monkeypatch.setattr(drive, "_alices_window", lambda at=None: None)
    global_kill_switch.reset()
    agent = SimpleNamespace(cancel=threading.Event(), ui=None)
    ctx = ToolContext(cwd=tmp_path, config=make_config({}), state={"agent": agent})
    yield SimpleNamespace(pg=pg, keys=keys, typed=typed, names=names, ctx=ctx, agent=agent,
                          do=lambda *steps: hands.Hands().run(ctx, steps=list(steps)).text)
    global_kill_switch.reset()


# ------------------------------------------------------------- what the model writes


@pytest.mark.parametrize("step, says", [
    ("click", "object"), ({}, "do is one of"), ({"do": "fly"}, "do is one of"), ({"do": "click"}, "needs points"),
    ({"do": "drag", "points": [[1, 1]]}, "two points"), ({"do": "click", "points": [[1, 2, 3]]}, "a point is"),
    ({"do": "click", "points": [[500, 1920]]}, "outside the picture"), ({"do": "key"}, "needs keys"),
    ({"do": "type", "text": ""}, "needs text"), ({"do": "click", "points": [["a", 1]]}, "number"),
    ({"do": "key", "keys": "left right", "times": 60}, "at most 100"), ({"do": "click", "points": [[1, 1]], "button": "up"}, "button is"),
])
def test_a_step_that_makes_no_sense_is_refused_before_anything_is_sent(desk, step, says):
    with pytest.raises(ToolError, match=says):
        desk.do({"do": "click", "points": [[500, 500]]}, step)
    assert desk.pg.calls == []


def test_no_steps_and_too_many(desk):
    for steps in (None, [], {"do": "wait"}, [{"do": "wait"}] * (hands.MAX_STEPS + 1)):
        with pytest.raises(ToolError):
            hands.Hands().run(desk.ctx, steps=steps)


def test_points_are_y_first_and_land_on_the_monitor_she_was_shown(desk):
    desk.do({"do": "click", "points": [[200, 100], [800, 900]]}, {"do": "right_click", "points": [500, 500]})
    assert desk.pg.calls == [("click", -900, 100, 1, "left"), ("click", -100, 400, 1, "left"), ("click", -500, 250, 1, "right")]


def test_the_corners_that_stop_everything_are_never_reached(desk):
    desk.do({"do": "click", "points": [[0, 0], [1000, 1000]]})
    assert [c[1:3] for c in desk.pg.calls] == [(-998, 2), (-3, 497)]


# ------------------------------------------------------------- the ways of the hand


def test_a_drag_presses_goes_along_the_line_and_lets_go(desk):
    text = desk.do({"do": "drag", "points": [[100, 100], [100, 500], [900, 500]], "seconds": 0.2})
    names = [c[0] for c in desk.pg.calls]
    assert names[:2] == ["move", "down"] and names[-1] == "up" and set(names[2:-1]) == {"drag"}
    way = [c[1:] for c in desk.pg.calls if c[0] == "drag"]
    assert (-500, 50) in way and way[-1] == (-500, 450)  # round the corner, not across it
    assert "drag through 3 points" in text and not held_tracker.held_mouse_buttons


def test_a_line_is_drawn_at_one_speed():
    way = [(0, 0), *hands.along([(0, 0), (10, 0), (110, 0)], 11)]
    steps = [b[0] - a[0] for a, b in zip(way, way[1:])]
    assert max(steps) - min(steps) <= 1 and way[-1] == (110, 0)
    assert list(hands.along([(5, 5), (5, 5)], 4)) == [(5, 5)]


def test_a_curve_goes_through_every_point_and_has_no_corners():
    ring = [(round(500 + 200 * math.cos(math.tau * i / 12)), round(300 + 200 * math.sin(math.tau * i / 12))) for i in range(13)]
    out = hands.rounded(ring)
    assert set(ring) <= set(out) and out[0] == out[-1]
    assert all(abs(math.hypot(x - 500, y - 300) - 200) < 4 for x, y in out)  # with straight lines it is 7 off
    assert hands.rounded(ring[:2]) == ring[:2]


def test_a_beat_keeps_its_time(desk, monkeypatch):
    due = []
    monkeypatch.setattr(hands, "_rest", lambda ctx, until: due.append(until))
    monkeypatch.setattr(hands, "_key", lambda ctx, k, s: (desk.keys.append(k), time.sleep(0.01)))
    desk.do({"do": "key", "keys": "a b", "times": 5, "every": 0.2})
    assert desk.keys == ["a", "b"] * 5
    gaps = [b - a for a, b in zip(due[1:], due[2:])]  # the time each key takes is not added to the beat
    assert len(gaps) == 8 and all(abs(g - 0.2) < 1e-6 for g in gaps)


def test_text_goes_out_in_pieces_and_says_how_far_it_got(desk, monkeypatch):
    desk.do({"do": "type", "text": "ığüşöç " * 10})
    assert "".join(desk.typed) == "ığüşöç " * 10 and max(map(len, desk.typed)) == hands.CHUNK
    desk.typed.clear()
    monkeypatch.setattr(hands, "type_out", lambda t: (desk.typed.append(t), desk.agent.cancel.set()))
    with pytest.raises(ToolError, match="40 of 70 characters"):
        desk.do({"do": "type", "text": "ığüşöç " * 10})
    assert len(desk.typed) == 1


# ------------------------------------------------------------- who may stop her, and when


@pytest.mark.parametrize("how", ["stop", "double esc"])
def test_stop_in_the_middle_of_a_drag_lets_go_at_once(desk, monkeypatch, how):
    from alice.safety import killswitch

    monkeypatch.setattr(killswitch, "_pyautogui", lambda: desk.pg)

    def stop(name):
        if len([c for c in desk.pg.calls if c[0] == "drag"]) == 5 and name == "drag":
            desk.agent.cancel.set() if how == "stop" else global_kill_switch.trigger_abort("test")

    desk.pg.on_call = stop
    with pytest.raises(ToolError, match="stopped ALICE") as e:
        desk.do({"do": "click", "points": [[1, 1]]}, {"do": "drag", "points": [[100, 100], [900, 900]], "seconds": 5}, {"do": "key", "keys": "a"})
    assert "1 of 3 steps" in str(e.value) and not desk.pg.down
    assert [k[0] for k in desk.keys] == (["escape"] if how == "stop" else [])
    assert len([c for c in desk.pg.calls if c[0] == "drag"]) == 5


def test_the_users_own_hand_ends_it_and_the_model_hears_how_far_it_got(desk, monkeypatch):
    def take(name):
        if name == "click":
            drive.monitor.taken_at, drive.monitor.why = 1.0, "the mouse moved"

    desk.ctx.config.data["drive"] = {**desk.ctx.config.data.get("drive", {}), "on_takeover": "stop"}
    desk.pg.on_call = take
    with pytest.raises(drive.UserTakeover, match="1 of 2 steps"):
        desk.do({"do": "click", "points": [[500, 500]]}, {"do": "key", "keys": "a"})
    assert desk.keys == []


def test_the_emergency_corner_is_said(desk):
    def corner(name):
        raise Mouse.FailSafeException

    desk.pg.on_call = corner
    with pytest.raises(ToolError, match="corner"):
        desk.do({"do": "click", "points": [[500, 500]]})


def test_a_send_button_waits_for_a_yes_also_as_the_second_of_several_clicks(desk):
    desk.names[(-500, 400)] = ("Gönder", "Button")
    with pytest.raises(ToolError, match="safety gate"):
        desk.do({"do": "click", "points": [[200, 500], [800, 500], [900, 500]]})
    assert [c[1:3] for c in desk.pg.calls] == [(-500, 100)]


@pytest.mark.parametrize("step", [{"do": "key", "keys": "alt+f4"}, {"do": "type", "text": "hunter2"},
                                  {"do": "drag", "points": [[100, 100], [800, 500]]}])
def test_closing_a_password_and_the_bin_wait_too(desk, step):
    desk.names.update({"keyboard": ("Password", "password"), (-500, 400): ("Delete", "Button")})
    with pytest.raises(ToolError, match="safety gate"):
        desk.do(step)
    assert desk.pg.calls == desk.keys == desk.typed == []


EVERY = [{"do": "click", "points": [[500, 500]]}, {"do": "drag", "points": [[1, 1], [9, 9]]}, {"do": "move", "points": [[5, 5]]},
         {"do": "scroll", "points": [[5, 5]]}, {"do": "key", "keys": "a"}, {"do": "type", "text": "a"}, {"do": "follow", "points": [[5, 5]]}]


def test_preview_lists_every_step_and_sends_none(desk):
    desk.ctx.state[policy.STATE_KEY] = "dry_run"
    text = desk.do(*EVERY, {"do": "wait", "seconds": 50}, {"do": "watch", "seconds": 50})
    assert text.count("DRY RUN") == len(EVERY) and "(-500, 250)" in text
    assert desk.pg.calls == desk.keys == desk.typed == []


@pytest.mark.parametrize("mode", ["guide", "background"])
def test_the_modes_without_her_hands_refuse(desk, mode):
    desk.ctx.state[policy.STATE_KEY] = mode
    for step in EVERY:
        with pytest.raises(policy.ModeRefusalError):
            desk.do(step)
    assert desk.pg.calls == desk.keys == desk.typed == []


def test_ask_before_each_step_ends_the_call_at_the_first_one_not_allowed(desk):
    desk.ctx.state["confirm_each"] = True
    assert "SKIPPED" in desk.do(*EVERY)
    assert desk.pg.calls == desk.keys == desk.typed == []


def test_an_app_the_user_keeps_from_her_is_not_touched(desk, monkeypatch):
    desk.ctx.config.data["safety"] = {**desk.ctx.config.data.get("safety", {}), "never_capture_apps": ["keepass"]}
    vault = privacy.WindowInfo("KeePass", "keepass.exe", (-600, 0, 0, 500))
    page = privacy.WindowInfo("Page", "chrome.exe", (-1000, 0, 0, 500), True)
    monkeypatch.setattr(privacy, "visible_windows", lambda fresh=False: [vault, page])
    monkeypatch.setattr(privacy, "foreground_window", lambda: page)
    desk.do({"do": "click", "points": [[500, 100]]})
    for step in ({"do": "click", "points": [[500, 700]]}, {"do": "drag", "points": [[500, 100], [500, 700]]}):
        with pytest.raises(ToolError, match="keepass"):
            desk.do(step)
    monkeypatch.setattr(privacy, "foreground_window", lambda: vault)
    with pytest.raises(ToolError, match="keepass"):
        desk.do({"do": "key", "keys": "a"})
    assert len(desk.pg.calls) == 1 and desk.keys == []


def test_her_own_bar_is_not_clicked_and_not_typed_into(desk, monkeypatch):
    from alice.reflex import observers
    from alice.tools import desktop

    monkeypatch.setattr(drive, "_alices_window", lambda at=None: True)
    with pytest.raises(ToolError, match="own window"):
        desk.do({"do": "click", "points": [[500, 500]]})
    front = []
    monkeypatch.setattr(observers, "user_windows", lambda windows=None: [privacy.WindowInfo("2048", "chrome.exe", None)])
    monkeypatch.setattr(desktop, "focus_window", front.append)
    desk.do({"do": "key", "keys": "left"})
    assert front == ["2048"] and [k for k, _s, _t in desk.keys] == ["left"]


# ------------------------------------------------------------- eyes that are quicker than one picture a second


def show(monkeypatch, paint):
    """The screen, painted anew for each picture."""

    class Sct:
        def grab(self, r):
            img = Image.new("RGB", (r["width"], r["height"]), "white")
            paint(ImageDraw.Draw(img), -r["left"], -r["top"])
            return SimpleNamespace(size=img.size, bgra=img.convert("RGBA").tobytes("raw", "BGRA"))

    monkeypatch.setattr(imaging, "screen_capture", lambda: contextlib.nullcontext(Sct()))


def test_watching_catches_what_shows_for_a_moment(desk, monkeypatch):
    n = iter(range(1000))

    def paint(d, ox, oy):
        if 2 <= next(n) < 5:
            d.rectangle((ox - 500, oy + 200, ox - 460, oy + 240), fill="black")

    show(monkeypatch, paint)
    desk.ctx.state["close_looks"] = []
    res = hands.Hands().run(desk.ctx, steps=[{"do": "watch", "seconds": 0.8}])
    assert "2 changes" in res.text and not res.images and len(desk.ctx.state["close_looks"]) == 1
    del desk.ctx.state["close_looks"]
    assert len(hands.Hands().run(desk.ctx, steps=[{"do": "watch", "seconds": 0.1}]).images) == 1


def test_following_stays_on_the_one_that_was_meant(desk, monkeypatch):
    t0 = time.monotonic()
    offs = []

    def ball():
        return -800 + 250 * (time.monotonic() - t0), 250

    def paint(d, ox, oy):
        x, y = ball()
        d.ellipse((ox - 700, oy + 330, ox - 660, oy + 370), fill="red")  # another red one, near its way
        d.ellipse((ox + x - 25, oy + y - 25, ox + x + 25, oy + y + 25), fill="red")

    show(monkeypatch, paint)
    desk.pg.on_call = lambda name: offs.append(math.hypot(desk.pg.at[0] - ball()[0], desk.pg.at[1] - ball()[1]))
    text = desk.do({"do": "follow", "points": [[500, (ball()[0] + 1000)]], "seconds": 1.5})
    assert "followed it" in text and len(offs) > 8 and sorted(offs)[len(offs) // 2] < 40


def test_following_finds_what_has_left_the_point_by_its_colour(desk, monkeypatch):
    """The model's picture is a second old: at the point it gives there is only background by then."""
    t0 = time.monotonic()
    offs = []

    def ball():
        return -700 + 250 * (time.monotonic() - t0), 250

    def paint(d, ox, oy):
        d.ellipse((ox - 940, oy + 230, ox - 900, oy + 270), fill="red")  # nearer to the point, and it stays
        x, y = ball()
        d.ellipse((ox + x - 25, oy + y - 25, ox + x + 25, oy + y + 25), fill="red")

    show(monkeypatch, paint)
    desk.pg.on_call = lambda name: offs.append(math.hypot(desk.pg.at[0] - ball()[0], desk.pg.at[1] - ball()[1]))
    text = desk.do({"do": "follow", "points": [[500, 150]], "colour": "#dd2020", "seconds": 1.5})
    assert "followed it" in text and len(offs) > 8 and sorted(offs)[len(offs) // 2] < 40
    with pytest.raises(ToolError, match="rrggbb"):
        desk.do({"do": "follow", "points": [[500, 150]], "colour": "red"})


def test_the_agent_asks_once_and_waits_no_second_time():
    """`hands` asks before each step by itself and returns when the screen is at rest."""
    from alice.agent import Agent
    from alice.tools import outcome

    assert "hands" in Agent.ASKS_ITSELF
    slept = []
    monkey = pytest.MonkeyPatch()
    with monkey.context() as m:
        m.setattr(outcome, "IS_WIN", True)
        m.setattr(outcome, "windows", dict)
        m.setattr(outcome, "uac_open", lambda: False)
        m.setattr(outcome, "foreground", lambda: 0)
        outcome.Watch(settled=True).note(slept.append)
    assert sum(slept) == 0


def test_following_ends_when_it_is_gone_or_the_user_takes_the_mouse(desk, monkeypatch):
    desk.ctx.config.data["drive"] = {**desk.ctx.config.data.get("drive", {}), "on_takeover": "stop"}
    monkeypatch.setattr(drive.monitor, "listen", lambda: False)
    seen = iter(range(1000))
    show(monkeypatch, lambda d, ox, oy: next(seen) < 4 and d.ellipse((ox - 525, oy + 225, ox - 475, oy + 275), fill="red"))
    assert "lost" in desk.do({"do": "follow", "points": [[500, 500]], "seconds": 10})
    show(monkeypatch, lambda d, ox, oy: d.ellipse((ox - 525, oy + 225, ox - 475, oy + 275), fill="red"))
    monkeypatch.setattr(computer, "mouse_position", lambda: (0, 0))
    with pytest.raises(drive.UserTakeover):
        desk.do({"do": "follow", "points": [[500, 500]], "seconds": 10})


def test_it_is_there_for_the_model_and_counts_as_control_of_the_computer():
    from alice.tools import builtin_tools
    from alice.tools.groups import TOOL_TO_GROUP
    from alice.voice.live import declarations

    tool = next(t for t in builtin_tools() if t.name == "hands")
    assert tool.risk_for({"steps": []}) == COMPUTER and TOOL_TO_GROUP["hands"] == "desktop"
    assert tool.summary({"steps": [{"do": "drag"}, {"do": "key"}]}) == "drag, key"
    step = declarations([tool.spec()])[0]["parameters"]["properties"]["steps"]["items"]
    assert step["properties"]["points"]["items"]["items"] and "drag" in step["properties"]["do"]["enum"]


def test_stop_does_not_wait_for_the_marks_to_go(monkeypatch):
    """Without a HUD, Windows takes two seconds to say so, and "dur" waited for that."""
    from alice.hud.companion import ALICE
    from alice.agent import Agent
    from types import SimpleNamespace

    cancel = threading.Event()
    seen = []
    monkeypatch.setattr(ALICE, "wipe", lambda: seen.append(cancel.is_set()))
    monkeypatch.setattr("alice.tools.shell.background_foreground", lambda ctx, why: set())
    monkeypatch.setattr("alice.tools.shell.kill_foreground", lambda ctx, skip=(): None)
    monkeypatch.setattr("alice.tools.browser.abort_browser", lambda ctx, why: None)
    monkeypatch.setattr("alice.tools.workflow.stop_runs", lambda ctx: None)
    Agent.stop(SimpleNamespace(is_child=False, cancel=cancel, ctx=SimpleNamespace(state={})))
    assert seen == [True]


# ------------------------------------------------------------- how live models really write it, and what came of it


def test_points_without_the_inner_lists_and_a_box_for_one_thing(desk):
    desk.do({"do": "drag", "points": [200, 100, 800, 100, 800, 900], "seconds": 0.05})
    assert ("move", -900, 100) in desk.pg.calls and desk.pg.at == (-100, 400)
    desk.pg.calls.clear()
    desk.do({"do": "click", "points": [480, 460, 520, 540]})
    assert desk.pg.calls == [("click", -500, 250, 1, "left")]


def test_the_second_a_model_fills_in_does_not_hold_a_click_down(desk):
    started = time.monotonic()
    desk.do({"do": "click", "points": [[500, 500]], "seconds": 1})
    assert desk.pg.calls == [("click", -500, 250, 1, "left")] and time.monotonic() - started < 0.5


@pytest.mark.parametrize("step, tip", [({"do": "click", "points": [[500, 500]]}, False), ({"do": "key", "keys": "left"}, True)])
@pytest.mark.parametrize("dead", [True, False])
def test_an_input_that_left_no_mark_on_the_screen_says_so(desk, monkeypatch, step, tip, dead):
    blank, other = Image.new("L", (400, 200), 255), Image.new("L", (400, 200), 255)
    ImageDraw.Draw(other).rectangle((100, 60, 220, 140), fill=0)
    monkeypatch.setattr(hands, "REACT", 0.1)
    monkeypatch.setattr(hands, "REACT_KEYS", 0.1)
    monkeypatch.setattr(hands, "picture", lambda monitor: other if not dead and (desk.pg.calls or desk.keys) else blank)
    text = desk.do(step)
    assert (hands.NOT_SEEN in text) is dead and ("Click the game" in text) is (dead and tip)


def test_the_first_thing_moved_is_held_until_a_browser_has_noticed(desk):
    """The first card of eight went into the box of the second in every other run."""
    ups = []
    desk.pg.on_call = lambda name: ups.append(time.monotonic()) if name in ("drag", "up") else None
    drag = {"do": "drag", "points": [[200, 100], [800, 900]], "seconds": 0.05}
    desk.do(drag)
    assert ups[-1] - ups[-2] >= hands.FIRST_GRIP - 0.02
    ups.clear()
    desk.do(drag, drag)
    assert ups[-1] - ups[-2] < hands.FIRST_GRIP


# ------------------------------------------------------------- a message of several lines


def _keys_of(monkeypatch, text, soft=0):
    sent: list[str] = []
    monkeypatch.setattr(computer, "press_keys", sent.append)
    monkeypatch.setattr(computer, "send_unicode", lambda line, pace: sent.append(line) or True)
    TYPE_OUT(text, soft)
    return sent


TYPE_OUT = hands.type_out


def test_a_line_break_inside_a_message_does_not_send_it(monkeypatch):
    assert _keys_of(monkeypatch, "a\nb\n") == ["a", "enter", "b", "enter"]  # an editor: every one is Enter
    assert _keys_of(monkeypatch, "a\n\nb\n", soft=4) == ["a", "shift+enter", "shift+enter", "b", "enter"]
    assert _keys_of(monkeypatch, "a\r\nb", soft=3) == ["a", "shift+enter", "b"]


@pytest.mark.parametrize("title, process, chat", [
    ("WhatsApp", "WhatsApp.Root.exe", True), ("Ayşe", "Telegram.exe", True), ("#genel | Takım", "Discord.exe", True),
    ("Chat | Ayşe | Microsoft Teams", "ms-teams.exe", True), ("(3) WhatsApp - Google Chrome", "chrome.exe", True),
    ("genel - Slack - Google Chrome", "chrome.exe", True), ("Notlar.txt - Not Defteri", "notepad.exe", False),
    ("discord notları.txt - Not Defteri", "notepad.exe", False), ("Belge1 - Google Docs - Google Chrome", "chrome.exe", False),
])
def test_which_window_is_a_chat(monkeypatch, title, process, chat):
    from alice.reflex import instant
    from alice.safety.privacy import WindowInfo

    monkeypatch.setattr(instant, "front_window", lambda *a: WindowInfo(title, process, None, True))
    assert hands.in_a_chat() is chat


@pytest.mark.parametrize("chat, text, soft", [
    (True, "a\nb\n", [3]), (True, "a\n", [None]), (False, "a\nb\n", [None]), (True, "x" * hands.CHUNK + "\nb\n", [hands.CHUNK + 2, 2]),
])
def test_a_message_goes_out_once_at_its_end(desk, monkeypatch, chat, text, soft):
    got: list = []
    monkeypatch.setattr(hands, "in_a_chat", lambda: chat)
    monkeypatch.setattr(hands, "type_out", lambda t, soft=None: got.append((t, soft)))
    desk.do({"do": "type", "text": text})
    assert "".join(t for t, _ in got) == text and [s for _, s in got] == soft


def test_what_has_gone_out_is_logged_even_when_a_later_step_fails(desk, monkeypatch):
    from alice import actionlog
    from alice.safety import gate

    logged = []
    monkeypatch.setattr(actionlog, "log_screen", lambda tool, sends: logged.extend(sends))
    monkeypatch.setattr(gate, "confirm", lambda *a, **k: gate.PillResult(True, "now"))
    monkeypatch.setattr(hands, "typing_into", lambda hand=None: ("Mesaj", "Edit"))

    def key(ctx, k, s):
        if k != "enter":
            raise ToolError("no such key")

    monkeypatch.setattr(hands, "_key", key)
    with pytest.raises(ToolError, match="no such key"):
        desk.do({"do": "key", "keys": "enter"}, {"do": "key", "keys": "a"})
    assert len(logged) == 1 and "enter" in logged[0]


def test_stop_in_the_middle_of_a_drag_takes_the_drag_back_before_the_button_comes_up(desk, monkeypatch):
    order = []
    monkeypatch.setattr(hands, "_key", lambda ctx, keys, seconds: order.append(keys))

    def stop(name):
        order.append(name)
        if name == "drag":
            desk.agent.cancel.set()

    desk.pg.on_call = stop
    with pytest.raises(ToolError, match="stopped ALICE"):
        desk.do({"do": "drag", "points": [[100, 100], [900, 900]], "seconds": 5})
    assert order[-2:] == ["escape", "up"] and not desk.pg.down


def test_following_the_users_mouse_pauses_like_other_input(desk, monkeypatch):
    waited = []

    def wait(ctx, m, after, *a, **k):
        waited.append(m.why)
        m.resume()

    monkeypatch.setattr(drive.monitor, "listen", lambda: False)
    monkeypatch.setattr(drive, "wait_for_user", wait)
    show(monkeypatch, lambda d, ox, oy: d.ellipse((ox - 525, oy + 225, ox - 475, oy + 275), fill="red"))
    monkeypatch.setattr(computer, "mouse_position", lambda: (0, 0))
    with pytest.raises(ToolError, match="user_resumed"):
        desk.do({"do": "follow", "points": [[500, 500]], "seconds": 10})
    assert waited == ["the mouse moved"]
    drive.monitor.reset()
