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


def test_a_row_chosen_after_the_job_scrolled_by_itself_is_the_one_that_is_pressed(lst, monkeypatch):
    """A job given away to the commands has pictures of its own. The live model's older one moved the click to the row beside it."""
    from alice import flow
    from tests.test_flow import agent

    monkeypatch.setattr("alice.tools.computer._announce_frames", lambda ctx, role="": None)
    lst.pg.on_call = lambda name: lst.show(NAMES[1:7]) if name == "scroll" else None
    y = row(2)[1]
    agent(flow.Desk(lst.ctx), "scroll -5 500,500", f"click {y * 2},920", "stop ok")[0].run("x")
    assert [c[1] for c in lst.clicks()] == [y]


def test_a_thing_without_a_name_is_followed_too(lst):
    lst.show([NAMES[8], *NAMES[:6]])
    lst.things = []
    assert "nothing was clicked yet" in lst.open("üçüncü satırdaki düğmeye tıkla") and not lst.clicks()  # shown from near first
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


# ------------------------------------------------------------------ the press itself
@pytest.fixture
def place(monkeypatch):
    """A list on the screen, and the look at the button of its third row."""
    from types import SimpleNamespace

    from alice.reflex.close_up import Region

    now = SimpleNamespace(img=rows(NAMES[:6]), window=7)
    monkeypatch.setattr("alice.reflex.close_up.capture", lambda part: now.img.crop((part.left, part.top, part.left + part.width, part.top + part.height)))
    monkeypatch.setattr(stale, "window_under", lambda x, y: now.window)
    now.check = stale.Check(SimpleNamespace(state={}), Region(0, 0, 1000, 500))
    now.look = stale.Look(now.check, *row(2))
    return now


def opened(names, i, text="Var", **how):
    """The list after the button of row i was pressed."""
    img = rows(names, **how)
    d = ImageDraw.Draw(img)
    d.rectangle((890, TOP + STEP * i + 8, 950, TOP + STEP * i + STEP - 8), fill=236, outline=150)
    d.text((910, TOP + STEP * i + 13), text, fill=20, font=FONT)
    return img


def test_the_last_look_sees_a_row_that_slid_while_the_press_was_made_ready(place):
    assert place.look.slid() is None
    place.img = rows(NAMES[:6], lit=2)
    assert place.look.slid() is None, "it lit up"
    place.img = rows([NAMES[8], *NAMES[:6]])
    assert place.look.slid() == pytest.approx((0, STEP), abs=1)
    place.img = rows([*NAMES[:2], *NAMES[3:6]])
    assert place.look.slid() == stale.LOOKS
    place.window = 8
    assert place.look.slid() == stale.WINDOW


def test_a_look_begins_with_the_picture_that_was_there_already(place):
    was = rows(NAMES[:6])
    place.img = rows([NAMES[8], *NAMES[:6]])
    assert stale.Look(place.check, *row(2), was).slid() == pytest.approx((0, STEP), abs=1)


def test_what_the_press_does_to_its_own_button_is_no_slide(place):
    place.img = opened(NAMES[:6], 2)
    assert place.look.slid(pressed=True) is None
    place.img = Image.new("L", (1000, 500), 250)  # it opened another page
    assert place.look.slid(pressed=True) is None


def test_after_a_slide_the_screen_shows_which_one_was_hit(place):
    later = [NAMES[8], *NAMES[:6]]
    place.img = rows(later)
    to = place.look.slid(pressed=True)
    assert to == pytest.approx((0, STEP), abs=1)
    assert place.look.hit(to) == stale.NEITHER
    place.img = opened(later, 2)
    assert place.look.hit(to) == stale.OTHER
    place.img = opened(later, 3)
    assert place.look.hit(to) == stale.MINE


def test_a_row_that_has_only_now_come_in_is_not_said_to_be_pressed(place):
    place.look = stale.Look(place.check, *row(0))
    place.img = rows([NAMES[8], *NAMES[:6]])
    assert place.look.hit(place.look.slid(pressed=True)) == ""
    place.img = opened([NAMES[8], *NAMES[:6]], 1)
    assert place.look.hit((0, STEP)) == stale.MINE


def with_button(names):
    """A list, and under it the button that adds a row to it."""
    img, y = rows(names), TOP + STEP * len(names) + 10
    d = ImageDraw.Draw(img)
    d.rectangle((180, y, 330, y + 34), fill=236, outline=150)
    d.text((205, y + 9), "Satır ekle", fill=20, font=FONT)
    return img, (255, y + 17)


def test_a_button_that_moves_on_because_it_was_pressed_was_pressed(place):
    place.img, at = with_button(NAMES[:4])
    place.look = stale.Look(place.check, *at)
    assert place.look.stands()
    place.img = with_button(NAMES[:5])[0]
    place.look.slid(pressed=True)
    assert place.look.hit((0, STEP)) == stale.MINE
    place.look.stood = False  # the real mouse is down and up at once: nobody has seen it
    assert place.look.hit((0, STEP)) == ""


def beside(names, right):
    """The list, and to the right of its buttons something that isn't part of it."""
    img = Image.new("L", (1300, 500), 246)
    img.paste(rows(names), (0, 0))
    d = ImageDraw.Draw(img)
    for i, text in enumerate(right):
        d.text((1000, TOP + STEP * i + 13), text, fill=30, font=FONT)
    return img


def test_what_stands_in_another_window_says_nothing_of_the_row():
    other = "Hava durumu", "Bugün 12 derece", "Yarın yağmurlu", "Rüzgâr hafif", "Nem yüzde elli", "Gün batımı"
    was, now = beside(NAMES[:6], other), beside([NAMES[8], *NAMES[:6]], other)
    (x, y), k = row(2), 1.0
    assert moved.shift(was, moved.View(now), x, y, k, within=(170, 0, 985, 500)) == pytest.approx((0, STEP), abs=1)
    assert moved.shift(was, moved.View(now), x, y, k) == moved.LOST, "in one window it may be a column of its own: nobody can say"
    assert moved.shift(was, moved.View(now), x, y, k, foreign=lambda box: box[0] > 985) == pytest.approx((0, STEP), abs=1), "a small one over it"
    assert moved.shift(was, moved.View(was), x, y, k) is None
    counts = beside([*NAMES[:2], "14:32:07", *NAMES[3:6]], other)
    assert moved.shift(was, moved.View(counts), x, y, k) is None, "what is right beside it stands"


def test_a_list_that_changes_all_the_time_goes_on_in_one_piece():
    """It is no video: its row is there, only somewhere else."""
    was, now = rows(NAMES[:6]), rows([NAMES[8], *NAMES[:6]])
    assert moved.shift(was, moved.View(now), *row(2), 1.0, busy=lambda box: True) == pytest.approx((0, STEP), abs=1)


@pytest.fixture
def by_hand(lst):
    """hands with one click on the button of the third row, and what happens at the press."""
    from alice.tools import hands

    x, y = row(2)
    lst.press = lambda: hands.Hands().run(lst.ctx, steps=[{"do": "click", "points": [[y * 2, x]]}])
    return lst


def at_the_press(monkeypatch, change):
    from alice.tools import hands

    send = hands._send

    def sent(ctx, pg, step):
        send(ctx, pg, step)
        if step.do == "click":
            change()
    monkeypatch.setattr(hands, "_send", sent)


def test_steps_by_hand_follow_the_row_and_press_it_where_it_is_now(by_hand):
    by_hand.show([NAMES[8], *NAMES[:6]])
    by_hand.press()
    (at,) = by_hand.clicks()
    assert abs(at[1] - row(3)[1]) <= 2


def test_a_row_that_slides_in_the_last_moment_is_looked_for_once_more(by_hand, monkeypatch):
    from alice.tools import hands

    ready, n = hands.Call.ready, []

    def slides(self, stroke):
        look = ready(self, stroke)
        n.append(1)
        if len(n) == 1:
            by_hand.show([NAMES[8], *NAMES[:6]])
        return look
    monkeypatch.setattr(hands.Call, "ready", slides)
    monkeypatch.setattr(stale, "FRESH", 60.0)  # a fast computer: the second try must not go by the picture of the first
    by_hand.press()
    (at,) = by_hand.clicks()
    assert abs(at[1] - row(3)[1]) <= 2 and len(n) == 2


@pytest.mark.parametrize("hit, said", [(2, "shows no sign of a press"), (None, "it may be that nothing was pressed")])
def test_she_says_so_when_it_slid_in_the_moment_of_the_press(by_hand, monkeypatch, hit, said):
    later = [NAMES[8], *NAMES[:6]]

    def change():
        by_hand.now = rows(later) if hit is None else opened(later, hit)
    at_the_press(monkeypatch, change)
    with pytest.raises(why.Failed, match="NOT CONFIRMED: what you pressed slid away") as e:
        by_hand.press()
    assert said in str(e.value) and f"[{round((TOP + STEP * 3 + STEP // 2) * 2)}, 920]" in str(e.value) and len(by_hand.clicks()) == 1


def test_nothing_is_said_when_the_right_one_was_hit_all_the_same(by_hand, monkeypatch):
    def change():
        by_hand.now = opened([NAMES[8], *NAMES[:6]], 3)
    at_the_press(monkeypatch, change)
    by_hand.press()
    assert len(by_hand.clicks()) == 1


def test_a_named_click_says_so_too(lst, monkeypatch):
    at_the_press(monkeypatch, lambda: setattr(lst, "now", opened([NAMES[8], *NAMES[:6]], 2)))
    with pytest.raises(why.Failed, match="slid away"):
        lst.open()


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


def form(ring, name="Ayla Ergün"):
    """Two fields under each other, the frame of the keyboard round one of them."""
    img = Image.new("L", (1000, 400), 246)
    d = ImageDraw.Draw(img)
    for i, (label, text) in enumerate((("Ad soyad", name), ("E-posta", ""))):
        y = 70 + STEP * i
        d.text((14, y + 7), label, fill=34, font=FONT)
        d.rounded_rectangle((170, y, 460, y + 32), 6, fill=255, outline=150)
        if ring == i:
            d.rounded_rectangle((168, y - 2, 462, y + 34), 8, outline=20, width=2)
        d.text((180, y + 7), text, fill=34, font=FONT)
    return img


@pytest.mark.parametrize("name", ["Ayla Ergün", ""])
@pytest.mark.parametrize("x", [240, 315, 420])
def test_the_frame_round_a_field_goes_to_the_next_one_and_no_field_has_moved(name, x):
    for was, now, y in ((0, 1, 86 + STEP), (1, 0, 86)):  # each is pressed: the frame comes to it
        a, b = form(was, name), form(now, name)
        assert moved.shift(a, moved.View(b), x, y, 1.0, [(x - 90, y - 24, x + 90, y + 24)]) is None
        assert moved.shift(a, moved.View(b), x, y, 1.0) is None
        assert moved.shift(b, moved.View(a), x, y, 1.0) is None, "and the one it has left"


def test_two_rows_that_change_places_have_moved():
    names = [NAMES[1], NAMES[0], *NAMES[2:6]]
    for i, to in ((0, STEP), (1, -STEP)):
        assert shift(rows(NAMES[:6]), rows(names), *row(i), 1.0) == pytest.approx((0, to), abs=1)


def test_what_she_has_followed_is_not_followed_once_more(place):
    """Her first click moved the rows: the second one goes to the row that was meant, and not as far again below it."""
    from alice.tools.hands import Call, Step

    place.check.start = place.img
    plan = [Step("click", points=[(40, 40)]), Step("click", points=[row(2)])]
    call = Call(grip=None, check=place.check, plan=plan, screen=place.check.screen, monitor=1, planned=False)
    place.check.expect([row(2)])
    place.check.did([(40, 40)])
    place.img = rows([NAMES[8], *NAMES[:6]])
    stroke = Step("click", points=[row(2)])
    assert call.follow(stroke)
    assert stroke.points[0] == pytest.approx(row(3), abs=1)
    assert call.ready(stroke).slid() is None


def test_names_that_come_later_than_the_picture_are_waited_for(lst, monkeypatch):
    """The screen shows the row further down already, and Windows still names what stood there before: the old place is not pressed."""
    import time

    before = lst.things
    lst.show([NAMES[8], *NAMES[:6]])
    after, lst.things = lst.things, [t for t in before if t[2][1] != TOP + STEP * 3 + 8]
    sleep = time.sleep

    def later(s):
        if s == pointed.SETTLES:
            lst.things = after
        sleep(0)

    monkeypatch.setattr(pointed.time, "sleep", later)
    lst.open()
    assert [round((y - row(3)[1]) / 5) for _x, y in lst.clicks()] == [0]


@pytest.mark.parametrize("names", [[NAMES[2]], [NAMES[2], *NAMES[:2], *NAMES[3:6]], [NAMES[0], NAMES[2], NAMES[1], *NAMES[3:6]]], ids=["the others are gone", "to the top", "one up"])
def test_a_list_that_is_put_in_order_by_the_press_has_not_slid(place, names):
    place.img = rows(names)
    to = place.look.slid(pressed=True)
    assert to is None or place.look.hit(to) == stale.MINE


def test_the_sheet_that_keeps_the_users_pointer_out_is_no_other_window(place, monkeypatch):
    from alice.modes import own

    monkeypatch.setattr(stale, "window_box", lambda hwnd: (0, 0, 1000, 500))
    look = stale.Look(place.check, *row(2))
    place.img, place.window = rows([NAMES[8], *NAMES[:6]]), 99
    assert look.slid(pressed=True) is None, "all of it lies under another window"
    monkeypatch.setattr(own, "sheets", {99})
    assert look.slid(pressed=True) == pytest.approx((0, STEP), abs=1)


@pytest.mark.parametrize("k", [1.0, 0.667])
def test_the_button_of_a_row_is_one_of_many_and_a_name_is_not(k):
    img = rows(NAMES[:6])
    small = img.resize((round(img.width * k), round(img.height * k)))
    x, y = row(2)
    assert moved.one_of_many(small, round(x * k), round(y * k), k)
    assert not moved.one_of_many(small, round(215 * k), round(y * k), k), "its name"
    assert not moved.one_of_many(small, round(600 * k), round(y * k), k), "nothing at all"
    assert not moved.one_of_many(small, 3, 3, k), "the corner of the screen"
