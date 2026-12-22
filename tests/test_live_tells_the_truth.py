# ruff: noqa: F811  (fixtures of other test files are arguments here)
"""What ALICE Live is told about its own steps is true, in both directions. On the user's 3440x1440 screen it drew with a pencil
and heard "nothing changed"; it clicked "Önceki video" for "sonraki" and heard "sent, and the screen changed"."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace as NS

import pytest
from PIL import Image, ImageDraw

from alice.agent import CLICK_DONE
from alice.reflex.close_up import Region
from alice.tools import browser, computer, desktop, hands, named, pointed
from alice.tools.base import ToolError
from alice.tools.extras import Media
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
def test_the_opposite_is_not_clicked(screen):
    screen.things = [("Önceki video", "Button", (-520, 230, -480, 270))]
    with pytest.raises(ToolError, match="opposite"):
        screen.reflex(goal="Sonraki Shorts videosuna geç", at=[500, 500])
    assert not screen.clicks()


def test_the_one_named_beside_its_opposite_is(screen, monkeypatch):
    screen.things = [("Önceki video", "Button", (-520, 230, -480, 270)), ("Sonraki video", "Button", (-470, 230, -430, 270))]
    monkeypatch.setattr(named, "beside", lambda want, x, y, scr, reach, only=False: named.Thing("Sonraki video", (-470, 230, -430, 270)))
    screen.reflex(goal="Sonraki Shorts videosuna geç", at=[500, 500])
    assert screen.clicks() == [(-450, 250)]


@pytest.mark.parametrize("goal, there, no", [
    ("sonraki videoya geç", "Previous (SHIFT+p)", True), ("Kabul et düğmesine bas", "Reddet", True), ("save the file", "Don't save", True),
    ("begen", "Bu videoyu beğenmedim", True), ("Like the video", "Dislike this video", True),
    ("sonraki videoya geç", "Sonraki video", False), ("Kaydet", "Farklı kaydet", False), ("siyahı seç", "Black", False),
    ("önceki sayfaya dön", "Geri", False), ("Kaydet", "Kaydet ve ileri", False)])
def test_what_is_an_opposite(goal, there, no):
    assert bool(pointed.opposite(goal, there)) is no


def test_a_name_that_is_only_once_in_the_window_is_found_from_afar(screen, monkeypatch):
    """Paint: "Fırça" was given with a point on the rubber."""
    screen.things = [("Silgi", "Button", (-520, 230, -480, 270)), ("Fırça", "Button", (-900, 100, -860, 140))]
    asked = []
    monkeypatch.setattr(named, "beside", lambda want, x, y, scr, reach, only=False: asked.append((want, only)) or named.Thing("Fırça", (-900, 100, -860, 140)))
    text = screen.reflex(goal='"Fırça" aracına tıkla', at=[500, 500])
    assert screen.clicks() == [(-880, 120)] and "'Fırça' (Button)" in text and asked == [("Fırça", True)]


def test_scrolling_at_a_place_does_not_click_it(screen):
    screen.things = [("Video oynatıcısı", "Group", (-1000, 0, 0, 500))]
    screen.reflex(goal="aşağı kaydır", at=[500, 500], keys=["down"])
    screen.reflex(goal="yukarı kaydır", at=[500, 500])
    does = [c for c in screen.pg.calls if c[0] not in ("move", "moveTo")]
    assert not screen.clicks() and not screen.keys and len(does) == 2 and "scroll" in does[0][0], does


def test_a_small_mark_at_the_place_is_no_proof_that_the_goal_is_reached(screen, monkeypatch):
    screen.things = [("Kaydet", "Button", (-520, 230, -460, 260))]
    monkeypatch.setattr(pointed, "what_changed", lambda *a: hands.LITTLE)
    text = screen.reflex(goal='"Kaydet" düğmesine tıkla', at=[500, 500])
    assert CLICK_DONE not in text and "changed" in text and not deeds.failed(text)


def test_one_request_is_not_done_twice(screen, monkeypatch):
    keys = []
    monkeypatch.setattr("alice.extras.nowplaying.control", lambda a: keys.append(a) or True)
    monkeypatch.setattr("alice.extras.nowplaying.now", lambda: None)
    monkeypatch.setattr("alice.extras.nowplaying.describe", lambda n: "x")
    screen.reflex(goal="videoyu oynatmak için oynat düğmesine tıkla", at=[500, 500])
    assert "not run" in Media().run(screen.ctx, action="play_pause").text and not keys
    screen.ctx.state["played_at"] = time.monotonic() - 5
    Media().run(screen.ctx, action="play_pause")
    assert keys == ["play_pause"]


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
