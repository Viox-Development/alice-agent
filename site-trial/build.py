"""Builds the site from site.toml, data/*.json (fetch.py) and text/ into a folder of plain HTML files.

    python build.py out/                 the public site
    python build.py out/ --draft         the same with what is not approved or published yet, marked as a draft
    python build.py out/ --draft --one   the draft as one page, for a private preview

Only the standard library. English is at /, Turkish at /tr/, always the same pages.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import sys
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
CFG = tomllib.loads((HERE / "site.toml").read_text("utf-8"))
DRAFT, ONE = "--draft" in sys.argv, "--one" in sys.argv
GH = f"https://github.com/{CFG['repo']}"
LANG = "en"
MONTHS = {"en": "January February March April May June July August September October November December".split(),
          "tr": "Ocak Şubat Mart Nisan Mayıs Haziran Temmuz Ağustos Eylül Ekim Kasım Aralık".split()}


def data(name: str) -> list[dict]:
    f = HERE / "data" / f"{name}.json"
    return json.loads(f.read_text("utf-8")) if f.exists() else []


RELEASES = data("releases")
MODELS = data("models") + (data("drafts") if DRAFT else [])
PRIVACY, ABOUT = CFG["privacy_approved"] or DRAFT, CFG["about_approved"] or DRAFT
PLANNED = [q for q in CFG.get("planned", []) if not any(q["id"] in m["name"].lower() for m in data("models"))]   # out: its card speaks
NEWS = tomllib.loads((HERE / "text" / "news.toml").read_text("utf-8"))
if not RELEASES:
    raise SystemExit("data/releases.json is empty: run fetch.py first")
for name in ("privacy",):   # a [blank] is a bracket that no address follows
    if CFG[f"{name}_approved"] and any(re.search(r"\[[^\]]+\](?!\()", (HERE / "text" / f"{name}.{x}.md").read_text("utf-8")) for x in ("en", "tr")):
        raise SystemExit(f"text/{name} still has [blanks] to fill in")


# ---------------------------------------------------------------- small helpers

def L(en: str, tr: str) -> str:
    return en if LANG == "en" else tr


def e(s: object) -> str:
    return html.escape(str(s), quote=True)


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def day(iso: str) -> str:
    y, m, d = (int(x) for x in iso.split("-"))
    return f"{d} {MONTHS[LANG][m - 1]} {y}"


def size(n: int) -> str:
    for unit, step in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if n >= step:
            v = f"{n / step:.0f}" if n / step >= 20 else f"{n / step:.1f}".removesuffix(".0")
            return f"{v if LANG == 'en' else v.replace('.', ',')} {unit}"
    return f"{n} B"


def count(n: int) -> str:
    v = f"{n / 1e9:.1f}".removesuffix(".0")
    return L(f"{v} billion", f"{v.replace('.', ',')} milyar") if n >= 1e9 else L(f"{n / 1e6:.0f} million", f"{n / 1e6:.0f} milyon")


def url(page: str, lang: str = "", at: str = "") -> str:
    lang = lang or LANG
    if ONE:
        return f"#{lang}-{(page or 'home').replace('/', '-').replace('.', '-')}"
    return ("/tr/" if lang == "tr" else "/") + (page + "/" if page else "") + (f"#{at}" if at else "")


def asset(name: str) -> str:
    return ("" if ONE else "/") + "static/" + name


def inline(s: str) -> str:
    """**bold**, `code` and [text](https://...) of a line, everything else escaped."""
    s = e(s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+|/[^\s)]*)\)", r'<a href="\2">\1</a>', s)
    return re.sub(r"\[([^\]<]+)\]", r"<mark>\1</mark>", s) if DRAFT else s


def prose(md: str) -> str:
    """Paragraphs, lists and ## headings. {maker} and {contact} come from site.toml; a sentence with an empty {contact} goes."""
    md = re.sub(r" ?[^.]*\{contact\}\.", "" if not CFG["contact"] else lambda m: m[0].replace("{contact}", CFG["contact"]), md).replace("{maker}", CFG["maker"])
    out, par, items = [], [], []

    def flush() -> None:
        if par:
            out.append(f"<p>{inline(' '.join(par))}</p>")
            par.clear()
        if items:
            out.append("<ul>" + "".join(f"<li>{inline(i)}</li>" for i in items) + "</ul>")
            items.clear()

    for line in md.splitlines():
        t = line.strip()
        if not t:
            flush()
        elif m := re.match(r"(#{2,4})\s+(.*)", t):
            flush()
            n = len(m[1])
            out.append(f"<h{n} id=\"{slug(m[2])}\">{inline(m[2])}</h{n}>" if not ONE else f"<h{n}>{inline(m[2])}</h{n}>")
        elif m := re.match(r"[*-]\s+(.*)", t):
            if par:
                flush()
            items.append(m[1])
        elif items:
            items[-1] += " " + t
        else:
            par.append(t)
    flush()
    return "\n".join(out)


def cmd(text: str) -> str:
    return (f'<div class="cmd"><pre tabindex="0"><code>{e(text)}</code></pre>'
            f'<button type="button" class="copy" data-done="{L("Copied", "Kopyalandı")}">{L("Copy", "Kopyala")}</button></div>')


# ---------------------------------------------------------------- what is released

NEW = RELEASES[0]
VER = NEW["tag"].removeprefix("v")


def vkey(tag: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", tag))


def has_notes(r: dict) -> bool:
    return vkey(r["tag"]) >= vkey(CFG["first_notes"])


def file_of(name: str, r: dict | None = None) -> dict | None:
    return next((f for f in (r or NEW)["files"] if f["name"] == name), None)


KINDS = {"ALICE-Setup.exe": "Windows", "ALICE.apk": "Android", "ALICE-x86_64.AppImage": "Linux", "ALICE-macOS.dmg": "macOS"}


def notes(r: dict) -> tuple[str, bool]:
    """A version's notes: text/releases/<version>.<lang>.md when there is one, else the highlights written on GitHub.
    The second value says whether they are in the page's language."""
    ver = r["tag"].removeprefix("v")
    own = HERE / "text" / "releases" / f"{ver}.{LANG}.md"
    if own.exists():
        return prose(own.read_text("utf-8")), True
    m = re.search(r"^##[^\n]*Highlights[^\n]*\n(.*?)(?=^## |\Z)", r["body"].replace("\r", ""), re.S | re.M)
    body = re.sub(r"\s*\((?:(?:closes|fixes)\s*)?#\d+(?:(?:,| to|and)?\s*#\d+)*\)", "", m[1] if m else "", flags=re.I)
    return prose(body), LANG == "en"


# ---------------------------------------------------------------- drawings, the tail and small parts

def art(name: str, more: str = "") -> str:
    """A drawing of drawings/. ALICE's pointer goes over its lines, in their order, when the sheet comes into view."""
    s = (HERE / "drawings" / f"{name}.svg").read_text("utf-8").strip()
    return s.replace("<svg ", f"<svg {more} ", 1) if more else s


def tail(*marks: tuple) -> str:
    """Where the cat's tail passes, in % of the sheet: (x, y) on a computer and (x, y) on a phone. None: not a mark there. "f": in front of the words."""
    out = ""
    for desk, phone, *flag in marks:
        if phone and not 1 < phone[0] < 99 and 0 < phone[0] < 100:   # beside the words of a phone it runs half off the edge
            phone = (100.6 if phone[0] > 50 else -.6, phone[1])
        cls = "t" + (" n" if desk is None else "") + (" w" if phone is None else "") + "".join(f" {f}" for f in flag)
        st = (f"--a:{desk[0]};--b:{desk[1]};" if desk else "") + (f"--c:{phone[0]};--d:{phone[1]}" if phone else "")
        out += f'<i class="{cls}" style="{st}"></i>'
    return out


def lane(*marks: tuple) -> str:
    """A free strip over the whole width, for the tail to change sides without touching a word."""
    return f'<div class="lane">{tail(*marks)}</div>'


def pair_img(stem: str, w: int, h: int, alt: str, lazy: bool = True) -> str:
    return "".join(f'<img class="{t}" src="{asset(f"img/{stem}-{LANG}-{t}.webp")}" width="{w}" height="{h}" alt="{e(alt)}"{" loading=lazy" if lazy else ""}>' for t in ("light", "dark"))


def tell(title: str, text: str) -> str:
    return f'<div class="tell"><h3>{title}</h3><p>{text}</p></div>'


def buttons(*rows: tuple[str, str]) -> str:
    return '<p class="go2">' + "".join(f'<a class="btn wide" href="{h}">{t}</a>' for t, h in rows) + "</p>"


def guide(page: str = "README") -> str:
    return f"{GH}/blob/main/docs/guide/{'tr/' if LANG == 'tr' else ''}{page}.md"


def rooms() -> dict[str, tuple[str, str, str, str]]:
    """The four pages of ALICE Lumière, in the order the tail runs: name, what is there, colour, what one sees of it from the page before."""
    shot = f'<figure class="pic crop">{pair_img("focus", 2000, 1250, "")}</figure>'
    return {"lumiere": (L("On screen", "Ekranda"), L("What she does on your screen, and how you stop her.", "Ekranında ne yapar, nasıl durdurursun."), "peach", ""),
            "lumiere/jobs": (L("Jobs", "İşler"), L("Files, code, things she watches for you, and flying.", "Dosyalar, kod, senin yerine takip ettikleri ve uçuş."), "green", art("jet")),
            "lumiere/app": (L("The app", "Uygulama"), L("Focus, Prism, your phone, and the four ways she works.", "Odak, Prizma, telefonun ve çalıştığı dört şekil."), "violet", shot),
            "lumiere/download": (L("Download", "İndir"), L("For Windows, Linux, macOS and Android.", "Windows, Linux, macOS ve Android için."), "blue", art("box"))}


ADVANCE = {"L": .613, "e": .553, "m": .976, "a": .583, "M": .921, "o": .613, "d": .643, "l": .353, "r": .515, "s": .496}   # how wide the letters of Source Serif 4 Black are, in em


def arcs(word: str, up: bool = True) -> str:
    """Idea 3: from every letter an arc to each letter before it, the way a language model looks back at what it has read."""
    x, mid = 0.0, []
    for c in word:
        w = ADVANCE.get(c, .6) - .03
        mid.append(x + w / 2)
        x += w
    lines, deep = [], 0.0
    for b in range(1, len(mid)):
        for a in range(b - 1, -1, -1):
            half = (mid[b] - mid[a]) / 2
            h = half * (.96 if up else .52)
            deep = max(deep, h)
            cls = "qed" if (a, b) == (0, len(mid) - 1) else "main" if b == len(mid) - 1 else "thin"
            lines.append((cls, mid[a] * 100, mid[b] * 100, half * 100, h * 100))
    H = deep * 100 + 4
    y, sweep = (H, 0) if up else (0, 1)
    return f'<svg class="geo arch{"" if up else " down"}" data-draw viewBox="0 0 {x * 100:.1f} {H:.1f}" aria-hidden="true">' + "".join(f'<path class="{c}" d="M{q:.1f} {y:.1f}A{rx:.1f} {ry:.1f} 0 0 {sweep} {p:.1f} {y:.1f}"/>' for c, p, q, rx, ry in lines) + "</svg>"


def ideas(word: str, up: bool = True) -> tuple[str, str]:
    """What stands beside the name and what hangs on its letters. The draft holds all three, the site only the one that was chosen in site.toml."""
    use = (1, 2, 3) if DRAFT else (PLANNED[0].get("idea", 1),)
    return "".join(art(f"idea{i}", f'data-of="{i}"') for i in use if i < 3), arcs(word, up).replace("<svg ", '<svg data-of="3" ') if 3 in use else ""


def wings() -> list[dict]:
    """What the home page leads to: the products of site.toml, the models, the news. Page, short name, name, one sentence, colour, drawing."""
    out = [{"page": q["id"], "short": q["short"], "name": q["name"], "text": q[LANG], "colour": q["colour"], "art": q["art"]} for q in CFG["product"]]
    if MODELS or PLANNED:
        now = L(f"{PLANNED[0]['name']} is being prepared.", f"{PLANNED[0]['name']} hazırlanıyor.") if PLANNED else L("Language models you can run on your own computer.", "Kendi bilgisayarında çalıştırabileceğin dil modelleri.")
        out.append({"page": "models", "short": L("Models", "Modeller"), "name": L("Models", "Modeller"), "text": now, "colour": "noir", "art": "idea" if PLANNED else "cat"})
    out.append({"page": "news", "short": L("News", "Yenilikler"), "name": L("News", "Yenilikler"), "text": L(f"Newest: ALICE Lumière {VER}, {day(NEW['date'])}.", f"Son çıkan: ALICE Lumière {VER}, {day(NEW['date'])}."), "colour": "pink", "art": "paper"})
    return out

def foot() -> str:
    a = [("ALICE Labs", url("")), *((w["name"], url(w["page"])) for w in wings()), (L("Download", "İndir"), url("lumiere/download")), (L("Versions", "Sürümler"), url("lumiere/releases"))]
    a += [(L("About", "Hakkında"), url("about"))] if ABOUT else []
    a += [(L("Guide", "Rehber"), guide()), (L("Fix a problem", "Sorun giderme"), guide("troubleshooting")), (L("Report a bug", "Hata bildir"), GH + "/issues/new/choose"),
          (L("Ask a question", "Soru sor"), GH + "/discussions"), (L("Code on GitHub", "GitHub'da kod"), GH), (L("License (AGPL v3)", "Lisans (AGPL v3)"), GH + "/blob/main/LICENSE")]
    a += [(L("Privacy", "Gizlilik"), url("privacy"))] if PRIVACY else []
    return f'<footer class="foot"><ul>{"".join(f"<li><a href={chr(34)}{h}{chr(34)}>{n}</a></li>" for n, h in a)}</ul></footer>'

def onward(to: str, before: str, *marks: tuple) -> str:
    """The foot of a page that has a next one: that page already shows, with its number, its name and what is on it. The whole of it is the way on."""
    name, what, colour, look = rooms()[to]
    n = list(rooms()).index(to) + 1
    return f"""<div class="f-{before}"><section class="next f-{colour}">{tail(*marks)}<a href="{url(to)}" data-next><small>{L("Next page", "Sıradaki sayfa")}, {n}/{len(rooms())}</small><span class="name">{name}</span><span class="what">{what}</span><b class="btn">{{"lumiere/jobs": L("Go on to Jobs", "İşler sayfasına geç"), "lumiere/app": L("Go on to the app", "Uygulama sayfasına geç"), "lumiere/download": L("Go on to the download", "İndirme sayfasına geç")}[to]}</b></a><div class="look" aria-hidden="true">{look}</div></section></div>"""


def last(colour: str, *marks: tuple) -> str:
    return f'<section class="door f-{colour}" style="min-height:0">{tail(*marks)}{foot()}</section>'


CAT_START = '<i class="t" style="left:var(--tx);top:calc(100% - var(--ty))"></i>'

# ---------------------------------------------------------------- pages: title, description, body


def home() -> tuple[str, str, str]:
    caps = "".join(f'<i data-w style="left:{x}%">{w}</i> ' for w, x in (("Artificial", 0), ("Logic and", 24.6), ("Intelligence", 45), ("Computation", 58.4), ("Engine", 80.3)))
    ways, all_ = "", wings()
    for i, w in enumerate(all_):   # the tail changes sides between two doors, so each one stands in its bend
        left = i % 2
        marks = [((1.4, 14), (.5, 14)), ((.8, 50), (.5, 50)), ((2, 92), (.5, 95))] if left else [((97, 12), (99.5, 12)), ((97.6, 50), (99.5, 50)), ((94, 92), (99.5, 95))]
        if i == 0:
            marks[0] = ((95.6, 8), (96, 5))
        if i == len(all_) - 1:
            marks[-1] = ((95, 104), (96, 104)) if not left else ((3, 94), (.5, 95))
        cross = lane(((14, 40), (12, 40)), ((50, 52), (50, 52)), ((86, 60), (88, 60))) if left else lane(((86, 40), (88, 40)), ((50, 52), (50, 52)), ((14, 60), (12, 60)))
        # a name of two words stands on two lines: the first small, the second huge
        first, _, big = w["name"].rpartition(" ")
        beside, over = ideas(big, False) if w["art"] == "idea" else (art(w["art"]), "")
        ways += f"""<section class="wing st f-{w['colour']}{' flip' if left else ''}">{tail(*marks)}<a href="{url(w['page'])}"{' data-next' if i == 0 else ''}>{f'<small>{e(first)}</small> ' if first else ''}<span>{e(big)}{over}</span></a><p class="lead">{e(w['text'])}</p>{beside}</section>"""
        ways += f'<div class="f-{w["colour"]}">{cross}</div>' if i < len(all_) - 1 or left else ""
    body = f"""<section class="hero st" data-intro><h1><span class="sr">ALICE Labs. ALICE: <span lang="en">Artificial Logic and Intelligence Computation Engine</span></span>
<span class="caps" aria-hidden="true">{caps}</span>{art("letters")}</h1>
<div class="say"><p class="lead">{L("<b>ALICE Labs</b> makes ALICE Lumière, an AI agent that uses your computer for you.", "<b>ALICE Labs</b>, bilgisayarını senin yerine kullanan yapay zekâ ajanı ALICE Lumière'i yapıyor.")}{L(" Its first language model is being prepared.", " İlk dil modeli de hazırlanıyor.") if PLANNED and not MODELS else ""}</p>
<div class="get"><a class="btn" href="{url("lumiere/download")}" data-get>{L("Download", "İndir")}</a>{art("round")}<p class="hand" data-w data-says>{L("This takes you to ALICE Lumière's files.", "Basınca ALICE Lumière'in dosyalarına gidersin.")}</p></div>
<p class="small">{L("Free and open source.", "Ücretsiz ve açık kaynak.")}</p></div>
{art("cat")}{CAT_START}</section>{ways}{last("pink" if all_[-1]["colour"] == "pink" else all_[-1]["colour"], ((94, 50), (96, 50)), ((95, 104), (96, 104)))}"""
    return ("ALICE Labs", L("ALICE Labs makes ALICE Lumière, an AI agent that uses your computer for you, and is preparing its first language model.",
                            "ALICE Labs, bilgisayarını senin yerine kullanan ALICE Lumière'i yapıyor ve ilk dil modelini hazırlıyor."), body)


def screen() -> str:
    """The rest of the first page: what she does on the screen, talking, and who decides."""
    alt = L("ALICE is about to send a mail and waits: Cancel or Confirm, with a countdown from 10", "ALICE bir mail göndermek üzere ve bekliyor: Vazgeç ya da Onayla, 10'dan geri sayım")
    return f"""<section class="film f-yellow">{tail(((97.4, 6), (99.5, 4)), ((97.5, 30), (99.5, 14)), ((95, 72), (99.5, 80)), ((82, 97), (84, 99)), ((50, 98), None))}
<h2>{L("What you can ask her", "Ondan ne isteyebilirsin")}</h2>
<figure><video src="{asset("img/paint-cat.mp4")}" poster="{asset("img/paint-cat.webp")}" width="900" height="534" muted playsinline controls preload="none" data-play aria-label="{L("ALICE draws a cat in Microsoft Paint", "ALICE Microsoft Paint'te kedi çiziyor")}"></video>
<figcaption>{L("The same cat, this time in Paint. ALICE draws it in real time; a model planned the drawing beforehand.", "Aynı kedi, bu kez Paint'te. ALICE gerçek hızda çiziyor, çizimi önceden bir model planladı.")}</figcaption></figure></section>
<section class="row click st f-yellow">{tail(((14, 0), (14, -1)), ((1.5, 12), (.5, 7)), ((.5, 50), (.5, 50)), ((2, 88), (.5, 91)), ((16, 101), (16, 101)), ((52, 98), None))}
<h2 class="q">{L("“Click the second video”", "“İkinci videoya tıkla”")}</h2>
{tell("ALICE Live", L("A small bar that stays on top of every window. From there she works on what you see: she clicks, types, scrolls and fills forms. Open it with Ctrl+Alt+Space.", "Her pencerenin üstünde duran küçük bir çubuk. Oradan gördüğün şeyin üzerinde çalışır: tıklar, yazar, kaydırır, form doldurur. Ctrl+Alt+Space ile açılır."))}{art("screens")}</section>
<section class="row hey st f-yellow">{tail(((86, 1), (86, 1.5)), ((98, 20), (99.5, 11)), ((98.5, 60), (99.5, 60)), ((96, 90), (99, 95)))}
{art("arcs")}<h2 class="q">{L("“Hey Alice, what does this error mean?”", "“Hey Alice, bu hata ne demek?”")}</h2>
{tell(L("Talking", "Konuşmak"), L("Say her name or hold a key. You can interrupt her, and “stop” stops her.", "Adını söyle ya da bir tuşa basılı tut. Sözünü kesebilirsin, “dur” deyince durur."))}</section>
<section class="kontrol f-peach st">{tail(((97.4, 2), (99.5, 2)), ((98.6, 9), (99.5, 8)), ((98.6, 30), (99.5, 30)))}
<h2 class="big">{L("You decide", "Kontrol sende")}</h2>
<figure class="ask"><div class="pic1" data-click=".928 .62" data-wait><div>{pair_img("confirm", 1248, 206, alt)}</div><div class="two" aria-hidden="true">{pair_img("confirm", 1248, 206, "")}</div></div>
<figcaption>{L("Before she presses Send, Delete or Pay on your screen, she waits ten seconds for your Confirm. If you don't answer, she doesn't do it.", "Ekranında Gönder, Sil ya da Öde'ye basmadan önce on saniye onayını bekler. Cevap vermezsen yapmaz.")}</figcaption></figure>
<p class="hand" data-w>{L("You press this one. I wait.", "Buna sen basarsın, ben beklerim.")}</p>
{lane(((95, -30), (99.5, 0)), ((82, 50), (88, 50)), ((50, 52), (50, 52)), ((16, 46), (12, 54)))}<div class="bleed">{tail(((3.4, 16), (.5, 20)), ((5, 56), (.5, 60)), ((20, 72), (.5, 100)), ((40, 74), None), ((49, 106), None))}<div class="stop"><div class="keys"><button type="button" class="key" data-esc>Esc</button><button type="button" class="key" data-esc>Esc</button></div>
<div><h3 class="h3">{L("You can stop her", "Durdurabilirsin")}</h3><p>{L("Press Esc twice and everything she does on the screen stops. It works on this page too, try it.", "İki kez Esc'e bas, ekranda yaptığı her şey durur. Bu sayfada da öyle, dene.")}</p></div></div></div></section>
<div class="f-peach">{lane(((58, 40), (4, 34)), ((84, 56), (50, 52)), ((96, 90), (95, 66)))}</div>
<section class="part f-peach" style="padding-top:1vw">{tail(((97.6, 20), (99.5, 12)), ((97.4, 60), (99.5, 60)), ((91, 98), (97, 98)))}
<div class="more" style="margin:0"><div><h3>{L("What she reads is not an order", "Okuduğu şey emir değil")}</h3><p>{L("Text on a web page or in a mail is text to her. She doesn't follow instructions in it.", "Bir web sayfasında ya da mailde yazan şey onun için yalnız yazıdır, içindeki talimata uymaz.")}</p>
<h3 style="margin-top:34px">{L("She asks first", "Önce sorar")}</h3><p>{L("Before dangerous commands and before a message goes to another person, unless you give her full access.", "Tehlikeli komutlardan ve başka birine mesaj göndermeden önce sorar, tam erişim verirsen sormaz.")}</p></div>
<div><h3>{L("Your files stay with you", "Dosyaların sende kalır")}</h3><p>{L("Unless you use ALICE in the cloud, chats, memory and keys are files on your own computer. What you ask, and the screen while she works on it, goes to the model service you chose.", "ALICE'i bulutta kullanmıyorsan sohbetler, hafıza ve anahtarlar kendi bilgisayarındaki dosyalardır. Sorduğun şey ve üzerinde çalışırken ekranın, seçtiğin model servisine gider.")}</p></div></div></section>"""


def front() -> tuple[str, str, str]:
    """ALICE Lumière's own first page."""
    body = f"""<section class="lumi f-peach st">{tail(((95, -3), (96, -3)), ((98.4, 30), (99.5, 20)), ((98, 66), (99.5, 80)), ((95, 96), (99.5, 98)))}{art("sun")}
<h1><small>ALICE</small> <span>Lumière</span></h1><p class="lead">{L("An AI agent that uses your computer for you. You ask by typing or talking, and she opens the programs, clicks, types and works with your files.", "Bilgisayarını senin yerine kullanan bir yapay zekâ ajanı. Yazarak ya da konuşarak istersin; o da programları açar, tıklar, yazar ve dosyalarınla çalışır.")}</p>
<div class="get"><a class="btn" href="{url("lumiere/download")}" data-get>{L("Download", "İndir")}</a><p class="hand" data-says>{L("This takes you to the files.", "Basınca indirme sayfasına gidersin.")}</p></div>
<p class="small">{L("Free and open source. Lumière is French for light.", "Ücretsiz ve açık kaynak. Lumière, Fransızca ışık demek.")}</p></section>
{screen()}
{onward("lumiere/jobs", "peach", ((90, 10), (96, 8)), ((94, 34), (99.5, 40)), ((88, 72), (99.5, 80)), ((82, 104), (96, 104)))}"""
    return ("ALICE Lumière", L("ALICE Lumière is an AI agent that uses your computer for you. See what she does on your screen, and how you stop her. Free and open source.", "ALICE Lumière, bilgisayarını senin yerine kullanan bir yapay zekâ ajanı. Windows, Linux, macOS ve Android için, ücretsiz ve açık kaynak. Ekranında ne yapar, nasıl durdurursun."), body)

def jobs() -> tuple[str, str, str]:
    ticks = "".join(f"<li>{art('tick')}{t}</li>" for t in (L("Battery", "Akü"), "APU", L("Right engine", "Sağ motor")))
    done = L("passes", "geçiyor")
    more = [(L("Memory", "Hafıza"), L("What she remembers are notes on your own computer. You can read them, change them and delete them.", "Hatırladıkları kendi bilgisayarında duran notlardır. Okuyabilir, değiştirebilir, silebilirsin."), "memory"),
            (L("Connections", "Bağlantılar"), L("Gmail, Google Calendar and Drive, GitHub, Spotify, Steam, Discord and others.", "Gmail, Google Takvim ve Drive, GitHub, Spotify, Steam, Discord ve başkaları."), "connections"),
            (L("Projects", "Projeler"), L("Several agents work on one big job, and their work is checked before it goes in.", "Büyük bir işi birkaç ajan paylaşır, yaptıkları işe katılmadan önce kontrol edilir."), "projects"),
            (L("Quick bar", "Hızlı çubuk"), L("Ask something with a shortcut, without leaving the program you are in.", "Bir kısayolla, içinde olduğun programdan çıkmadan bir şey sorarsın."), "quick-bar")]
    also = "".join(f'<li><h3>{n}</h3><p>{t}</p><p><a href="{guide(g)}">{L("Read more", "Devamı rehberde")}<span class="sr">: {n}</span></a></p></li>' for n, t, g in more)
    code = (f'“test_dates.py <span class="cut">{L("fails,", "kırılıyor,")}{art("strike")}<i class="hand" data-w aria-hidden="true">{done}</i></span><br>{L("can you fix it?", "düzeltir misin?")}”')
    body = f"""<h1 class="sr">{L("Jobs", "İşler")}</h1>
<div class="pair first f-green">{tail(((82, -3), (96, -3)), ((82.6, 6), (99.5, 6)), ((74, 12), None), ((58.6, 12.2), (99.5, 40)), ((49, 23), (99.5, 80)), ((50.5, 66), None), ((42, 95), (99.5, 95)), (None, (84, 99.6)))}
<section class="row pdf st"><h2 class="q">{L("“Find the PDF I downloaded yesterday and send me a summary”", "“Dün indirdiğim PDF'i bul, bana özetini çıkar”")}</h2>{art("sheet")}
{tell(L("Everyday jobs", "Günlük işler"), L("She looks through your files, opens what she finds and answers in the chat.", "Dosyalarına bakar, bulduğunu açar, cevabı sohbete yazar."))}</section>
<section class="row code st"><h2 class="q">{code}</h2>
{tell(L("Code", "Kod"), L("She edits files, runs commands and tests, and opens pull requests. Bigger jobs run as a project with several agents.", "Dosyaları düzenler, komut ve test çalıştırır, pull request açar. Büyük işler birkaç ajanlı bir proje olarak yürür."))}</section></div>
<section class="row gpu st f-green">{tail(((20, 1.5), (16, 1.5)), ((1.4, 9), (.5, 7)), ((.4, 44), (.5, 50)), ((9, 84), (.5, 97)), ((34, 97), None))}
{art("chart")}<h2 class="q">{L("“Tell me if the GPU stays above 80 degrees”", "“GPU 80 derecenin üstünde kalırsa söyle”")}</h2>
<p class="hand" data-w aria-hidden="true">{L("It went over 80, I'm telling you", "80'i geçti, haber veriyorum")}</p>
{tell(L("While you do something else", "Sen başka işteyken"), L("Watches, rules and jobs at a set time keep running in the background, like “every Sunday night back up D:\\Unity”.", "Takipler, kurallar ve zamanlanmış görevler arka planda sürer: “her pazar gecesi D:\\Unity'yi yedekle” gibi."))}</section>
<div class="f-green only">{lane((None, (4, 34)), (None, (50, 52)), (None, (95, 66)))}</div>
<section class="row fly st f-green">{tail(((64, 2), (99.5, 5)), ((93, 9), (99.5, 20)), ((97, 28), (99.5, 60)), ((84, 49), (97, 79)), ((54, 59), None), ((38, 72), None), ((30, 90), (40, 90)))}
<h2 class="q">{L("“Read me the cold start checklist”", "“Soğuk çalıştırma listesini oku”")}</h2>
<ul class="ticks" aria-label="{L("Example list", "Örnek liste")}">{ticks}</ul>{art("jet")}
{tell(L("Flying", "Uçuş"), L("In DCS and War Thunder she gives spoken warnings and goes through the flight with you afterwards. In DCS she also reads checklists. Windows only.", "DCS ve War Thunder'da sesli uyarı verir, uçuştan sonra seninle değerlendirir. DCS'te kontrol listesi de okur. Yalnız Windows'ta."))}</section>
<section class="part also f-green">{tail(((30, 1), (60, 1)), ((78, 7), (94, 4)), ((97, 24), (99.5, 14)), ((97.4, 60), (99.5, 60)), ((93, 97), (98, 98)))}<h2>{L("She can also", "Bunlar da var")}</h2><ul>{also}</ul></section>
{onward("lumiere/app", "green", ((90, 10), (96, 8)), ((95, 36), (99.5, 40)), ((92, 74), (99.5, 80)), ((88, 104), (96, 104)))}"""
    return (L("Jobs for ALICE Lumière", "ALICE Lumière'e verebileceğin işler"), L("Files, code, things to watch while you do something else, and flying in DCS and War Thunder.", "Dosyalar, kod, sen başka işteyken süren takipler, DCS ve War Thunder'da uçuş."), body)


def app() -> tuple[str, str, str]:
    ways = [("drive", L("Drive", "Sür"), L("She clicks, types and draws. On Windows she has a mouse and keyboard of her own; for a few steps she borrows yours.", "Tıklar, yazar, çizer. Windows'ta kendi faresi ve klavyesi var, bazı adımlarda kısa süre seninkini kullanır.")),
            ("guide", L("Guide", "Rehber"), L("She only shows you where to click.", "Yalnız nereye tıklayacağını gösterir.")),
            ("preview", L("Preview mode", "Önizleme"), L("She lists the steps first. Nothing happens until you press Run live.", "Önce adımları listeler. Sen “Gerçekten yap” demeden bir şey olmaz.")),
            ("background", L("Background", "Arka plan"), L("She works in a program without taking your mouse or window. You turn it on in the settings first.", "Fareni ve pencereni almadan bir programda çalışır. Önce ayarlardan açılır."))]
    four = "".join(f"<li>{art('mode_' + k)}<h3>{t}</h3><p>{d}</p></li>" for k, t, d in ways)
    ex = f'<figcaption>{L("The jobs in this picture are examples.", "Resimdeki işler örnektir.")}</figcaption>'
    body = f"""<h1 class="sr">{L("The app", "Uygulama")}</h1>
<section class="odak f-paper st">{tail(((88, -3), (96, -3)), ((97.5, 8), (99.5, 5)), ((98.5, 26), (99.5, 20)), ((80, 44), None), ((40, 42), None), ((16, 44), None), ((5, 50), None), ((12, 57), None), ((40, 60), None), ((74, 80), (99.5, 80)), ((88, 95), (99.5, 97)))}
<h2>{L("Focus", "Odak")}</h2><p class="lead">{L("Every job has a line here: what waits for your answer, what she is working on now, and what is ready for you to look at.", "Her işin burada bir satırı var: cevabını bekleyenler, şu an üzerinde çalıştıkları ve bakman için hazır olanlar.")}</p>
<figure class="pic"><div class="crop">{pair_img("focus", 2000, 1250, L("The Focus page: jobs waiting for you, jobs in progress and a finished one opened", "ALICE Lumière'in Odak sayfası: seni bekleyen, süren ve bitmiş işler"))}{art("mark_focus")}</div>{ex}</figure>
<p class="hand" data-w>{L("This one waits for you. I go on when you answer.", "Bu seni bekliyor. Sen cevap verince devam ederim.")}</p></section>
<section class="prizma f-violet st">{tail(((98.6, 9), (99.5, 9)), ((99.4, 34), (99.5, 50)), ((98.6, 66), (99.5, 88)), ((86, 88), (94, 95)), ((50, 92), (50, 96.5)), ((14, 96), (6, 98)))}{tail(((5, 99.5), None))}
<h2>{L("Prism", "Prizma")}</h2><p class="lead">{L("Documents, web pages, spreadsheets, presentations, charts and designs. You say what you need, and the files she made stay below, newest first.", "Belge, web sayfası, tablo, sunum, grafik ve tasarım. Ne istediğini söylersin, hazırladığı dosyalar altta, en yenisi başta sıralanır.")}</p>
<figure class="pic"><div class="crop">{pair_img("prism", 2000, 1250, L("Prism: a box to say what ALICE should make, six kinds and the latest files", "Prizma: ALICE'in ne yapacağını yazdığın kutu, altı tür ve son dosyalar"))}{art("mark_prism")}</div><figcaption>{L("The files in this picture are examples.", "Resimdeki dosyalar örnektir.")}</figcaption></figure>
<p class="hand" data-w>{L("You write it like this, and the spreadsheet comes here.", "Böyle yazarsın, tablo buraya gelir.")}</p></section>
<section class="telefon f-aqua st">{tail(((.9, 10), (.5, 3)), ((.6, 46), (.5, 9)), ((.7, 74), (.5, 57)), ((8, 90), None), ((30, 93), (24, 74)), ((60, 74), (50, 80)), ((75, 56), None), ((97, 66), (99.5, 86)), ((94, 95), (90, 99.8)))}
<div class="txt"><h2>{L("On your phone", "Telefonunda")}</h2><p class="lead">{L("The Android app has the same chats and jobs as your computer. She sends her questions as a notification, and you answer with Allow or Deny.", "Android uygulamasında bilgisayarındaki sohbetler ve işler var. Bir şey soracağında bildirim gelir, İzin ver ya da Reddet dersin.")}</p>
<p>{L("It connects to ALICE on your computer by scanning a code.", "Bilgisayarındaki ALICE'e bir kod okutarak bağlanır.")}</p>
<p class="os2"><span class="yes">Android{art("yes")}</span> <span class="no"><span class="sr">{L("no: ", "yok: ")}</span>iPhone{art("no")}</span></p></div>
<figure class="ph a">{pair_img("phone-focus", 780, 1544, L("Focus on the phone", "Telefonda Odak"))}</figure><figure class="ph b">{pair_img("phone-prism", 780, 1544, L("Prism on the phone", "Telefonda Prizma"))}</figure></section>
<section class="modes f-peach st">{tail(((96.4, 6), (97, 4)), ((98.8, 40), (99.5, 30)), ((98.8, 72), (99.5, 80)), ((94, 98), (98, 98)))}
<h2 class="q">{L("Four ways to work on your screen", "Ekranında dört şekilde çalışır")}</h2><ul>{four}</ul></section>
{onward("lumiere/download", "peach", ((88, 10), (96, 8)), ((93, 36), (99.5, 40)), ((93, 74), (99.5, 80)), ((86, 104), (96, 104)))}"""
    return (L("The ALICE Lumière app", "ALICE Lumière uygulaması"), L("Focus, Prism and the phone app: what ALICE Lumière looks like, in real pictures.", "Odak, Prizma ve telefon: ALICE Lumière'in gerçek ekranları."), body)


SLAB = [((97, -20), (97, -34)), ((96, 50), (97, 50)), ((95, 112), (96, 122)), ((94, 119.8), None), ((91.5, 123), (91, 142), "f"), ((89, 119.8), None, "f"), ((88, 112), (86, 120), "f"), ((89, 50), (86, 50), "f"), ((90, -10), None, "f"), ((89.1, -16.7), None, "f"), ((87, -19.5), None, "f"),
        ((84.9, -16.7), None), ((84, -10), None), ((84, 50), None), ((84, 112), None), ((83, 119.8), None), ((80.5, 123), None, "f"), ((78, 119.8), None, "f"), ((77, 112), None, "f"), ((78, 50), None, "f"), ((76.5, 16), (85, 12), "f")]   # twice round the button on a computer, once on a phone


def download() -> tuple[str, str, str]:
    line = "curl -fsSL https://raw.githubusercontent.com/" + CFG["repo"] + "/main/install.sh | bash"
    exe, apk, img, dmg = (file_of(n) for n in KINDS)

    def get(f: dict | None) -> str:
        return f'<p class="file"><a class="btn" href="{e(f["url"])}">{e(f["name"])}</a></p>' if f else ""

    def part(key: str, name: str, small: str, right: str) -> str:
        return f'<details name="os-{LANG}" data-for="{key}"><summary>{name}<small>{small}</small></summary><div class="text">{right}</div></details>'

    parts = ""
    if CFG["web_app"]:
        parts += part("web", L("Browser", "Tarayıcı"), "", f'<p class="file"><a class="btn" href="{e(CFG["web_app"])}">{L("Open ALICE", "ALICE&#39;i aç")}</a></p><p>{L("Nothing to install. You need an ALICE account.", "Kurulum gerekmez. ALICE hesabı ister.")}</p>')
    if exe:
        parts += part("windows", "Windows", size(exe["size"]), get(exe) + f"""<ol><li>{L("Open the file. It needs no admin rights and brings everything it runs on.", "Dosyayı aç. Yönetici izni istemez, çalışması için gereken her şey içinde.")}</li>
<li>{L("Windows shows “Windows protected your PC”, because the file isn't signed. Press <b>More info</b>, then <b>Run anyway</b>.", "Dosya imzalı olmadığı için Windows “Windows kişisel bilgisayarınızı korudu” der. <b>Ek bilgi</b>'ye, sonra <b>Yine de çalıştır</b>'a bas.")}</li>
<li>{L("ALICE opens and asks for your language, a model and the features you want.", "ALICE açılır; dilini, modelini ve istediğin özellikleri sorar.")}</li></ol>
<p class="small">{L("If Smart App Control is on in Windows 11, it blocks unsigned programs and offers no “Run anyway”. ALICE can't be installed on such a PC while it is on.", "Windows 11'de Akıllı Uygulama Denetimi açıksa imzasız programları engeller ve “Yine de çalıştır” seçeneği çıkmaz. O açıkken ALICE o bilgisayara kurulamaz.")}</p>""")
    linux = f"""<p>{L("You need Python 3.11 or newer and Git. Run this in a terminal:", "Python 3.11 ya da üstü ve Git gerekir. Terminalde şunu çalıştır:")}</p>{cmd(line)}
<p>{L("If a system package is missing, it prints the command that installs it and stops. Run that, then the line above again. Afterwards open ALICE from the menu or with <code>alice app</code>.", "Eksik bir sistem paketi varsa onu kuran komutu yazıp durur. O komutu, sonra yukarıdaki satırı yeniden çalıştır. Bitince ALICE'i menüden ya da <code>alice app</code> ile aç.")}</p>"""
    if img:
        linux += f"<p>{L('Without typing commands: make this file executable and open it. It downloads and installs ALICE once, then you open her from the menu. It needs Python and Git too.', 'Komut yazmadan: bu dosyayı çalıştırılabilir yap ve aç. ALICE&#39;i bir kez indirip kurar, sonra menüden açarsın. Python ve Git yine gerekir.')}</p>" + get(img)
    linux += f'<p class="small">{L("ALICE Live and global shortcuts need an X11 session; Wayland doesn&#39;t allow them.", "ALICE Live ve genel kısayollar X11 oturumu ister, Wayland izin vermiyor.")}</p>'
    parts += part("linux", "Linux", L("terminal or AppImage", "terminal ya da AppImage"), linux)
    mac = f"""<p>{L("Install Python 3.11 or newer and Git first, for example with <code>brew install python git</code>. Then run this in a terminal and start her with <code>alice app</code>:",
                    "Önce Python 3.11 ya da üstünü ve Git'i kur, örneğin <code>brew install python git</code> ile. Sonra terminalde şunu çalıştır, ALICE'i <code>alice app</code> ile aç:")}</p>{cmd(line)}"""
    if dmg:
        mac = get(dmg) + f"""<p>{L("Drag ALICE to Applications. Apple hasn't signed the app, so open it once, then press <b>Open Anyway</b> in System Settings, Privacy &amp; Security.",
                       "ALICE'i Uygulamalar'a sürükle. Uygulama Apple tarafından imzalı değil: bir kez açmayı dene, sonra Sistem Ayarları, Gizlilik ve Güvenlik altında <b>Yine de Aç</b>'a bas.")}</p><p>{L("Or from a terminal:", "Ya da terminalden:")}</p>""" + mac
    else:
        mac = f"<p>{L(f'Version {VER} has no Mac file, so ALICE is installed from the terminal.', f'{VER} sürümünün Mac dosyası yok, ALICE terminalden kurulur.')}</p>" + mac
    mac += f'<p class="small">{L("Few people use her on a Mac yet, and voice is not tested there.", "Mac&#39;te kullananı henüz az, ses orada denenmedi.")}</p>'
    parts += part("mac", "macOS", size(dmg["size"]) if dmg else "terminal", mac)
    if apk:
        parts += part("android", "Android", size(apk["size"]), get(apk) + f"""<ol><li>{L("Install ALICE on your computer first. The phone app works with her.", "Önce bilgisayarına ALICE'i kur. Telefon uygulaması onunla çalışır.")}</li>
<li>{L("Open the file on the phone. It isn't from the Play Store, so Android asks once whether your browser may install apps. Allow it.", "Dosyayı telefonda aç. Play Store'dan gelmediği için Android bir kez, tarayıcının uygulama kurmasına izin verilsin mi diye sorar. İzin ver.")}</li>
<li>{L("On the computer open Settings, Connections, Cloud and phone, and turn on <b>ALICE on your phone</b>. In the app press <b>Scan the square on my computer</b>. Both must be on the same Wi-Fi.", "Bilgisayarda Ayarlar, Bağlantılar, Bulut ve telefon'da <b>Telefondan ALICE</b>'i aç. Uygulamada <b>Bilgisayarımdaki kareyi okut</b>'a bas. İkisi aynı Wi-Fi'da olmalı.")}</li></ol>
<p class="small">{L("Android 8 or newer. There is no iPhone app.", "Android 8 ya da üstü. iPhone uygulaması yok.")}</p>""")
    sums = "".join(f"<tr><td>{e(f['name'])}</td><td><code>{f['sha256']}</code></td></tr>" for f in NEW["files"] if f["name"] in KINDS and f["sha256"])
    parts += f"""<details name="os-{LANG}"><summary class="less">{L("Check the file", "Dosyayı doğrula")}</summary><div class="text"><p>{L("The files come from GitHub, where they are built from the public code. If you want to be sure that yours arrived unchanged, compare its SHA256 with this list.", "Dosyalar GitHub'dan iner, orada herkese açık koddan derlenir. Seninkinin değişmeden geldiğinden emin olmak istersen SHA256 değerini bu listeyle karşılaştır.")}</p>
{cmd("Get-FileHash .\\ALICE-Setup.exe")}<div class="scroll"><table><thead><tr><th>{L("File", "Dosya")}</th><th>SHA256</th></tr></thead><tbody>{sums}</tbody></table></div></div></details>"""
    yes, no = L("yes", "var"), L("no", "yok")
    grid = [(L("Chat, code, web, memory", "Sohbet, kod, web, hafıza"), yes, yes, yes), (L("Mouse and keyboard, ALICE Live", "Fare ve klavye, ALICE Live"), yes, L("yes, on X11", "X11'de var"), yes),
            (L("Voice and “Hey Alice”", "Ses ve “Hey Alice”"), yes, yes, L("not tested", "denenmedi")), (L("Shortcuts anywhere", "Her yerde kısayol"), yes, L("yes, on X11", "X11'de var"), yes), ("DCS, War Thunder", yes, no, no)]
    parts += f"""<details name="os-{LANG}"><summary class="less">{L("What works where", "Hangi sistemde ne çalışır")}</summary><div class="text"><div class="scroll"><table><thead><tr><th></th><th>Windows</th><th>Linux</th><th>macOS</th></tr></thead><tbody>{"".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in grid)}</tbody></table></div>
<p>{L("On a Mac, the system asks for Accessibility, Screen Recording and Microphone permission.", "Mac'te sistem Erişilebilirlik, Ekran Kaydı ve Mikrofon izni ister.")} <a href="{guide("platforms")}">{L("The full table", "Tablonun tamamı")}</a></p></div></details>
<details name="os-{LANG}"><summary class="less">{L("Remove it", "Kaldır")}</summary><div class="text"><p>{L("<b>Windows:</b> Settings, Apps, ALICE, Uninstall. <b>Linux and macOS:</b> run <code>alice core uninstall</code>, then delete <code>~/.local/share/alice</code> and <code>~/.local/bin/alice</code>.", "<b>Windows:</b> Ayarlar, Uygulamalar, ALICE, Kaldır. <b>Linux ve macOS:</b> önce <code>alice core uninstall</code> çalıştır, sonra <code>~/.local/share/alice</code> ve <code>~/.local/bin/alice</code>'ı sil.")}</p>
<p>{L("Your chats, memory and keys stay in the folder <code>~/.alice</code> until you delete it.", "Sohbetlerin, hafızan ve anahtarların <code>~/.alice</code> klasöründe, sen silene kadar kalır.")}</p></div></details>"""
    title = L("Download", "İndir")
    body = f"""<section class="indir f-blue st" data-after>{tail(((86, -3), (96, -3)), ((90, 12), (90, 9)), ((87, 20), None))}<h1 class="sr">{L("Download ALICE Lumière", "ALICE Lumière'i indir")}</h1>
<p class="slab"><a href="#{"" if ONE else "files"}" data-get data-files>{title}</a>{tail(*SLAB)}</p>
<p class="hand" data-w>{L("The tail ends here, on the button.", "Kuyruk burada bitiyor, düğmenin üstünde.")}</p></section>
<section class="oses f-blue st"{"" if ONE else ' id="files"'}><div><p class="need" style="margin-bottom:26px">{L(f"Version {VER}, {day(NEW['date'])}. Free, no ads. She updates herself.", f"Sürüm {VER}, {day(NEW['date'])}. Ücretsiz, reklam yok. Kendini günceller.")} <a href="{url("lumiere/releases")}">{L("All versions", "Bütün sürümler")}</a></p>{parts}
<p class="need" style="margin-top:30px">{L(f'She needs a model to think with: a Claude, ChatGPT or Google Antigravity subscription you already have, a free API key, or a model on your own computer. Without one she opens but can&#39;t answer. <a href="{guide("keys")}">How to connect a model</a>', f'Düşünmesi için bir model ister: kullandığın bir Claude, ChatGPT ya da Google Antigravity aboneliği, ücretsiz bir API anahtarı ya da kendi bilgisayarındaki bir model. Hiçbiri yoksa açılır ama cevap veremez. <a href="{guide("keys")}">Model nasıl bağlanır</a>')}</p></div>{art("box")}</section>
{last("blue")}"""
    return (L("Download ALICE Lumière", "ALICE Lumière'i indir"), L(f"ALICE Lumière {VER} for Windows, Android, Linux and macOS, and what you see when you open each file.", f"ALICE Lumière {VER}: Windows, Android, Linux ve macOS. Her dosyayı açınca ne göreceğin de burada."), body)


def releases() -> tuple[str, str, str]:
    rows = ""
    for r in RELEASES:
        ver = r["tag"].removeprefix("v")
        kinds = [k for n, k in KINDS.items() if file_of(n, r)]
        to = url(f"lumiere/releases/{ver}") if has_notes(r) else r["url"]
        rows += f'<li><i class="t" data-band="1"></i><h2><a href="{e(to)}">{ver}</a></h2><span>{day(r["date"])}</span><span>{", ".join(kinds) or L("Source code only", "Yalnız kaynak kod")}</span></li>'
    body = f"""<section class="sheet1 f-pink st"><h1>{L("Versions", "Sürümler")}</h1><p class="lead">{L("One stripe on the tail for each version, newest first.", "Kuyruktaki her çizgi bir sürüm, en yenisi üstte.")}</p>{art("cat")}{CAT_START}</section>
<section class="versions f-pink">{tail(((90, 1.4), (96, 1.5)), ((62, 3.4), (60, 3.6)))}<ul class="vers" style="padding-top:7vw">{rows}</ul></section>
{last("paper")}"""
    return (L("Versions of ALICE Lumière", "ALICE Lumière sürümleri"), L("Every released version of ALICE Lumière with its date and files.", "ALICE Lumière'in yayınlanan bütün sürümleri, tarihleri ve dosyalarıyla."), body)


def story(r: dict, lead: bool = False) -> str:
    ver = r["tag"].removeprefix("v")
    n = NEWS.get(ver, {})
    t = n.get(LANG, {"title": f"ALICE Lumière {ver}", "text": ""})
    points = "".join(f"<li>{e(x)}</li>" for x in t.get("points", []))
    to = url(f"lumiere/releases/{ver}") if has_notes(r) else r["url"]
    return f"""<article class="story st{' lead1' if lead else ''}">{art("new_" + n["art"]) if n else ""}<div><p class="when"><b>{day(r["date"]).rpartition(" ")[0]}</b> ALICE Lumière {ver}</p><h{2 if lead else 3} class="head">{e(t["title"])}</h{2 if lead else 3}><p>{e(t["text"])}</p>{f"<ul>{points}</ul>" if points else ""}<p><a href="{e(to)}">{L("Notes and files", "Notları ve dosyaları")}<span class="sr">: ALICE Lumière {ver}</span></a></p></div></article>"""


def news() -> tuple[str, str, str]:
    """What came out and what it changed for you, newest first: the newest one large, the others by month."""
    newest = max(vkey(k) for k in NEWS)
    shown = [r for r in RELEASES if r["tag"].removeprefix("v") in NEWS or vkey(r["tag"].removeprefix("v")) > newest]
    months: dict[str, list] = {}
    for r in shown[1:]:
        months.setdefault(r["date"][:7], []).append(r)
    body, all_ = "", list(months.items())
    for i, (_, rs) in enumerate(all_):   # as on the home page, the tail changes sides between two months
        left, c = i % 2, ("yellow", "aqua", "violet", "green")[i % 4]
        marks = [((2, 6), (.5, 3)), ((1, 50), (.5, 50)), ((2, 94), (.5, 97))] if left else [((97, 6), (99.5, 3)), ((98, 50), (99.5, 50)), ((97, 94), (99.5, 97))]
        end = i == len(all_) - 1
        cross = lane(((14, 40), (12, 40)), ((50, 54), (50, 52)), ((86, 40), (88, 50))) if left else lane(((86, 40), (88, 40)), ((50, 52), (50, 52)), ((14, 60), (12, 60)))
        name = day(rs[0]["date"]).split(" ")[1]
        body += f"""<section class="month f-{c}{' flip' if left else ''}">{tail(*marks)}<h2>{name}</h2><div class="stories">{"".join(story(r) for r in rs)}</div></section><div class="f-{c}">{cross}</div>"""
    n = len(all_) % 2
    body = f"""<section class="sheet1 press f-pink st"><h1>{L("News", "Yenilikler")}</h1><p class="lead">{L("What came out of ALICE Labs and what it changed for you, newest first.", "ALICE Labs'ten ne çıktı, senin için ne değişti. En yenisi üstte.")}</p>{art("loaf")}<i class="t loafend"></i></section>
<section class="part newest f-pink">{tail(((97, 4), (99.5, 3)), ((97.8, 50), (99.5, 50)), ((97, 97), (99.5, 97)))}{story(shown[0], True)}</section>{body}
<section class="part f-paper" style="padding-top:5vw"><p class="need"><a href="{url("lumiere/releases")}">{L("All versions of ALICE Lumière, small fixes too", "ALICE Lumière'in bütün sürümleri, küçük düzeltmeler de")}</a></p></section>
{last("paper")}"""
    return (L("News", "Yenilikler"), L("What ALICE Labs has released and what it changed for you, newest first.", "ALICE Labs'in çıkardıkları ve senin için ne değiştiği, en yenisi üstte."), body)


def release(r: dict) -> tuple[str, str, str]:
    ver = r["tag"].removeprefix("v")
    text, own = notes(r)
    files = "".join(f'<tr><td><a href="{e(f["url"])}">{e(f["name"])}</a></td><td>{KINDS[f["name"]]}</td><td>{size(f["size"])}</td></tr>' for f in r["files"] if f["name"] in KINDS)
    lacks = "" if file_of("ALICE-macOS.dmg", r) else f'<p>{L("This version has no Mac file.", "Bu sürümün Mac dosyası yok.")}</p>'
    body = f"""<section class="sheet1 f-pink st"><h1 style="font-size:21vw">{ver}</h1><p class="lead"><b>ALICE Lumière</b>, {day(r["date"])}. <a href="{url("lumiere/releases")}">{L("All versions", "Bütün sürümler")}</a></p>{art("cat")}{CAT_START}</section>
<section class="part f-pink">{tail(((96, 6), (97, 3)), ((98, 40), (99, 30)), ((94, 78), (99, 90)), ((80, 90), (90, 97)))}
<div class="duo beside" style="padding-right:9vw"><div class="text"><h2>{L("What is new", "Neler yeni")}</h2>{"" if own else "<p class=small>Bu notlar GitHub'daki İngilizce sürüm notlarından geliyor.</p>"}<div class="text"{"" if own else ' lang="en"'}>{text or f"<p>{L('This version has no highlights written.', 'Bu sürüm için öne çıkanlar yazılmamış.')}</p>"}</div>
<p><a href="{e(r['url'])}">{L("The full list of changes on GitHub", "Bütün değişiklikler GitHub'da")}</a></p></div>
<div class="text"><h2>{L("Files", "Dosyalar")}</h2><div class="scroll"><table><tbody>{files}</tbody></table></div>{lacks}<p><a href="{url('lumiere/download')}">{L("How to install", "Nasıl kurulur")}</a></p></div></div></section>
{last("paper")}"""
    return (f"ALICE Lumière {ver}", L(f"What is new in ALICE Lumière {ver}, and its files.", f"ALICE Lumière {ver} sürümünde neler yeni ve dosyaları."), body)


def blank() -> str:
    return f'<span class="none">{L("The card doesn&#39;t say", "Kartta yazmıyor")}</span>'


def models() -> tuple[str, str, str]:
    out = "".join(f'<li><h2><a href="{url("models/" + slug(m["name"]))}">{e(m["name"])}</a></h2><p>{count(m["params"]) + L(" parameters", " parametre") if m.get("params") else e(m.get("params_label") or "")}. {L("Built on", "Temeli:")} {e(", ".join(b.split("/")[-1] for b in m["base"])) or blank()}. {day(m["created"])}</p></li>' for m in MODELS)
    soon = "".join(f'<li><h2><a href="{url("models/" + q["id"])}"{" data-next" if i == 0 and not MODELS else ""}>{e(q["short"])}</a></h2><p>{e(q["name"])}, {L("in preparation", "hazırlanıyor")}</p></li>' for i, q in enumerate(PLANNED))
    lead = L("Language models from ALICE Labs. You can run them on your own computer, with or without ALICE Lumière.", "ALICE Labs'in dil modelleri. Kendi bilgisayarında çalıştırabilirsin, ALICE Lumière ile ya da onsuz.") if MODELS else L("The language models of ALICE Labs will stand here. None is out yet, the first one is being prepared.", "ALICE Labs'in dil modelleri burada duracak. Henüz çıkan yok, ilki hazırlanıyor.")
    beside, over = ideas(PLANNED[0]["short"], False) if PLANNED else (art("cat") + CAT_START, "")
    soon = soon.replace("</a></h2>", over + "</a></h2>", 1)
    body = f"""<section class="sheet1 line st">{tail(((90, -4), (96, -3)), ((97, 40), (99.5, 50))) if PLANNED else ""}<h1>{L("Models", "Modeller")}</h1><p class="lead">{lead}</p>{"" if PLANNED else beside}</section>
<section class="part line st">{tail(((97.6, 14), (99.5, 6)), ((97.6, 48), (99.5, 40)), ((95.5, 84), (99.5, 90)), ((92, 104), (96, 104)))}<ul class="huge">{out}{soon}</ul>{beside if PLANNED else ''}</section>
<section class="line door end">{tail(((90, 40), (96, 40)), ((88, 104), (96, 104)))}{foot()}</section>"""
    return (L("Models", "Modeller"), L("The language models of ALICE Labs.", "ALICE Labs'in dil modelleri."), body)


def planned(q: dict) -> tuple[str, str, str]:
    """A model that isn't out: its name, and what will stand here. Nothing about what it can do."""
    f = HERE / "text" / "models" / f"{q['id']}.{LANG}.md"
    beside, over = ideas(q["short"])
    body = f"""<section class="proof line st">{tail(((88, -3), (96, -3)), ((97.4, 16), (99.5, 12)), ((97.8, 56), (99.5, 56)), ((92, 94), (99.5, 92)))}<h1><span>{e(q["short"])}{over}</span></h1><p class="lead">{e(q["name"])}, {L("in preparation.", "hazırlanıyor.")}</p>{beside}</section>
<section class="part line">{tail(((72, 6), (97, 3)), ((56, 14), (99.5, 20)), ((52, 40), (99.5, 60)), ((56, 74), (99, 90)), ((49, 90), (90, 97)))}<div class="two2 text">{prose(f.read_text("utf-8")) if f.exists() else ""}</div></section>
<section class="line door end">{foot()}</section>"""
    return (e(q["name"]), L(f"{q['name']}, a language model in preparation at ALICE Labs.", f"{q['name']}, ALICE Labs'te hazırlanan bir dil modeli."), body)


def model(m: dict) -> tuple[str, str, str]:
    own = HERE / "text" / "models" / f"{slug(m['name'])}.{LANG}.md"
    hub = "https://huggingface.co/"
    base = ", ".join(f'<a href="{hub}{e(b)}">{e(b)}</a>' for b in m["base"])
    facts = [(L("Built on", "Temel aldığı model"), base), (L("Size", "Büyüklük"), (count(m["params"]) + L(" parameters", " parametre")) if m.get("params") else e(m.get("params_label") or "")),
             (L("Context", "Bağlam"), f"{m['context']:,} token".replace(",", "," if LANG == "en" else ".") if m.get("context") else ""),
             (L("License", "Lisans"), e(m["license"])), (L("Languages", "Diller"), e(", ".join(m["languages"]))),
             (L("Training data", "Eğitim verisi"), e(", ".join(m["datasets"]))), (L("Published", "Yayın tarihi"), day(m["created"]) if not m.get("draft") else L("not published", "yayınlanmadı"))]
    dl = "".join(f"<div><dt>{k}</dt><dd>{v or blank()}</dd></div>" for k, v in facts)
    files = "".join(f"<tr><td>{e(f['name'])}</td><td>{size(f['size'])}</td></tr>" for f in m["files"])
    tests = "".join(f"<tr><td>{e(t['data'] or t['task'])}</td><td>{e(t['metric'])}</td><td>{e(t['value'])}</td></tr>" for t in m["tests"])
    gguf = next((f["name"] for f in m["files"] if f["name"].endswith(".gguf")), "")
    quant = re.search(r"(?:^|[-.])((?:I?Q\d\w*|B?F\d+))\.gguf$", gguf, re.I)
    run = f"""<h2>{L("Run it", "Çalıştır")}</h2><p>{L("With Ollama installed, this downloads and starts it:", "Ollama kuruluysa bu satır indirip başlatır:")}</p>{cmd(f"ollama run hf.co/{m['id']}" + (f":{quant[1]}" if quant else ""))}
<p>{L("ALICE Lumière finds models in Ollama by herself; pick it in the model menu under the message box.", "ALICE Lumière, Ollama'daki modelleri kendisi bulur; yazı kutusunun altındaki model menüsünden seçersin.")}</p>""" if gguf else ""
    note = f'<p class="note"><mark>{L("Draft", "Taslak")}</mark> {L("This model is not public. The facts come from your own files, to show how the page will look.", "Bu model herkese açık değil. Bilgiler kendi dosyalarından geliyor, sayfanın nasıl duracağını göstermek için.")}</p>' if m.get("draft") else ""
    link = "" if m.get("draft") else buttons((L("Files on Hugging Face", "Dosyalar Hugging Face'te"), e(m["url"])))
    text = prose(own.read_text("utf-8")) if own.exists() else ""
    body = f"""<section class="sheet1 line st"><h1>{e(m['name'])}</h1><p class="lead"><a href="{url("models")}">{L("All models", "Bütün modeller")}</a></p>{note}{link}
{art("cat")}{CAT_START}</section>
<section class="part line">{tail(((96, 5), (97, 2)), ((98.4, 30), (99.5, 20)), ((97, 80), (99.5, 90)), ((92, 93), (92, 97)))}<div class="duo" style="padding:2vw 9vw 0 0"><div class="text">{text}{run}
<h2>{L("Test results", "Test sonuçları")}</h2>{f'<div class="scroll"><table><thead><tr><th>{L("Test", "Test")}</th><th>{L("Measure", "Ölçü")}</th><th>{L("Result", "Sonuç")}</th></tr></thead><tbody>{tests}</tbody></table></div>' if tests else f"<p>{L('The card has no test results.', 'Kartta test sonucu yok.')}</p>"}
<h2>{L("Files", "Dosyalar")}</h2><div class="scroll"><table><tbody>{files}</tbody></table></div></div>
<div class="text"><h2>{L("Facts", "Bilgiler")}</h2><dl>{dl}</dl></div></div></section>
<section class="line door end">{foot()}</section>"""
    return (e(m["name"]), L(f"{m['name']}: what it is built on, its files and how to run it.", f"{m['name']}: temeli, dosyaları ve nasıl çalıştırıldığı."), body)


def privacy() -> tuple[str, str, str]:
    note = "" if CFG["privacy_approved"] else f'<p class="note"><mark>{L("Draft", "Taslak")}</mark> {L("Not approved yet. Marked words are blanks to fill in.", "Henüz onaylanmadı. İşaretli yerler doldurulacak.")}</p>'
    body = f"""<section class="sheet1 f-aqua"><h1>{L("Privacy", "Gizlilik")}</h1><p class="lead">{L("What this site, the app and an ALICE account keep, and who can read it.", "Bu sitenin, uygulamanın ve ALICE hesabının ne sakladığı ve kimin okuyabildiği.")}</p>{note}</section>
<section class="looks f-aqua st"><figure>{art("cat")}<figcaption>{L("The server can read this", "Sunucu bunları okuyabilir")}</figcaption></figure><figure>{art("cat_shut")}<i class="t catend"></i><figcaption>{L("It can't read this", "Bunları okuyamaz")}</figcaption></figure>{tail(((90, 88), (99.5, 66)))}</section>
<section class="part f-paper">{tail(((90, 3), (99.5, 3)), ((92, 14), (99.5, 10)), ((86, 30), (99.5, 30)), ((93, 48), (99.5, 50)), ((86, 66), (99.5, 70)), ((92, 84), (99.5, 90)), ((82, 95), (90, 98)))}<div class="text long">{prose((HERE / 'text' / f'privacy.{LANG}.md').read_text('utf-8'))}</div></section>
{last("aqua")}"""
    return (L("Privacy", "Gizlilik"), L("What this site, the app and an ALICE account keep, and who can read it.", "Bu sitenin, uygulamanın ve ALICE hesabının ne sakladığı ve kimin okuyabildiği."), body)


def about() -> tuple[str, str, str]:
    who = e(CFG["maker"])
    beside = "".join(ideas("Lemma"))
    names = [("ALICE", art("cat"), L('<span lang="en">Artificial Logic and Intelligence Computation Engine</span>. She is the agent: she works on your computer, and you talk to her.', '<span lang="en">Artificial Logic and Intelligence Computation Engine</span>. Ajanın adı bu: bilgisayarında çalışan ve konuştuğun o.'), ""),
             ("Lumière", art("sun"), L("French for light. It is the app you use ALICE in, for Windows, Linux, macOS and Android.", "Fransızca ışık. ALICE'i kullandığın uygulama; Windows, Linux, macOS ve Android için."), f'<a href="{url("lumiere")}">{L(f"It is out, version {VER} is the newest", f"Çıktı, en yenisi {VER} sürümü")}</a>')]
    names += [(e(q["short"]), beside, L("In mathematics, a result you prove on the way to the theorem. It is the name of the first language model.", "Matematikte, asıl teoreme varmadan önce ispatlanan sonuç. İlk dil modelinin adı."), f'<a href="{url("models/" + q["id"])}">{L("It is being prepared", "Hazırlanıyor")}</a>') for q in PLANNED[:1]]
    rows = "".join(f'<li class="st"><div class="mini">{a}</div><h3>{n}</h3><div><p>{t}</p>{f"<p>{more}</p>" if more else ""}</div></li>' for n, a, t, more in names)
    ways = [("open", L("The code is open", "Kodu açık"), L(f'Everything ALICE does stands in code that anyone can read, change and use, under the AGPL v3. The files you download are built from it. <a href="{GH}">Read it on GitHub</a>', f'ALICE\'in yaptığı her şey herkesin okuyabildiği, değiştirebildiği ve kullanabildiği bir kodda yazıyor, lisansı AGPL v3. İndirdiğin dosyalar da ondan derleniyor. <a href="{GH}">GitHub\'da oku</a>')),
            ("keys", L("You can always stop her", "Onu hep durdurabilirsin"), L("She asks before a dangerous command and before a message goes to someone. Press Esc twice and she stops, whatever she is doing on the screen.", "Tehlikeli bir komuttan ve birine mesaj gitmeden önce sorar. İki kez Esc'e basarsan ekranda ne yapıyorsa bırakır.")),
            ("folder", L("Your files stay with you", "Dosyaların sende kalır"), L("Chats, memory and keys are files on your own computer, unless you use ALICE in the cloud.", "Bulutu kullanmadıkça sohbetler, hafıza ve anahtarlar kendi bilgisayarındaki dosyalardır.")),
            ("models", L("You choose who she thinks with", "Neyle düşüneceğini sen seçersin"), L("A subscription you already have, a free key, or a model on your own computer. When one is out of quota, the next one takes over.", "Zaten kullandığın bir abonelik, ücretsiz bir anahtar ya da kendi bilgisayarındaki bir model. Birinin kotası bitince sıradaki devralır."))]
    how = "".join(f'<li class="st">{art("new_" + k)}<h3>{t}</h3><p>{d}</p></li>' for k, t, d in ways)
    links = [(L("Something doesn't work", "Bir şey çalışmıyor"), L("Troubleshooting", "Sorun giderme"), guide("troubleshooting")), (L("A question or an idea", "Sorun ya da fikrin var"), L("Discussions", "Tartışmalar"), GH + "/discussions"),
             (L("You want to write code", "Kod yazmak istiyorsun"), L("How to start", "Nereden başlanır"), GH + "/blob/main/CONTRIBUTING.md"), (L("You found a security hole", "Güvenlik açığı buldun"), L("Report it privately", "Özel olarak bildir"), GH + "/security/advisories/new")]
    if CFG["contact"]:
        links.append((L("Anything else", "Başka bir şey"), e(CFG["contact"]), "mailto:" + e(CFG["contact"])))
    body = f"""<section class="maker f-aqua st"><h1>{L(f"{who} makes<br>ALICE Labs", f"ALICE Labs'i<br>{who} yapıyor")}</h1>
<p class="lead">{L("Two things are made here: an agent that uses your computer for you, and a language model. The agent is out, the model is being prepared.", "Burada iki şey yapılıyor: bilgisayarını senin yerine kullanan bir ajan ve bir dil modeli. Ajan çıktı, model hazırlanıyor.")}</p>{art("cat_tag")}{CAT_START}</section>
<section class="why f-peach st">{tail(((95.6, 8), (96, 4)), ((98, 40), (99.5, 40)), ((96, 90), (99.5, 95)))}<h2>{L("What ALICE does", "ALICE ne yapar")}</h2>
<p class="lead">{L("You tell ALICE what needs to be done. She doesn't explain the steps and leave them to you: she opens the program, clicks, types and does it, while you watch. That is what ALICE Labs works on.", "ALICE'e ne yapılacağını söylersin. Adımları anlatıp sana bırakmaz: programı açar, tıklar, yazar ve yapar, sen de izlersin. ALICE Labs'in uğraştığı şey bu.")}</p>{art("new_live")}</section>
<div class="f-peach">{lane(((86, 40), (88, 40)), ((50, 52), (50, 52)), ((14, 60), (12, 60)))}</div>
<section class="names f-yellow flip">{tail(((2, 5), (.5, 3)), ((1, 50), (.5, 50)), ((2, 95), (.5, 97)))}<h2>{L("What the names mean", "Adların anlamı")}</h2><ul>{rows}</ul></section>
<div class="f-yellow">{lane(((14, 40), (12, 40)), ((50, 54), (50, 52)), ((86, 40), (88, 50)))}</div>
<section class="how f-violet">{tail(((97, 4), (99.5, 3)), ((98, 50), (99.5, 50)), ((97, 86), (99.5, 93)), ((93, 98), (92, 98.6)))}<h2>{L("How she is made", "Nasıl yapılıyor")}</h2><ul>{how}</ul></section>
<section class="part reach f-paper"><h2 class="sub">{L("Get in touch", "Ulaşmak istersen")}</h2><ul>{"".join(f'<li>{q}<br><a href="{h}">{t}</a></li>' for q, t, h in links)}</ul></section>
{last("paper")}"""
    return (L("About ALICE Labs", "ALICE Labs hakkında"), L("Who makes ALICE Labs, what is made here, what the names mean and how it is made.", "ALICE Labs'i kim yapıyor, burada ne yapılıyor, adların anlamı ne ve nasıl yapılıyor."), body)


def product(q: dict) -> tuple[str, str, str]:
    f = HERE / "text" / "products" / f"{q['id']}.{LANG}.md"
    body = f"""<section class="sheet1 f-{q['colour']} st"><h1 class="long">{e(q['name'])}</h1><p class="lead">{e(q[LANG])}</p>{art("cat")}{CAT_START}</section>
<section class="part f-paper">{tail(((96, 6), (97, 3)), ((98, 40), (99.5, 40)), ((92, 90), (92, 96)))}<div class="text long">{prose(f.read_text("utf-8")) if f.exists() else ""}</div></section>
{last(q['colour'])}"""
    return (e(q["name"]), e(q[LANG]), body)


def missing() -> tuple[str, str, str]:
    # one line without lifting the tail: a stem upwards, the slope, the bar, round the nought and a bit more, and the second four
    way = [(22, 97), (22.4, 40), (21.6, 9), (17, 12), (4, 54), (7, 63), (31, 62), (36.6, 70), (41, 88), (49.5, 96), (59, 84), (62, 50), (58, 15), (49.5, 4), (41, 15), (37.4, 50), (41, 86), (50, 97), (68, 101), (85, 99), (89.6, 84), (90, 40), (89, 9), (84.6, 12), (71.6, 54), (74.6, 63), (99, 61)]
    body = f"""<section class="lost f-yellow"><div class="knot" aria-hidden="true">{tail(*((p, p) for p in way))}</div><h1>{L("This page doesn't exist", "Böyle bir sayfa yok")}</h1>
<p class="lead" style="margin-top:14px">{L("The address may be mistyped, or the page has moved.", "Adres yanlış yazılmış ya da sayfa taşınmış olabilir.")}</p>{buttons((L("Go to the home page", "Ana sayfaya git"), url("")), (L("Download", "İndir"), url("lumiere/download")))}</section>"""
    return (L("Page not found", "Sayfa bulunamadı"), "", body)


OWN = {"lumiere": front}   # products with a page of their own here
PAGES = {"": home, **{q["id"]: OWN.get(q["id"]) or (lambda q=q: product(q)) for q in CFG["product"]},
         "lumiere/jobs": jobs, "lumiere/app": app, "lumiere/download": download, "lumiere/releases": releases,
         **{f"lumiere/releases/{r['tag'].removeprefix('v')}": (lambda r=r: release(r)) for r in RELEASES if has_notes(r)}, "news": news}
if MODELS or PLANNED:
    PAGES |= {"models": models, **{f"models/{slug(m['name'])}": (lambda m=m: model(m)) for m in MODELS}, **{f"models/{q['id']}": (lambda q=q: planned(q)) for q in PLANNED}}
if ABOUT:
    PAGES["about"] = about
if PRIVACY:
    PAGES["privacy"] = privacy


# ---------------------------------------------------------------- the frame around every page

def says() -> dict:
    """What the page's scripts say, and the file each system gets."""
    files = {}
    for key, name, text in (("windows", "ALICE-Setup.exe", L("ALICE Lumière for Windows downloads, {}.", "Basınca ALICE Lumière'in Windows dosyası iner, {}.")),
                            ("linux", "ALICE-x86_64.AppImage", L("ALICE Lumière for Linux downloads, {}.", "Basınca ALICE Lumière'in Linux dosyası iner, {}.")),
                            ("android", "ALICE.apk", L("Press it and ALICE.apk downloads, {}. Install ALICE on your computer first.", "Basınca ALICE.apk iner, {}. Önce bilgisayarına kur."))):
        if f := file_of(name):
            files[key] = [f["url"], text.format(size(f["size"]).replace(" ", "\u00a0"))]
    return {"files": files, "download": url("lumiere/download"), "get": L("Download", "İndir"), "stop": L("Stop", "Dur"), "go": L("Go on", "Devam et"), "stopped": L("Stopped.", "Durdum."), "going": L("Going on.", "Devam ediyorum."), "done": L("Done.", "Bitti."),
            "dark": L("Make it dark", "Sayfayı karart"), "light": L("Make it light", "Sayfayı aydınlat"), "point": L("Click where she should mark.", "İşaretlenecek yere tıkla."),
            "jobs": {"cat": L("ALICE is drawing a cat.", "ALICE kedi çiziyor."), "house": L("ALICE is drawing a house.", "ALICE ev çiziyor."), "bike": L("ALICE is drawing a bicycle.", "ALICE bisiklet çiziyor."),
                     "dark": L("ALICE is changing the page's colour.", "ALICE sayfanın rengini değiştiriyor."), "where": L("The download button is here.", "İndirme düğmesi burada."),
                     "pick": L("ALICE is marking the place you showed.", "ALICE gösterdiğin yeri işaretliyor."), "wipe": L("ALICE is wiping off what she drew.", "ALICE çizdiklerini siliyor.")}}


SUN = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>'


def frame(page: str, main: str) -> str:
    other = "tr" if LANG == "en" else "en"
    pid = f'{LANG}-{(page or "home").replace("/", "-").replace(".", "-")}'
    link = lambda p, n: f'<a href="{url(p)}"{" aria-current=page" if page == p else " class=in" if page.startswith(p + "/") else ""}>{n}</a>'  # noqa: E731
    links = "".join(link(w["page"], w["short"]) for w in wings()) + (link("about", L("About", "Hakkında")) if ABOUT else "")
    get = f'<a href="{url("lumiere/download")}">{L("Download", "İndir")}</a>'
    noir = " noir" if page.split("/")[0] == "models" else ""
    swap = f'<a class="lang" href="{url(page, other)}" lang="{other}" hreflang="{other}" data-lang="{other}">{"Türkçe" if other == "tr" else "English"}</a>'
    job = lambda k, en, tr: f'<button type="button" data-job="{k}">{L(en, tr)}</button>'  # noqa: E731
    dock = f"""<div class="dock" role="region" aria-label="{L("Give ALICE a job", "ALICE'e iş ver")}"><div class="jobs" id="{pid}-dock"><p>{L("No model runs on this page: the pointer is the app's own, the drawings and jobs are prepared.", "Bu sayfada bir model çalışmıyor: imleç uygulamanınki, çizimler ve işler önceden hazır.")}</p>
{job("cat", "Draw a cat", "Kedi çiz")}{job("house", "Draw a house", "Ev çiz")}{job("bike", "Draw a bicycle", "Bisiklet çiz")}{"" if noir else job("dark", "Make it dark", "Sayfayı karart")}{job("where", "Where's the download?", "İndirme nerede?")}{job("pick", "Let me show you a place", "Bir yer göstereyim")}</div>
<button type="button" class="open" aria-expanded="false" aria-controls="{pid}-dock">{L("Give ALICE a job", "ALICE'e iş ver")}</button><button type="button" class="halt" data-halt>{L("Stop", "Dur")}</button><button type="button" class="wipe" data-wipe hidden>{L("Wipe", "Sil")}</button></div><p class="sr said" role="status"></p>"""
    stops = "".join(f'<li><a href="{url(p)}"{" aria-current=page" if p == page else ""}><i>{i}</i> {v[0]}</a></li>' for i, (p, v) in enumerate(rooms().items(), 1))
    bar = f'<nav class="bar" aria-label="ALICE Lumière"><ol>{stops}</ol></nav>' if page.split("/")[0] == "lumiere" else ""
    ideas = f"""<div class="try" role="region" aria-label="{L("Drawing for Lemma", "Lemma'nın çizimi")}"><span>{L("Drawing for Lemma", "Lemma'nın çizimi")}</span>{"".join(f'<button type="button" data-idea="{i}">{i}. {t}</button>' for i, t in enumerate((L("Proof", "İspat"), L("Steps", "Basamak"), L("Arcs", "Yay")), 1))}</div>""" if DRAFT and PLANNED and (page == "" or noir) else ""
    inner = f"""<a class="skip" href="#{'main' if not ONE else pid}">{L("Skip to the content", "İçeriğe geç")}</a>
<header><a class="home" href="{url('')}">{SUN}ALICE Labs</a><button type="button" class="menu" aria-expanded="false">{L("Menu", "Menü")}</button><nav class="all" aria-label="{L('Pages', 'Sayfalar')}">{links}{get}{swap}</nav></header>{bar}
<main{'' if ONE else ' id="main"'}>{main}</main>{dock}{ideas}"""
    say = e(json.dumps(says(), ensure_ascii=False))
    return f'<div class="view page{noir}" id="{pid}" lang="{LANG}" data-say="{say}" hidden>{inner}</div>' if ONE else f'<div class="page{noir}" data-say="{say}">{inner}</div>'


SCRIPTS = ("alice", "sketches", "cat", "site")
# before the first paint: day or night from the visitor's last choice, else from the system. `go` hides what she is about to draw; without it (no script,
# less motion, a script that never came) the finished page stands there
THEME = ('{const r=document.documentElement,g=k=>{try{return localStorage.getItem(k)}catch{}};const l=g("light");if(l&&!r.dataset.theme)r.dataset.theme=l;r.classList.add("js");'
         'if(!matchMedia("(prefers-reduced-motion: reduce)").matches){r.classList.add("go");setTimeout(()=>window.she||r.classList.remove("go"),4000)}'
         'try{if(sessionStorage.getItem("next")){sessionStorage.removeItem("next");r.dataset.go="next";setTimeout(()=>delete r.dataset.go,1200)}}catch{}}')


def document(page: str, title: str, desc: str, body: str) -> str:
    base = CFG["base"]
    alt = "" if page == "404" else "".join(f'<link rel="alternate" hreflang="{x}" href="{base}{url(page, y)}">' for x, y in (("en", "en"), ("tr", "tr"), ("x-default", "en"))) + f'<link rel="canonical" href="{base}{url(page)}">'
    full = title if title.startswith("ALICE") else f"{title} | ALICE Labs"
    facts = {"@context": "https://schema.org", "@type": "SoftwareApplication", "name": "ALICE Lumière", "applicationCategory": "UtilitiesApplication", "operatingSystem": "Windows, Linux, macOS, Android", "softwareVersion": VER, "datePublished": NEW["date"],
             "url": base + url("lumiere"), "downloadUrl": base + url("lumiere/download"), "license": GH + "/blob/main/LICENSE", "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"}} if page in ("lumiere", "lumiere/download") else \
            {"@context": "https://schema.org", "@type": "Organization", "name": "ALICE Labs", "url": base, "logo": base + "/static/touch.png"} if page == "" else None
    known = f'<script type="application/ld+json">{json.dumps(facts, ensure_ascii=False).replace("</", "<")}</script>' if facts else ""
    return f"""<!DOCTYPE html>
<html data-idea="{PLANNED[0].get('idea', 1) if PLANNED else 0}" lang="{LANG}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{full}</title><meta name="description" content="{e(desc)}">{'<meta name="robots" content="noindex">' if DRAFT or page == "404" else ''}
{alt}<meta property="og:type" content="website"><meta property="og:site_name" content="ALICE Labs"><meta property="og:url" content="{base}{url(page)}"><meta property="og:locale" content="{L("en_US", "tr_TR")}"><meta property="og:title" content="{full}"><meta property="og:description" content="{e(desc)}"><meta property="og:image" content="{base}/static/img/share-{LANG}.jpg"><meta name="twitter:card" content="summary_large_image">
<meta name="color-scheme" content="light dark"><meta name="theme-color" media="(prefers-color-scheme: light)" content="#ffffff"><meta name="theme-color" media="(prefers-color-scheme: dark)" content="#191919">
<link rel="icon" href="/static/favicon.svg" type="image/svg+xml"><link rel="apple-touch-icon" href="/static/touch.png"><link rel="preload" href="/static/fonts/SourceSerif4-latin.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="/static/site.css">{known}<script>{THEME}</script>{"".join(f'<script src="/static/{x}.js" defer></script>' for x in SCRIPTS)}</head><body>
{body}
</body></html>
"""


def main() -> None:
    global LANG
    out = Path(sys.argv[1])
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(HERE / "static", out / "static", ignore=shutil.ignore_patterns("sketches"))
    drawings = {f.stem: re.sub(r"<svg (?!xmlns)", '<svg xmlns="http://www.w3.org/2000/svg" ', f.read_text("utf-8")) for f in sorted((HERE / "static" / "sketches").glob("*.svg"))}
    (out / "static" / "sketches.js").write_text(f"window.SKETCHES={json.dumps({k: v for k, v in drawings.items() if k in ("cat", "house", "bicycle")})};\n", "utf-8")
    seen, whole = [], []
    for LANG in ("en", "tr"):
        for page, make in PAGES.items():
            title, desc, body = make()
            if ONE:
                whole.append(frame(page, body))
                continue
            f = out / ("tr" if LANG == "tr" else "") / page / "index.html"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(document(page, title, desc, frame(page, body)), "utf-8")
            seen.append(CFG["base"] + url(page))
    if ONE:
        (out / "index.html").write_text(
            '<!DOCTYPE html>\n<html data-idea="{PLANNED[0].get('idea', 1) if PLANNED else 0}" lang="tr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>alicelabs.app taslağı, ALICE Labs</title>'
            '<meta name="claude:search" content="Private draft of the ALICE website in Turkish and English: ALICE Labs as a whole: home page, ALICE Lumière, models, news, about and privacy. Click through it like the real site; the links between pages work.">'
            '<link rel="stylesheet" href="static/site.css"></head><body><script>' + THEME + "</script>\n" + "\n".join(whole) + "\n" + "".join(f'<script src="static/{x}.js"></script>' for x in SCRIPTS) + "</body></html>\n", "utf-8")
        print(f"one page, {len(whole)} views")
        return
    LANG = "en"
    title, desc, body = missing()
    (out / "404.html").write_text(document("404", title, desc, frame("404", body)).replace(url("404", "tr"), url("", "tr")), "utf-8")
    (out / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(f"<url><loc>{u}</loc></url>" for u in seen) + "</urlset>\n", "utf-8")
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {CFG['base']}/sitemap.xml\n", "utf-8")
    until = datetime.now(timezone.utc) + timedelta(days=180)
    (out / ".well-known").mkdir()
    (out / ".well-known" / "security.txt").write_text(f"Contact: {GH}/security/advisories/new\nPolicy: {GH}/blob/main/SECURITY.md\nPreferred-Languages: en, tr\nCanonical: {CFG['base']}/.well-known/security.txt\nExpires: {until:%Y-%m-%dT%H:%M:%SZ}\n", "utf-8")
    print(f"{len(seen)} pages")


main()
