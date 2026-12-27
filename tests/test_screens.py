"""With two monitors ALICE stays on the one the job is on (alice/tools/screens.py, #1744)."""

from types import SimpleNamespace as NS

import pytest

from alice.reflex import observers
from alice.safety.privacy import WindowInfo
from alice.tools import screens, stale
from alice.tools.screens import Program, Screens, Window

ALL = {"left": -3440, "top": -200, "width": 6000, "height": 1640}
LEFT = {"left": -3440, "top": -200, "width": 3440, "height": 1440}  # left of the main one: negative places
MAIN = {"left": 0, "top": 0, "width": 2560, "height": 1440}
TWO = [ALL, MAIN, LEFT]

PIANO, CHAT, FILM, NEW = 1, 2, 3, 4


class Desk:
    """Two monitors with windows on them, and the user's hand."""

    def __init__(self):
        self.places = {PIANO: ("Piano", (100, 100, 1500, 1200)), CHAT: ("Discord", (-3000, 0, -1000, 900)),
                       FILM: ("Film - Opera", (-900, 0, -100, 900))}
        self.order = [PIANO, CHAT, FILM]
        self.hand = 0  # the window of ALICE's own mouse
        self.has_hand = False
        self.user = (-1e9, None, -1e9)
        self.kinds = {}
        self.programs = {PIANO: Program(1, "piano.exe", 0), CHAT: Program(2, "discord.exe", 0), FILM: Program(3, "opera.exe", 0)}
        self.time = lambda: 0.0

    def count(self):
        return 2

    def window(self, h):
        return Window(h, *self.places[h]) if h in self.places else None

    def windows(self):
        return [self.window(h) for h in self.order if h in self.places]

    def front(self):
        return next(iter(self.windows()), None)

    def program(self, h):
        return self.programs.get(h)

    def everything(self):
        return set(self.places)

    def under(self, x, y):
        found = next((w.handle for w in self.windows() if w.rect[0] <= x < w.rect[2] and w.rect[1] <= y < w.rect[3]), 0)
        return found, self.kinds.get(found, "")

    def hers(self):
        return self.hand if self.hand in self.places else 0

    def own_hand(self):
        return self.has_hand

    def users_hand(self):
        return self.user

    # what happens
    def to_front(self, h):
        self.order = [h, *(o for o in self.order if o != h)]

    def opens(self, h, title, rect, program=None):
        self.places[h] = (title, rect)
        self.programs[h] = program or Program(100 + h, "new.exe", self.time())  # a program that has just been started
        self.to_front(h)

    def closes(self, h):
        del self.places[h]


@pytest.fixture
def desk():
    return Desk()


@pytest.fixture
def clock():
    return NS(t=1000.0)


@pytest.fixture
def s(desk, clock):
    desk.time = lambda: clock.t
    return Screens(desk, lambda: clock.t, lambda: clock.t)


def user_clicks(desk, clock, h):
    left, top, right, bottom = desk.places[h][1]
    clock.t += 1
    desk.user = (clock.t, ((left + right) / 2, (top + bottom) / 2), -1e9)
    desk.to_front(h)
    clock.t += 0.2


def step(s, clock, does=lambda: None, tool="hands", action=""):
    note = []
    with s.step(tool, action, lambda: TWO, note):
        does()
        clock.t += 0.5
    return " ".join(note)


def test_one_monitor_has_nothing_to_say(s):
    assert s.now(TWO[:2]) is None and s.about(TWO[:2]) == ""


def test_without_a_job_it_is_the_monitor_the_user_is_on(s, desk, clock):
    assert s.now(TWO) is MAIN
    user_clicks(desk, clock, CHAT)
    assert s.now(TWO) is LEFT


def test_the_user_goes_on_on_the_other_monitor_while_she_works(s, desk, clock):
    """The user's report: she has a mouse of her own, they click in Discord on the left, and her pictures went there."""
    desk.has_hand = True
    s.asked(TWO)
    step(s, clock, lambda: setattr(desk, "hand", PIANO))
    user_clicks(desk, clock, CHAT)
    assert s.now(TWO) is MAIN
    assert step(s, clock) == "" and s.now(TWO) is MAIN
    clock.t += 40  # she thinks for long
    assert s.now(TWO) is MAIN


def test_the_user_clicks_there_in_the_middle_of_a_step(s, desk, clock):
    desk.has_hand = True
    s.asked(TWO)
    assert step(s, clock, lambda: (setattr(desk, "hand", PIANO), user_clicks(desk, clock, CHAT))) == ""
    assert s.now(TWO) is MAIN


@pytest.mark.parametrize("how", ["taskbar", "alt+tab"])
def test_the_user_changes_the_window_another_way(s, desk, clock, how):
    s.asked(TWO)
    step(s, clock)
    clock.t += 1
    if how == "taskbar":
        desk.places[9] = ("", (0, 1400, 2560, 1440))
        desk.order.append(9)
        desk.kinds[9] = "Shell_TrayWnd"
        desk.user = (clock.t, (300, 1420), -1e9)
    else:
        desk.user = (-1e9, None, clock.t)
    desk.to_front(FILM)
    assert s.now(TWO) is MAIN


def test_a_window_that_comes_up_by_itself_is_not_followed(s, desk, clock):
    s.asked(TWO)
    step(s, clock)
    clock.t += 20
    desk.opens(NEW, "Incoming call", (-2000, 100, -1500, 500))
    assert s.now(TWO) is MAIN


def test_closing_her_window_does_not_send_her_to_the_next_one(s, desk, clock):
    s.asked(TWO)
    assert step(s, clock, lambda: desk.closes(PIANO), "windows", "close") == ""  # Windows puts Discord in front now
    assert s.now(TWO) is MAIN
    clock.t += 1
    assert s.now(TWO) is MAIN


def test_a_window_she_opens_takes_her_along_and_she_is_told(s, desk, clock):
    s.asked(TWO)
    said = step(s, clock, lambda: desk.opens(NEW, "Paint", (-2000, 100, -500, 900)), "windows", "open")
    assert s.now(TWO) is LEFT
    assert "screen 2 (left)" in said and '"Paint"' in said


def test_a_program_that_takes_its_time_is_still_hers(s, desk, clock):
    s.asked(TWO)
    step(s, clock, tool="windows", action="open")
    clock.t += 9
    desk.opens(NEW, "Photoshop", (-3440, -200, 0, 1240))
    assert s.now(TWO) is LEFT


def test_one_that_comes_up_after_its_step_is_told_with_the_next(s, desk, clock):
    s.asked(TWO)
    assert not step(s, clock, tool="windows", action="open")
    clock.t += 4
    desk.opens(NEW, "Paint", (-2000, 100, -800, 900))
    assert s.now(TWO) == LEFT  # her pictures are of it already
    assert "you are on screen 2" in step(s, clock)
    assert not step(s, clock)


def test_what_her_own_click_opened_is_hers_though_the_user_is_elsewhere(s, desk, clock):
    desk.has_hand = True
    desk.to_front(CHAT)
    user_clicks(desk, clock, PIANO)
    s.asked(TWO)
    desk.hand = PIANO
    step(s, clock)
    clock.t += 10
    said = step(s, clock, lambda: desk.opens(NEW, "Photo", (-2000, 100, -500, 900)))
    assert s.now(TWO) is LEFT and "screen 2" in said


def test_a_window_that_takes_the_front_during_her_step_is_not_followed_but_told(s, desk, clock):
    """A call, a game, a message: nobody clicked, and she works without a pause."""
    s.asked(TWO)
    said = step(s, clock, lambda: desk.to_front(CHAT))
    assert s.now(TWO) == MAIN
    assert '"Discord" came to the front' in said and "stay on screen 1" in said and "look with screen 2" in said
    assert not step(s, clock)  # once
    clock.t += 1
    desk.opens(NEW, "Gelen arama", (-2000, 100, -1500, 400), Program(2, "discord.exe", 0))  # and between two steps
    assert s.now(TWO) == MAIN
    assert "Gelen arama" in step(s, clock)
    assert s.now(TWO) == MAIN


def test_one_that_comes_long_after_a_program_was_opened_is_not_it(s, desk, clock):
    s.asked(TWO)
    step(s, clock, tool="windows", action="open")
    clock.t += 12
    desk.to_front(CHAT)
    assert s.now(TWO) == MAIN
    desk.opens(NEW, "Paint", (-2000, 100, -800, 900))
    assert s.now(TWO) == LEFT


def test_another_window_of_the_program_she_works_in_is_hers(s, desk, clock):
    s.asked(TWO)
    assert "you are on screen 2" in step(s, clock, lambda: desk.opens(NEW, "Kaydet", (-2000, 100, -1500, 400), Program(1, "piano.exe", 0)))
    assert "you are on screen 1" in step(s, clock, lambda: (desk.closes(NEW), desk.to_front(PIANO)))  # it is done with: back


def test_the_start_menu_takes_her_there_and_back(s, desk, clock):
    user_clicks(desk, clock, CHAT)
    s.asked(TWO)
    step(s, clock, lambda: desk.opens(NEW, "Start", (600, 300, 1400, 1300), Program(9, "searchhost.exe", 0)))
    assert s.now(TWO) == MAIN
    step(s, clock, lambda: (desk.closes(NEW), desk.to_front(CHAT)))
    assert s.now(TWO) == LEFT
    step(s, clock, lambda: desk.opens(NEW, "Start", (600, 300, 1400, 1300), Program(9, "searchhost.exe", 0)))
    said = step(s, clock, lambda: (desk.closes(NEW), desk.to_front(PIANO)))  # one from it that was there all the time, or the user's
    assert "you are on screen 2" in said  # back, before anything else
    clock.t += 1
    assert s.now(TWO) == LEFT
    step(s, clock, lambda: desk.opens(5, "Hesap", (600, 300, 900, 900)))
    assert s.now(TWO) == MAIN


def test_no_window_in_front_is_no_reason_to_move(s, desk, clock):
    user_clicks(desk, clock, CHAT)
    s.asked(TWO)
    desk.places.clear()
    assert s.now(TWO) == LEFT
    step(s, clock)
    assert s.now(TWO) == LEFT


def test_the_users_window_in_front_again_is_no_sign(s, desk, clock):
    """Her click brings the window she works in forward for a moment, and ALICE gives the front back."""
    desk.has_hand = True
    user_clicks(desk, clock, CHAT)
    s.go(1, TWO)
    clock.t += 10

    def click():
        desk.hand = PIANO
        desk.to_front(PIANO)
        assert s.now(TWO) is MAIN  # a picture is taken meanwhile
        desk.to_front(CHAT)

    assert step(s, clock, click) == ""
    assert s.now(TWO) is MAIN


def test_a_window_that_is_in_front_already_is_gone_to_by_name(s, desk, clock):
    desk.has_hand = True
    s.asked(TWO)
    step(s, clock, lambda: setattr(desk, "hand", PIANO))
    user_clicks(desk, clock, FILM)
    clock.t += 10
    assert "screen 2" in step(s, clock, lambda: s.brought(FILM), "windows", "focus")
    assert s.now(TWO) is LEFT


def test_her_window_is_moved_to_the_other_monitor(s, desk, clock):
    s.asked(TWO)
    step(s, clock)
    desk.places[PIANO] = ("Piano", (-3000, 0, -1500, 900))
    assert s.now(TWO) is LEFT


def test_she_goes_there_when_the_user_means_that_one(s, desk, clock):
    s.asked(TWO)
    assert s.go(2, TWO).handle == CHAT  # the one in front there
    assert s.now(TWO) is LEFT
    step(s, clock)
    assert s.now(TWO) is LEFT


def test_the_next_request_is_about_the_same_place(s, desk, clock):
    desk.has_hand = True
    user_clicks(desk, clock, CHAT)
    s.go(1, TWO)
    step(s, clock, lambda: setattr(desk, "hand", PIANO))
    s.over()
    clock.t += 30
    s.asked(TWO)
    assert s.now(TWO) is MAIN
    s.over()
    clock.t += 100  # a good while later it is where the user is
    s.asked(TWO)
    assert s.now(TWO) is LEFT


def test_the_next_request_goes_with_a_user_who_has_moved_on(s, desk, clock):
    s.asked(TWO)
    step(s, clock)
    s.over()
    user_clicks(desk, clock, FILM)
    s.asked(TWO)
    assert s.now(TWO) is LEFT


def test_the_user_goes_on_in_their_window_after_she_only_looked_at_the_other_monitor(s, desk, clock):
    """With the real mouse: their window was in front all the time, and a click in it is all there is to see."""
    s.asked(TWO)
    s.go(2, TWO)
    s.over()
    clock.t += 3
    assert s.now(TWO) == LEFT
    desk.user = (clock.t, (500, 500), -1e9)
    clock.t += 1
    assert s.now(TWO) == MAIN
    desk.has_hand = True  # with a mouse of her own they click there all the time
    assert s.now(TWO) == LEFT


def test_speaking_meanwhile_does_not_move_her(s, desk, clock):
    desk.has_hand = True
    s.asked(TWO)
    step(s, clock, lambda: setattr(desk, "hand", PIANO))
    user_clicks(desk, clock, CHAT)
    s.asked(TWO, busy=True)  # a tune goes on by itself
    assert s.now(TWO) is MAIN

    def spoken():
        user_clicks(desk, clock, FILM)
        s.asked(TWO)

    step(s, clock, spoken)
    assert s.now(TWO) is MAIN


def test_a_monitor_that_is_unplugged(s, desk, clock):
    s.asked(TWO)
    s.go(2, TWO)
    desk.places = {PIANO: desk.places[PIANO]}
    three = [ALL, MAIN, {"left": 2560, "top": 0, "width": 1920, "height": 1080}]
    assert s.now(three) is None or s.now(three) is MAIN


def test_she_is_told_what_is_where(s, desk, clock):
    user_clicks(desk, clock, FILM)
    s.go(1, TWO)
    said = s.about(TWO)
    assert said.startswith("You are on screen 1 of 2 (right, the main one)")
    assert 'On screen 2 (left): "Film - Opera" (the user is in it), "Discord".' in said and "Piano" not in said


def test_an_app_the_user_keeps_out_is_not_named(monkeypatch):
    from alice.safety import privacy

    monkeypatch.setattr(privacy, "current_policy", lambda: NS(active=True, listed=True))
    monkeypatch.setattr(privacy, "visible_windows", lambda: [WindowInfo("KeePass", "keepass.exe", (0, 0, 9, 9), handle=5)])
    monkeypatch.setattr(privacy, "excluded_app", lambda w, pol: "KeePass" if "KeePass" in w.title else "")
    assert screens.shown(Window(5, "KeePass", (0, 0, 9, 9))) == ""
    assert screens.shown(Window(6, "not in the list", (0, 0, 9, 9))) == ""


@pytest.mark.parametrize("m,words", [
    ({"left": 0, "top": -1080, "width": 1920, "height": 1080}, "above"),
    ({"left": 300, "top": 1440, "width": 1920, "height": 1080}, "below"),
    ({"left": 2560, "top": 700, "width": 1080, "height": 1920}, "right"),
])
def test_where_the_other_one_stands(m, words):
    assert screens.side([ALL, MAIN, m], 2) == words


def test_a_window_across_both_belongs_to_the_one_with_more_of_it():
    assert screens.on(TWO, (-300, 0, 900, 900)) is MAIN
    assert screens.on(TWO, (-900, 0, 300, 900)) is LEFT
    assert screens.on(TWO, (-32000, -32000, -31840, -31972)) is None  # minimized


# ---------------------------------------------------------------------- the pictures and the points
@pytest.fixture
def shown(monkeypatch, s):
    """Two real pictures to take, and a session that has them."""
    from alice.tools import computer, imaging

    class Capture:
        monitors = TWO

        def __enter__(self):
            return self

        def __exit__(self, *_e):
            pass

        def grab(self, m):
            size = m["width"] // 10, m["height"] // 10
            return NS(size=size, bgra=(b"\x20\x20\x20\xff" if m is MAIN else b"\xe0\xe0\xe0\xff") * (size[0] * size[1]))

    monkeypatch.setattr(imaging, "screen_capture", Capture)
    monkeypatch.setattr(computer, "_dpi_aware", lambda: None)
    monkeypatch.setattr(screens, "SCREENS", s)
    monkeypatch.setattr(screens, "several", lambda: True)
    return NS(state={"seen_screen": stale.Seen()})


def test_a_point_is_read_on_the_monitor_of_its_picture(shown, s, desk, clock):
    from alice.tools import hands
    from alice.voice.live import screen_frame

    s.asked(TWO)
    seen = shown.state["seen_screen"]
    seen.picture(screen_frame(400))
    seen.ask()
    s.go(2, TWO)  # she has moved on since
    region, n = hands.pictured(shown)
    assert (region.left, region.width, n) == (0, 2560, 1)
    assert hands.the_screen()[1] == 2
    seen.picture(screen_frame(400))
    seen.ask()
    region, n = hands.pictured(shown)
    assert (region.left, region.top, n) == (-3440, -200, 2)
    assert region.point(500, 500) == (-1720, 520)


def test_look_goes_to_the_other_screen(shown, s, monkeypatch):
    from alice.tools.computer import Look

    s.asked(TWO)
    shown.state["close_looks"] = []
    shown.config = NS(data={})
    said = Look().run(shown, screen=2).text
    assert "You are on screen 2 (left) now" in said and "Discord" in said
    assert shown.state["close_looks"] == [] and s.now(TWO) is LEFT
    said = Look().run(shown, box=[0, 0, 500, 500], screen=1).text
    assert "screen 1" in said and len(shown.state["close_looks"]) == 1
    with pytest.raises(Exception, match="they are 1 to 2"):
        Look().run(shown, screen=3)


def test_a_result_on_the_other_monitor_counts_as_a_change(shown, s, desk, clock, monkeypatch):
    from alice.tools import hands

    monkeypatch.setattr(hands, "_what_changed", lambda *a, **kw: False)
    s.asked(TWO)
    with s.step("hands", "", lambda: TWO, []):
        assert hands.what_changed(1, None, None) is False
        desk.opens(NEW, "Paint", (-2000, 100, -500, 900))
        assert hands.what_changed(1, None, None) is True


# ---------------------------------------------------------------------- the window behind the bar
def test_a_player_that_stays_on_top_is_not_the_window_behind_the_bar(monkeypatch, s):
    wins = [WindowInfo("ALICE Live", "", (900, 1200, 1500, 1300), True, 7),
            WindowInfo("Picture in picture", "", (-900, 0, -100, 500), False, 8, True), WindowInfo("Piano", "", (100, 100, 1500, 1200), False, 9)]
    assert [w.title for w in observers.user_windows(wins)] == ["Piano", "Picture in picture"]
    monkeypatch.setattr(screens, "SCREENS", s)
    s.at.window, s.at.working = 8, True  # she works in that one
    assert [w.title for w in observers.user_windows(wins)] == ["Picture in picture", "Piano"]
    assert [w.title for w in observers.user_windows(wins, job=False)] == ["Piano", "Picture in picture"]


# ---------------------------------------------------------------------- what the model is given
def test_the_model_hears_of_it_only_with_two_monitors(monkeypatch):
    from alice.tools.computer import Look
    from alice.voice import live_mind, one_model

    cfg = NS(data={})
    monkeypatch.setattr("alice.prompts.own_words", lambda cfg: [])
    spec = one_model.seen_specs({"look": Look()}, ("look",))[0]
    params = (spec.get("function") or spec)["parameters"]
    assert "screen" not in params["properties"] and params["required"] == ["box"]
    assert screens.PROMPT not in live_mind.instructions(cfg, [])
    monkeypatch.setattr(screens, "several", lambda: True)
    spec = one_model.seen_specs({"look": Look()}, ("look",))[0]
    assert "screen" in (spec.get("function") or spec)["parameters"]["properties"]
    assert screens.PROMPT in live_mind.instructions(cfg, [])


def test_the_agent_tells_it_with_the_result(monkeypatch, tmp_path, s, desk):
    from alice.tools.base import Tool, ToolError, ToolResult, obj

    class Opens(Tool):
        name, description, parameters = "windows", "", obj({"action": {"type": "string"}})

        def run(self, ctx, action="", bad=False):
            desk.opens(NEW, "Paint", (-2000, 100, -500, 900))
            if bad:
                raise ToolError("not all of it")
            return ToolResult("opened: Paint")

    monkeypatch.setattr(screens, "SCREENS", s)
    monkeypatch.setattr(screens, "monitors", lambda: TWO)
    from tests.test_agent import make_agent

    agent = make_agent([], tmp_path)
    agent = agent[0] if isinstance(agent, tuple) else agent
    res = agent._run_tool(Opens(), {"action": "open"})
    assert res.text.startswith("opened: Paint\n") and "screen 2" in res.text
    desk.closes(NEW)
    desk.to_front(PIANO)
    s.go(1, TWO)
    res = agent._run_tool(Opens(), {"action": "open", "bad": True})
    assert res.is_error and "screen 2" in res.text


def test_the_users_own_click_is_told_apart_from_hers():
    from alice.modes.drive import InjectedInputTag, UserTakeoverMonitor

    t = NS(now=50.0)
    m = UserTakeoverMonitor(tag=InjectedInputTag(clock=lambda: t.now), clock=lambda: t.now, on_takeover=lambda: None)
    m.click(True, (5, 5))
    assert m.clicked is None
    m.click(False, (-300, 5))
    assert (m.clicked, m.clicked_at) == ((-300, 5), 50.0)
    m.key("a")
    m.key("alt_r")  # AltGr: a letter
    assert m.switching_at < 0
    m.key("cmd")
    assert m.switching_at == 50.0


def test_the_frame_is_round_the_monitor_she_works_on():
    from alice.hud import style
    from alice.hud.model import Item

    def edges(data):
        it = Item(kind="frame", data=data, id="f", born=0.0, until=9e9)
        return {sp.key: (sp.x, sp.y, sp.w, sp.h) for sp in style.layout([it], 2560, 1440)}

    d = style.FRAME_DEPTH * style.scale_for(1440)
    assert edges({"tint": "blue"})["f:top"] == (0, 0, 2560, round(d))
    got = edges({"tint": "blue", "x": -3440, "y": -200, "w": 3440, "h": 1440})
    assert got["f:top"] == (-3440, -200, 3440, round(d)) and got["f:right"][0] == -round(d)
    img = style.render(style.layout([Item(kind="frame", data={"tint": "blue", "x": -3440, "y": -200, "w": 3440, "h": 900}, id="f",
                                          born=0.0, until=9e9)], 2560, 1440)[1], 1440)
    assert img.getbbox() is not None
