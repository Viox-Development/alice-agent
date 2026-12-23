"""Rows that move between the picture and the click (#1755): the button of the row that was meant is pressed, or none."""

from __future__ import annotations

import base64
import io

import pytest
from PIL import Image, ImageDraw, ImageFont

from alice.tools import moved, pointed, stale, why
from tests.test_hands import desk  # noqa: F401
from tests.test_pointed import screen  # noqa: F401

NAMES = ["Mart özeti", "Ders programı", "Uçuş bilgisi", "Kargo takibi", "Doğum günü", "Tamir randevusu", "Kitap listesi", "Bütçe tablosu", "Tatil planı"]
STEP, TOP = 46, 40
FONT = ImageFont.load_default(15)


def rows(names, top=TOP, lit=None, size=(1000, 500)):
    """A list whose rows all have the same button, at (920, middle of the row)."""
    img = Image.new("L", size, 246)
    d = ImageDraw.Draw(img)
    for i in range(9):
        d.text((20, 30 + 50 * i), f"Bölüm {i * i + 3}", fill=70, font=FONT)
    for i, name in enumerate(names):
        y = top + STEP * i
        d.rectangle((180, y, 980, y + STEP), fill=222 if i == lit else 255, outline=225)
        d.text((196, y + 13), name, fill=30, font=FONT)
        d.rectangle((890, y + 8, 950, y + STEP - 8), fill=236, outline=150)
        d.text((910, y + 13), "Aç", fill=20, font=FONT)
    return img


def cards(names, across=3):
    img = Image.new("L", (1000, 500), 246)
    d = ImageDraw.Draw(img)
    for i, name in enumerate(names):
        x, y = 30 + 310 * (i % across), 20 + 160 * (i // across)
        d.rectangle((x, y, x + 290, y + 150), fill=255, outline=205)
        d.text((x + 14, y + 14), name, fill=30, font=FONT)
        d.rectangle((x + 14, y + 100, x + 130, y + 136), fill=236, outline=150)
        d.text((x + 26, y + 109), "Sepete ekle", fill=20, font=FONT)
    return img


def seen(img, k):
    buf = io.BytesIO()
    img.convert("RGB").resize((round(img.width * k), round(img.height * k))).save(buf, "JPEG", quality=70)
    return buf.getvalue()


def shift(was, now, x, y, k=0.667):
    old = Image.open(io.BytesIO(seen(was, k))).convert("L")
    to = moved.shift(old, moved.View(now, old.width / now.width), round(x * k), round(y * k), k)
    return tuple(round(v / k) for v in to) if isinstance(to, tuple) else to


def row(i):
    return 920, TOP + STEP * i + STEP // 2


def beside_a_video(turn, focus=False, lit=None):
    """An empty field, whose only neighbour is a picture that is another one each time."""
    import random

    chance = random.Random(turn)
    img = Image.new("L", (1000, 500), 246)
    d = ImageDraw.Draw(img)
    for _ in range(400):
        x, y = chance.randrange(40, 330), chance.randrange(80, 230)
        d.rectangle((x, y, x + 30, y + 30), fill=chance.randrange(255))
    for i, name in enumerate(("Arttır", "Azalt")):
        d.rectangle((500, 80 + 60 * i, 640, 116 + 60 * i), fill=229 if i == lit else 239, outline=118)
        d.text((548, 89 + 60 * i), name, fill=0, font=FONT)
    if focus:
        d.rounded_rectangle((499, 219, 767, 257), 3, fill=255, outline=16, width=2)
        d.line((504, 230, 504, 246), fill=0)
    else:
        d.rectangle((500, 220, 766, 256), fill=255, outline=118)
    return img


# ------------------------------------------------------------------ what stands beside it
@pytest.mark.parametrize("k", [1, 0.8, 0.667, 0.5])
def test_a_row_is_found_where_it_has_gone(k):
    was = rows(NAMES[:6])
    for now, down in ((rows([NAMES[8], *NAMES[:6]]), STEP), (rows([*NAMES[7:9], *NAMES[:6]]), 2 * STEP), (rows(NAMES[1:6]), -STEP), (rows(NAMES[:6], TOP + 17), 17)):
        across, found = shift(was, now, *row(2), k)
        assert across == 0 and abs(found - down) <= 2


@pytest.mark.parametrize("k", [1, 0.9, 0.8, 0.75, 0.667, 0.5, 0.42])
def test_an_empty_field_beside_a_video_is_not_one_of_many(k):
    """Its edges look like each other, and each part of it like the part next to it. Seen on Windows: the click was not sent."""
    for x, y in ((630, 236), (530, 238), (740, 232), (630, 245), (570, 98), (200, 170)):
        for focus in (False, True):
            assert shift(beside_a_video(1, focus), beside_a_video(2, False, 1), x, y, k) is None, (x, y, focus)


@pytest.mark.parametrize("k", [1, 0.667, 0.42])
def test_a_row_that_stands_where_it_stood_is_let_alone(k):
    was = rows(NAMES[:6])
    for now in (was, rows(NAMES[:6], lit=2), rows([*NAMES[:3], NAMES[8], *NAMES[3:6]]), rows(NAMES[:4])):
        assert shift(was, now, *row(2), k) is None


@pytest.mark.parametrize("k", [1, 0.8, 0.5])
def test_the_end_of_a_list_moves_without_its_last_row(k):
    short = [*NAMES[:5], "lmn"]  # hardly a name: what is left to tell it by is the border under it
    assert shift(rows(short), rows([*short, *NAMES[7:9]]), *row(5), k) in (None, moved.LOST)


def test_a_row_that_is_gone_is_no_other_one():
    was = rows(NAMES[:6])
    assert shift(was, rows([*NAMES[:2], *NAMES[3:6]]), *row(2)) == moved.LOST


def test_something_there_is_only_one_of_may_have_other_things_beside_it():
    was, now = rows(NAMES[:1]), rows(NAMES[4:5])
    assert shift(was, now, *row(0)) is None


def test_a_card_goes_to_the_side_or_down():
    was, x, y = cards(NAMES), 30 + 310 + 70, 20 + 118
    assert shift(was, was, x, y) is None
    assert shift(was, cards(["Yeni ürün", *NAMES[:8]]), x, y) == pytest.approx((310, 0), abs=2)
    assert shift(was, cards(["Yeni ürün", "Bir başka", "Üçüncüsü", *NAMES[:6]]), x, y) == pytest.approx((0, 160), abs=2)


def test_what_changes_all_the_time_and_what_she_did_herself_say_nothing():
    was, now = rows(NAMES[:6]), rows([*NAMES[:2], "14:32:07", *NAMES[3:6]])
    x, y = row(2)
    assert moved.shift(was, moved.View(now), x, y, 1.0) == moved.LOST
    assert moved.shift(was, moved.View(now), x, y, 1.0, busy=lambda box: True) is None
    assert moved.shift(was, moved.View(now), x, y, 1.0, skip=[(180, y - 23, 400, y + 23)]) is None


# ------------------------------------------------------------------ the click
@pytest.fixture
def lst(screen, monkeypatch):  # noqa: F811
    """The list on the desk's monitor (its left edge is at -1000), as the model saw it and as it is now."""
    def show(names, top=TOP):
        screen.now = rows(names, top)
        screen.things = [("Aç", "Button", (-110, top + STEP * i + 8, -50, top + STEP * i + STEP - 8)) for i in range(len(names))]

    show(NAMES[:6])
    look = stale.Seen()
    look.picture(base64.b64encode(seen(screen.now, 0.667)).decode())
    look.ask()
    screen.ctx.state["seen_screen"], screen.show, screen.seen = look, show, look
    monkeypatch.setattr(pointed, "picture", lambda monitor: screen.now)
    monkeypatch.setattr(stale, "APART", 0.0)
    monkeypatch.setattr(stale, "window_under", lambda x, y: 0)
    monkeypatch.setattr("alice.reflex.close_up.capture", lambda r: screen.now.convert("RGB").crop((r.left + 1000, r.top, r.left + 1000 + r.width, r.top + r.height)))
    x, y = row(2)
    screen.open = lambda goal='"Aç" düğmesine tıkla': screen.reflex(goal=goal, at=[y * 2, x])
    return screen


def test_the_button_of_the_row_that_was_meant_is_pressed(lst):
    lst.open()
    lst.show([NAMES[8], *NAMES[:6]])
    lst.open()
    first, second = lst.clicks()
    assert first == (-80, row(2)[1]) and abs(second[1] - row(3)[1]) <= 2


def test_a_thing_without_a_name_is_followed_too(lst):
    lst.show([NAMES[8], *NAMES[:6]])
    lst.things = []
    lst.open("üçüncü satırdaki düğmeye tıkla")
    assert abs(lst.clicks()[0][1] - row(3)[1]) <= 2


def test_when_its_row_is_gone_nothing_is_pressed_and_the_model_looks_again(lst):
    lst.show([*NAMES[:2], *NAMES[3:6]])
    with pytest.raises(why.Failed, match="NOT RUN: the screen has changed"):
        lst.open()
    assert not lst.clicks()
    lst.open()  # it has looked, and means this one
    assert len(lst.clicks()) == 1


def test_a_list_that_never_stands_still_is_not_clicked(lst, monkeypatch):
    n = iter(range(1, 9))

    def picture(monitor):
        lst.show(NAMES[:6], TOP + 9 * next(n))
        return lst.now

    monkeypatch.setattr(pointed, "picture", picture)
    with pytest.raises(why.Failed, match="NOT RUN"):
        lst.open()
    assert not lst.clicks()


def test_the_only_thing_of_that_name_is_right_wherever_it_is_found(lst):
    """The name led to it, further off than the picture had it: what stands at the old place doesn't matter."""
    lst.show([NAMES[8], *NAMES[:6]])
    lst.things = [("Kaydet", "Button", (-110, 400, -50, 430))]
    assert pointed._follow(lst.ctx, '"Kaydet" düğmesine tıkla', stale.LOOKS, (-80, 415), (-80, row(2)[1]), True, None, None) is None


def test_steps_by_hand_stop_at_a_row_that_has_moved(lst):
    from alice.reflex.close_up import Region

    check, (x, y) = stale.Check(lst.ctx, Region(-1000, 0, 1000, 500)), row(2)
    assert check.landing(x - 1000, y, click=True) == ""
    lst.show([NAMES[8], *NAMES[:6]])
    check._shot = None
    assert check.landing(x - 1000, y) == "" and check.landing(x - 1000, y, click=True) == stale.LOOKS


# ------------------------------------------------------------------ the thing itself, after her own first step
def column(names, k=1.0):
    img = Image.new("L", (900, 700), 240)
    d = ImageDraw.Draw(img)
    for x in (30, 320, 610):
        d.rectangle((x, 20, x + 260, 680), fill=228)
    for i, name in enumerate(names):
        d.rounded_rectangle((50, 60 + 66 * i, 270, 114 + 66 * i), 6, fill=255, outline=190)
        d.text((66, 78 + 66 * i), name, fill=20, font=FONT)
    return img if k == 1 else img.resize((round(900 * k), round(700 * k)))


def slid(was, now, x, y, k=1.0):
    r = round(36 * k)
    x, y = round(x * k), round(y * k)
    return moved.slid(was, now, (x - r, y - r, x + r, y + r), k)


@pytest.mark.parametrize("k", [1, 0.667, 0.5])
def test_the_cards_below_the_one_she_took_have_closed_up(k):
    cards = ["Fatura", "Kira", "Market", "Dişçi", "Rapor"]
    was, now = column(cards, k), column([c for c in cards if c != "Kira"], k)
    for i in (2, 3, 4):
        assert slid(was, now, 90, 87 + 66 * i, k) == pytest.approx((0, -66 * k), abs=1.5)
    assert slid(was, column(cards[:2], k), 90, 87 + 66 * 3, k) is None, "it is gone"


def test_one_of_many_is_not_guessed():
    was = column(["Aç", "Aç", "Aç", "Aç"])
    assert slid(was, column(["Aç", "Aç", "Aç"]), 90, 87 + 66 * 2) == moved.LOST


@pytest.mark.parametrize("k", [1, 0.667, 0.5])
def test_a_card_that_is_held_where_nothing_is_written(k, monkeypatch):
    """She points at the middle of a card and its name stands at the left."""
    from types import SimpleNamespace

    from alice.reflex.close_up import Region
    from alice.tools import stale

    cards = ["Fatura", "Kira", "Market", "Dişçi", "Rapor", "Sunum"]
    check = stale.Check(SimpleNamespace(state={}), Region(0, 0, 900, 700), column(cards, k))
    left = [c for c in cards if c not in ("Fatura", "Market")]
    monkeypatch.setattr(check, "_capture", lambda part: column(left).crop((part.left, part.top, part.left + part.width, part.top + part.height)))
    check.did([(160, 87), (450, 400)])
    check.did([(160, 87 + 66), (450, 400)])
    for i, up in ((1, 1), (3, 2), (5, 2)):
        assert check.followed(160, 87 + 66 * i) == pytest.approx((160, 87 + 66 * (i - up)), abs=3)
    assert check.shows(160, 87 + 66) and not check.shows(600, 380), "on an empty page nothing can slide, so no line waits for it"


def test_the_last_look_sees_a_row_that_slid_while_the_press_was_made_ready(monkeypatch):
    from types import SimpleNamespace

    from alice.reflex.close_up import Region
    from alice.tools import stale

    check, was = stale.Check(SimpleNamespace(state={}), Region(0, 0, 1000, 500)), rows(NAMES[:4])
    now = [was]
    monkeypatch.setattr("alice.reflex.close_up.capture", lambda part: now[0].crop((part.left, part.top, part.left + part.width, part.top + part.height)))
    assert check.still(was, *row(2))
    now[0] = rows(NAMES[:4], lit=2)
    assert check.still(was, *row(2)), "it lit up"
    now[0] = rows([NAMES[8], *NAMES[:4]])
    assert not check.still(was, *row(2))


@pytest.mark.parametrize("there, waits", [(True, True), (False, False)])
def test_only_where_something_could_have_slid_the_next_step_waits_a_moment(there, waits, monkeypatch):
    from types import SimpleNamespace as NS

    from alice.tools import hands

    slept = []
    monkeypatch.setattr(hands.time, "sleep", slept.append)
    call = hands.Call(check=NS(shows=lambda x, y: there, followed=lambda x, y: None, did=lambda points: None), plan=[], grip=None, screen=None, monitor=1, planned=False)
    call.did(hands.Step("drag", points=[(10, 10), (300, 10)]))
    call.follow(hands.Step("drag", points=[(10, 80), (300, 10)]))
    assert bool(slept) == waits
