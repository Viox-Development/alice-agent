"""Words ALICE writes on the screen come letter by letter (alice/hud/writing.py), in place, quickly, and only if motion is
wanted. PIL draws into memory; no window opens."""

from __future__ import annotations

import ctypes
import queue
import subprocess
from types import SimpleNamespace

import pytest
from PIL import ImageChops

from alice.hud import ink, style, window, writing, x11
from alice.hud.model import READ_SPEED, HudModel

SW, SH = 1920, 1080
LOOK = {"label_size": "normal", "label_near": True, "top": False, "tint": "blue", "ttl": 9}
NOTE = {"kind": "note", "id": "guide:n", "x": 300, "y": 300, "text": "Kaydet\n1. Dosya menüsü\n[x] Klasör\n- Şığ İĞ", **LOOK}
TAG = {"kind": "circle", "id": "guide:c", "x": 300, "y": 300, "w": 120, "h": 40, "text": "Buraya basınca kaydolur", **LOOK}
SAY = {"kind": "say", "id": "say", "turn": 1, "state": "say", "text": "Kaydet düğmesi burada.", "ttl": 20}
GUIDE = {"kind": "label", "id": "guide:label", "text": "Önce Kaydet düğmesine bas", "ttl": 9, "label_size": "normal", "label_bg": "light"}


class Win:
    def __init__(self, still=False):
        self.still, self.images = still, {}

    def style(self, h): pass
    def exclude_from_capture(self, h): return True
    def show(self, h, v): pass
    def topmost(self, h): pass
    def cursor_pos(self): return (600, 500)
    def reduced_motion(self): return self.still
    def update_layered(self, h, img, x, y): self.images.setdefault(h, []).append((img, x, y)); return True


class Screen:
    def __init__(self, monkeypatch, **win):
        n = iter(range(1, 99))
        self.win, self.now, self.mp = Win(**win), 100.0, monkeypatch
        self.hud = window.HudWindow(HudModel(), queue.Queue(), win32=self.win, root=object(), rect=(0, 0, SW, SH), opacity=1.0,
                                    make_slot=lambda root: (SimpleNamespace(destroy=lambda: None), next(n)))

    def run(self, seconds, *msgs):
        for m in msgs:
            self.hud.inbox.put(m)
        end = self.now + seconds
        while self.now < end:
            self.mp.setattr(window.time, "monotonic", lambda: self.now)
            self.hud.tick()
            self.now += 1 / 60

    def of(self, key):
        return self.win.images[self.hud.slots[key].hwnd]


def same(a, b):
    return a.size == b.size and ImageChops.difference(a, b).getbbox(alpha_only=False) is None


# ------------------------------------------------------------------ the hand
def test_a_text_is_written_from_its_first_letter_to_its_last():
    h = writing.Hand()
    h.write("Merhaba dünya", 5.0)
    at = [h.letters(5.0 + i / 60) for i in range(60)]
    assert at[0] == 0 and at == sorted(at) and at[-1] >= len("Merhaba dünya") and not h.busy(6.0)


@pytest.mark.parametrize("n", [3, 40, 120, 400, 1200])
def test_the_hand_is_always_ahead_of_the_eye_and_soon_done(n):
    h = writing.Hand()
    h.write("a" * n, 0.0)
    assert not h.busy(writing.LONGEST)
    assert all(h.letters(t / 60) >= min(n, READ_SPEED * t / 60) for t in range(120))


def test_words_that_come_in_pieces_go_on_where_the_hand_is():
    h = writing.Hand()
    h.write("Tamam, dosyanı", 0.0)
    h.write("Tamam, dosyanı", 0.1)  # nothing new
    half = h.letters(0.1)
    h.write("Tamam, dosyanı açtım", 0.1)
    assert 0 < half < 14 and h.letters(0.1) == half
    done = 3.0
    h.write("Tamam, dosyanı açtım ve", done)
    assert h.letters(done) == len("Tamam, dosyanı açtım"), "what stands there stays"


def test_a_piece_every_moment_is_kept_up_with():
    h, text = writing.Hand(), ""
    for i in range(60):  # 50 letters a second: faster than anybody speaks
        text += "kelim"
        h.write(text, i / 10)
    assert len(text) - h.letters(5.99) < 15


def test_again_and_still():
    h = writing.Hand()
    h.write("aynı söz", 0.0)
    h.write("aynı söz", 9.0, again=True)
    assert h.letters(9.0) == 0
    h.write("yeni", 20.0, still=True)
    assert h.letters(20.0) >= 4 and not h.busy(20.0)


# ------------------------------------------------------------------ the pictures
@pytest.mark.parametrize("bg", ["glass", "light", "dark"])
@pytest.mark.parametrize("size", ["normal", "large"])
@pytest.mark.parametrize("k", [1.0, 1.25, 1.5, 2.0])
def test_every_line_ends_up_as_it_always_looked(bg, size, k):
    m = HudModel()
    m.apply({**NOTE, "label_bg": bg, "label_size": size}, 0.0)
    text, page = ink.page(m.items[0], k)
    assert text == "Kaydet -Dosya menüsü -Klasör -Şığ İĞ" and len(text) == sum(len(r.stops) for r in page.rows) - 1
    assert page.rows[0].top == 0 and page.rows[-1].bottom == page.full.height
    assert all(a.bottom == b.top for a, b in zip(page.rows, page.rows[1:])), "no pixel is left out"
    assert same(page.at(len(text) + writing.AFTER), page.full) and same(page.at(0), page.bare)
    half = page.at(len(text) / 2)
    assert half.size == page.full.size and not same(half, page.full) and not same(half, page.bare)
    first, last = page.rows[0], page.rows[-1]
    top, low = (0, first.top, half.width, first.bottom), (0, last.top, half.width, last.bottom)
    assert same(half.crop(top), page.full.crop(top)) and same(half.crop(low), page.bare.crop(low))


# ------------------------------------------------------------------ on the screen
@pytest.mark.parametrize("msg,key", [(NOTE, "guide:n"), (TAG, "guide:c:tag"), (SAY, window.BUBBLE_KEY)])
def test_nothing_changes_its_size_or_place_while_it_is_written(monkeypatch, msg, key):
    s = Screen(monkeypatch)
    s.run(0.2, {"kind": "cursor", "id": "guide:p", "x": 900, "y": 300, "ttl": 30})
    s.run(0.6)
    s.run(1.6, msg)
    seen = s.of(key)
    assert len({(img.size, x, y) for img, x, y in seen}) == 1
    solid = [img for img, *_ in seen if img.getchannel("A").getextrema()[1] > 250]
    assert sum(not same(a, b) for a, b in zip(solid, solid[1:])) > 5, "letter after letter"
    if msg["kind"] != "say":
        assert same(seen[-1][0], style.render(s.hud.slots[key].sprite, SH))


def test_the_marks_of_a_moved_page_are_not_written_anew(monkeypatch):
    s = Screen(monkeypatch)
    s.run(2.0, NOTE)
    whole = s.of("guide:n")[-1][0]
    s.run(0.5, {"kind": "move", "id": "guide:n", "dx": 0, "dy": -40})
    assert same(s.of("guide:n")[-1][0], whole) and s.hud.slots["guide:n"].hand.letters(s.now) > 20
    count = len(s.of("guide:n"))
    s.run(1.0)
    assert len(s.of("guide:n")) == count, "nothing is painted while nothing moves"


def test_the_island_opens_wide_enough_for_the_sentence_that_is_written_in_it(monkeypatch):
    s = Screen(monkeypatch)
    s.run(0.03, GUIDE)
    assert (s.hud.island.w.x, s.hud.island.h.x) == (s.hud.island.w.target, s.hud.island.h.target)


def test_guides_next_sentence_is_written_from_its_beginning(monkeypatch):
    s = Screen(monkeypatch)
    s.run(0.3, GUIDE)
    assert s.hud.island.hand.busy(s.now)
    s.run(2.0)
    assert not s.hud.island.hand.busy(s.now)
    s.run(0.05, {**GUIDE, "text": "Önce klasörü seç"})
    assert s.hud.island.hand.letters(s.now) < 6
    s.run(2.0)
    count = len(s.of(window.ISLAND_KEY))
    s.run(0.5)
    assert len(s.of(window.ISLAND_KEY)) == count


@pytest.mark.parametrize("prefix", ["guide:"])
def test_clear_takes_a_note_away_while_it_is_being_written(monkeypatch, prefix):
    s = Screen(monkeypatch)
    s.run(0.2, {**NOTE, "text": "uzun " * 80}, TAG)
    s.run(style.FADE_OUT + 0.15, {"kind": "clear", "prefix": prefix})
    assert not s.hud.slots


def test_with_animations_switched_off_every_letter_is_there_at_once(monkeypatch):
    s = Screen(monkeypatch, still=True)
    s.run(0.1, NOTE, SAY, GUIDE)
    slot = s.hud.slots["guide:n"]
    assert same(slot.base[1], slot.page[1].full)
    assert not any(h.busy(s.now) for h in (slot.hand, s.hud.bubble.hand, s.hud.island.hand))


def test_a_new_answer_with_the_same_words_is_written_again(monkeypatch):
    s = Screen(monkeypatch)
    s.run(1.5, SAY)
    s.run(0.05, {**SAY, "turn": 2})
    assert s.hud.bubble.hand.busy(s.now)


# ------------------------------------------------------------------ animations switched off: nothing moves at all
def test_marks_pointer_and_words_are_in_place_from_the_first_frame(monkeypatch):
    s = Screen(monkeypatch, still=True)
    s.run(0.05, {"kind": "cursor", "id": "guide:p", "x": 1500, "y": 900, "action": "click", "ttl": 9}, TAG, SAY,
          {"kind": "box", "id": "guide:b", "x": 900, "y": 200, "w": 200, "h": 60, "ttl": 9, "tint": "blue"},
          {"kind": "guide_arrow", "id": "guide:a", "x1": 200, "y1": 700, "x2": 400, "y2": 600, "ttl": 9, "tint": "blue"})
    assert s.hud.pointer.at(100.0) == (1500, 900)
    for key in ("guide:c", "guide:a", "guide:b"):
        assert same(s.hud.slots[key].base[1], style.render(s.hud.slots[key].sprite, SH)), "whole, and only fading in"
        assert s.hud.slots[key].last[1] == 1.0, "nothing shrinks into place"
    s.run(1.0)
    assert len({(img.size, x, y) for img, x, y in s.of(window.POINTER_KEY)}) == 1
    s.run(0.05, {**SAY, "text": SAY["text"] + " Basınca dosyan masaüstüne gider, sonra kapatabilirsin."})
    assert s.hud.bubble.w.x == s.hud.bubble.w.target and s.hud.bubble.h.x == s.hud.bubble.h.target


def test_the_island_changes_its_size_without_a_spring(monkeypatch):
    s = Screen(monkeypatch, still=True)
    s.run(0.03, GUIDE)
    isl = s.hud.island
    assert (isl.w.x, isl.h.x) == (isl.w.target, isl.h.target)
    s.run(1.0)
    before = isl.w.x, isl.h.x
    s.run(0.03, {**GUIDE, "text": "Önce Kaydet düğmesine bas, sonra açılan pencerede klasörü seç"})
    assert before != (isl.w.x, isl.h.x) == (isl.w.target, isl.h.target)


def test_a_change_of_the_setting_is_seen_without_a_restart(monkeypatch):
    s = Screen(monkeypatch)
    s.run(0.5, GUIDE)
    assert not s.hud.still
    s.win.still = True
    s.run(1.1)
    assert s.hud.still and s.hud.pointer.still and s.hud.island.still and s.hud.bubble.still


def test_with_animations_on_the_pointer_still_glides(monkeypatch):
    s = Screen(monkeypatch)
    s.run(0.05, {"kind": "cursor", "id": "guide:p", "x": 1500, "y": 900, "ttl": 9})
    assert s.hud.pointer.at(s.now) != (1500, 900)
    s.run(0.6)
    assert s.hud.pointer.at(s.now) == (1500, 900)


# ------------------------------------------------------------------ the system's setting
@pytest.mark.parametrize("works,on,want", [(1, 1, False), (1, 0, True), (0, 0, False)])
def test_windows_is_asked_for_its_animation_effects(works, on, want):
    def ask(what, _n, ref, _f):
        assert what == 0x1042
        ref._obj.value = on
        return works

    w = window.Win32.__new__(window.Win32)
    w.ctypes, w.wt, w.user32 = ctypes, SimpleNamespace(BOOL=ctypes.c_long), SimpleNamespace(SystemParametersInfoW=ask)
    assert w.reduced_motion() is want


@pytest.mark.parametrize("out,want", [("false\n", True), ("true\n", False), ("", False), (OSError(), False)])
def test_linux_asks_gnomes_setting(monkeypatch, out, want):
    def run(cmd, **kw):
        if isinstance(out, OSError):
            raise out
        return subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(x11.subprocess, "run", run)
    x = x11.X11.__new__(x11.X11)
    x._no_motion = False
    x.ask_motion()
    assert x.reduced_motion() is want
