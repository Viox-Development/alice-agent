"""What makes ALICE's hands steady: a key stays down while something else is done and always comes up again, she waits for a
thing and not for seconds, she doesn't click what has changed since she looked, the text is in the field, and the log says
what kind of failure it was. scripts/steady_check.py does it on a real desktop."""

from __future__ import annotations

import base64
import io
import json
import threading
import time
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from alice.modes import drive
from alice.reflex.close_up import Region
from alice.safety import killswitch
from alice.safety.killswitch import global_kill_switch, held_tracker
from alice.tools import computer, hands, held, pointed, stale, typed, until, why
from alice.tools.base import ToolError, ToolResult
from tests.test_hands import desk  # noqa: F401

SCREEN = Region(0, 0, 1000, 600)


@pytest.fixture
def keyed(desk, monkeypatch):  # noqa: F811
    """`desk`, with keys that go down and up in the same list as the mouse."""
    calls = desk.pg.calls

    def key(name, k):
        calls.append((name, k))
        desk.pg.on_call(name)

    desk.pg.keyDown = lambda k: key("key down", k)
    desk.pg.keyUp = lambda k: key("key up", k)
    monkeypatch.setattr(computer, "SCANCODES", False)
    monkeypatch.setattr(killswitch, "_pyautogui", lambda: desk.pg)
    monkeypatch.setattr(held, "TAKES", 0.0)
    monkeypatch.setattr(hands, "_key", lambda ctx, k, s: key("press", k))
    drive.monitor.reset()
    yield desk
    drive.monitor.reset()


def shape(calls):
    """Without the many moves of a way."""
    out = []
    for c in calls:
        if c[0] not in ("move", "drag") or not out or out[-1][0] != c[0]:
            out.append(c if c[0] not in ("move", "drag") else (c[0],))
    return out


# ------------------------------------------------------------------ 1. something stays down
def test_shift_is_down_for_the_whole_line_and_up_after_it(keyed):
    keyed.do({"do": "drag", "points": [[100, 100], [100, 900]], "hold": "shift", "seconds": 0.05})
    assert shape(keyed.pg.calls) == [("key down", "shift"), ("move",), ("down", "left"), ("drag",), ("up", "left"), ("key up", "shift")]
    assert not held_tracker.held_keys


def test_steps_that_hold_the_same_do_not_let_it_go_between(keyed):
    text = keyed.do({"do": "click", "points": [[100, 100], [200, 100]], "hold": "ctrl"}, {"do": "click", "points": [[300, 100]], "hold": "ctrl"},
                    {"do": "click", "points": [[400, 100]]})
    names = [c[0] for c in keyed.pg.calls]
    assert names == ["key down", "click", "click", "click", "key up", "click"] and "holding ctrl" in text


def test_a_movement_key_while_the_mouse_looks_round_and_a_button_while_keys_are_pressed(keyed):
    keyed.do({"do": "move", "points": [[500, 100], [500, 900]], "hold": "w", "seconds": 0.05},
             {"do": "key", "keys": "e", "hold": "w right_button"}, {"do": "wait", "seconds": 0.05, "hold": "right_button"})
    assert shape(keyed.pg.calls) == [("key down", "w"), ("move",), ("down", "right"), ("press", "e"), ("key up", "w"), ("up", "right")]


def test_a_held_button_goes_down_where_the_way_begins(keyed):
    keyed.do({"do": "move", "points": [[500, 100], [500, 900]], "hold": "right_button", "seconds": 0.05})
    assert keyed.pg.calls[:2] == [("move", -900, 250), ("down", "right")] and keyed.pg.calls[-1] == ("up", "right")


@pytest.mark.parametrize("step, says", [
    ({"do": "type", "text": "a", "hold": "ctrl"}, "without hold"), ({"do": "click", "points": [[1, 1]], "hold": "left_button"}, "down already"),
    ({"do": "wait", "hold": "esc"}, "Esc can't"), ({"do": "key", "keys": "w", "hold": "w"}, "can't be pressed as well"),
    ({"do": "wait", "hold": "a b c d e"}, "at most 4"), ({"do": "wait", "until": "soon"}, "until is one of"),
    ({"do": "wait", "until": "there"}, "needs text")])
def test_what_makes_no_sense_is_refused_before_anything_goes_down(keyed, step, says):
    with pytest.raises(ToolError, match=says):
        keyed.do({"do": "click", "points": [[500, 500]]}, step)
    assert keyed.pg.calls == []


def test_the_combination_that_quits_waits_for_a_yes_also_when_alt_is_held(keyed, monkeypatch):
    from alice.safety import gate

    asked = []
    monkeypatch.setattr(gate, "confirm", lambda verdict, ask: asked.append(verdict.action.keys) or SimpleNamespace(confirmed=False))
    monkeypatch.setattr(gate, "stopped_text", lambda v, a: "safety gate: no")
    with pytest.raises(ToolError, match="safety gate"):
        keyed.do({"do": "key", "keys": "f4", "hold": "alt"})
    assert asked == ["alt+f4"] and ("press", "f4") not in keyed.pg.calls and keyed.pg.calls[-1] == ("key up", "alt")


def _stop(d):
    d.agent.cancel.set()


def _esc(_d):
    global_kill_switch.trigger_abort()


def _hand(_d):
    drive.monitor.mouse(0, 0, sure=True)
    drive.monitor.mouse(500, 500, sure=True)


def _break(_d):
    raise RuntimeError("the desktop went away")


@pytest.mark.parametrize("ends", [_stop, _esc, _hand, _break])
def test_whatever_ends_it_everything_comes_up_at_once(keyed, ends):
    keyed.ctx.config.data["drive"] = {**keyed.ctx.config.data.get("drive", {}), "on_takeover": "stop"}
    n = [0]

    def on_call(name):
        if name in ("move", "drag"):
            n[0] += 1
            if n[0] == 5:
                ends(keyed)

    keyed.pg.on_call = on_call
    began = time.monotonic()
    with pytest.raises(Exception):  # noqa: B017 - each ends in its own way
        keyed.do({"do": "move", "points": [[500, 100], [500, 900]], "hold": "w right_button", "seconds": 20}, {"do": "click", "points": [[1, 1]]})
    names = [c for c in keyed.pg.calls if c[0] in ("key up", "up", "click")]
    assert sorted(names) == [("key up", "w"), ("up", "right")] and time.monotonic() - began < 2  # each once, and no click after it
    assert not held_tracker.held_keys and not held_tracker.held_mouse_buttons


def test_the_users_hand_is_noticed_while_she_only_waits_with_a_key_down(keyed):
    keyed.ctx.config.data["drive"] = {**keyed.ctx.config.data.get("drive", {}), "on_takeover": "stop"}
    threading.Timer(0.15, lambda: drive.monitor.click(at=(1, 1), sure=True)).start()
    began = time.monotonic()
    with pytest.raises(drive.UserTakeover):
        keyed.do({"do": "wait", "seconds": 10, "hold": "w"})
    assert time.monotonic() - began < 2 and keyed.pg.calls[-1] == ("key up", "w")


def test_a_button_comes_up_also_when_the_pointer_is_in_the_corner_that_stops_everything():
    ups = []

    class Pg:
        FAILSAFE = True

        def mouseDown(self, button="left", _pause=True):
            pass

        def mouseUp(self, button="left", _pause=True):
            assert not self.FAILSAFE
            ups.append(button)

    grip = held.Grip(pg := Pg())
    grip.change(["left_button"])
    grip.let_go()
    assert ups == ["left"] and pg.FAILSAFE


# ------------------------------------------------------------------ 2. until it is there
def pictures(*rows):
    """A screen that shows these one after another, the last one for good."""
    left = list(rows)
    return lambda: left.pop(0) if len(left) > 1 else left[0]


def page(*boxes, size=(1000, 600)):
    img = Image.new("L", size, 255)
    d = ImageDraw.Draw(img)
    for b in boxes:
        d.rectangle(b, fill=40)
    return img


def test_it_goes_on_the_moment_the_thing_is_there_and_gives_up_at_the_limit():
    looks = [False, False, True]
    slept = []
    got = until.wait("there", "Kaydet", SCREEN, pictures(page()), None, 5, slept.append, lambda: looks.pop(0))
    assert got is True
    began = time.monotonic()
    assert until.wait("there", "Kaydet", SCREEN, pictures(page()), None, 0.2, time.sleep, lambda: False) is False
    assert time.monotonic() - began < 0.6


def test_one_that_is_there_already_costs_no_wait():
    assert until.wait("there", "x", SCREEN, lambda: pytest.fail("no picture is needed"), None, 5, lambda s: pytest.fail("waited"), lambda: True)


def test_gone_waits_for_a_thing_that_has_not_come_yet():
    looks = [False, True, True, False]
    got = until.wait("gone", "Loading", SCREEN, pictures(page()), None, 5, lambda s: None, lambda: looks.pop(0))
    assert got is True and not looks


def test_what_cannot_be_told_is_not_said_to_be_so():
    assert until.wait("there", "x", SCREEN, pictures(page()), None, 9, lambda s: time.sleep(0.01), lambda: None) is None


def test_still_is_not_the_quiet_before_the_page_begins_to_load():
    clock = [0.0]
    before = page()
    rows = [before] * 6 + [page((100, 100, 300, 300))] * 2 + [page((100, 100, 300, 300), (400, 100, 700, 500))]
    looked = []
    shots = pictures(*rows)
    got = until.rest_until(lambda: looked.append(1) or shots(), before, 99, lambda s: clock.__setitem__(0, clock[0] + s), by=lambda: clock[0])
    assert got
    assert 1.2 <= clock[0] < 2 and len(looked) > 9


def test_still_comes_though_a_video_plays():
    clock, n = [0.0], [0]

    def shot():
        n[0] += 1
        return page((300 + 20 * (n[0] % 5), 200, 340 + 20 * (n[0] % 5), 300))

    assert until.rest_until(shot, None, 6, lambda s: clock.__setitem__(0, clock[0] + s), by=lambda: clock[0]) is True


def test_what_did_not_come_ends_the_call_and_what_came_is_acted_on(keyed, monkeypatch):
    monkeypatch.setattr(until, "wait", lambda *a: False)
    with pytest.raises(why.Failed, match="1 of 3 steps") as e:
        keyed.do({"do": "click", "points": [[500, 500]]}, {"do": "wait", "until": "there", "text": "Save as"}, {"do": "click", "points": [[1, 1]]})
    assert e.value.why == why.TOO_EARLY and '"Save as" did not come' in str(e.value)
    assert sum(c[0] == "click" for c in keyed.pg.calls) == 1
    monkeypatch.setattr(until, "wait", lambda *a: True)
    assert "waited" in keyed.do({"do": "wait", "until": "still"}, {"do": "click", "points": [[1, 1]]})


# ------------------------------------------------------------------ 3. what she looked at is what she clicks
def button(d, x, y, text, fill=225):
    d.rectangle((x - 60, y - 18, x + 60, y + 18), fill=fill, outline=90)
    d.text((x - 24, y - 6), text, fill=max(0, fill - 200))


def app(*buttons, fill=225, size=(1000, 600)):
    img = Image.new("L", size, 248)
    d = ImageDraw.Draw(img)
    for x, y, text in buttons:
        button(d, x, y, text, fill)
    return img


def jpeg(img, k=1.0):
    buf = io.BytesIO()
    img.convert("RGB").resize((round(img.width * k), round(img.height * k))).save(buf, "JPEG", quality=70)
    return base64.b64encode(buf.getvalue()).decode()


@pytest.fixture
def look(monkeypatch, tmp_path):
    """A screen, and what the model was shown of it."""
    from alice.reflex import close_up

    now = SimpleNamespace(img=app((300, 300, "Save"), (600, 300, "Send")), each=None)

    def capture(r):
        img = now.each() if now.each else now.img
        return img.convert("RGB").crop((r.left, r.top, r.left + r.width, r.top + r.height))

    monkeypatch.setattr(close_up, "capture", capture)
    monkeypatch.setattr(stale, "APART", 0.0)
    monkeypatch.setattr(stale, "window_under", lambda x, y: 0)
    seen = stale.Seen()
    seen.picture(jpeg(now.img, 0.6))
    seen.ask()
    now.seen, now.ctx = seen, SimpleNamespace(state={"seen_screen": seen})
    now.check = lambda: stale.Check(now.ctx, SCREEN)
    return now


def test_an_unchanged_place_is_clicked_also_when_the_model_saw_it_smaller_and_as_a_jpeg(look):
    assert look.check().landing(300, 300) == "" and look.check().landing(800, 500) == ""


def test_another_thing_in_that_place_stops_it(look):
    look.img = app((300, 230, "Save"), (600, 230, "Send"), (300, 300, "Delete all"))
    assert look.check().landing(600, 300) == stale.LOOKS
    look.seen.refused = None
    assert look.check().landing(300, 300) == stale.LOOKS  # a button of the same size, with another word on it


def test_the_pointer_on_a_button_a_caret_and_paint_are_no_other_thing(look, monkeypatch):
    look.img = app((300, 300, "Save"), (600, 300, "Send"), fill=195)
    monkeypatch.setattr(computer, "mouse_position", lambda: (320, 310))
    assert look.check().landing(300, 300) == ""
    look.img = app((300, 300, "Save"), (600, 300, "Send"))
    ImageDraw.Draw(look.img).line((640, 288, 640, 312), fill=0, width=2)
    assert look.check().landing(600, 300) == ""
    look.img = Image.new("L", (1000, 600), 90)  # an empty area that got another colour
    assert look.check().landing(800, 500) == ""


def test_what_moves_by_itself_does_not_stop_it(look):
    import random

    rnd = random.Random(1)

    def video():
        img = app((300, 300, "Save"))
        for _ in range(60):
            x, y = rnd.randrange(540, 660), rnd.randrange(240, 360)
            ImageDraw.Draw(img).rectangle((x, y, x + 14, y + 14), fill=rnd.randrange(255))
        return img

    look.each = video
    assert look.check().landing(600, 300) == ""


def test_what_she_did_there_herself_is_no_surprise(look):
    check = look.check()
    check.did([(560, 280), (640, 330)])
    look.img = app((300, 300, "Save"), (600, 270, "Other"))
    assert check.landing(600, 300) == ""
    assert look.check().landing(600, 300) == ""  # nor in the next call that was made from the same picture


def test_what_she_did_in_the_same_moment_as_the_picture_is_her_own_too(look, monkeypatch):
    """Windows' clock goes in steps of 16 ms."""
    monkeypatch.setattr(stale.time, "monotonic", lambda: look.seen.base()[0])
    look.check().did([(560, 280), (640, 330)])
    look.img = app((300, 300, "Save"), (600, 270, "Other"))
    assert look.check().landing(600, 300) == ""


def test_the_picture_it_was_chosen_from_counts_and_not_the_newest(look):
    look.img = app((300, 230, "Save"), (300, 300, "Delete all"))
    asked, begun = look.seen.asked_at, time.monotonic()
    while time.monotonic() <= max(asked, begun):  # Windows' clock goes in steps of 16 ms: the same one would count as before
        time.sleep(0.001)
    look.seen.picture(jpeg(look.img, 0.6))  # it went out while the answer was being made
    assert look.check().landing(300, 300) == stale.LOOKS
    look.seen.refused = None
    look.seen.ask()  # the model has been asked again, with this picture
    assert look.check().landing(300, 300) == ""


def test_the_same_place_is_refused_once_and_then_meant(look):
    look.img = app((300, 230, "Save"), (300, 300, "Delete all"))
    assert look.check().landing(300, 300) == stale.LOOKS and look.check().landing(302, 299) == ""


def test_after_another_tool_of_hers_the_old_picture_says_nothing(look):
    look.img = app((300, 300, "Delete all"))
    look.seen.acted()
    assert look.check().landing(300, 300) == ""


def test_another_window_there_is_told_whatever_it_looks_like(look, monkeypatch):
    windows = [7, 9]
    monkeypatch.setattr(stale, "window_under", lambda x, y: windows.pop(0))
    check = look.check()
    check.expect([(300, 300)])
    assert check.landing(300, 300) == stale.WINDOW


def test_keys_do_not_go_to_a_window_that_came_to_the_front_by_itself(look, monkeypatch):
    front = [5]
    monkeypatch.setattr(stale, "front_window", lambda: front[0])
    look.seen.ask()
    assert look.check().keyboard() == ""
    front[0] = 6
    check = look.check()
    check.did([])
    assert check.keyboard() == ""  # she has opened it
    assert look.check().keyboard() == stale.WINDOW and look.check().keyboard() == ""


def test_the_rest_of_the_call_is_not_sent_and_the_model_hears_why(keyed, monkeypatch):
    lands = ["", stale.LOOKS]
    monkeypatch.setattr(stale.Check, "landing", lambda self, x, y, pixels=True, click=False: lands.pop(0))
    with pytest.raises(why.Failed, match=r"where step 2 would land(.|\n)*1 of 3 steps") as e:
        keyed.do(*({"do": "click", "points": [[200 * n, 500]]} for n in (1, 2, 3)))
    assert e.value.why == why.CHANGED and sum(c[0] == "click" for c in keyed.pg.calls) == 1


def test_a_melody_is_not_held_up(keyed, monkeypatch):
    looked = []
    monkeypatch.setattr(stale.Check, "landing", lambda self, x, y, pixels=True, click=False: looked.append(x) or "")
    keyed.do({"do": "click", "points": [[500, 100], [500, 200], [500, 300]], "every": 0.01})
    assert len(looked) == 1


def test_a_bare_point_is_held_against_the_picture_and_a_name_that_is_found_is_not(keyed, monkeypatch):
    monkeypatch.setattr(stale.Check, "landing", lambda self, x, y, pixels=True, click=False: stale.LOOKS)
    with pytest.raises(why.Failed, match="NOT RUN"):
        pointed.run(keyed.ctx, "siyah renk", at=[500, 500])
    assert not any(c[0] == "click" for c in keyed.pg.calls)
    monkeypatch.setattr(pointed, "settle_on", lambda goal, x, y, *a: (x, y, "'Kaydet' (Button)", True))
    assert pointed.run(keyed.ctx, '"Kaydet" düğmesine tıkla', at=[500, 500]).text.startswith("done: click")


# ------------------------------------------------------------------ 4. the text is in the field
def field(**kw):
    return typed.Focus(**{"name": "Ara", "kind": typed.EDIT, "writable": True, "rect": (0, 0, 300, 40), **kw})


@pytest.mark.parametrize("text, before, after, says", [
    ("merhaba", "", "merhaba", typed.IN), ("merhaba", "selam ", "selam merhaba", typed.IN), ("merhaba", "x", "x", typed.NOT_IN),
    ("merhaba", "", "mrhb", typed.OTHER), ("merhaba", "", None, ""), ("5321234567", "", "(532) 123 45 67", typed.IN),
    ('"evet" -- tamam...', "", "“Evet” — tamam…", typed.IN), ("aa", "aaaa", "aaaa", ""), ("satır\niki", "", "satır\r\niki", typed.IN)])
def test_is_it_there(text, before, after, says):
    assert typed.judge(text, before, after) == says


def test_a_button_with_the_keyboard_takes_no_text_and_a_field_that_is_late_is_waited_for():
    b = typed.Focus(kind=50000)
    looks = [b, b, field()]
    f, wrong = typed.ready(None, lambda: looks.pop(0), lambda at: None, lambda s: None)
    assert f.field and not wrong
    assert "button" in typed.ready(None, lambda: b, lambda at: None, time.sleep)[1]


def test_the_field_that_was_clicked_is_the_one_that_gets_the_text():
    other = field(rect=(0, 100, 300, 140))
    assert "another field" in typed.ready((10, 120), field, lambda at: other, time.sleep)[1]
    assert not typed.ready((10, 20), field, lambda at: pytest.fail("no need to ask"), time.sleep)[1]
    assert not typed.ready((10, 120), field, lambda at: typed.Focus(kind=50033), time.sleep)[1]  # a label beside it


def test_where_nobody_says_what_has_the_keyboard_nothing_is_refused(keyed):
    assert typed.ready((1, 1), lambda: None, lambda at: None, time.sleep) == (None, "")
    assert "done" in keyed.do({"do": "type", "text": "x"}) and keyed.typed == ["x"]


def test_a_password_is_neither_read_nor_logged(keyed, monkeypatch, tmp_path):
    from alice.agent import Agent

    secret = field(password=True, el=object())
    monkeypatch.setattr(typed, "focus", lambda: secret)
    monkeypatch.setattr(typed, "_pattern", lambda *a: pytest.fail("a password field was read"))
    keyed.do({"do": "type", "text": "not-a-real-one"})
    assert keyed.ctx.state[why.SECRET]
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    log = lambda name, args, res: Agent._log_tool_call(SimpleNamespace(ctx=keyed.ctx), name, args, res, 0.1)  # noqa: E731
    log("reflex", {"goal": 'type "not-a-real-one"', "text": "not-a-real-one", "at": [1, 2]}, ToolResult("done: type 14 characters"))
    log("hands", {"steps": "a click"}, ToolResult("NOT CONFIRMED: it was sent", is_error=False))
    rows = [json.loads(line) for line in (tmp_path / "logs" / "tools.log").read_text(encoding="utf-8").splitlines()]
    assert "not-a-real" not in json.dumps(rows) and "why" not in rows[0]
    assert rows[1]["why"] == why.NOT_CONFIRMED and rows[1]["args"] == {"steps": "a click"}


def test_enter_is_not_pressed_after_a_text_that_is_not_there(keyed, monkeypatch):
    monkeypatch.setattr(typed, "focus", lambda: field(el=object()))
    monkeypatch.setattr(typed, "before_caret", lambda f, n: "old")
    monkeypatch.setattr(typed, "LANDS", 0.03)
    with pytest.raises(why.Failed, match="NOT TYPED") as e:
        keyed.do({"do": "type", "text": "merhaba"}, {"do": "key", "keys": "enter"})
    assert e.value.why == why.NOT_TYPED and not any(c[0] == "press" for c in keyed.pg.calls) and "old" not in str(e.value)


def test_a_text_that_is_there_needs_no_picture(keyed, monkeypatch):
    reads = ["", "merhaba"]
    monkeypatch.setattr(typed, "focus", lambda: field(el=object()))
    monkeypatch.setattr(typed, "before_caret", lambda f, n: reads.pop(0))
    monkeypatch.setattr(computer, "_screen_signature", lambda monitor=1: page())
    monkeypatch.setattr(hands, "what_changed", lambda *a: pytest.fail("the field has said it"))
    assert typed.LANDED in keyed.do({"do": "type", "text": "merhaba"})


SENTENCE = "Yarın saat üçte geliyorum, haber veririm."


@pytest.fixture
def chat(keyed, monkeypatch):
    """A chat box over the whole screen that Windows can read. A click puts the caret in the middle of what stands there."""
    box = SimpleNamespace(text="", caret=0, keyed=keyed)

    def put(t):
        box.text, box.caret = box.text[:box.caret] + t + box.text[box.caret:], box.caret + len(t)
        keyed.typed.append(t)

    def on_call(name):
        if name == "click":
            box.caret = len(box.text) // 2

    def press(ctx, k, s):
        keyed.keys.append((k, s, 0.0))
        if k == "ctrl+a":
            box.text = ""  # what is typed next takes its place
        box.caret = len(box.text)

    before = lambda f, n: box.text[:box.caret][-n:]  # noqa: E731
    keyed.pg.on_call = on_call
    monkeypatch.setattr(hands, "type_out", put)
    monkeypatch.setattr(hands, "_key", press)
    monkeypatch.setattr(typed, "focus", lambda: field(name="Prompt", rect=(-5000, -5000, 5000, 5000), el=object()))
    monkeypatch.setattr(typed, "before_caret", before)
    monkeypatch.setattr(typed, "_pattern", lambda el, number, name: SimpleNamespace(CurrentValue=box.text, CurrentIsReadOnly=False) if number == typed._VALUE else None)
    monkeypatch.setattr(pointed, "under", lambda x, y, up=4: [])
    monkeypatch.setattr(pointed, "picture", lambda monitor: None)
    monkeypatch.setattr(pointed, "what_changed", lambda *a: True)
    monkeypatch.setattr(pointed, "HOVER", 0)
    box.reflex = lambda **kw: pointed.run(keyed.ctx, "mesaj kutusuna yaz", **{"at": [500, 500], "text": SENTENCE, **kw}).text
    return box


def test_the_same_call_twice_does_not_put_the_sentence_into_the_middle_of_itself(chat):
    first = chat.reflex()
    assert typed.LANDED in first and typed.ALREADY not in first
    again = chat.reflex(expect="focused chat input field")
    assert chat.text == SENTENCE and typed.LANDED in again and typed.ALREADY in again and SENTENCE not in again
    assert not why.of(ToolResult(again))  # it is there, so nothing has to be put right


def test_so_it_is_with_hands_and_enter_is_still_pressed(chat):
    steps = {"do": "click", "points": [[500, 500]]}, {"do": "type", "text": SENTENCE}
    chat.keyed.do(*steps)
    assert typed.ALREADY in chat.keyed.do(*steps) and chat.text == SENTENCE
    chat.reflex(keys=["enter"])
    assert chat.text == SENTENCE and [k[0] for k in chat.keyed.keys] == ["enter"]
    chat.keyed.typed.clear()
    chat.reflex(text=SENTENCE + "\n")
    assert chat.keyed.typed == ["\n"]


def test_the_same_text_twice_is_typed_where_it_is_meant(chat):
    chat.reflex()
    assert typed.TWICE in chat.reflex(press_first=["ctrl+end"]) and chat.text == SENTENCE * 2
    chat.text = ""  # sent, or another field of the form
    assert typed.ALREADY not in chat.reflex() and chat.text == SENTENCE
    assert typed.TWICE in chat.reflex(at=None) and chat.text == SENTENCE * 2
    chat.text = ""
    chat.keyed.do({"do": "click", "points": [[500, 500]]}, {"do": "type", "text": "ha"}, {"do": "type", "text": "ha"})
    assert chat.text == "haha"


def test_a_text_that_is_not_the_same_is_put_right(chat):
    chat.text = "yarın saat üçte geliyorum, haber veririm."  # a small letter
    assert typed.ALREADY not in chat.reflex(press_first=["ctrl+a"]) and chat.text == SENTENCE
    chat.text = SENTENCE[:20]
    assert typed.MIDDLE in chat.reflex() and chat.text != SENTENCE  # half of it stood there: it is told what became of it
    told = chat.reflex(press_first=["ctrl+a"])
    assert chat.text == SENTENCE and not any(t in told for t in (typed.MIDDLE, typed.TWICE, typed.ALREADY))


def test_what_stands_there_counts_as_it_is_written():
    def holds(have, text):
        return typed.stands([have], text)

    assert holds("bir iki\n", "bir iki") and holds("bir\xa0iki\ufeff", "bir iki") and holds("a\rb", "a\nb") and holds("süt", "süt\n")
    assert not holds("Bir iki", "bir iki") and not holds("biriki", "bir iki") and not holds("bir iki üç", "bir iki") and not holds("", "\n")
    assert not holds("süt\n", "süt\n")  # a list: the next line may be the same
    assert not typed.stood(field(el=object(), kind=typed.DOCUMENT, writable=False), "bir iki") and not typed.stood(None, "bir iki")


def test_what_a_browser_completes_is_no_other_text(monkeypatch):
    monkeypatch.setattr(typed, "_all_of", lambda f, n: iter(["youtube.com"]))
    assert typed.beside(field(el=object()), "you", [""]) == ""
    assert typed.beside(field(el=object()), "you", ["tube.com"]) == typed.MIDDLE


def test_a_browser_that_tells_of_the_text_a_moment_later_is_waited_for(monkeypatch):
    """The same text stood there before: at the first look it was taken for "can't be told"."""
    reads = ["merhaba", "merhaba", "merhabamerhaba"]
    monkeypatch.setattr(typed, "before_caret", lambda f, n: reads.pop(0))
    assert typed.landed(field(el=object()), "merhaba", "merhaba", lambda s: None) == typed.IN


# ------------------------------------------------------------------ 5. what kind of failure
@pytest.mark.parametrize("error, kind", [
    (drive.UserTakeover("user_takeover: x"), why.USER), (drive.UserResumed("user_resumed: x"), why.USER),
    (drive.UserSpoke("mode_refusal: x"), why.SPOKE), (drive.JobStopped("mode_refusal: x"), why.STOPPED),
    (drive.DriveNotAllowed("drive_not_allowed: x"), why.NOT_ALLOWED), (why.Failed("x", why.TOO_EARLY), why.TOO_EARLY),
    (ToolError("step 3: drag needs two points or more"), why.BAD_CALL), (ToolError("something new"), why.ERROR),
    (ToolError("ALICE's own window is at that point"), why.OWN_WINDOW), (ToolError("'x' runs as administrator, and"), why.NOT_ALLOWED)])
def test_each_failure_has_its_word(error, kind):
    assert why.of_error(error) == kind


def test_a_step_that_worked_has_none_and_one_that_did_nothing_has():
    assert why.of(ToolResult(f"done: click\n{hands.CHANGED} {hands.ASKED_FOR}")) == ""
    assert why.of(ToolResult(f"done: click\n{hands.SEE}")) == why.UNCLEAR
    assert why.of(ToolResult(f"done: click\n{hands.NOT_SEEN}: it was sent")) == why.NOT_CONFIRMED
    assert why.of(ToolResult(pointed.WHICH)) == why.WRONG_TARGET


def test_the_feed_and_the_answer_tell_which_picture_it_was():
    from alice.voice.one_model import Wire

    asked = []
    wire = Wire(SimpleNamespace(send=lambda d: None), lambda m: None, lambda w: None)
    wire.asked = lambda: asked.append(1)
    wire.send('{"realtimeInput": {"activityEnd": {}}}')
    wire.send('{"toolResponse": {"functionResponses": [{"id": "1"}]}}')
    wire.send('{"realtimeInput": {"video": {}}}')
    assert len(asked) == 2




def test_the_ring_round_the_field_that_had_the_keyboard_is_no_other_thing(look):
    def with_field(ring):
        img = app((300, 300, "Save"))
        ImageDraw.Draw(img).rectangle((540, 284, 760, 316), fill=255, outline=20 if ring else 130, width=3 if ring else 1)
        return img

    look.img = with_field(True)
    look.seen.picture(jpeg(look.img, 0.6))
    look.seen.ask()
    look.img = with_field(False)
    assert look.check().landing(640, 300) == "" and look.check().landing(550, 300) == ""


def test_a_click_on_a_toolbar_button_leaves_the_keyboard_in_the_field_and_another_button_takes_it(monkeypatch):
    now = [0.0]  # a clock of its own: on a busy computer a sleep of 0.02 s took longer than the whole 0.15 s
    monkeypatch.setattr(typed, "time", SimpleNamespace(monotonic=lambda: now[0]))

    def pause(seconds):
        now[0] += seconds

    doc, bold = field(rect=(0, 100, 900, 600)), typed.Focus(kind=50000, rect=(10, 10, 40, 40))
    f, wrong = typed.ready((20, 20), lambda: doc, lambda at: bold, pause)
    assert f is doc and not wrong
    looks = [doc, doc, bold]
    got = typed.ready((20, 20), lambda: looks.pop(0) if len(looks) > 1 else looks[0], lambda at: bold, pause)
    assert "button" in got[1]


def test_one_picture_serves_all_places_of_a_moment(look, monkeypatch):
    from alice.reflex import close_up

    n, real = [0], close_up.capture
    monkeypatch.setattr(close_up, "capture", lambda r: n.__setitem__(0, n[0] + 1) or real(r))
    check = look.check()
    check.expect([(300, 300), (600, 300), (800, 500)])
    assert [check.landing(*p) for p in check.windows] == ["", "", ""] and n[0] == 1


# ------------------------------------------------------------------ 6. what a hand can do with a mouse
@pytest.fixture
def raw(keyed, monkeypatch):
    """`keyed` on Windows, where some things go out as events of its own."""
    from alice.tools import mouse

    monkeypatch.setattr(mouse, "WINDOWS", True)
    names = {mouse._XDOWN: "side down", mouse._XUP: "side up", mouse._HWHEEL: "wheel right", mouse._MOVE: "by"}
    monkeypatch.setattr(mouse, "_event", lambda flags, dx=0, dy=0, data=0: keyed.pg.calls.append((names[flags], *((dx, dy) if flags == mouse._MOVE else (data,)))))
    return keyed


def test_press_and_release_are_steps_with_others_between(keyed):
    keyed.do({"do": "press", "keys": "left_button", "points": [[200, 100]]}, {"do": "move", "points": [[400, 100]]}, {"do": "wait", "seconds": 0.02},
             {"do": "key", "keys": "shift"}, {"do": "release", "keys": "left_button", "points": [[600, 100]]}, {"do": "click", "points": [[1, 1]]})
    got = shape(keyed.pg.calls)
    assert got == [("move",), ("down", "left"), ("drag",), ("press", "shift"), ("drag",), ("up", "left"), ("click", -998, 2, 1, "left")]
    assert keyed.pg.calls[1] == ("move", -900, 100)


def test_what_was_pressed_and_never_released_comes_up_at_the_end(keyed):
    keyed.do({"do": "press", "keys": "w shift"}, {"do": "move", "points": [[1, 1]]}, {"do": "release", "keys": "shift"}, {"do": "move", "points": [[9, 9]]})
    assert [c for c in keyed.pg.calls if c[0] != "move"] == [("key down", "w"), ("key down", "shift"), ("key up", "shift"), ("key up", "w")]


@pytest.mark.parametrize("steps, says", [
    ([{"do": "press"}], "press needs keys"), ([{"do": "press", "keys": "w"}, {"do": "press", "keys": "w"}], "step 2: w is down already"),
    ([{"do": "release", "keys": "w"}], "w is not down"), ([{"do": "press", "keys": "left_button"}, {"do": "click", "points": [[1, 1]]}], "down already"),
    ([{"do": "move", "by": 5}], "by is"), ([{"do": "move"}], "needs points"), ([{"do": "click"}], "needs points")])
def test_halves_that_do_not_fit_are_refused_before_anything_is_sent(keyed, steps, says):
    with pytest.raises(ToolError, match=says):
        keyed.do(*steps)
    assert keyed.pg.calls == []


def test_a_thing_is_not_dropped_on_send_without_a_yes(keyed):
    keyed.names[(-900, 300)] = ("Send", "Button")
    with pytest.raises(ToolError, match="safety gate"):
        keyed.do({"do": "press", "keys": "left_button", "points": [[200, 100]]}, {"do": "release", "points": [[600, 100]]})


def test_a_move_by_an_amount_goes_out_as_one_and_comes_to_exactly_that(raw):
    raw.do({"do": "move", "by": [-100, 250], "seconds": 0.1, "hold": "right_button"})
    steps = [c for c in raw.pg.calls if c[0] == "by"]
    assert (sum(c[1] for c in steps), sum(c[2] for c in steps)) == (250, -50) and len(steps) > 3  # of a screen of 1000x500
    assert not any(c[0] == "move" for c in raw.pg.calls) and raw.pg.calls[-1] == ("up", "right")


def test_the_side_buttons_the_wheel_sideways_and_three_clicks(raw):
    raw.do({"do": "click", "points": [[500, 500]], "button": "back"}, {"do": "scroll", "points": [[500, 500]], "amount": 3, "sideways": True},
           {"do": "triple_click", "points": [[500, 500]]}, {"do": "wait", "hold": "forward_button", "seconds": 0.01})
    assert [c for c in raw.pg.calls if c[0] != "move"] == [("side down", 1), ("side up", 1), ("wheel right", 360), ("click", -500, 250, 3, "left"),
                                                           ("side down", 2), ("side up", 2)]


def test_a_click_where_the_pointer_is_does_not_move_it(keyed):
    keyed.pg.at = (-300, 200)
    keyed.names[(-300, 200)] = ("Send", "Button")
    with pytest.raises(ToolError, match="safety gate"):  # what is under it counts as for any other
        keyed.do({"do": "click", "here": True})
    keyed.names.clear()
    keyed.do({"do": "click", "here": True, "times": 2})
    assert keyed.pg.calls == [("down", "left"), ("up", "left")] * 2


def test_ctrl_and_the_wheel(keyed):
    keyed.do({"do": "scroll", "points": [[500, 500]], "amount": -3, "hold": "ctrl"})
    assert keyed.pg.calls == [("key down", "ctrl"), ("move", -500, 250), ("scroll", 3), ("key up", "ctrl")]


def test_a_held_key_repeats_itself_like_on_a_keyboard(monkeypatch):
    sent = []
    monkeypatch.setattr(computer, "SCANCODES", True)
    monkeypatch.setattr(computer, "_scan_codes", lambda names: ([ord(n) for n in names], lambda vk, up: sent.append((chr(vk), up))))
    now, waits = [0.0], []

    def rest(seconds, late=0.0):  # the test's own clock: no real wait, so a slow machine sends the same keys (#1794)
        waits.append(seconds)
        now[0] += seconds + late

    computer.press_keys_game("a+b", 0.7, rest, lambda: now[0])
    assert sent[:2] == [("a", False), ("b", False)] and sent[-2:] == [("b", True), ("a", True)]
    # down after LATE, then one repeat of the last key every AGAIN for the other 0.2 s: 7 of them
    assert len(sent) == 2 + 7 + 2 and set(sent[2:-2]) == {("b", False)}
    assert waits[0] == computer.LATE and sum(waits) == pytest.approx(0.7) and now[0] == pytest.approx(0.7)
    # a machine that wakes 0.08 s late from each wait sends fewer repeats and still lifts the keys when the hold is over
    sent.clear()
    waits.clear()
    now[0] = 0.0
    computer.press_keys_game("a+b", 0.7, lambda s: rest(s, 0.08), lambda: now[0])
    assert sent == [("a", False), ("b", False), ("b", False), ("b", False), ("b", True), ("a", True)]
    assert len(waits) == 3 and now[0] - 0.7 < computer.AGAIN + 0.08
    sent.clear()
    grip = held.Grip(None)
    grip.change(["b"])
    grip.again()
    assert sent == [("b", False)]  # not yet
    grip._since -= 1
    grip.again()
    global_kill_switch.trigger_abort()
    grip.again()
    grip.let_go()
    global_kill_switch.reset()
    assert sent == [("b", False), ("b", False), ("b", True)]


def test_a_key_stays_down_while_she_watches_and_comes_up_before_a_look_without_it(keyed, monkeypatch):
    monkeypatch.setattr(hands, "watch", lambda ctx, screen, s: keyed.pg.calls.append(("watch",)) or ([(0.0, None)], 0))
    monkeypatch.setattr(hands, "sheet", lambda frames: "x")
    keyed.do({"do": "press", "keys": "w"}, {"do": "watch"}, {"do": "release"}, {"do": "watch"}, {"do": "watch", "hold": "e"}, {"do": "watch"})
    assert keyed.pg.calls == [("key down", "w"), ("watch",), ("key up", "w"), ("watch",), ("key down", "e"), ("watch",), ("key up", "e"), ("watch",)]
