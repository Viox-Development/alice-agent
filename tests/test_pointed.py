"""A step at the point a live model gives (alice/tools/pointed.py): the right thing is clicked although its name is in
another language or the point is a little off, keys and text are sent without a search, and "it did nothing" is said."""

from __future__ import annotations

import time

import pytest

from alice.agent import CLICK_DONE
from alice.tools import hands, named, pointed
from alice.tools.base import ToolError
from alice.tools.meta import Reflex
from alice.voice import deeds
from tests.test_hands import desk  # noqa: F401

# `desk`: a monitor of 1000x500 whose left edge is at x = -1000


@pytest.fixture
def screen(desk, monkeypatch):  # noqa: F811
    """What Windows says is where, and a screen that changes with a click unless `desk.dead`."""
    desk.things = []  # (name, role, rectangle)
    desk.dead = False
    desk.ctx.state["close_looks"] = []

    def under(x, y, up=4):
        return [t for t in desk.things if t[2][0] <= x < t[2][2] and t[2][1] <= y < t[2][3]]

    monkeypatch.setattr(pointed, "under", under)
    monkeypatch.setattr(pointed, "picture", lambda monitor: None)
    monkeypatch.setattr(pointed, "what_changed", lambda *a: not desk.dead)
    monkeypatch.setattr(pointed, "HOVER", 0)
    desk.clicks = lambda: [c[1:3] for c in desk.pg.calls if c[0] == "click"]
    desk.reflex = lambda **kw: Reflex().run(desk.ctx, **kw).text
    return desk


def test_the_thing_with_that_name_is_clicked_and_the_job_is_done(screen):
    screen.things = [("Kaydet", "Button", (-520, 230, -460, 260))]
    text = screen.reflex(goal='"Kaydet" düğmesine tıkla', at=[500, 500])
    assert screen.clicks() == [(-500, 250)] and CLICK_DONE in text and "'Kaydet' (Button)" in text


def test_a_little_beside_it_the_one_named_is_clicked_and_not_its_neighbour(screen):
    screen.things = [("Kaydet", "Button", (-560, 230, -512, 260)), ("Vazgeç", "Button", (-510, 230, -460, 260))]
    screen.reflex(goal='"Kaydet" düğmesine tıkla', at=[500, 495])
    x, y = screen.clicks()[0]
    assert -560 <= x < -512 and 230 <= y < 260


def test_a_name_in_another_language_does_not_stop_it_and_is_told(screen):
    screen.things = [("Black", "Button", (-520, 230, -460, 260))]
    screen.reflex(goal='"Siyah" rengini seç', at=[500, 500])  # looked at first (test_live_tells_the_truth.py)
    text = screen.reflex(goal='"Siyah" rengini seç', at=[500, 500])
    assert screen.clicks() == [(-500, 250)] and "'Black' (Button)" in text and CLICK_DONE not in text and not deeds.failed(text)


def test_on_a_canvas_or_in_a_game_the_point_is_all_there_is(screen):
    text = screen.reflex(goal="kırmızı karta tıkla", at=[500, 500])
    assert screen.clicks() == [(-500, 250)] and "RESULT" in text


def test_a_click_that_changed_nothing_is_no_success(screen):
    screen.things, screen.dead = [("Kaydet", "Button", (-520, 230, -460, 260))], True
    text = screen.reflex(goal='"Kaydet" düğmesine tıkla', at=[500, 500])
    assert hands.NOT_SEEN in text and CLICK_DONE not in text and deeds.failed(text)


def test_a_window_is_never_closed_by_mistake(screen):
    screen.things = [("Close", "Button", (-20, 0, 0, 20))]
    with pytest.raises(ToolError, match="NOT DONE"):
        screen.reflex(goal='"Ayarlar" düğmesine tıkla', at=[10, 995])
    assert not screen.clicks()


def test_keys_are_pressed_and_not_looked_for(screen):
    """"press down arrow key" was given to a decision model that read the whole window: 14 s."""
    screen.reflex(goal="aşağı ok tuşuna bas", keys=["down", "left"])
    assert [k[0] for k in screen.keys] == ["down", "left"] and not screen.clicks()


def test_a_field_is_clicked_emptied_and_typed_into(screen):
    screen.things = [("Ara", "Edit", (-520, 230, -460, 260))]
    text = screen.reflex(goal='"Ara" kutusuna yaz', at=[500, 500], press_first=["ctrl+a"], text="lofi", keys=["enter"])
    assert screen.clicks() and [k[0] for k in screen.keys] == ["ctrl+a", "enter"] and screen.typed == ["lofi"]
    assert "Only this was done" in text


@pytest.mark.parametrize("at, spot", [([500, 500], (-500, 250)), ("[500, 500]", (-500, 250)), ([[500, 500]], (-500, 250)), ([400, 400, 600, 600], (-500, 250))])
def test_the_point_as_models_write_it(screen, at, spot):
    screen.reflex(goal="ona tıkla", at=at)
    assert screen.clicks() == [spot]


@pytest.mark.parametrize("at", [[500], ["a", 1], [500, 1920], "orada"])
def test_a_point_that_is_none_is_refused(screen, at):
    with pytest.raises(ToolError, match=r"\[y, x\]"):
        screen.reflex(goal="ona tıkla", at=at)
    assert not screen.pg.calls


@pytest.mark.parametrize("goal, do", [("ona çift tıkla", 2), ("double-click it", 2), ("ona tıkla", 1)])
def test_twice_when_it_is_said(screen, goal, do):
    screen.reflex(goal=goal, at=[500, 500])
    assert [c[3] for c in screen.pg.calls if c[0] == "click"] == [do]


def test_a_live_model_that_gives_no_point_is_asked_for_one_and_no_other_model_is(screen, monkeypatch):
    """The decision engine on the network took 7 to 38 s for a click the live model could have pointed at."""
    from alice.reflex import agent as reflex_agent
    from alice.reflex.loop import ReflexResult

    seen = []

    def run(self, goal, *a, **kw):
        seen.append(self.rules_only)
        return ReflexResult("needs_help", 0, "not found") if self.rules_only else pytest.fail("a model was asked")

    monkeypatch.setattr(reflex_agent.ScreenAgent, "run", run)
    screen.ctx.decider = screen.ctx.router = object()
    text = screen.reflex(goal='"Siyah" rengini seç')
    assert seen == [True] and "at=[y, x]" in text and deeds.failed(text)


@pytest.mark.parametrize("moved, closes", [(True, True), (False, False), (None, True)])
def test_a_scroll_that_moved_nothing_does_not_end_with_done(screen, monkeypatch, moved, closes):
    from alice.reflex import instant
    from alice.tools import meta

    monkeypatch.setattr(meta, "_run_plain", lambda ctx, plan, *a: instant.InstantResult("acted", "scrolled down", plan))
    monkeypatch.setattr(pointed, "watch_for_it", lambda: lambda: moved)
    text = screen.reflex(goal="aşağı kaydır")
    assert bool(instant.closing_words(text)) is closes and deeds.failed(text) is not closes


def test_a_point_on_nothing_goes_to_the_thing_of_that_name_only_when_there_is_one(screen, monkeypatch):
    """37 px above the button there was only the page. But the nearest of several "Aç" was the one of the next row."""
    from alice.tools import named

    asked = []
    monkeypatch.setattr(named, "beside", lambda want, x, y, scr, reach, only=False, alone=False: asked.append(alone) or named.Thing("Beğeniler", (-520, 262, -480, 292)))
    screen.reflex(goal='"Beğeniler" sekmesine git', at=[470, 500])
    assert screen.clicks() == [(-500, 277)] and asked == [True]
    text = screen.reflex(goal='"Ders programı" satırındaki "Aç" düğmesine tıkla', at=[470, 500])
    assert "nothing was clicked" in text and len(screen.clicks()) == 1 and asked == [True]


def test_a_small_thing_nobody_can_name_is_looked_at_before_it_is_clicked(screen, monkeypatch):
    from alice.tools import named

    monkeypatch.setattr(named, "beside", lambda *a, **k: None)
    first = screen.reflex(goal='"Beğen" düğmesine tıkla', at=[470, 500])
    assert not screen.clicks() and deeds.failed(first) and "nothing tells" in first
    screen.reflex(goal='"Beğen" düğmesine tıkla', at=[500, 500])
    assert screen.clicks() == [(-500, 250)]


def test_a_picture_or_a_card_without_a_name_is_clicked_at_once(screen, monkeypatch):
    from alice.tools import named

    monkeypatch.setattr(named, "beside", lambda *a, **k: None)
    screen.reflex(goal='"Dağ yolu" videosuna tıkla', at=[500, 500])
    assert screen.clicks() == [(-500, 250)]


def close_ups(monkeypatch, screen):
    """A close-up of the middle: its points are 0-1000 of (-600, 200) to (-400, 300)."""
    from alice.reflex import close_up

    monkeypatch.setattr(close_up, "show_point", lambda ctx, *a: close_up.keep(ctx, close_up.Region(-600, 200, 200, 100)) or True)


def test_an_icon_without_quotes_is_looked_at_too_and_clicked_from_the_close_up(screen, monkeypatch):
    close_ups(monkeypatch, screen)
    first = screen.reflex(goal="Çöp kutusu simgesine tıkla", at=[470, 500])
    assert not screen.clicks() and pointed.CLOSE in first
    screen.reflex(goal="Çöp kutusu simgesine tıkla", at=[500, 250], picture="close_up")
    assert screen.clicks() == [(-550, 250)]
    assert "nothing was clicked" in screen.reflex(goal="Çöp kutusu simgesine tıkla", at=[470, 500])  # each time anew


def test_the_numbers_of_the_whole_picture_are_no_place_in_the_close_up(screen, monkeypatch):
    close_ups(monkeypatch, screen)
    screen.reflex(goal="Çöp kutusu simgesine tıkla", at=[91, 172])
    again = screen.reflex(goal="Çöp kutusu simgesine tıkla", at=[91, 172], picture="close_up")
    assert not screen.clicks() and deeds.failed(again)
    screen.things = [("Black", "Button", (-520, 230, -460, 260))]
    screen.reflex(goal='"Siyah" düğmesine tıkla', at=[500, 500])
    screen.reflex(goal='"Siyah" düğmesine tıkla', at=[500, 500], picture="close_up")  # "it is the right one after all"
    assert screen.clicks() == [(-500, 250)]


def test_over_a_thing_is_not_a_click(screen):
    screen.things = [("Kadın", "Text", (-520, 230, -460, 260))]
    screen.reflex(goal='"Kadın" başlığının üzerine gel', at=[500, 500])
    assert not screen.clicks() and screen.pg.position() == (-500, 250)


def test_a_button_that_showed_nothing_comes_with_a_close_up(screen, monkeypatch):
    close_ups(monkeypatch, screen)
    screen.things, screen.dead = [("9", "Button", (-520, 230, -460, 260))], True
    text = screen.reflex(goal='"9" düğmesine tıkla', at=[500, 500])
    assert hands.NOT_SEEN in text and pointed.CLOSE in text and deeds.failed(text)


@pytest.mark.parametrize("sign", ["✂️", "\ue74d"])
def test_an_icon_whose_name_is_only_a_sign_is_looked_at_first(screen, monkeypatch, sign):
    close_ups(monkeypatch, screen)
    screen.things = [(sign, "Text", (-520, 230, -460, 260))]
    assert "nothing was clicked" in screen.reflex(goal='"Zarf" simgesine tıkla', at=[500, 500]) and not screen.clicks()


def test_a_small_thing_without_a_name_is_found_by_a_question_of_its_own(screen, monkeypatch):
    from alice.reflex import close_up

    monkeypatch.setattr(close_up, "around", lambda *a: close_up.Region(-600, 200, 200, 100))
    monkeypatch.setattr(close_up, "capture", lambda part: None)
    monkeypatch.setattr(close_up, "jpeg", lambda img: "picture")
    asked = []
    screen.ctx.state["eye"] = lambda goal, take: asked.append((goal, take())) or (500.0, 250.0)
    text = screen.reflex(goal="Zarf simgesine tıkla", at=[470, 500])
    assert screen.clicks() == [(-550, 250)] and "on what you named" in text and asked == [("Zarf simgesine tıkla", "picture")]
    screen.ctx.state["eye"] = lambda goal, take: None  # it isn't there
    assert "nothing was clicked" in screen.reflex(goal="Zarf simgesine tıkla", at=[470, 500]) and len(screen.clicks()) == 1


def test_what_the_eye_answers():
    from alice.reflex import eye

    assert eye._place({"there": True, "at": [10, 20]}) == (10.0, 20.0)
    assert [eye._place(a) for a in ({"there": False, "at": [1, 2]}, {"there": True}, {"there": True, "at": [1200, 5]}, {"at": ["x", 1]})] == [None] * 4
    assert eye.where("x", "", "", key="") is None


def test_the_button_of_the_next_row_is_not_taken_for_the_one_beside_the_point(monkeypatch):
    from alice.tools import named

    rows = [named.Thing("Aç", (100, 100 + 40 * i, 140, 130 + 40 * i)) for i in range(3)]
    monkeypatch.setattr(named, "_asks", lambda: lambda box, want, screen, reach: named.pick(things, want, box, (1000, 500), reach))
    monkeypatch.setattr("sys.platform", "win32")
    things = rows
    assert named.beside("Aç", 145, 115, (0, 0, 1000, 500), 8) is rows[0]
    assert named.beside("Aç", 145, 115, (0, 0, 1000, 500), 8, only=True, alone=True) is None
    things = rows[:1]
    assert named.beside("Aç", 145, 115, (0, 0, 1000, 500), 8, only=True, alone=True) is rows[0]


@pytest.fixture
def eye(screen, monkeypatch):
    """`eye.sees`: (y, x) by the width of the part it is shown; it keeps the widths it was asked about."""
    from types import SimpleNamespace

    from alice.reflex import close_up

    it = SimpleNamespace(sees={}, asked=[], now=100.0)
    monkeypatch.setattr(close_up, "capture", lambda part: part)
    monkeypatch.setattr(close_up, "jpeg", lambda part: part.width)
    monkeypatch.setattr(close_up, "show_point", lambda ctx, scr, x, y: close_up.keep(ctx, close_up.around(scr, x, y)) or True)
    monkeypatch.setattr(pointed.time, "monotonic", lambda: it.now)
    screen.ctx.state["eye"] = lambda goal, take: it.asked.append(take()) or it.sees.get(it.asked[-1])
    return it


def test_what_is_not_near_the_point_is_looked_for_in_a_wider_part(screen, eye):
    wide = round(420 * pointed.WIDER)
    eye.sees[wide] = (500, 500)
    screen.reflex(goal="Zarf simgesine tıkla", at=[500, 500])
    assert eye.asked == [420, wide] and len(screen.clicks()) == 1
    eye.sees.clear()
    told = screen.reflex(goal="Uçak simgesine tıkla", at=[500, 500])
    assert deeds.failed(told) and pointed.WHOLE in told and 'close_up' not in told and len(screen.clicks()) == 1


def test_a_press_in_flight_is_asked_about_once(screen, eye):
    eye.sees[420] = (500, 500)
    go = lambda goal="Zarf simgesine tıkla": screen.reflex(goal=goal, at=[500, 500])  # noqa: E731
    go()
    go("zarfın simgesine tıkla")  # in the same answer: both are meant
    assert len(screen.clicks()) == 2
    eye.now += 2
    assert "was pressed" in go("mektup simgesine tıkla") and len(screen.clicks()) == 2  # other words, the same thing
    go()  # it insists
    assert len(screen.clicks()) == 3
    eye.now += 2
    go("ileri düğmesine tıkla")  # who goes on by a page presses the same button again
    assert len(screen.clicks()) == 4


def test_a_thing_found_by_its_look_gets_one_verdict(screen, eye, monkeypatch):
    eye.sees[420] = (500, 500)
    monkeypatch.setattr(pointed, "what_changed", lambda *a: False)
    text = screen.reflex(goal="Zarf simgesine tıkla", at=[500, 500])
    assert "it was the right one" in text and not deeds.failed(text) and "another point" not in text


def test_after_a_close_up_a_point_is_still_one_of_the_whole_screen(screen, eye):
    screen.reflex(goal="Uçak simgesine tıkla", at=[500, 500])
    n = len(eye.asked)
    eye.sees[420] = (500, 500)
    screen.reflex(goal="Uçak simgesine tıkla", at=[100, 100])
    assert len(eye.asked) == n + 1 and len(screen.clicks()) == 1 and abs(screen.clicks()[0][1] - 0.1 * 1080) < 60


def test_a_setting_called_hover_is_clicked(screen):
    screen.reflex(goal='"Hover" ayarını değiştir', at=[500, 500])
    screen.reflex(goal="menünün üzerine gelip Dosya'yı seç", at=[300, 300])
    assert len(screen.clicks()) == 2


def test_a_few_bare_clicks_on_tiny_things_are_sent_to_the_eye_once(screen, eye, monkeypatch):
    from alice.tools.hands import Hands

    steps = lambda n: [{"do": "click", "points": [[500, 500 + i]]} for i in range(n)]  # noqa: E731
    monkeypatch.setattr(pointed, "under", lambda x, y, up=4: [("", "Pane", (0, 0, 1900, 1000))])  # a canvas
    Hands().run(screen.ctx, steps=steps(1))
    monkeypatch.setattr(pointed, "under", lambda x, y, up=4: [("", "Button", (x - 10, y - 10, x + 10, y + 10))])
    Hands().run(screen.ctx, steps=steps(5))  # a pattern
    assert len(screen.clicks()) == 6
    told = Hands().run(screen.ctx, steps=steps(2)).text
    assert "reflex" in told and deeds.failed(told) and len(screen.clicks()) == 6
    Hands().run(screen.ctx, steps=steps(2))
    assert len(screen.clicks()) == 8


# ------------------------------------------------------------------ found with real Gemini runs, 2026-12-26
def test_a_browser_gets_a_moment_to_name_its_things(screen, monkeypatch):
    """The first question wakes its accessibility side and is answered with an empty pane."""
    answers = [[("", "Pane", (-1000, 0, 0, 500))]] * 2 + [[("Beğen", "Button", (-520, 230, -460, 260))]] * 50
    monkeypatch.setattr(pointed, "under", lambda x, y, up=4: answers.pop(0))
    monkeypatch.setattr(pointed, "_browser", lambda x, y: True)
    text = screen.reflex(goal='"Beğen" düğmesine tıkla', at=[500, 500])
    assert screen.clicks() == [(-500, 250)] and CLICK_DONE in text


@pytest.mark.parametrize("goal", ["4 tuşuna bas", "Tuş takımında 4 rakamına bas", "click the 4 button", "click digit 4"])
def test_a_key_that_is_only_a_number_is_known_by_it(screen, goal):
    screen.things = [("4", "Button", (-520, 230, -460, 260))]
    assert CLICK_DONE in screen.reflex(goal=goal, at=[500, 500]) and screen.clicks() == [(-500, 250)]


def test_the_button_of_the_row_that_is_named(screen, monkeypatch):
    """Every row has an "Aç", and the point was on the one of another row."""
    rows = {"Uçuş bilgisi": 100, "Ders programı": 160}
    things = [named.Thing(n, (-900, y, -780, y + 20)) for n, y in rows.items()] + [named.Thing("Aç", (-400, y - 5, -350, y + 25), kind=50000) for y in rows.values()]
    monkeypatch.setattr(named, "having", lambda words, *a: [t for t in things if any(w in t.name for w in words)])
    screen.things = [("Aç", "Button", (-400, y - 5, -350, y + 25)) for y in rows.values()]
    for goal in ("Ders programı satırındaki Aç düğmesine bas", '"Ders programı" satırındaki "Aç" düğmesine tıkla'):
        screen.pg.calls.clear()
        text = screen.reflex(goal=goal, at=[1000 * 110 / 500, 625])
        assert screen.clicks() == [(-375, 170)] and CLICK_DONE in text


def test_the_name_of_a_menu_is_not_that_of_its_lines(screen, monkeypatch):
    screen.things = [("", "MenuItem", (-600, 230, -400, 255)), ("Görünüm", "Menu", (-600, 200, -400, 300))]
    text = screen.reflex(goal='"Yakınlaştırma" seçeneğine tıkla', at=[485, 500])
    assert not screen.clicks() and "Görünüm" not in text  # its lines have no names: looked at first
    text = screen.reflex(goal='"Yakınlaştırma" seçeneğine tıkla', at=[485, 500])
    assert len(screen.clicks()) == 1 and "Görünüm" not in text


def test_the_dot_of_a_code_is_a_change_and_the_cursor_of_a_field_is_none():
    from PIL import Image

    before, dot, caret = (Image.new("RGB", (1000, 500), "white") for _ in range(3))
    dot.paste("black", (63, 119, 71, 125))
    caret.paste("black", (63, 119, 65, 139))
    window = (0.0, 0.0, 0.5, 0.5)
    assert hands.specks(before, dot, window) and not hands.specks(before, caret, window)
    assert not hands.specks(before, dot, (0.5, 0.5, 1.0, 1.0))  # of another window


def test_a_step_that_was_done_is_not_done_once_more_without_a_word(screen, monkeypatch):
    """The "Aç" of a row is still there after it opened: a real model pressed it 20 times more."""
    now = [100.0]
    monkeypatch.setattr(pointed.time, "monotonic", lambda: now[0])
    screen.things = [("Kaydet", "Button", (-520, 230, -460, 260)), ("Kapat", "Button", (-300, 230, -260, 260))]
    kaydet, kapat = dict(goal='"Kaydet" düğmesine tıkla', at=[500, 500]), dict(goal='"Kapat" düğmesine tıkla', at=[500, 720])
    screen.reflex(**kaydet)
    now[0] += 2
    assert "not run" in screen.reflex(**kaydet) and len(screen.clicks()) == 1
    screen.reflex(**kaydet)  # they do want it twice
    assert len(screen.clicks()) == 2
    now[0] += 2
    screen.reflex(**kapat)
    now[0] += 2
    screen.reflex(**kaydet)  # another step came between: a new one
    assert len(screen.clicks()) == 4


def test_the_keys_of_a_pad_are_told_before_they_are_pressed_by_points(screen):
    screen.things = [(str(n), "Button", (-1000 + 40 * n, 100, -965 + 40 * n, 135)) for n in range(6)]
    points = [(-980, 110), (-900, 110), (-10, 400)]
    told = pointed.past_the_eye(screen.ctx, points, 500)
    assert "'0', '2', nothing" in told and deeds.failed(told)
    assert not pointed.past_the_eye(screen.ctx, points, 500)  # the same ones again: they are meant
    assert "'0', '3'" in pointed.past_the_eye(screen.ctx, [(-980, 110), (-860, 110)], 500)


def test_a_line_taken_from_a_menu_is_done_when_the_menu_has_shut(screen, monkeypatch):
    screen.things = [("%150", "MenuItem", (-600, 230, -400, 255))]

    def shuts(*a):
        screen.things = []
        return None  # it fades out: the pictures can't tell
    monkeypatch.setattr(pointed, "what_changed", shuts)
    text = screen.reflex(goal='"%150" seçeneğine tıkla', at=[485, 500])
    assert "This step is done" in text and not deeds.failed(text) and "can't be told" not in text


def test_a_code_that_is_all_pressed_is_told(screen):
    """It shows as dots, and a real model that had pressed it right went on for 20 more."""
    screen.things = [(str(n), "Button", (-1000 + 40 * n, 100, -965 + 40 * n, 135)) for n in range(6)]
    screen.ctx.state["the_request"] = ("Kasaya 204 kodunu gir", time.monotonic())
    said = [screen.reflex(goal=f"{n} tuşuna bas", at=[220, 40 * n + 18]) for n in (2, 0, 4)]
    assert "Pressed so far, in this order: 20." in said[1] and "all of 204" in said[2] and "all of" not in said[1]


def test_the_wrong_key_of_a_code_is_not_pressed(screen):
    """A real model pressed 3, 9 and 3 for 206029: its points were a row off, and it said only "press the key"."""
    screen.things = [(str(n), "Button", (-1000 + 40 * n, 100, -965 + 40 * n, 135)) for n in range(6)]
    screen.ctx.state["the_request"] = ("Kasaya 204 kodunu gir", time.monotonic())
    press = lambda n: screen.reflex(goal="tuşa bas", at=[220, 40 * n + 18])  # noqa: E731
    press(2)
    told = press(3)
    assert "next key is '0'" in told and deeds.failed(told) and len(screen.clicks()) == 1
    press(0), press(4)
    assert "all of 204" in press(4) and len(screen.clicks()) == 3
    press(4)  # nor when it insists
    assert len(screen.clicks()) == 3
    pointed.new_request(screen.ctx.state)
    press(2)  # they ask for it once more
    assert len(screen.clicks()) == 4
    assert "Press only what is left, in this order: 0, 4." in pointed.wrong_keys(screen.ctx, ["2", "0", "4"])
    assert not pointed.wrong_keys(screen.ctx, ["0", "4"]) and not pointed.wrong_keys(screen.ctx, ["Kaydet"])


@pytest.mark.parametrize("request_, goal, last", [
    ("Görünüm menüsünden Yakınlaştırma altındaki %150 seçeneğini seç", '"%150" seçeneğine tıkla', True),
    ("Görünüm menüsünden Yakınlaştırma altındaki %150 seçeneğini seç", '"Kenar çubuğu" seçeneğine tıkla', False),
    ("Dosya menüsünden Yeni seç, sonra Düzen menüsünden Bul seç", '"Bul" seç', False), ("", '"Bul" seç', False)])
def test_the_last_line_of_a_menu_they_asked_for(screen, request_, goal, last):
    screen.ctx.state["the_request"] = (request_, time.monotonic())
    assert pointed._last_line(screen.ctx, goal) is last


def test_icons_pressed_for_this_request_are_not_pressed_all_over_again(screen):
    """Of "the printer, then the bell" a real model pressed both, and both again, five times."""
    ctx = screen.ctx
    ctx.state["the_request"] = ("önce yazıcı simgesine, sonra zil simgesine tıkla", time.monotonic())
    assert not pointed._pressed_before(ctx, "yazıcı simgesine tıkla")
    assert not pointed._by_look_so_far(ctx, "yazıcı simgesine tıkla")
    assert "yazıcı simgesine tıkla; zil simgesine tıkla" in pointed._by_look_so_far(ctx, "zil simgesine tıkla")
    assert "not run" in pointed._pressed_before(ctx, "yazıcı simgesine bas") and not pointed._pressed_before(ctx, "yazıcı simgesine bas")  # they mean it
    assert "not run" in pointed._pressed_before(ctx, "zil simgesine tekrar bas")  # the model's own "again"
    ctx.state["the_request"] = ("zil simgesine tekrar tıkla", time.monotonic())
    assert not pointed._pressed_before(ctx, "zil simgesine bas")
    pointed.new_request(ctx.state)
    assert not pointed._pressed_before(ctx, "zil simgesine tıkla")


@pytest.mark.parametrize("given, name", [('"2" düğmesi', "2"), ("2 tuşu", "2"), ("“Kaydet” düğmesine", "Kaydet"), ("Save button", "Save"),
                                         ("Düğmesi", "Düğmesi"), ("Son kayıtlar", "Son kayıtlar")])
def test_a_name_is_looked_for_without_its_quotes_and_its_kind(given, name):
    assert hands._bare(given) == name


def test_a_list_that_slid_on_while_the_eye_looked_is_seen():
    from PIL import Image

    def picture(y):
        img = Image.new("RGB", (400, 200), "white")
        img.paste("black", (20, y, 120, y + 12))
        return img
    assert not pointed._moved(picture(90), picture(90), 480) and pointed._moved(picture(90), picture(50), 480)


@pytest.mark.parametrize("request_, goals, all_", [
    ("Araç çubuğunda önce çöp kutusu simgesine, sonra zarf simgesine tıkla", ["çöp kutusu simgesine tıkla", "zarf simgesine tıkla"], True),
    ("Araç çubuğunda önce çöp kutusu simgesine, sonra zarf simgesine tıkla", ["çöp kutusu simgesine tıkla"], False),
    ("Araç çubuğunda önce çöp kutusu simgesine, sonra zarf simgesine tıkla", ["çöp kutusu simgesine tıkla", "zil simgesine tıkla"], False),
    ("Araç çubuğunda önce çöp kutusu simgesine, sonra zarf simgesine tıkla",
     ["Araç çubuğunda çöp kutusu simgesine tıkla", "Araç çubuğunda zarf simgesine tıkla"], True),
    ("zarf simgesine üç kere tıkla", ["zarf simgesine tıkla"], False), ("zarf simgesine tıkla ve adını yaz", ["zarf simgesine tıkla"], False),
    ("zarf simgesine tıkla", ["zarf simgesine tıkla"], True), ("", ["zarf simgesine tıkla"], False)])
def test_everything_a_request_named_has_been_pressed(screen, request_, goals, all_):
    screen.ctx.state["the_request"] = (request_, time.monotonic())
    for goal in goals:
        pointed._by_look_so_far(screen.ctx, goal)
    assert pointed._all_pressed(screen.ctx) is all_


def test_the_row_comes_from_the_request_when_the_model_leaves_it_out(screen):
    screen.ctx.state["the_request"] = ("Ders programı satırındaki Aç düğmesine bas", time.monotonic())
    assert "Ders programı" in pointed._with_its_row(screen.ctx, '"Aç" düğmesine tıkla')
    assert pointed._with_its_row(screen.ctx, '"Kapat" düğmesine tıkla') == '"Kapat" düğmesine tıkla'
    screen.ctx.state["the_request"] = ("Ders programı satırındaki Aç düğmesine bas, sonra Kapat düğmesine bas", time.monotonic())
    assert pointed._with_its_row(screen.ctx, '"Aç" düğmesine tıkla') == '"Aç" düğmesine tıkla'


def test_a_key_that_is_twice_in_the_code_may_be_pressed_twice(screen):
    screen.ctx.state["the_request"] = ("Kasaya 2020 kodunu gir", time.monotonic())
    pointed._by_look_so_far(screen.ctx, '"0" düğmesine tıkla')
    assert not pointed._pressed_before(screen.ctx, '"0" düğmesine tıkla')
    pointed.keys_pressed(screen.ctx, ["2"])
    assert all(pointed._wrong_key(screen.ctx, "'9' (Button)", "") for _ in range(3)) and not pointed._wrong_key(screen.ctx, "'0' (Button)", "")


def test_a_step_asked_for_again_ends_a_request_that_is_done(screen):
    from alice.agent import ALL_DONE

    state = screen.ctx.state
    state["the_request"] = ("Ders programı satırındaki Aç düğmesine bas", time.monotonic())
    assert ALL_DONE not in pointed._and_all(screen.ctx, "not run")
    state["sure_click"] = (("ac",), time.monotonic(), True)
    assert ALL_DONE in pointed._and_all(screen.ctx, "not run") and not pointed._and_all(screen.ctx, "")
    state["sure_click"] = None
    state["the_request"] = ("Kasaya 204 kodunu gir", time.monotonic())
    pointed.keys_pressed(screen.ctx, ["2", "0"])
    assert ALL_DONE not in pointed._and_all(screen.ctx, "not run")
    pointed.keys_pressed(screen.ctx, ["4"])
    assert ALL_DONE in pointed._and_all(screen.ctx, "not run")


def test_a_name_in_single_quotes_is_a_name(screen):
    screen.things = [("2", "Button", (-520, 230, -485, 260)), ("3", "Button", (-480, 230, -445, 260))]
    assert "'2'" in screen.reflex(goal="'2' tuşuna tıkla", at=[485, 537]) and pointed.small("2 tuşuna bas")
    assert -520 <= screen.clicks()[0][0] <= -485


def test_a_browser_that_says_the_page_at_first_is_asked_once_more(monkeypatch):
    page, button = [("Kısa videolar", "Document", (0, 0, 900, 600))], [("Önceki video", "Button", (10, 10, 130, 42))]
    answers = [page, button]
    monkeypatch.setattr(pointed, "_browser", lambda x, y: True)
    monkeypatch.setattr(pointed, "under", lambda x, y, up=4: answers.pop(0) if len(answers) > 1 else answers[0])
    assert pointed.under_awake(70, 26) == button
    answers = [page]
    began = time.monotonic()
    assert pointed.under_awake(400, 500) == page and time.monotonic() - began < 1  # there really is only the page
    monkeypatch.setattr(pointed, "_browser", lambda x, y: False)
    answers = [page, button]
    assert pointed.under_awake(70, 26) == page  # another app says at once what is there


def test_the_button_of_an_english_app_is_known_by_its_turkish_name(screen, monkeypatch):
    """The user says "Gönder" and the button says Send: the point a little beside it clicked the text field, the pane and an old message."""
    send = ("Send", "Button", (-380, 440, -360, 460))
    screen.things = [send, ("Prompt", "Edit", (-900, 430, -300, 470))]
    screen.reflex(goal='"Gönder" ok simgesine tıkla', at=[900, 630])
    assert screen.clicks() == [(-370, 450)]
    asked = []
    monkeypatch.setattr(named, "beside", lambda want, *a, **k: asked.append((want, k)) or (named.Thing("Send", send[2]) if want == "send" else None))
    screen.things = [("Prompt", "Edit", (-900, 430, -400, 470)), send]
    screen.reflex(goal='"Gönder" ok simgesine tıkla', at=[900, 560])
    assert screen.clicks()[-1] == (-370, 450)
    assert asked == [("Gönder", {"only": True}), ("send", {"alone": True})]  # only when there is one of that name, and only near the point


def test_only_a_button_is_known_by_its_other_name():
    from alice.reflex.target import also_called

    assert also_called("Gönder") == ["send"] and "gonder" in also_called("Send") and also_called("Sign in") and also_called("Gönderilenler") == []
    assert pointed.is_it(("gonder",), [("Send", "Text", (0, 0, 9, 9))]) is None
    assert pointed.is_it(("gonder",), [("Send feedback", "Button", (0, 0, 9, 9))]) is None
