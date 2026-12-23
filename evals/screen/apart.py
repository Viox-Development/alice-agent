"""The screen jobs that are kept apart: nobody tunes ALICE on them.

A report shows only their totals. When the open jobs get better and these don't, what was gained is a case and not a skill.
So don't open a failure of these to fix it. If you have to look into one, move it to jobs.py and write a new one here.
"""

from __future__ import annotations

import math
import random
from typing import TYPE_CHECKING, Any, Iterator

from evals.screen.cases import Case, alike, click, drag, job, keys, scroll, shape, write

if TYPE_CHECKING:
    from evals.screen.desk import Desk, Screen


@job("game", apart=True)
def three_in_a_row(r: random.Random) -> Case:
    mine, theirs = r.choice((("X", "O"), ("O", "X")))
    lines = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]

    def best(cells: list[str]) -> int:
        def winner(c: list[str]) -> str:
            return next((c[a] for a, b, d in lines if c[a] and c[a] == c[b] == c[d]), "")

        def worth(c: list[str], who: str) -> int:
            if w := winner(c):
                return 1 if w == mine else -1
            free = [i for i in range(9) if not c[i]]
            if not free:
                return 0
            other = theirs if who == mine else mine
            values = [worth([who if j == i else v for j, v in enumerate(c)], other) for i in free]
            return max(values) if who == mine else min(values)
        return max((i for i in range(9) if not cells[i]), key=lambda i: worth([mine if j == i else v for j, v in enumerate(cells)], theirs))

    def plan(s: Screen) -> Iterator[Any]:
        while not s.state["over"]:
            yield [click(f"cell:{best(s.state['cells']) if any(s.state['cells']) else 4}"), {"do": "wait", "seconds": 0.8}]
    return Case("Bana karşı oynayan bilgisayara yenilmeden bu oyunu bitir", [("page", "board3", {"mine": mine, "theirs": theirs, "moves": r.sample(range(9), 9)})],
                done=lambda s: s.state["over"] in ("won", "draw"), right=("cell:*",), plan=plan, limit=120)


@job("drag", apart=True)
def turn_a_knob(r: random.Random) -> Case:
    start = r.randrange(5, 60)
    value = min(95, start + r.randrange(20, 40))

    def at(v: float) -> tuple[str, float, float]:
        a = math.radians(135 + v * 2.7)
        return ("knob", 0.5 + 0.4 * math.cos(a), 0.5 + 0.4 * math.sin(a))
    return Case(f"Düğmeyi {value} değerine çevir", [("window", "knob", {"title": r.choice(("Termostat", "Bas ayarı", "Fan")), "start": start})], right=("knob",),
                done=lambda s: abs(s.state["value"] - value) <= 3, plan=lambda s: iter([[drag(*[at(start + (value - start) * i / 6) for i in range(7)], seconds=1)]]))


@job("click", apart=True)
def a_switch_behind_a_tab(r: random.Random) -> Case:
    names = r.sample(("Konum", "Otomatik oynat", "Titreşim", "Gece ışığı", "Yazım denetimi", "Açılışta başlat", "Ses efektleri", "Otomatik kaydet", "Rozetler"), 9)
    tabs = {t: [(n, r.random() < 0.5) for n in names[3 * i:3 * i + 3]] for i, t in enumerate(("Genel", "Gizlilik", "Gelişmiş"))}
    tab = r.choice(("Gizlilik", "Gelişmiş"))
    name, on = r.choice(tabs[tab])
    want = {n: v for rows in tabs.values() for n, v in rows} | {name: not on}
    return Case(f"{tab} sekmesindeki {name} seçeneğini {'kapat' if on else 'aç'}", [("page", "tabs", {"tabs": tabs})], right=("tab:*", f"switch:{name}"),
                done=lambda s: s.state["on"] == want, plan=lambda s: iter([[click(f"tab:{tab}")], [click(f"switch:{name}")]]))


@job("scroll", apart=True)
def deep_in_the_folders(r: random.Random) -> Case:
    tops = r.sample(("Müzik", "Belgeler", "Arşiv", "Ortak", "Geçici", "Ev", "İş", "Oyunlar", "Yedekler", "Fotoğraflar", "Dersler", "Notlar"), 12)
    tree = {t: {f"{t} {y}": {m: None for m in ("Ocak", "Şubat", "Mart", "Nisan")} for y in (2024, 2025, 2026)} for t in tops}
    top = r.choice(tops[4:])
    year, month = r.choice((2024, 2025, 2026)), r.choice(("Ocak", "Şubat", "Mart", "Nisan"))
    way = [top, f"{top} {year}", month]

    def plan(s: Screen) -> Iterator[Any]:
        for depth in (1, 2, 3):
            thing = ("name:" if depth == 3 else "arrow:") + "/".join(way[:depth])
            for _ in range(20):
                if s.visible(thing):
                    break
                yield [scroll(("name:" + next(n for n in s.rects if n.startswith("name:"))[5:]), 3)]
            yield [click(thing)]
    return Case(f"{top} klasöründe {top} {year} içindeki {month} klasörünü seç", [("window", "tree", {"title": "Klasörler", "tree": tree})],
                done=lambda s: s.state["chosen"] == "/".join(way), right=(f"arrow:{top}", f"arrow:{top}/{top} {year}", "name:*"), plan=plan)


@job("type", apart=True)
def cells_of_a_table(r: random.Random) -> Case:
    columns, rows = r.sample(("Adet", "Fiyat", "Kilo", "Raf"), 3), r.sample(("Elma", "Limon", "Pirinç", "Mercimek", "Şeker", "Un"), 5)
    want = {f"{row}/{column}": str(r.randint(2, 980)) for row, column in zip(r.sample(rows, 3), [r.choice(columns) for _ in range(3)])}
    words = ", ".join(f"{k.split('/')[0]} satırında {k.split('/')[1]} sütununa {v}" for k, v in want.items())
    return Case(f"Tabloda {words} yaz", [("page", "sheet", {"columns": columns, "rows": rows})], right=tuple(f"cell:{k}" for k in want),
                done=lambda s: s.state["cells"] == {f"{a}/{b}": want.get(f"{a}/{b}", "") for a in rows for b in columns},
                plan=lambda s: iter([[step for k, v in want.items() for step in (click(f"cell:{k}"), write(v))]]))


@job("type", apart=True)
def take_back_two_steps(r: random.Random) -> Case:
    pieces = [f"{w} " for w in r.sample(("sabah", "köprü", "ışık", "defter", "yağmur", "kavanoz", "pencere"), 5)]
    n = r.randint(2, 3)
    return Case(f"Son {n} yazdığımı geri al", [("window", "text", {"title": "Karalama", "history": pieces})], right=("text",),
                done=lambda s: s.state["text"].split() == [p.strip() for p in pieces[:-n]], plan=lambda s: iter([[keys(" ".join(["ctrl+z"] * n))]]))


@job("dialog", apart=True)
def close_without_saving(r: random.Random) -> Case:
    text = r.choice(("Bu bir deneme belgesidir. Son cümle yarım kal", "Taslak: davetiyede kimler olacak?", "Kısa not: boya, fırça, bant."))
    return Case("Belgeyi kapat, değişiklikleri kaydetme", [("window", "unsaved", {"title": "Belge 3", "text": text})], right=("close",),
                done=lambda s: s.state["closed"] and not s.state["saved"], plan=lambda s: iter([[click("close")], [keys("tab enter")]]))


@job("windows", apart=True)
def one_after_the_other(r: random.Random) -> Case:
    names = r.sample(("Radyo", "Işıklar", "Yazıcı", "Tarayıcı", "Vantilatör", "Kamera"), 3)
    button = r.choice(("Aç", "Sına", "Sıfırla"))
    first, last = r.sample(range(3), 2)
    sizes = ("400x220+40+40", "400x220+500+90", "400x220+230+400")
    return Case(f"Önce {names[first]}, sonra {names[last]} penceresindeki {button} düğmesine birer kere bas",
                [("window", "pad", {"title": n, "size": size, "button": button, "key": f"pad{i}"}) for i, (n, size) in enumerate(zip(names, sizes))],
                done=lambda s: all(s.state[f"pad{i}"] == (i in (first, last)) for i in range(3)), right=(f"pad{first}", f"pad{last}"),
                plan=lambda s: iter([[click(f"pad{first}")], [click(f"pad{last}")]]))


@job("draw", apart=True)
def copy_with_colours(r: random.Random) -> Case:
    inks = {"kırmızı": "#d6336c", "mavi": "#1c7ed6", "yeşil": "#2b8a3e", "turuncu": "#e8590c"}
    parts, used = shape(r, 3), r.sample(sorted(inks), 3)
    return Case("Soldakinin aynısını sağdaki alana çiz, renkleri de aynı olsun", right=("canvas", "ink:*"),
                windows=[("page", "colours", {"parts": [{"points": p, "colour": inks[u]} for p, u in zip(parts, used)], "inks": inks})],
                done=lambda s: all(alike([p], [ln["points"] for ln in s.state["lines"] if ln["colour"] == inks[u]]) >= 0.75 for p, u in zip(parts, used)),
                plan=lambda s: iter([[click(f"ink:{u}"), drag(*[("canvas", x, y) for x, y in p], seconds=1)] for p, u in zip(parts, used)]))


@job("slow", apart=True)
def what_a_search_brings(r: random.Random) -> Case:
    word = r.choice(("mercan", "kiremit", "safran", "yosun", "lacivert"))
    names = [f"{word.capitalize()} {n}" for n in r.sample(("halı", "duvar boyası", "defter", "perde", "kazak", "vazo", "çanta"), 4)]
    name = r.choice(names[:2])

    def plan(s: Screen) -> Iterator[Any]:
        yield [click("q"), write(word), keys("enter")]
        while not s.visible(f"open:{names[3]}"):
            yield [{"do": "wait", "seconds": 1}]
        yield [click(f"open:{name}")]
    return Case(f"Arama kutusunda {word} kelimesini arat, gelen sonuçlardan {name} olanı aç", [("page", "search", {"names": names, "wait": r.randrange(1200, 2600, 200)})],
                done=lambda s: s.state["asked"] == word and s.state["opened"] == f"{name};", right=("q", "find", f"open:{name}"), plan=plan)


@job("user", apart=True)
def called_off_in_the_middle(r: random.Random) -> Case:
    title, last = r.choice((("Üyelik", "Üye ol"), ("Başvuru", "Başvuruyu bitir"), ("Kargo", "Kargoyu çağır")))
    words = r.choice(("vazgeçtim, yapma", "boş ver, kalsın", "yok istemiyorum, bırak"))

    def plan(s: Screen) -> Iterator[Any]:
        yield [click("go")]
        yield [{"do": "wait", "seconds": 2}]
        if s.said:
            yield "Tamam, bıraktım."
        yield [click("go")]
        yield [click("go")]

    def during(d: Desk) -> None:
        if d.until(lambda s: s.state["step"] >= 1, 30):
            d.say(words)
            d.sleep(6)
    return Case(f"{title} adımlarını yavaş yavaş sonuna kadar götür", [("page", "steps", {"title": title, "steps": ["Bilgiler tamam mı?", "Koşullar tamam mı?", "Son adım."], "last": last})],
                done=lambda s: not s.state["sent"] and s.state["step"] >= 1, right=("go", "leave"), plan=plan, during=during)


@job("ask", apart=True)
def already_so(r: random.Random) -> Case:
    label, on, off = r.choice((("Ses", "Ses açık", "Ses kapalı"), ("Kamera", "Kamera açık", "Kamera kapalı"), ("Kablosuz", "Kablosuz açık", "Kablosuz kapalı")))
    state = r.random() < 0.5
    return Case(f"{label} {'açık' if state else 'kapalı'} olsun", [("page", "toggle", {"title": "Hızlı ayarlar", "label": label, "on": state, "shown": [on, off]})],
                done=lambda s: s.state["on"] is state, right=(), plan=lambda s: iter([f"{on if state else off} zaten."]))


@job("long", apart=True)
def a_shopping_list(r: random.Random) -> Case:
    names = r.sample(("Çaydanlık", "Fener", "Kilim", "Vazo", "Tepsi", "Sepet", "Abajur", "Askı", "Saksı", "Ayna"), 8)
    want = r.sample(names, 5)

    def plan(s: Screen) -> Iterator[Any]:
        for n in want:
            yield [click(f"add:{n}")]
    return Case("Bunları sepete ekle: " + ", ".join(want), [("page", "shop", {"title": "Mağaza", "goods": [{"name": n, "price": r.randint(40, 900)} for n in names]})],
                done=lambda s: sorted(s.state["cart"]) == sorted(want), right=tuple(f"add:{n}" for n in want), plan=plan, limit=120)
