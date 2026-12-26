"""The `draw` tool and ALICE's words beside her pointer (alice/tools/drawtool.py, alice/hud/companion.py)."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from alice.hud import client, ondemand
from alice.hud import companion as comp
from alice.hud.follow import Eyes, Follower
from alice.hud.model import HudModel
from alice.modes.policy import ModePolicy
from alice.tools import drawtool
from alice.tools.base import ToolError

REAL_PICTURE = drawtool.Picture
AREA = {"left": 0, "top": 0, "width": 2000, "height": 1000}


@pytest.fixture
def screen(monkeypatch):
    """What the HUD got, with a button "Kaydet" at 200,100 - 300,140."""
    sent: list[dict] = []
    button = (200.0, 100.0, 300.0, 140.0)

    def control(r):
        from alice.hud.follow import FIT, overlap

        return ("b", "Kaydet", button) if overlap(r, button) >= FIT else None

    f = Follower(sent.append, Eyes(control=control, box=lambda c: button), thread=False)
    her = comp.Companion(sent.append, ensure=lambda cfg: "", thread=False, follower=f)
    her._hooked = True
    monkeypatch.setattr(comp, "ALICE", her)
    monkeypatch.setattr(ondemand, "ensure", lambda cfg=None: "")
    monkeypatch.setattr(client, "send", lambda m: sent.append(m) or True)
    monkeypatch.setattr(client, "drawing", True)
    real = drawtool.Picture
    monkeypatch.setattr(real, "_grab", lambda self, area: None)  # an empty screen; the tests about what is there put theirs
    monkeypatch.setattr(drawtool, "Picture", lambda area=None: real(AREA))
    return SimpleNamespace(sent=sent, her=her, ctx=SimpleNamespace(config=SimpleNamespace(data={"hud": {}}), state={}))


def draw(screen, *marks, **kw):
    return drawtool.Draw().run(screen.ctx, marks=list(marks), **kw)


def test_a_circle_goes_round_the_control_that_was_meant(screen):
    res = draw(screen, {"shape": "circle", "box": [98, 98, 142, 152], "text": "Buraya bas"})
    m, = screen.sent
    assert m["kind"] == "circle" and m["text"] == "Buraya bas" and m["tint"] == "blue" and m["label_near"] is True
    assert m["x"] < 200 and m["x"] + m["w"] > 300 and m["y"] < 100 and m["y"] + m["h"] > 140
    assert 'circle on "Kaydet"' in res.text and not res.is_error


@pytest.mark.parametrize("mark,kind", [
    ({"shape": "box", "box": [500, 500, 600, 700]}, "box"),
    ({"shape": "highlight", "box": [500, 500, 520, 700]}, "highlight"),
    ({"shape": "arrow", "box": [100, 100, 140, 150]}, "guide_arrow"),
    ({"shape": "arrow", "points": [[500, 500], [700, 700]]}, "guide_arrow"),
    ({"shape": "line", "points": [[500, 100], [500, 600]]}, "line"),
    ({"shape": "line", "box": [500, 500, 520, 700]}, "line"),
    ({"shape": "pen", "points": [[500, 100], [450, 200], [520, 300]]}, "pen"),
    ({"shape": "note", "box": [100, 100, 140, 150], "text": "Adımlar\n- bir\n- iki"}, "note"),
    ({"shape": "note", "points": [[300, 300]], "text": "burada"}, "note"),
    ({"shape": "note", "points": [300, 300], "text": "düz bir nokta"}, "note"),
    ({"shape": "number", "box": [100, 100, 140, 150], "text": "3"}, "badge"),
    ({"shape": "point", "box": [100, 100, 140, 150], "text": "x"}, "cursor"),
])
def test_every_shape_reaches_the_hud_as_something_it_draws(screen, mark, kind):
    assert not draw(screen, mark).is_error
    m, = screen.sent
    assert m["kind"] == kind and HudModel().apply(m, 0.0), "the HUD takes it"


def test_an_arrow_ends_at_the_edge_of_its_target(screen):
    draw(screen, {"shape": "arrow", "box": [100, 100, 140, 150], "points": [[500, 125]]})
    m, = screen.sent
    assert (m["x1"], m["y1"]) == (250, 500) and m["x2"] == 250 and 140 <= m["y2"] <= 150


def ground(monkeypatch, back, *things):
    """A screen of one colour with some busy places on it."""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (AREA["width"], AREA["height"]), back)
    d = ImageDraw.Draw(img)
    for l, t, r, b in things:
        for x in range(l, r, 6):
            d.line([(x, t), (x, b)], fill=(0, 0, 0), width=2)
    monkeypatch.setattr(REAL_PICTURE, "_grab", lambda self, a: (
        img.crop((max(0, int(a[0])), max(0, int(a[1])), int(a[2]), int(a[3]))), max(0, int(a[0])), max(0, int(a[1]))))


def test_an_arrow_comes_over_the_empty_side_and_ends_at_the_middle_of_the_thing(screen, monkeypatch):
    for busy, side in (((310, 0, 520, 400), "left"), ((0, 0, 190, 400), "right")):
        ground(monkeypatch, (255, 255, 255), busy, (200, 40, 300, 90), (200, 150, 300, 300))
        screen.sent.clear()
        draw(screen, {"shape": "arrow", "box": [100, 100, 140, 150]})
        m, = screen.sent
        assert m["y2"] == 120 and (m["x1"] < m["x2"] < 200 if side == "left" else 300 < m["x2"] < m["x1"])


def test_where_her_colour_would_not_be_seen_the_mark_is_white(screen, monkeypatch):
    for back, ink in (((60, 130, 240), "white"), ((255, 255, 255), None), ((20, 20, 24), None)):
        ground(monkeypatch, back)
        screen.sent.clear()
        draw(screen, {"shape": "circle", "box": [98, 98, 142, 152]}, {"shape": "box", "box": [500, 500, 600, 700], "color": "blue"})
        assert screen.sent[0].get("ink") == ink and "ink" not in screen.sent[1], "a colour the user asked for stays"


def test_what_is_wrong_is_said_and_the_rest_is_drawn(screen):
    res = draw(screen, {"shape": "circle"}, {"shape": "blob", "box": [1, 1, 9, 9]}, {"shape": "box", "box": [500, 500, 600, 700]})
    assert len(screen.sent) == 1 and not res.is_error
    assert "mark 1 not drawn: circle needs box" in res.text and "mark 2 not drawn: unknown shape" in res.text
    assert draw(screen, {"shape": "box", "box": [600, 500, 500, 700]}).is_error
    with pytest.raises(ToolError):
        draw(screen)


def test_clear_takes_all_of_it_off(screen):
    draw(screen, {"shape": "box", "box": [500, 500, 600, 700]})
    assert screen.her.drawn
    screen.sent.clear()
    assert "off the screen" in drawtool.Draw().run(screen.ctx, clear=True).text
    assert {"kind": "clear", "prefix": "guide:"} in screen.sent and not screen.her.drawn


def test_a_desktop_without_a_hud_says_so(screen, monkeypatch):
    monkeypatch.setattr(ondemand, "ensure", lambda cfg=None: "can't open here")
    res = draw(screen, {"shape": "box", "box": [500, 500, 600, 700]})
    assert res.is_error and res.text == "can't open here"


def test_a_monitor_left_of_the_main_one():
    p = drawtool.Picture({"left": -1280, "top": 40, "width": 1280, "height": 1000})
    assert p.point([500, 500]) == (-640.0, 540.0)


@pytest.mark.parametrize("mode", ["drive", "guide", "dry_run", "background"])
def test_every_mode_may_draw(mode):
    ModePolicy(mode).check_tool("draw", drawtool.Draw.risk)


# ------------------------------------------------------------------ her words
CFG = SimpleNamespace(data={"hud": {}})


def says(sent):
    return [m for m in sent if m["kind"] == "say"]


def test_an_answer_that_grows_is_one_answer(screen):
    screen.her.clock = lambda: 100.0
    for text in ("Merhaba", "Merhaba, **buradayım**"):
        screen.her.say(CFG, text)
    screen.her.say(CFG, "Merhaba, buradayım.", final=True)
    screen.her.heard(CFG)
    screen.her.say(CFG, "Başka", final=True)
    got = [m for m in says(screen.sent) if m["state"] == "say"]
    assert [m["turn"] for m in got] == [1, 1, 1, 3] and got[1]["text"] == "Merhaba, buradayım"
    assert 2.0 <= got[2]["ttl"] < 5 < got[0]["ttl"]
    assert all(HudModel().apply(m, 0.0) for m in got)


def test_what_she_says_over_the_steps_goes_on_in_one_bubble(screen):
    now = [100.0]
    screen.her.clock = lambda: now[0]
    screen.her.say(CFG, "Aşağı ve sağa", final=True)
    first = says(screen.sent)[-1]
    now[0] += 1
    screen.her.step(CFG)  # a step without a word: what stands there is still being read
    assert says(screen.sent)[-1]["text"] == "Aşağı ve sağa" and says(screen.sent)[-1]["ttl"] == pytest.approx(first["ttl"] - 1)
    screen.her.say(CFG, "yaparak devam", final=False)
    screen.her.say(CFG, "yaparak devam ediyorum.", final=True)
    got = says(screen.sent)[-1]
    assert got["text"] == "Aşağı ve sağa yaparak devam ediyorum." and got["turn"] == first["turn"] and got["ttl"] > first["ttl"] - 1
    screen.her.say(CFG, "Bu söz geri alınıyor")
    screen.her.step(CFG)  # taken back: only that piece goes
    assert says(screen.sent)[-1]["text"] == got["text"]
    screen.her.say(CFG, "uzun " * 40, final=True)
    assert says(screen.sent)[-1]["turn"] == first["turn"] + 1, "too much for one bubble: a new one"
    now[0] += 60
    screen.her.say(CFG, "Oldu.", final=True)
    assert says(screen.sent)[-1]["text"] == "Oldu.", "read long ago"
    screen.her.wipe()
    screen.her.step(CFG)
    assert says(screen.sent)[-1]["text"] == "Oldu." and screen.sent[-1]["kind"] == "clear"


def test_a_very_long_answer_fits_in_one_message(screen):
    import json

    from alice.hud.model import MAX_BYTES, parse

    screen.her.say(CFG, "çok uzun bir cevap " * 600, final=True)
    raw = json.dumps(says(screen.sent)[0], ensure_ascii=False).encode()
    assert len(raw) < MAX_BYTES and parse(raw) is not None and says(screen.sent)[0]["ttl"] <= 90


def test_turned_off_nothing_is_written(screen):
    off = SimpleNamespace(data={"hud": {"pointer_text": False}})
    screen.her.say(off, "Merhaba", final=True)
    screen.her.heard(off)
    assert not says(screen.sent)


def test_quiet_takes_her_words_off_and_leaves_the_drawings(screen):
    draw(screen, {"shape": "box", "box": [500, 500, 600, 700]})
    screen.her.say(CFG, "Şurada")
    screen.her.quiet()
    assert screen.sent[-1] == {"kind": "clear", "id": "say"} and screen.her.drawn


def test_speaking_never_waits_for_the_hud():
    sent, gate = [], threading.Event()
    her = comp.Companion(sent.append, ensure=lambda cfg: gate.wait(5) and "", follower=Follower(sent.append, Eyes()))
    her._hooked = True
    t0 = time.monotonic()
    for i in range(50):
        her.say(CFG, "kelime " * (i + 1))
    assert time.monotonic() - t0 < 0.2 and not sent
    gate.set()
    end = time.monotonic() + 3
    while not sent and time.monotonic() < end:
        time.sleep(0.01)
    time.sleep(0.1)
    assert len(sent) <= 2 and sent[-1]["text"].count("kelime") == 50, "only the newest words"


def test_words_taken_back_before_the_hud_opened_are_not_shown():
    sent, gate = [], threading.Event()
    her = comp.Companion(sent.append, ensure=lambda cfg: gate.wait(5) and "", follower=Follower(sent.append, Eyes()))
    her._hooked = True
    her.say(CFG, "Merhaba")
    time.sleep(0.05)
    her.quiet()
    gate.set()
    time.sleep(0.15)
    assert not says(sent)


def test_a_hud_that_can_not_open_is_not_tried_at_every_word():
    tried, now = [], [0.0]
    her = comp.Companion(lambda m: None, ensure=lambda cfg: tried.append(1) or "no", clock=lambda: now[0], thread=False)
    her._hooked = True
    for _ in range(5):
        her.say(CFG, "Merhaba")
    assert len(tried) == 1
    now[0] = 60.0
    her.say(CFG, "Merhaba")
    assert len(tried) == 2


@pytest.mark.parametrize("words", ["sil", "Sil", "SİL", "temizle", "çizimleri sil", "hepsini sil", "tamam sil artık", "ekranı temizle",
                                   "okları kaldır", "çizdiklerini siler misin", "Alice, bunları kaldır lütfen", "clear", "clear the marks",
                                   "erase it", "remove all the drawings please", "clear the screen"])
def test_words_that_wipe(words):
    assert comp.wipe_words(words)


@pytest.mark.parametrize("words", ["", "bu dosyayı sil", "son satırı sil", "sildin mi", "remove the second row", "clear my inbox",
                                   "maili sil", "delete the file", "silgi aç", "temizlik listesini aç"])
def test_words_that_are_about_something_else(words):
    assert not comp.wipe_words(words)


# ------------------------------------------------------------------ a HUD that is there for the pointer only
def test_the_pointer_is_shown_and_no_click_waits_for_it(monkeypatch):
    from alice.hud import views

    sent = []
    monkeypatch.setattr(client, "send", lambda m: sent.append(m) or True)
    monkeypatch.setattr(client, "active", False)
    monkeypatch.setattr(client, "drawing", True)
    t0 = time.monotonic()
    with views.Aim(100, 100, "click") as aim:
        aim.settle(5.0)
    assert time.monotonic() - t0 < 0.5 and [m["kind"] for m in sent] == ["cursor", "cursor"]
    assert views.notification(SimpleNamespace(kind="x", topic="", title="t", body="b", severity="info")) is False


def test_words_wait_for_a_hud_that_is_still_opening():
    sent, tried = [], []
    her = comp.Companion(sent.append, ensure=lambda cfg: tried.append(1) or (ondemand.SLOW if len(tried) < 3 else ""),
                         follower=Follower(sent.append, Eyes()))
    her._hooked = True
    her.say(CFG, "Merhaba", final=True)
    end = time.monotonic() + 3
    while not sent and time.monotonic() < end:
        time.sleep(0.01)
    assert len(tried) == 3 and says(sent)[0]["text"] == "Merhaba"


def test_a_mark_has_its_label_beside_it_and_not_at_the_top_too(screen):
    from alice.hud import style

    draw(screen, {"shape": "circle", "box": [98, 98, 142, 152], "text": "Buraya bas"})
    m = HudModel()
    m.apply(screen.sent[0], 0.0)
    assert m.items and style.entries(m.items) == []


def test_her_pointer_leaves_the_words_on_a_button_free(screen):
    draw(screen, {"shape": "point", "box": [98, 98, 142, 152]})
    assert (screen.sent[0]["x"], screen.sent[0]["y"]) == (260, 129)


def test_the_main_models_answer_is_beside_the_pointer_and_the_live_ones_only_once(screen):
    screen.her.heard(CFG)
    screen.her.say(CFG, "Kaydettim.", final=True)
    screen.her.answered(CFG, "**Kaydettim.**")
    assert [m["text"] for m in says(screen.sent)] == ["", "Kaydettim."]
    screen.her.answered(CFG, "Dosyayı buldum ve düzelttim. " + "Ayrıntılar burada uzun uzun duruyor. " * 20, "aqua")
    last = says(screen.sent)[-1]
    assert last["text"].startswith("Dosyayı buldum") and last["text"].endswith("duruyor.") and len(last["text"]) <= comp.SUM
    assert last["tint"] == "aqua" and last["turn"] == 3


def test_what_comes_after_the_end_of_an_answer_does_not_take_its_place(screen, monkeypatch):
    """The words are complete at generationComplete; the sound's own end, and a last piece, come later."""
    from alice.voice import one_model
    from alice.voice.one_model_bar import BarSession

    monkeypatch.setattr(one_model, "ALICE", screen.her)
    s = BarSession(CFG, SimpleNamespace(ctx=screen.ctx, tools={}, messages=[]), open_mic=True)
    s.on_step, s.TAIL = (lambda step: None), 0.01
    s._saw({"serverContent": {"outputTranscription": {"text": "Merhaba, hoş geldin"}}})
    s._saw({"serverContent": {"generationComplete": True}})
    time.sleep(0.1)
    s._saw({"serverContent": {"outputTranscription": {"text": "."}}})
    s._saw({"serverContent": {"turnComplete": True}})
    assert [m["text"] for m in says(screen.sent)] == ["Merhaba, hoş geldin"] * 2
