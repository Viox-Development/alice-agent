# ruff: noqa: F811  (fixtures of other test files are arguments here)
"""What ALICE Live is told about its own steps is true, in both directions. On the user's 3440x1440 screen it drew with a pencil
and heard "nothing changed"; it clicked "Önceki video" for "sonraki" and heard "sent, and the screen changed"."""

from __future__ import annotations

import json
import queue
import threading
import time
from types import SimpleNamespace as NS

import pytest
from PIL import Image, ImageDraw

from alice.agent import CLICK_DONE
from alice.reflex.close_up import Region
from alice.tools import browser, computer, desktop, hands, named, pointed
from alice.tools.base import ToolResult
from alice.voice import deeds
from tests.test_hands import desk  # noqa: F401
from tests.test_one_model import app, calls, connect_bar, heard, here, idle, reflexes, says, talk  # noqa: F401
from tests.test_pointed import screen  # noqa: F401

W, H = 3440, 1440


# ------------------------------------------------------------------ did it do anything?
class Film:
    """The pictures of the screen, one after the other; the last one stays."""

    def __init__(self, monkeypatch, *frames, rests=True):
        self.frames, self.n = frames, 0
        monkeypatch.setattr(hands, "picture", lambda monitor: self.next())
        monkeypatch.setattr(computer, "settle_screen", lambda monitor=1, max_wait=0.0: (0.1 if rests else max_wait, True))

    def next(self):
        self.n += 1
        return self.frames[min(self.n, len(self.frames)) - 1]


def frame(*boxes, size=(W, H), line=None, width=1):
    img = Image.new("L", size, 250)
    d = ImageDraw.Draw(img)
    for b in boxes:
        d.rectangle(b, fill=20)
    if line:
        d.line(line, fill=0, width=width)
    return img


WIDE = Region(0, 0, W, H)
BLANK = frame()


def drag(*points):
    return [hands.Step("drag", list(points))]


@pytest.mark.parametrize("size", [(1920, 1080), (3440, 1440), (3840, 2160)])
def test_a_pencil_stroke_is_seen_on_every_screen(monkeypatch, size):
    w, h = size
    a, b = (w // 2, h // 2), (w // 2 + 90, h // 2 - 40)
    blank = frame(size=size)
    Film(monkeypatch, frame(size=size, line=(*a, *b)))
    assert hands.what_changed(1, blank, blank, 0.0, hands.places(Region(0, 0, w, h), drag(a, b)))


def test_a_short_stroke_is_seen_where_it_was_drawn_and_a_speck_elsewhere_is_not(monkeypatch):
    a, b = (1700, 700), (1725, 690)
    Film(monkeypatch, frame(line=(*a, *b)))
    assert hands.what_changed(1, BLANK, BLANK, 0.0, hands.places(WIDE, drag(a, b))) == hands.LITTLE
    assert hands.what_changed(1, BLANK, BLANK, 0.0, hands.places(WIDE, drag((200, 200), (300, 200)))) is False


def test_a_like_beside_a_video_is_seen(monkeypatch):
    """The video never rests; the button does, until it is clicked."""
    one, two = frame((800, 300, 1500, 1100)), frame((900, 300, 1600, 1100))
    after = frame((850, 300, 1550, 1100), (2110, 920, 2130, 940))
    where = hands.places(WIDE, [hands.Step("click", [(2120, 930)])])
    Film(monkeypatch, after)
    assert hands.what_changed(1, one, two, 0.0, where)
    Film(monkeypatch, frame((850, 300, 1550, 1100)))
    assert hands.what_changed(1, one, two, 0.0, where) is None, "nothing there, and the rest can't be told"


def test_a_video_that_stood_still_for_a_moment_is_no_effect(monkeypatch):
    a, b, c = (frame((x, 300, x + 700, 1100)) for x in (800, 900, 1000))
    Film(monkeypatch, a, b, c, rests=False)
    assert hands.what_changed(1, BLANK, BLANK, 0.0) is None
    # A page that comes to rest is one, and so is a menu that opens beside the video
    Film(monkeypatch, a, rests=True)
    assert hands.what_changed(1, BLANK, BLANK, 0.0) is True
    menu = (2600, 100, 3000, 700)
    Film(monkeypatch, frame((800, 300, 1500, 1100), menu), frame((900, 300, 1600, 1100), menu), frame((1000, 300, 1700, 1100), menu), rests=False)
    assert hands.what_changed(1, BLANK, BLANK, 0.0) is True


def test_what_hands_says_is_no_failure_unless_it_is_one(desk, monkeypatch):
    for changed, line, bad in ((True, hands.CHANGED, False), (None, hands.SEE, False), (False, hands.NOT_SEEN, True)):
        monkeypatch.setattr(hands, "picture", lambda monitor: BLANK)
        monkeypatch.setattr(hands, "what_changed", lambda *a, changed=changed: changed)
        text = desk.do({"do": "drag", "points": [[100, 100], [300, 300]]})
        assert line in text and deeds.failed(text) is bad


# ------------------------------------------------------------------ the right thing, or none
def test_the_neighbour_whose_name_fits_better_is_the_one(screen, monkeypatch):
    """Two arrows side by side, and the point on the wrong one. No word is special: the names are compared."""
    screen.things = [("Önceki video", "Button", (-520, 230, -480, 270)), ("Sonraki video", "Button", (-470, 230, -430, 270))]
    asked = []
    monkeypatch.setattr(named, "having", lambda words, x, y, scr, reach: asked.append(words) or [named.Thing(n, r) for n, _k, r in screen.things])
    screen.reflex(goal="Sonraki Shorts videosuna geç", at=[500, 500])
    assert screen.clicks() == [(-450, 250)] and "Sonraki" in asked[0], "asked as it is written, with its Turkish letters"


@pytest.mark.parametrize("goal, there, near, takes", [
    ("sonraki videoya geç", "Önceki video", "Sonraki video", True), ("reject the cookies", "Accept all cookies", "Reject all cookies", True),
    ("yakınlaştır", "Uzaklaştır", "Yakınlaştır", True), ("sayfa 3'e geç", "Sayfa 2", "Sayfa 13", False),
    ("beğen", "Beğen", "Beğenmekten vazgeç", False), ("siyahı seç", "Black", "White", False), ("kaydet", "Kaydet", "Farklı kaydet", False)])
def test_when_a_neighbour_fits_better(monkeypatch, goal, there, near, takes):
    monkeypatch.setattr(named, "having", lambda *a: [named.Thing(there, (0, 0, 9, 9)), named.Thing(near, (10, 0, 19, 9))])
    one = pointed.fitter(goal, (there, "Button", (0, 0, 9, 9)), 5, 5, (0, 0, 1000, 500))
    assert (one is not None and one.name == near) is takes


def test_a_large_thing_is_no_neighbour(monkeypatch):
    monkeypatch.setattr(named, "having", lambda *a: pytest.fail("not looked for"))
    assert pointed.fitter("tuvalin ortasına imza at", ("Tuval", "Group", (0, 0, 900, 400)), 5, 5, (0, 0, 1000, 500)) is None


def test_another_name_at_the_point_is_looked_at_before_the_click(screen, monkeypatch):
    screen.things = [("Black", "Button", (-520, 230, -460, 260))]
    monkeypatch.setattr("alice.reflex.close_up.capture", lambda part: Image.new("RGB", (part.width, part.height)))
    first = screen.reflex(goal='"Siyah" rengini seç', at=[500, 500])
    assert not screen.clicks() and "'Black' (Button)" in first and pointed.CLOSE in first and len(screen.ctx.state["close_looks"]) == 1
    from alice.voice.one_model import left_a_picture
    assert left_a_picture("reflex", first) and deeds.failed(first)
    # It is the right thing in another language: the same call again, or with its own name, clicks it
    text = screen.reflex(goal='"Siyah" rengini seç', at=[500, 500])
    assert len(screen.clicks()) == 1 and "'Black' (Button)" in text
    screen.reflex(goal='"Black" rengini seç', at=[500, 500])
    assert len(screen.clicks()) == 2
    assert "nothing was clicked" in screen.reflex(goal='"Silgi" aracına tıkla', at=[500, 500]), "another name for it is asked about again"


def test_a_point_in_the_close_up(screen):
    from alice.reflex import close_up

    close_up.keep(screen.ctx, Region(-600, 200, 100, 50))
    screen.reflex(goal="simgeye tıkla", at=[500, 500], picture="close_up")
    assert screen.clicks() == [(-550, 225)]


def test_a_name_that_is_only_once_in_the_window_is_found_from_afar(screen, monkeypatch):
    """Paint: "Fırça" was given with a point on the rubber."""
    screen.things = [("Silgi", "Button", (-520, 230, -480, 270)), ("Fırça", "Button", (-900, 100, -860, 140))]
    asked = []
    monkeypatch.setattr(named, "beside", lambda want, x, y, scr, reach, only=False: asked.append((want, only)) or named.Thing("Fırça", (-900, 100, -860, 140)))
    text = screen.reflex(goal='"Fırça" aracına tıkla', at=[500, 500])
    assert screen.clicks() == [(-880, 120)] and "'Fırça'" in text and asked == [("Fırça", True)]


def test_scrolling_at_a_place_does_not_click_it(screen):
    screen.things = [("Video oynatıcısı", "Group", (-1000, 0, 0, 500))]
    screen.reflex(goal="aşağı kaydır", at=[500, 500], keys=["down"])
    screen.reflex(goal="yukarı kaydır", at=[500, 500])
    does = [c for c in screen.pg.calls if c[0] not in ("move", "moveTo")]
    assert not screen.clicks() and not screen.keys and len(does) == 2 and "scroll" in does[0][0], does


def test_a_small_mark_at_the_place_is_shown_from_near(screen, monkeypatch):
    screen.things = [("Kaydet", "Button", (-520, 230, -460, 260))]
    monkeypatch.setattr(pointed, "what_changed", lambda *a: hands.LITTLE)
    monkeypatch.setattr("alice.reflex.close_up.capture", lambda part: Image.new("RGB", (part.width, part.height)))
    text = screen.reflex(goal='"Kaydet" düğmesine tıkla', at=[500, 500])
    assert CLICK_DONE not in text and pointed.CLOSE in text and screen.ctx.state["close_looks"] and not deeds.failed(text)


# ------------------------------------------------------------------ what was expected
@pytest.mark.parametrize("changed, bad", [(True, False), (None, False), (False, True), (hands.LITTLE, False)])
def test_every_result_gives_the_expectation_back(screen, monkeypatch, changed, bad):
    screen.things = [("Kaydet", "Button", (-520, 230, -460, 260))]
    monkeypatch.setattr(pointed, "what_changed", lambda *a: changed)
    monkeypatch.setattr(hands, "what_changed", lambda *a: changed)
    monkeypatch.setattr(hands, "picture", lambda monitor: BLANK)
    for text in (screen.reflex(goal='"Kaydet" düğmesine tıkla', at=[500, 500], expect="Dosya adı soran bir pencere"),
                 screen.reflex(goal="enter'a bas", keys=["enter"], expect="Dosya adı soran bir pencere"),
                 hands.Hands().run(screen.ctx, steps=[{"do": "key", "keys": "enter"}], expect="Dosya adı soran bir pencere").text):
        assert 'You expected: "Dosya adı soran bir pencere"' in text and deeds.failed(text) is bad, text
        assert CLICK_DONE not in text, "a click that opened something else is not done"


def test_a_plain_click_is_still_over_without_words(screen):
    from alice.voice.one_model import finished

    screen.things = [("Kaydet", "Button", (-520, 230, -460, 260))]
    for more in ({}, {"expect": "kaydedildi yazısı"}):
        assert finished("Kaydet'e tıkla", screen.reflex(goal='"Kaydet" düğmesine tıkla', at=[500, 500], **more))


def test_after_an_unclear_click_it_looks_before_it_clicks_again(screen, monkeypatch):
    monkeypatch.setattr(pointed, "what_changed", lambda *a: None)
    monkeypatch.setattr("alice.reflex.close_up.capture", lambda part: Image.new("RGB", (part.width, part.height)))
    screen.reflex(goal="anahtarı aç", at=[500, 500])
    again = screen.reflex(goal="anahtarı aç", at=[502, 501])
    assert len(screen.clicks()) == 1 and "not run" in again and pointed.CLOSE in again
    screen.reflex(goal="anahtarı aç", at=[500, 500])  # it looked, and it is still off
    assert len(screen.clicks()) == 2
    screen.reflex(goal="öbürünü aç", at=[100, 100])
    assert len(screen.clicks()) == 3, "another place is another thing"


@pytest.mark.parametrize("first, runs", [("done: click on the point\n" + hands.SEE, 1), ("done: key a\nNOT CONFIRMED: nothing", 1),
                                         ("done: click\n" + hands.CHANGED, 2)])
def test_the_rest_of_an_answer_waits_when_a_step_was_unclear(app, monkeypatch, first, runs):
    """A click on "play" and the play key came in one answer, and the second undid the first."""
    st, _ = app
    agent = st.live_chat().agent
    ran, took = [], {}
    for name, res in (("reflex", first), ("media", "done")):
        monkeypatch.setattr(agent.tools[name], "run", lambda ctx, name=name, res=res, **kw: ran.append(name) or took.update(kw) or ToolResult(res))
    agent.ctx.state["close_looks"] = []

    def call(tool, **args):
        return {"id": tool, "type": "function", "function": {"name": tool, "arguments": json.dumps(args)}}

    two = [call("reflex", target="desktop", goal="oynat", at=[5, 5], expect="oynuyor", picture="screen"), call("media", action="play_pause")]
    out = agent._execute_calls(two)
    assert len(ran) == runs, out[0].text
    assert took["expect"] == "oynuyor" and took["picture"] == "screen", "nothing of it is lost on the way"
    assert ("not run" in out[1].text) is (runs == 1)
    agent.lasting = "ben dur diyene kadar oyna"
    ran.clear()
    agent._execute_calls(two)
    assert len(ran) == 2, "in a game a key that changes nothing is normal"


@pytest.mark.parametrize("first, runs", [("done: click on the point\n" + hands.SEE, 1), ("done: click\n" + hands.CHANGED, 2)])
def test_hey_alice_waits_as_well(first, runs):
    from tests.test_one_model import agent, asks, hey

    ran = []

    def on(m, w):
        if asks(m):
            both = calls("reflex", cid="a", goal="oynat", at=[5, 5])
            both["toolCall"]["functionCalls"] += calls("media", cid="b", action="play_pause")["toolCall"]["functionCalls"]
            w.say(heard("videoyu oynat"), both)
        elif "toolResponse" in m and m["toolResponse"]["functionResponses"][0]["id"] == "b":
            w.say(says("Oynuyor."))

    ag = agent()
    ag._execute_calls = lambda cs: [ran.append(c["function"]["name"]) or ToolResult(first if c["function"]["name"] == "reflex" else "done") for c in cs]
    ag.tools["media"] = NS(spec=lambda: {"function": {"name": "media", "description": "m"}}, risk_for=lambda args: "computer")
    s, _ws = hey(on, ag)
    s.converse("videoyu oynat", queue.Queue(), threading.Event())
    assert len(ran) == runs, ran


# ------------------------------------------------------------------ a page nobody sees, a page of results
def test_a_scroll_in_a_page_the_user_does_not_see_is_no_scroll(monkeypatch):
    ctx = NS(state={"close_looks": [], "builtin_browser": lambda: None})
    monkeypatch.setattr("alice.reflex.observers.front_title", lambda: "Bir video - Opera")
    monkeypatch.setattr("alice.modes.policy.current_mode", lambda c: "drive")
    why = browser.unseen(ctx, "scroll")
    assert "hands" in why and deeds.failed(why) and not browser.unseen(ctx, "goto")
    ctx.state["browser"] = NS(builtin=False)
    assert not browser.unseen(ctx, "scroll"), "the user's own browser"
    assert not browser.unseen(NS(state={}), "scroll"), "a chat works in it as before"


@pytest.mark.parametrize("target, yes", [("youtube.com", True), ("https://a.b/c d", True), ("about:newtab", True), ("play2048.co/x?y=1", True),
                                         ("Claude Duet", False), ("hava durumu", False), ("v0.8.0 notları", False)])
def test_what_the_address_bar_opens_and_what_it_searches_for(target, yes):
    assert desktop.is_address(target) is yes


def test_a_search_is_not_the_thing(monkeypatch):
    monkeypatch.setattr(desktop, "focus_window", lambda name: name)
    monkeypatch.setattr(desktop, "browser_window_title", lambda: "Opera")
    monkeypatch.setattr(desktop, "active_title", lambda: "Bir sayfa - Opera")
    monkeypatch.setattr(computer, "press_keys", lambda k: None)
    monkeypatch.setattr(computer, "type_text", lambda t: None)
    monkeypatch.setattr(desktop.time, "sleep", lambda s: None)
    assert "NOT open" in desktop.navigate_tab("Takvim Defteri", new_tab=True)
    assert desktop.navigate_tab("takvim.example", new_tab=True) == "opened in a new tab: takvim.example"
    monkeypatch.setattr(desktop, "switch_tab", lambda want, title=None: "Takvim Defteri - Google'da Ara - Opera")
    text = desktop.Windows().run(NS(state={}), action="switch_tab", target="Takvim").text
    assert "only search results" in text


def test_the_tab_itself_comes_before_a_search_for_it(monkeypatch):
    took = []
    tabs = [(n, NS(select=lambda n=n: took.append(n))) for n in ("Takvim - Google'da Ara", "Haberler", "Takvim Defteri")]
    monkeypatch.setattr(desktop, "active_title", lambda: took[-1] if took else "Haberler - Opera")
    assert desktop._pick_tab("takvim", "Haberler - Opera", tabs) == (True, "Takvim Defteri")


# ------------------------------------------------------------------ what is said about it
def test_the_step_that_comes_after_the_second_promise_counts(app, monkeypatch):
    """17:03 on the user's PC: "I couldn't do that", and 0.7 s later it was done."""
    st, _ = app

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard("videoyu beğen"), says("Beğeniyorum."))
        elif "called no tool" in json.dumps(m):
            w.say(says("Videoyu beğendim."))
            w.say(calls("reflex", cid="c2", goal='"Beğen" düğmesine tıkla', at=[600, 600]))
        elif "toolResponse" in m:
            w.say(says("Beğenildi."))

    connect_bar(monkeypatch, on)
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch)
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    assert ran and deeds.honest() not in [m.get("content") for m in chat.agent.messages]


@pytest.mark.parametrize("words, goes_back", [("tamam güzel oldu", False), ("bir de Hesap Makinesi'ni aç", True)])
def test_what_it_says_of_the_last_job_is_not_called_a_lie(monkeypatch, words, goes_back):
    from tests.test_one_model import bar

    s, _ws = bar(lambda m, w: None)
    step = NS(calls=[], heard=words, text="Evet, açtım.")
    s._acted_until = time.monotonic() - 5
    assert bool(s._baseless(step)) is goes_back
    s._acted_until = time.monotonic() - 500
    assert s._baseless(step), "long ago: nothing is behind it"


# ------------------------------------------------------------------ how long it looks
@pytest.mark.parametrize("keys, at_once", [(["right"], True), (["up", "Left"], True), (["w", "a", "space"], True), (["enter"], False),
                                           (["ctrl+t"], False), (["right", "enter"], False), (["f5"], False)])
def test_a_move_in_a_game_is_not_looked_at_as_long_as_a_page_that_opens(screen, monkeypatch, keys, at_once):
    seen = {}
    monkeypatch.setattr(pointed, "what_changed", lambda monitor, earlier, before, most, where, rest, window=None: seen.update(most=most, rest=rest) or True)
    screen.reflex(goal="tuşa bas", keys=keys)
    assert (seen["most"], seen["rest"]) == ((hands.REACT_KEYS, hands.REST_PLAY) if at_once else (pointed.REACT, hands.REST))


def test_the_screen_is_at_rest_sooner_after_a_move(monkeypatch):
    asked = []
    Film(monkeypatch, frame((100, 100, 900, 900)))
    monkeypatch.setattr(computer, "settle_screen", lambda monitor=1, max_wait=0.0, react=0.3: asked.append(react) or (0.1, True))
    assert hands.what_changed(1, BLANK, BLANK, 0.0, (), hands.REST_PLAY) is True and hands.what_changed(1, BLANK, BLANK, 0.0) is True
    assert asked == [hands.REST_PLAY, 0.3]
