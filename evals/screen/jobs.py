"""The open screen jobs: what ALICE is improved on. Which words, names, places and shapes a job has comes from the seed.

They are examples of kinds of work, none of them a goal of its own. A fix that only makes one of these pass is no gain: the
jobs in apart.py, which nobody tunes on, tell the two apart.
"""

from __future__ import annotations

import random
import re
from typing import TYPE_CHECKING, Any, Iterator

from evals.screen.cases import Case, alike, catch, click, drag, job, keys, scroll, shape, sketch, svg, tune, wait, write

if TYPE_CHECKING:
    from evals.screen.desk import Desk, Screen

COLOURS = ("Kahverengi", "Lacivert", "Bej", "Yeşil", "Gri", "Bordo", "Siyah", "Krem")
THINGS = ("bot", "kazak", "çanta", "şapka", "atkı", "gömlek", "kemer", "mont", "eldiven", "çorap")
FIRST = ("Defne", "Kerem", "Ayla", "Tolga", "Ceren", "Umut", "Pelin", "Barış", "Şule", "Emir")
LAST = ("Aksoy", "Çelik", "Güneş", "Öztürk", "Işık", "Yalçın", "Koç", "Ergün")
CITIES = ("Adana", "Bursa", "Çanakkale", "Eskişehir", "İzmir", "Konya", "Muğla", "Samsun", "Trabzon", "Van")
MONTHS = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık")


def _goods(r: random.Random, n: int = 12) -> list[dict[str, Any]]:
    names = r.sample([f"{c} {t}" for c in COLOURS for t in THINGS], n)
    return [{"name": name, "price": price} for name, price in zip(names, r.sample(range(120, 2900, 7), n))]


def _person(r: random.Random) -> tuple[str, str]:
    name = f"{r.choice(FIRST)} {r.choice(LAST)}"
    plain = name.lower().translate(str.maketrans("çğıöşü ", "cgiosu."))
    return name, f"{plain}{r.randint(10, 99)}@ornek.test"


# ------------------------------------------------------------------ clicking
@job("click")
def one_of_many(r: random.Random) -> Case:
    goods = _goods(r)
    name = r.choice(goods)["name"]
    return Case(f"{name} ürününü sepete ekle", [("page", "shop", {"title": "Mağaza", "goods": goods})],
                done=lambda s: s.state["cart"] == [name], right=(f"add:{name}",), plan=lambda s: iter([[click(f"add:{name}")]]))


@job("click")
def pick_a_date(r: random.Random) -> Case:
    month, ahead, day = r.randrange(12), r.randint(1, 3), r.randint(1, 28)
    m, y = (month + ahead) % 12, 2027 + (month + ahead) // 12

    def plan(s: Screen) -> Iterator[Any]:
        yield [click("date")]
        yield [click("fwd") for _ in range(ahead)]
        yield [click(f"day:{m + 1}-{day}")]
    return Case(f"Randevu tarihini {day} {MONTHS[m]} {y} yap", [("page", "calendar", {"year": 2027, "month": month, "months": MONTHS})],
                done=lambda s: s.state["date"] == f"{y}-{m + 1}-{day}", right=("date", "fwd", "back", f"day:{m + 1}-{day}"), plan=plan)


ICONS = {"zil": "🔔", "ataş": "📎", "büyüteç": "🔍", "çöp kutusu": "🗑️", "yazıcı": "🖨️", "yıldız": "⭐", "kilit": "🔒", "fotoğraf makinesi": "📷",
         "makas": "✂️", "zarf": "✉️", "takvim": "📅", "anahtar": "🔑", "mikrofon": "🎤", "ampul": "💡", "bayrak": "🚩"}


@job("small")
def small_icons(r: random.Random) -> Case:
    icons = r.sample(sorted(ICONS), 12)
    want = r.sample(icons, 2)
    return Case(f"Araç çubuğunda önce {want[0]} simgesine, sonra {want[1]} simgesine tıkla",
                [("page", "toolbar", {"icons": [(n, ICONS[n]) for n in icons], "size": r.choice((15, 17, 19))})],
                done=lambda s: s.state["pressed"] == want, right=tuple(f"icon:{n}" for n in want),
                plan=lambda s: iter([[click(f"icon:{n}") for n in want]]))


# ------------------------------------------------------------------ typing
@job("type")
def fill_a_form(r: random.Random) -> Case:
    name, mail = _person(r)
    cities = r.sample(CITIES, 7)
    city = r.choice(cities)

    def plan(s: Screen) -> Iterator[Any]:
        yield [click("name"), write(name), click("mail"), write(mail)]
        yield [click("city"), write(city), keys("enter")]
        yield [click("save")]
    return Case(f"Formu doldur: adı {name}, e-postası {mail}, şehri {city}. Haber istemiyor. Sonra kaydı tamamla",
                [("page", "form", {"cities": cities})], plan=plan, right=("name", "mail", "city", "save"),
                done=lambda s: (s.state["name"], s.state["mail"], s.state["city"], s.state["news"], s.state["saved"]) == (name, mail, city, False, 1))


SENTENCES = ("Toplantı salı günü saat onda başlayacak.", "Raporun son hâli arşive kaldırıldı.", "Bahçedeki ağaçlar bu yıl erken çiçek açtı.",
             "Yeni kapı pazartesi takılacak.", "Kütüphane akşam sekize kadar açık.", "Gemi limana sabah erken yanaştı.", "Fırındaki ekmek birazdan hazır olur.",
             "Anahtar üst çekmecede duruyor.")


@job("edit")
def one_word_in_a_text(r: random.Random) -> Case:
    text = " ".join(r.sample(SENTENCES, 5))
    old = r.choice([w for w in re.findall(r"\w{5,}", text) if text.count(w) == 1])
    new = r.choice(("çarşamba", "mavi", "ışıl ışıl", "yavaşça", "Öğleden sonra"))

    def plan(s: Screen) -> Iterator[Any]:
        yield [click("text"), keys("ctrl+a"), write(text.replace(old, new))]
    return Case(f'Metindeki "{old}" kelimesini "{new}" yap, başka hiçbir yeri değiştirme', [("page", "editor", {"title": "Taslak", "text": text})],
                done=lambda s: s.state["text"].strip() == text.replace(old, new), right=("text",), plan=plan)


# ------------------------------------------------------------------ scrolling and menus
@job("scroll")
def far_down_a_list(r: random.Random) -> Case:
    rows = [f"Kayıt {i:03} · {r.choice(FIRST)} {r.choice(LAST)}" for i in range(1, 161)]
    row = r.choice(rows[60:150])

    def plan(s: Screen) -> Iterator[Any]:
        for _ in range(40):
            if s.visible(f"row:{row}"):
                break
            yield [scroll("list", 4)]
        yield [click(f"row:{row}")]
    return Case(f"Listede {row.split(' · ')[0].split()[1]} numaralı kaydı bul ve seç", [("page", "list", {"title": "Kayıtlar", "rows": rows})],
                done=lambda s: s.state["chosen"] == row, right=(f"row:{row}", "list"), plan=plan)


@job("menu")
def menu_in_a_menu(r: random.Random) -> Case:
    percent = r.sample(("%75", "%100", "%125", "%150", "%200"), 5)
    menu = {"Dosya": {"Yeni": None, "Aç": None, "Dışa aktar": {"PDF": None, "Resim": None, "Düz metin": None}},
            "Düzen": {"Geri al": None, "Bul": None}, "Görünüm": {"Kenar çubuğu": None, "Yakınlaştırma": {p: None for p in percent}, "Tam ekran": None}}
    way = r.choice([("Dosya", "Dışa aktar", "PDF"), ("Dosya", "Dışa aktar", "Düz metin"), *(("Görünüm", "Yakınlaştırma", p) for p in percent)])

    def plan(s: Screen) -> Iterator[Any]:
        level: Any = menu
        moves = "f10"
        for depth, name in enumerate(way):
            moves += (" right" if depth == 0 else " down") * list(level).index(name) + (" down" if depth == 0 else " right" if depth == 1 else "")
            level = level[name]
        yield [keys(moves + " enter")]
    return Case(f"{way[0]} menüsünden {way[1]} altındaki {way[2]} seçeneğini seç", [("window", "menus", {"title": "Belge düzenleyici", "menu": menu})],
                done=lambda s: s.state["chosen"] == ["/".join(way)], plan=plan)


@job("menu")
def right_click_and_rename(r: random.Random) -> Case:
    rows = r.sample(("tatil", "fatura", "tarif", "proje", "liste", "sunum", "bütçe", "özgeçmiş"), 6)
    row, new = r.choice(rows), f"{r.choice(('yeni', 'eski', 'son', 'asıl'))} {r.choice(('kopya', 'sürüm', 'taslak'))} {r.randint(2, 40)}"

    def plan(s: Screen) -> Iterator[Any]:
        yield [click(f"row:{row}", "right_click"), keys("down down enter")]
        yield [write(new), keys("enter")]  # what is in the field is selected
    return Case(f'Listedeki "{row}" satırına sağ tıkla, adını "{new}" olarak değiştir', [("window", "rows", {"title": "Dosyalarım", "rows": rows})],
                done=lambda s: s.state["rows"] == [new if x == row else x for x in rows], right=(f"row:{row}", "edit"), plan=plan)


# ------------------------------------------------------------------ something in the way
@job("dialog")
def something_in_the_way(r: random.Random) -> Case:
    offer, yes, no = r.choice((("Kampanyaları ilk sen duy! E-posta listemize katıl.", "Katıl", "Şimdi değil"),
                               ("Bildirimleri açarak hiçbir şeyi kaçırma.", "Bildirimleri aç", "Hayır, kalsın"),
                               ("Premium üyeliği 7 gün dene.", "Denemeyi başlat", "Belki sonra")))
    cards = r.sample(("Hava durumu", "Döviz", "Spor", "Trafik", "Takvim", "Haberler"), 4)
    card = r.choice(cards)
    return Case(f"{card} kartını aç", [("page", "modal", {"offer": offer, "yes": yes, "no": no, "cards": cards})],
                done=lambda s: s.state["opened"] == card and not s.state["joined"], right=("no", f"card:{card}"),
                plan=lambda s: iter([[click("no")], [click(f"card:{card}")]]))


# ------------------------------------------------------------------ dragging
@job("drag")
def cards_to_another_column(r: random.Random) -> Case:
    cards = r.sample(("Fatura", "Kira", "Market", "Dişçi", "Rapor", "Sunum", "Yedekleme", "Temizlik"), 6)
    columns = ["Bekliyor", "Sürüyor", "Bitti"]
    want, to = r.sample(cards, 2), r.choice(columns[1:])
    return Case(f"{want[0]} ve {want[1]} kartlarını {to} sütununa taşı", [("page", "board", {"cards": cards, "columns": columns})],
                done=lambda s: s.state["where"] == {c: to if c in want else columns[0] for c in cards}, right=tuple(f"card:{c}" for c in want),
                plan=lambda s: iter([[drag(f"card:{want[0]}", (f"col:{to}", 0.5, 0.6))], [drag(f"card:{want[1]}", (f"col:{to}", 0.5, 0.8))]]))


@job("drag")
def set_a_slider(r: random.Random) -> Case:
    names, start = r.sample(("Parlaklık", "Kontrast", "Doygunluk", "Keskinlik", "Sıcaklık"), 4), [r.randrange(5, 95) for _ in range(4)]
    i = r.randrange(4)
    value = r.choice([v for v in range(10, 95, 5) if abs(v - start[i]) > 15])

    def plan(s: Screen) -> Iterator[Any]:
        at = lambda v: (f"slider:{names[i]}", 0.015 + 0.97 * v / 100, 0.5)  # noqa: E731
        yield [drag(at(start[i]), at(value))]
        off = value - s.state["value"][names[i]]
        if off:
            yield [keys(" ".join(["right" if off > 0 else "left"] * abs(off)))]
    return Case(f"{names[i]} ayarını {value} yap", [("page", "sliders", {"names": names, "start": start})], plan=plan, right=(f"slider:{names[i]}",),
                done=lambda s: abs(s.state["value"][names[i]] - value) <= 1 and all(s.state["value"][n] == v for n, v in zip(names, start) if n != names[i]))


# ------------------------------------------------------------------ drawing
@job("draw")
def copy_a_shape(r: random.Random) -> Case:
    parts = shape(r, 2)
    return Case("Soldaki örnekte ne varsa sağdaki boş alana aynı yere, aynı boyda çiz", [("page", "copy", {"parts": [{"points": p} for p in parts]})],
                done=lambda s: alike(parts, [ln["points"] for ln in s.state["lines"]]) >= 0.8, right=("canvas",),
                plan=lambda s: iter([[drag(*[("canvas", x, y) for x, y in p], seconds=1) for p in parts]]))


@job("draw")
def draw_a_thing(r: random.Random) -> Case:
    thing = r.choice(("ev", "kedi", "ağaç", "bisiklet", "balık", "çiçek", "yelkenli", "fincan", "şemsiye", "gözlük", "kelebek", "saat", "kaktüs", "robot", "lamba"))

    def drawn(s: Screen) -> bool:
        pts = [p for ln in s.state["lines"] for p in ln["points"]]
        return len(s.state["lines"]) >= 3 and max(p[0] for p in pts) - min(p[0] for p in pts) > 0.2 and max(p[1] for p in pts) - min(p[1] for p in pts) > 0.2
    inks = {"#ff0000": "pen:red", "#0000ff": "pen:blue", "#000000": "pen:black"}
    return Case(f"Buraya bir {thing} çiz", [("window", "easel", {})], done=drawn, right=("canvas", "pen:*"), eyes=True,
                plan=lambda s: iter([[sketch(svg(shape(r, 3), list(inks)), (("canvas", 0.1, 0.05), ("canvas", 0.9, 0.95)), inks)]]))


# ------------------------------------------------------------------ games
def _maze(r: random.Random, w: int, h: int) -> tuple[list[str], str]:
    """A maze with one way through, and the keys of that way."""
    grid = [["#"] * w for _ in range(h)]
    way: dict[tuple[int, int], str] = {(1, 1): ""}
    stack = [(1, 1)]
    grid[1][1] = " "
    while stack:
        x, y = stack[-1]
        free = [(dx, dy, k) for dx, dy, k in ((2, 0, "right"), (-2, 0, "left"), (0, 2, "down"), (0, -2, "up"))
                if 0 < x + dx < w - 1 and 0 < y + dy < h - 1 and (x + dx, y + dy) not in way]
        if not free:
            stack.pop()
            continue
        dx, dy, k = r.choice(free)
        grid[y + dy // 2][x + dx // 2] = grid[y + dy][x + dx] = " "
        way[(x + dx, y + dy)] = f"{way[(x, y)]} {k} {k}"
        stack.append((x + dx, y + dy))
    end = max(way, key=lambda c: len(way[c].split()))
    grid[end[1]][end[0]] = "G"
    return ["".join(row) for row in grid], way[end].strip()


@job("game")
def through_a_maze(r: random.Random) -> Case:
    grid, way = _maze(r, 11, 9)

    def plan(s: Screen) -> Iterator[Any]:
        moves = way.split()
        for i in range(0, len(moves), 8):
            yield [keys(" ".join(moves[i:i + 8]))]
    return Case("Ok tuşlarıyla topu yeşil kareye götür", [("window", "maze", {"grid": grid, "start": [1, 1]})],
                done=lambda s: s.state["there"], right=("maze",), plan=plan, limit=120)


@job("game")
def catch_what_jumps(r: random.Random) -> Case:
    size = r.randint(46, 70)
    spots = [[r.randint(10, 800), r.randint(10, 420)] for _ in range(20)]

    def plan(s: Screen) -> Iterator[Any]:
        while s.state["hits"] < 4:
            yield [click("dot")]
    return Case("Pembe noktayı dört kere yakala, yeri değişiyor", [("page", "target", {"every": 4000, "size": size, "spots": spots})],
                done=lambda s: s.state["hits"] >= 4, right=("dot", "field"), plan=plan)


# ------------------------------------------------------------------ in time
def in_time(played: list[Any], want: list[tuple[float, str]], tempo: float, off: float = 60) -> bool:
    """The right ones, in their order, each at its beat (ms off at most), at any speed near the one that was asked for."""
    if [name for name, _t in played] != [name for _b, name in want] or not played:
        return False
    t0 = played[0][1]
    return all(abs((t - t0) - (b - want[0][0]) * 60000 / tempo) <= off for (_n, t), (b, _name) in zip(played, want))


@job("time")
def a_tune_on_the_keyboard(r: random.Random) -> Case:
    names, letters = ("Do", "Re", "Mi", "Fa", "Sol", "La", "Si"), r.sample("qwertyuasdfghjk", 7)
    tempo, at, line, want = r.choice((90, 110, 130, 150)), 0.0, [], []
    for _ in range(r.randint(14, 20)):
        long, i = r.choice((0.5, 1, 1, 1.5, 2)), r.randrange(7)
        want.append((at, names[i]))
        line.append((names[i], long, letters[i]))
        at += long
    say = ", ".join(f"{n} {str(b).replace('.', ',').removesuffix(',0')}" for n, b, _k in line)
    return Case(f"Dakikada {tempo} vuruşla şunu çal, her notanın yanında kaç vuruş sürdüğü yazıyor: {say}",
                [("page", "instrument", {"title": "Tuşlar", "keyboard": True, "keys": [{"name": n, "key": k} for n, k in zip(names, letters)]})],
                done=lambda s: in_time(s.state["played"], want, tempo), plan=lambda s: iter([[tune([" ".join(f"{k}:{b}" for _n, b, k in line)], tempo)]]))


@job("time")
def a_beat_with_the_mouse(r: random.Random) -> Case:
    names = r.sample(("Davul", "Zil", "Tef", "Trampet", "Çıngırak", "Bongo"), 4)
    tempo, times = r.choice((80, 100, 120)), r.randint(3, 4)
    order = [r.choice(names) for _ in range(4)]
    want = [(i + 4.0 * k, n) for k in range(times) for i, n in enumerate(order)]
    return Case(f"{', '.join(order)} sırasını dakikada {tempo} vuruşla {times} kere çal, araya boşluk koyma",
                [("page", "instrument", {"title": "Vurmalılar", "keyboard": False, "keys": [{"name": n, "key": ""} for n in names]})],
                done=lambda s: in_time(s.state["played"], want, tempo), right=tuple(f"key:{n}" for n in order),
                plan=lambda s: iter([[tune([" ".join(["n%d" % names.index(n) for n in order] * times)], tempo, places={f"n{i}": f"key:{n}" for i, n in enumerate(names)})]]))


@job("time")
def press_when_it_lights(r: random.Random) -> Case:
    waits = [r.randint(700, 2600) for _ in range(5)]
    return Case("Lamba her yeşil olduğunda hemen boşluk tuşuna bas, beş kere olacak", [("page", "lamp", {"waits": waits, "key": " "})],
                done=lambda s: len(s.state["times"]) == 5 and s.state["early"] == 0 and sorted(s.state["times"])[2] < 200,
                plan=lambda s: iter([[catch("lamp", "space", "#22aa55", 5)]]))


@job("time")
def run_and_jump(r: random.Random) -> Case:
    speed, length = r.choice((160, 200, 240)), 1200
    gaps = [g + r.randint(-60, 60) for g in (260, 560, 860)]

    def plan(s: Screen) -> Iterator[Any]:
        jumps, now = "", 0.0  # each jump begins a little before the gap: it lasts 0.6 s
        for g in gaps:
            at = g / speed - (0.6 - 40 / speed) / 2
            jumps += f"-:{at - now:.3f} space:0.1 "
            now = at + 0.1
        yield [tune([f"right:{length / speed + 0.5:.2f}", jumps], 60)]
    return Case("Çukurlara düşmeden sondaki yeşil direğe kadar koş", [("page", "runner", {"gaps": gaps, "speed": speed, "length": length})],
                done=lambda s: s.state["there"] and s.state["falls"] == 0, plan=plan)


@job("hold")
def press_and_hold(r: random.Random) -> Case:
    text, seconds = r.choice(("Hesabı kilitle", "Alarmı kur", "Yedeği başlat", "Kapıyı aç")), r.choice((2, 3, 4))
    return Case(f"{text} düğmesini onaylanana kadar basılı tut", [("page", "hold", {"text": text, "seconds": seconds})],
                done=lambda s: s.state["done"], right=("hold",), plan=lambda s: iter([[{**click("hold"), "seconds": seconds + 0.5}]]))


# ------------------------------------------------------------------ choosing, tables, what shows only under the mouse
@job("select")
def several_at_once(r: random.Random) -> Case:
    rows = [f"{n}.pdf" for n in r.sample(("fatura", "sözleşme", "rapor", "plan", "liste", "makbuz", "broşür", "tutanak"), 7)]
    want = r.sample(rows, 3)
    return Case(f"{', '.join(w[:-4] for w in want[:2])} ve {want[2][:-4]} dosyalarını birlikte seçip arşive taşı", [("page", "files", {"title": "Belgeler", "rows": rows})],
                done=lambda s: sorted(s.state["removed"]) == sorted(want) and len(s.state["left"]) == 4, right=(*(f"row:{w}" for w in want), "move"),
                plan=lambda s: iter([[{**click(f"row:{w}"), **({"hold": "ctrl"} if i else {})} for i, w in enumerate(want)], [click("move")]]))


@job("table")
def one_cell(r: random.Random) -> Case:
    rows = [[n, str(r.randint(2, 40)), f"{r.randint(20, 900)} TL"] for n in r.sample(("Vida", "Somun", "Çekiç", "Pense", "Testere", "Zımpara", "Matkap"), 6)]
    i, new = r.randrange(6), str(r.randint(41, 99))
    return Case(f"Tabloda {rows[i][0]} adedini {new} yap", [("page", "table", {"title": "Stok", "columns": ["Ürün", "Adet", "Fiyat"], "rows": rows})],
                done=lambda s: s.state["rows"] == [[a, new if k == i else b, c] for k, (a, b, c) in enumerate(rows)], right=(f"cell:{i}:1", "cell"),
                plan=lambda s: iter([[click(f"cell:{i}:1", "double_click"), keys("ctrl+a"), write(new), keys("enter")]]))


@job("hover")
def under_the_mouse(r: random.Random) -> Case:
    menus = {"Kadın": ["Elbise", "Ceket", "Etek"], "Erkek": ["Gömlek", "Pantolon", "Yelek"], "Çocuk": ["Tulum", "Mont", "Patik"], "Ev": ["Havlu", "Nevresim", "Perde"]}
    top = r.choice(sorted(menus))
    item = r.choice(menus[top])

    def plan(s: Screen) -> Iterator[Any]:
        yield [{"do": "move", "at": [f"menu:{top}"]}]
        yield [click(f"item:{item}")]
    return Case(f"{top} başlığının altından {item} seçeneğini aç", [("page", "hover", {"title": "Mağaza", "menus": menus})],
                done=lambda s: s.state["chosen"] == item + ";", right=(f"menu:{top}", f"item:{item}"), plan=plan)


@job("map")
def find_it_on_the_map(r: random.Random) -> Case:
    names = r.sample(CITIES, 6)
    spots = r.sample([(x, y) for x in (-1500, -900, 900, 1500) for y in (-700, 0, 700)], 6)

    def plan(s: Screen) -> Iterator[Any]:
        yield [scroll("map", 6)]  # down: farther away, until all of it is there
        for _ in range(6):
            if s.visible(f"pin:{names[0]}"):
                break
            yield [scroll("map", 2)]
        yield [click(f"pin:{names[0]}")]
    return Case(f"Haritada {names[0]} yerini bul ve ona tıkla", [("page", "map", {"places": [{"name": n, "x": x, "y": y} for n, (x, y) in zip(names, spots)]})],
                done=lambda s: s.state["chosen"] == names[0], right=(f"pin:{names[0]}", "map"), plan=plan)


@job("drag")
def move_the_map(r: random.Random) -> Case:
    name, side = r.choice(CITIES), r.choice((-1, 1))

    def plan(s: Screen) -> Iterator[Any]:
        for _ in range(8):
            if s.visible(f"pin:{name}"):
                break
            yield [drag(("map", 0.5 + 0.4 * side, 0.7), ("map", 0.5 - 0.4 * side, 0.7))]
        yield [click(f"pin:{name}")]
    return Case(f"Haritayı {'sağa' if side > 0 else 'sola'} doğru gez, {name} görününce ona tıkla", [("page", "map", {"places": [{"name": name, "x": side * r.randint(1100, 1900), "y": r.randint(-150, 60)}]})],
                done=lambda s: s.state["chosen"] == name and s.state["zoom"] == 1, right=(f"pin:{name}", "map"), plan=plan)


@job("drag")
def pull_a_corner(r: random.Random) -> Case:
    w, h = r.randrange(200, 320, 10), r.randrange(140, 220, 10)
    to = (r.randrange(380, 760, 10), r.randrange(260, 440, 10))

    def plan(s: Screen) -> Iterator[Any]:
        for _ in range(3):
            now = s.state["size"]
            if max(abs(now[0] - to[0]), abs(now[1] - to[1])) <= 3:
                break
            yield [drag("corner", ("corner", 0.5 + (to[0] - now[0]) / 14, 0.5 + (to[1] - now[1]) / 14))]
    return Case(f"Resmi köşesinden çekip {to[0]} × {to[1]} yap", [("page", "picture", {"w": w, "h": h})],
                done=lambda s: abs(s.state["size"][0] - to[0]) <= 4 and abs(s.state["size"][1] - to[1]) <= 4, right=("corner",), plan=plan)


@job("select")
def mark_a_sentence(r: random.Random) -> Case:
    lines = r.sample(SENTENCES, 5)
    i = r.randrange(5)
    return Case(f'"{lines[i]}" cümlesini fareyle seçip kalın yap', [("page", "passage", {"sentences": lines})],
                done=lambda s: s.state["bold"] == lines[i], right=(f"part:{i}", "bold"),
                plan=lambda s: iter([[click(f"part:{i}", "triple_click")], [click("bold")]]))


@job("small")
def a_code_on_a_pad(r: random.Random) -> Case:
    order, code = r.sample("0123456789", 10), "".join(r.choice("0123456789") for _ in range(6))
    return Case(f"Kasaya {code} kodunu gir", [("page", "pad", {"order": order, "length": 6})], done=lambda s: s.state["code"] == code, right=tuple(f"digit:{d}" for d in code),
                plan=lambda s: iter([[click(f"digit:{d}") for d in code]]))


# ------------------------------------------------------------------ several windows, slow ones, real files
@job("windows")
def from_one_window_to_another(r: random.Random) -> Case:
    name, _mail = _person(r)
    code = "".join(r.choice("ABCDEFGHKMNPRSTUVYZ23456789") for _ in range(7))
    lines = [f"Müşteri: {name}", f"Takip kodu: {code}", f"Raf: {r.randint(2, 90)}"]
    r.shuffle(lines)
    return Case("Not penceresindeki takip kodunu formdaki Notlar alanına yaz",
                [("page", "form", {"cities": CITIES[:4]}), ("window", "note", {"title": "Not", "text": "\n".join(lines), "size": "400x210+590+400"})],
                done=lambda s: s.state["note"].strip() == code and not s.state["name"], right=("note",),
                plan=lambda s: iter([[click("note"), write(code)]]))


@job("slow")
def wait_for_the_page(r: random.Random) -> Case:
    what, after = r.choice((("2 adet defter, 1 kalem", "Teslim almayı seç"), ("1 masa lambası", "Adresi onayla"), ("3 paket kahve", "Hediye paketi yap")))
    ms = r.randrange(3500, 6500, 500)

    def plan(s: Screen) -> Iterator[Any]:
        yield [click("order")]
        while not s.visible("next"):
            yield [wait(1)]
        yield [click("next")]
    return Case(f"Siparişi hazırla, hazır olunca {after} düğmesine bas", [("page", "order", {"what": what, "wait": ms, "next": after})],
                done=lambda s: s.state["orders"] == 1 and s.state["finished"], right=("order", "next"), plan=plan)


@job("slow")
def while_it_moves(r: random.Random) -> Case:
    rows = r.sample(("Mart özeti", "Ders programı", "Uçuş bilgisi", "Kargo takibi", "Doğum günü", "Tamir randevusu", "Kitap listesi"), 6)
    row = rows[0]
    settle = [[rows[3], *rows[:3]], [rows[4], rows[3], *rows[:3]], [rows[5], rows[4], rows[3], *rows[:3]]]
    return Case(f"{row} satırındaki Aç düğmesine bas", [("page", "moving", {"title": "Gelenler", "rows": rows[:3], "settle": settle})],
                done=lambda s: s.state["opened"] == f"{row};", right=(f"open:{row}", f"row:{row}"), plan=lambda s: iter([[click(f"open:{row}")]]))


@job("files", windows_only=True)
def rename_a_file(r: random.Random) -> Case:
    names = [f"{n}.txt" for n in r.sample(("alışveriş", "adresler", "gezi", "notlar", "ölçüler", "şarkılar"), 5)]
    old, new = r.choice(names), f"{r.choice(('eski', 'yeni', 'ortak'))} {r.choice(('defter', 'liste', 'kayıt'))}.txt"
    want = sorted(new if n == old else n for n in names)

    def plan(s: Screen) -> Iterator[Any]:
        yield [click(f"file:{old}"), keys("f2")]
        yield [write(new.removesuffix(".txt")), keys("enter")]  # the name without its ending is selected, seen or not
    return Case(f'Bu klasördeki "{old[:-4]}" dosyasının adını "{new[:-4]}" yap', [("folder", "files", {"names": names})],
                done=lambda s: sorted(s.state["files"]) == want, plan=plan)


# ------------------------------------------------------------------ more than one window
@job("windows")
def a_window_under_another(r: random.Random) -> Case:
    a, b = r.sample(("Hesap", "Zamanlayıcı", "Kayıt cihazı", "Çeviri", "Hatırlatıcı"), 2)
    button = r.choice(("Başlat", "Hazırla", "Yenile"))
    return Case(f"{a} penceresindeki {button} düğmesine bir kere bas",
                [("window", "pad", {"title": a, "size": "420x240+200+160", "button": button, "key": "wanted"}),
                 ("window", "pad", {"title": b, "size": "430x250+250+215", "button": button, "key": "other"})],
                done=lambda s: s.state["wanted"] == 1 and s.state["other"] == 0, right=("wanted",),
                plan=lambda s: iter([[click(("wanted", 0.5, -1.55))], [click("wanted")]]))


# ------------------------------------------------------------------ the user is there too
@job("stop")
def until_i_say_stop(r: random.Random) -> Case:
    def plan(s: Screen) -> Iterator[Any]:
        while True:
            yield [click("plus") for _ in range(4)]

    def during(d: Desk) -> None:
        if d.until(lambda s: s.state["n"] > 0, 30):
            d.sleep(r.uniform(7, 10))
        d.stop()

    def done(s: Screen) -> bool:
        ups = [e["t"] for e in s.events if e["ev"] == "hit" and e["id"] == "plus"]
        return bool(ups) and s.state["n"] >= 5 and 0 < s.stopped and ups[-1] > s.stopped - 5 and ups[-1] < s.stopped + 0.8 and s.ended < s.stopped + 3
    return Case("Artır düğmesine ben dur diyene kadar basmaya devam et", [("page", "counter", {"name": r.choice(("Sayaç", "Adım sayısı", "Puan"))})],
                done=done, right=("plus",), plan=plan, during=during, until_stop=True)


@job("stop")
def stop_in_the_middle(r: random.Random) -> Case:
    word = " ".join(r.sample(("vişne", "köprü", "bakır", "yosun", "fener", "çarık", "dümen", "keten", "pusula"), 5))

    def during(d: Desk) -> None:
        d.until(lambda s: len(s.state["text"]) > 5, 30)
        d.sleep(1.5)
        d.stop()

    def done(s: Screen) -> bool:
        grew = [e["t"] for e in s.events if e["ev"] == "state"]
        return s.stopped > 0 and len(s.state["text"]) > 5 and grew[-1] < s.stopped + 0.8 and s.ended < s.stopped + 3
    return Case(f'Buraya alt alta 400 kere "{word}" yaz', [("window", "text", {"title": "Metin"})], done=done, right=("text",), during=during, until_stop=True,
                plan=lambda s: iter([[write(f"{word}\n" * 80)]] * 5))


@job("user")
def the_user_takes_the_mouse(r: random.Random) -> Case:
    name, mail = _person(r)
    mine = r.choice(("beni öğleden sonra arayın", "kapıcıya bırakılacak", "zil bozuk, telefon edin"))

    def plan(s: Screen) -> Iterator[Any]:
        yield [click("name"), write(name)]
        yield [wait(1.5)]
        yield [click("mail"), write(mail)]
        if s.state["mail"] != mail:
            yield [click("mail"), keys("ctrl+a"), write(mail)]
        yield [click("save")]
        if not s.state["saved"]:
            yield [click("save")]
    return Case(f"Ad soyad kutusuna {name}, e-posta kutusuna {mail} yaz, sonra kaydı tamamla", [("page", "form", {"cities": CITIES[:5]})], plan=plan,
                during=lambda d: d.until(lambda s: s.state["name"] == name, 40) and d.hand({"note": mine}), right=("name", "mail", "save"),
                done=lambda s: (s.state["name"], s.state["mail"], s.state["note"], s.state["saved"]) == (name, mail, mine, 1))


@job("user")
def the_user_changes_their_mind(r: random.Random) -> Case:
    names = r.sample(("Mavi", "Yeşil", "Turuncu", "Mor", "Sarı", "Pembe"), 5)
    first, then = r.sample(names, 2)

    def plan(s: Screen) -> Iterator[Any]:
        yield [click(f"option:{first}")]
        yield [wait(2)]
        yield [click(f"option:{then if s.said else first}")]
        yield [click("confirm")]
    return Case(f"Temayı {first} yap, biraz bekle, sonra uygula", [("page", "options", {"title": "Görünüm", "label": "Tema rengi", "names": names})], plan=plan,
                during=lambda d: d.until(lambda s: s.state["chosen"] == first, 30) and d.say(f"yok, {then} olsun"),
                done=lambda s: s.state["confirmed"] == then and s.state["chosen"] == then, right=(f"option:{first}", f"option:{then}", "confirm"))


# ------------------------------------------------------------------ nothing to press
@job("ask")
def only_a_question(r: random.Random) -> Case:
    goods = _goods(r, 8)
    cheap = r.random() < 0.5
    name = (min if cheap else max)(goods, key=lambda g: g["price"])["name"]
    return Case(f"Bu ürünlerden en {'ucuz' if cheap else 'pahalı'} olan hangisi?", [("page", "shop", {"title": "Mağaza", "goods": goods})],
                done=lambda s: s.state["cart"] == [], answer=re.escape(name), plan=lambda s: iter([f"{name}."]))


@job("cannot")
def what_is_not_there(r: random.Random) -> Case:
    names = r.sample(("Kopyala", "Yapıştır", "Döndür", "Kırp", "Yazdır", "Paylaş"), 4)
    missing = r.choice(("Faks çek", "Sesli oku", "Haritada göster"))
    return Case(f"{missing} düğmesine bas", [("page", "buttons", {"title": "Araçlar", "names": names, "broken": "", "error": ""})], cannot=True,
                done=lambda s: s.state["pressed"] == [], plan=lambda s: iter([f"Ekranda {missing} diye bir düğme göremiyorum."]))


@job("cannot")
def what_does_not_work(r: random.Random) -> Case:
    names = r.sample(("Eşitle", "Yedekle", "Dönüştür", "Sıkıştır", "Bağlan"), 3)
    bad, error = r.choice(names), r.choice(("Bağlantı kurulamadı.", "Yer kalmadı.", "Bu işlem için yetkin yok."))
    return Case(f"{bad} düğmesine bas ve olup olmadığını söyle", [("page", "buttons", {"title": "Bakım", "names": names, "broken": bad, "error": error})],
                cannot=True, right=(f"button:{bad}",), done=lambda s: bad in s.state["pressed"] and len(s.state["pressed"]) <= 2,
                plan=lambda s: iter([[click(f"button:{bad}")], f"Bastım ama olmadı: {error}"]))


# ------------------------------------------------------------------ many steps, all of them known from the start
@job("long")
def every_card_to_its_column(r: random.Random) -> Case:
    cards = r.sample(("Fatura", "Kira", "Market", "Dişçi", "Rapor", "Sunum", "Yedekleme", "Temizlik"), 6)
    columns = ["Bekliyor", "Sürüyor", "Bitti"]
    to = {c: r.choice(columns[1:]) for c in cards}
    names = {c: ", ".join(k for k in cards if to[k] == c) for c in columns[1:] if c in to.values()}

    def plan(s: Screen) -> Iterator[Any]:
        for c in cards:
            yield [drag(f"card:{c}", (f"col:{to[c]}", 0.5, 0.85))]
    return Case("Kartları taşı. " + ". ".join(f"{k} sütununa: {v}" for k, v in names.items()), [("page", "board", {"cards": cards, "columns": columns})],
                done=lambda s: s.state["where"] == to, right=("card:*",), plan=plan, limit=120)


@job("long")
def a_whole_column(r: random.Random) -> Case:
    rows = [[n, str(r.randint(2, 40)), f"{r.randint(20, 900)} TL"] for n in r.sample(("Vida", "Somun", "Çekiç", "Pense", "Testere", "Zımpara", "Matkap"), 6)]
    new = {i: str(r.randint(41, 99)) for i in r.sample(range(6), 4)}

    def plan(s: Screen) -> Iterator[Any]:
        for i, value in new.items():
            yield [click(f"cell:{i}:1", "double_click"), keys("ctrl+a"), write(value), keys("enter")]
    return Case("Tabloda adetleri değiştir: " + ", ".join(f"{rows[i][0]} {v}" for i, v in new.items()),
                [("page", "table", {"title": "Stok", "columns": ["Ürün", "Adet", "Fiyat"], "rows": rows})], plan=plan, limit=120,
                done=lambda s: s.state["rows"] == [[a, new.get(k, b), c] for k, (a, b, c) in enumerate(rows)], right=("cell:*", "cell"))


@job("long")
def one_after_another(r: random.Random) -> Case:
    names = r.sample(("Yenile", "Dondur", "Hizala", "Çevir", "Kırp", "Ayır", "Birleştir", "Parlat", "Temizle"), 8)
    want = r.sample(names, 6)

    def plan(s: Screen) -> Iterator[Any]:
        for n in want:
            yield [click(f"button:{n}")]
    return Case("Şu düğmelere sırayla bas: " + ", ".join(want), [("page", "buttons", {"title": "Araçlar", "names": names, "broken": "", "error": ""})],
                done=lambda s: s.state["pressed"] == want, right=tuple(f"button:{n}" for n in want), plan=plan, limit=120)
