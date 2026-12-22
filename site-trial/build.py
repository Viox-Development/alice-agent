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
PRIVACY = CFG["privacy_approved"] or DRAFT
if not RELEASES:
    raise SystemExit("data/releases.json is empty: run fetch.py first")
if CFG["privacy_approved"] and any("[" in (HERE / "text" / f"privacy.{x}.md").read_text("utf-8") for x in ("en", "tr")):
    raise SystemExit("text/privacy still has [blanks] to fill in")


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


def shot(name: str, w: int, h: int, alt: str, cap: str = "", cls: str = "", lang: bool = True, eager: bool = False) -> str:
    """A picture of the app in the page's language, one for light and one for dark."""
    load = "" if eager else ' loading="lazy"'
    stem = f"img/{name}-{LANG}" if lang else f"img/{name}"
    pics = "".join(f'<img class="{t}" src="{asset(f"{stem}-{t}.webp")}" width="{w}" height="{h}" alt="{e(alt)}"{load}>' for t in ("light", "dark"))
    return f'<figure class="shot {cls or name}"><div class="pic">{pics}</div>{f"<figcaption>{cap}</figcaption>" if cap else ""}</figure>'


ICONS = {
    "drive": '<path d="M13.97 15.76a3 3 0 0 1 1.8-1.8l5.71-2.08a1 1 0 0 0-.1-1.8l-17-7a1 1 0 0 0-1.3 1.3l7 17a1 1 0 0 0 1.86-.04z"/>',
    "guide": '<path d="M12 13v8"/><path d="M12 3v3"/><path d="M18 6a2 2 0 0 1 1.4.6l2.3 2.2a1 1 0 0 1 0 1.4l-2.3 2.2A2 2 0 0 1 18 13H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2z"/>',
    "preview": '<path d="M2 12.3a1 1 0 0 1 0-.7 10.8 10.8 0 0 1 20 0 1 1 0 0 1 0 .7 10.8 10.8 0 0 1-20 0"/><circle cx="12" cy="12" r="3"/>',
    "background": '<path d="m12.8 2.2a2 2 0 0 0-1.6 0L2.6 6.1a1 1 0 0 0 0 1.8l8.6 3.9a2 2 0 0 0 1.6 0l8.6-3.9a1 1 0 0 0 0-1.8z"/><path d="M2 12a1 1 0 0 0 .6.9l8.6 3.9a2 2 0 0 0 1.6 0l8.6-3.9A1 1 0 0 0 22 12"/><path d="M2 17a1 1 0 0 0 .6.9l8.6 3.9a2 2 0 0 0 1.6 0l8.6-3.9A1 1 0 0 0 22 17"/>',
    "down": '<path d="M12 15V3"/><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5"/>',
}


def icon(name: str) -> str:
    return f'<svg class="i" viewBox="0 0 24 24" aria-hidden="true">{ICONS[name]}</svg>'


def inline(s: str) -> str:
    """**bold**, `code` and [text](https://...) of a line, everything else escaped."""
    s = e(s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+|/[^\s)]*)\)", r'<a href="\2">\1</a>', s)
    return re.sub(r"\[([^\]<]+)\]", r"<mark>\1</mark>", s) if DRAFT else s


def prose(md: str) -> str:
    """Paragraphs, lists and ## headings."""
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


# ---------------------------------------------------------------- pages: (path, title, description, body)

def buttons(*rows: tuple[str, str, bool]) -> str:
    return '<p class="btns">' + "".join(f'<a class="btn{" p" if p else ""}" href="{h}">{t}</a>' for t, h, p in rows) + "</p>"


def home() -> tuple[str, str, str]:
    lines = "".join(f'<span><b>{w[0]}</b>{w[1:]}</span> ' for w in ("Artificial", "Logic and", "Intelligence", "Computation", "Engine"))
    parts = ""
    for p in CFG["product"]:
        parts += f"""<section class="band"><div class="wrap">
<div class="two"><h2 class="serif">{e(p['name'])}</h2><div><p class="lead">{e(p[LANG])}</p>
{buttons((L("Download", "İndir"), url("download"), True), (L("What she can do", "Neler yapabiliyor"), url(p['id']), False))}</div></div>
{shot("focus", 2000, 1250, L("The Focus page of ALICE Lumière: jobs waiting for you, jobs in progress and a finished one opened", "ALICE Lumière'in Odak sayfası: seni bekleyen, süren ve bitmiş işler"),
      L("Focus lists what ALICE is working on and what waits for you. The jobs in this picture are examples.", "Odak, ALICE'in neyle uğraştığını ve neyin seni beklediğini gösterir. Resimdeki işler örnektir."))}
</div></section>"""
    if MODELS:
        parts += f"""<section class="band plain"><div class="wrap"><div class="two"><h2 class="serif">{L("Models", "Modeller")}</h2>
<div><p class="lead">{L("The language models published under the ALICE name.", "ALICE adıyla yayınlanan dil modelleri.")}</p></div></div>{model_rows()}</div></section>"""
    body = f"""<section class="wrap name"><h1 aria-label="ALICE, Artificial Logic and Intelligence Computation Engine">{lines}</h1>
<div class="say"><p>{L("ALICE is a project for an assistant that does jobs on your computer for you. The app you can use today is called ALICE Lumière.",
 "ALICE, bilgisayarında senin için iş yapan bir yardımcı projesi. Bugün kullanabileceğin uygulamanın adı ALICE Lumière.")}</p>
<p>{L(f'It is open source and free. <a href="{GH}">The code is on GitHub</a>.', f'Açık kaynak ve ücretsiz. <a href="{GH}">Kodu GitHub\'da</a>.')}</p></div></section>{parts}"""
    return ("ALICE", L("ALICE stands for Artificial Logic and Intelligence Computation Engine. Its app, ALICE Lumière, is an AI agent that uses your computer for you.",
                       "ALICE'in açılımı Artificial Logic and Intelligence Computation Engine. Uygulaması ALICE Lumière, bilgisayarını senin yerine kullanan bir yapay zekâ ajanı."), body)


def lumiere() -> tuple[str, str, str]:
    asks = [
        (L("Find the PDF I downloaded yesterday and send me a summary", "Dün indirdiğim PDF'i bul, bana özetini çıkar"),
         L("Everyday jobs", "Günlük işler"), L("She looks through your files, opens what she finds and answers in the chat.", "Dosyalarına bakar, bulduğunu açar, cevabı sohbete yazar.")),
        (L("Click the second video", "İkinci videoya tıkla"),
         "ALICE Live", L("A small bar that stays on top of every window. From there she works on what you see: she clicks, types, scrolls and fills forms. Open it with Ctrl+Alt+Space.",
                         "Her pencerenin üstünde duran küçük bir çubuk. Oradan gördüğün şeyin üzerinde çalışır: tıklar, yazar, kaydırır, form doldurur. Ctrl+Alt+Space ile açılır.")),
        (L("Hey Alice, what does this error mean?", "Hey Alice, bu hata ne demek?"),
         L("Talking", "Konuşmak"), L("Say her name or hold a key. You can interrupt her, and \u201cstop\u201d stops her.", "Adını söyle ya da bir tuşa basılı tut. Sözünü kesebilirsin, \u201cdur\u201d deyince durur.")),
        (L("test_dates.py fails, can you fix it?", "test_dates.py kırılıyor, düzeltir misin?"),
         L("Code", "Kod"), L("She edits files, runs commands and tests, and opens pull requests. Bigger jobs run as a project with several agents.", "Dosyaları düzenler, komut ve test çalıştırır, pull request açar. Büyük işler birkaç ajanlı bir proje olarak yürür.")),
        (L("Tell me if the GPU stays above 80°C", "GPU 80 derecenin üstünde kalırsa söyle"),
         L("While you do something else", "Sen başka işteyken"), L("Watches, rules and jobs at a set time keep running in the background, like \u201cevery Sunday night back up D:\\Unity\u201d.", "Takipler, kurallar ve zamanlanmış görevler arka planda sürer: \u201cher pazar gecesi D:\\Unity'yi yedekle\u201d gibi.")),
        (L("Read me the cold start checklist", "Soğuk çalıştırma listesini oku"),
         L("Flying", "Uçuş"), L("In DCS and War Thunder she gives spoken warnings and goes through the flight with you afterwards. In DCS she also reads checklists. Windows only.", "DCS ve War Thunder'da sesli uyarı verir, uçuştan sonra seninle değerlendirir. DCS'te kontrol listesi de okur. Yalnız Windows'ta.")),
    ]
    rows = "".join(f'<li><q>{e(q)}</q><div><h3>{t}</h3><p>{e(d)}</p></div></li>' for q, t, d in asks)
    modes = [("drive", "blue", L("Drive", "Sür"), L("She clicks, types and draws. On Windows she has a mouse and keyboard of her own, so you can go on in another window. For a few steps she borrows yours.", "Tıklar, yazar, çizer. Windows'ta kendi faresi ve klavyesi var, sen başka pencerede çalışmaya devam edersin. Bazı adımlarda kısa süre seninkini kullanır.")),
             ("guide", "aqua", L("Guide", "Rehber"), L("She only shows you where to click and never clicks herself.", "Yalnız nereye tıklayacağını gösterir, kendisi tıklamaz.")),
             ("preview", "yellow", L("Preview mode", "Önizleme"), L("She lists the steps first. Nothing happens until you press Run live.", "Önce adımları listeler. Sen \u201cGerçekten yap\u201d demeden bir şey olmaz.")),
             ("background", "violet", L("Background", "Arka plan"), L("She works in a program without taking your mouse or your window. You turn it on in the settings first.", "Fareni ve pencereni almadan bir programda çalışır. Önce ayarlardan açılır."))]
    moderows = "".join(f'<li data-tint="{c}"><span class="tile">{icon(i)}</span><h3>{t}</h3><p>{d}</p></li>' for i, c, t, d in modes)
    keep = [(L("She asks first", "Önce sorar"), L("Before dangerous commands and before a message goes to another person, unless you give her full access. You can also make her ask about everything, or let her only read.",
                                                 "Tehlikeli komutlardan ve başka birine mesaj göndermeden önce sorar, tam erişim verirsen sormaz. İstersen her şeyi sorsun, istersen yalnız okusun.")),
            (L("You can stop her", "Durdurabilirsin"), L("Press Esc twice and everything she does on the screen stops. Use the window she works in and she lets go of it, then goes on when you are done.",
                                                      "İki kez Esc'e bas, ekranda yaptığı her şey durur. Çalıştığı pencereyi sen kullanınca bırakır, işin bitince devam eder.")),
            (L("What she reads is not an order", "Okuduğu şey emir değil"), L("Text on a web page or in a mail is text to her. She doesn't follow instructions in it.",
                                                                            "Bir web sayfasında ya da mailde yazan şey onun için yalnız yazıdır, içindeki talimata uymaz.")),
            (L("Your files stay with you", "Dosyaların sende kalır"), L("Unless you use ALICE in the cloud, chats, memory and keys are files on your own computer. What you ask, and the screen while she works on it, goes to the model service you chose.",
                                                                     "ALICE'i bulutta kullanmıyorsan sohbetler, hafıza ve anahtarlar kendi bilgisayarındaki dosyalardır. Sorduğun şey ve üzerinde çalışırken ekranın, seçtiğin model servisine gider."))]
    keeps = "".join(f"<div><h3>{t}</h3><p>{d}</p></div>" for t, d in keep)
    body = f"""<section class="wrap hero"><div><h1 class="serif">ALICE Lumière</h1>
<p class="lead">{L("ALICE Lumière is an AI agent that uses your computer for you. You ask by typing or talking, and she opens the programs, clicks, types and works with your files.",
 "ALICE Lumière, bilgisayarını senin yerine kullanan bir yapay zekâ ajanı. Yazarak ya da konuşarak istersin; o da programları açar, tıklar, yazar ve dosyalarınla çalışır.")}</p>
{buttons((L("Download", "İndir"), url("download"), True), (L("Read the guide", "Rehberi oku"), guide(), False))}
<p class="small">{L("Free and open source. Windows, Linux and macOS, with an Android app. English and Turkish.", "Ücretsiz ve açık kaynak. Windows, Linux ve macOS'ta çalışır, Android uygulaması var. Türkçe ve İngilizce.")}</p></div>
<figure class="shot film"><video src="{asset('img/paint-cat.mp4')}" poster="{asset('img/paint-cat.webp')}" width="900" height="534" muted loop playsinline controls preload="metadata" data-play aria-label="{L('ALICE draws a cat in Microsoft Paint', 'ALICE Microsoft Paint&#39;te kedi çiziyor')}"></video>
<figcaption>{L("ALICE drawing in Paint, in real time. A model planned the drawing beforehand.", "ALICE Paint'te çiziyor, gerçek hızda. Çizimi önceden bir model planladı.")}</figcaption></figure></section>

<section class="wrap"><h2 class="serif">{L("What you can ask her", "Ondan ne isteyebilirsin")}</h2><ul class="asks">{rows}</ul></section>

<section class="band"><div class="wrap"><div class="two"><h2 class="serif">{L("Focus", "Odak")}</h2>
<p class="lead">{L("Every job has a line here: what waits for your answer, what she is working on now, and what is ready for you to look at.", "Her işin burada bir satırı var: cevabını bekleyenler, şu an üzerinde çalıştıkları ve bakman için hazır olanlar.")}</p></div>
{shot("focus", 2000, 1250, L("Focus: jobs waiting for you, jobs in progress and a finished one opened", "Odak: seni bekleyen, süren ve bitmiş işler"), L("The jobs in this picture are examples.", "Resimdeki işler örnektir."))}</div></section>

<section class="band plain"><div class="wrap"><div class="two"><h2 class="serif">{L("Prism", "Prizma")}</h2>
<p class="lead">{L("Documents, web pages, spreadsheets, presentations, charts and designs. You say what you need, and the files she made stay below, newest first.", "Belge, web sayfası, tablo, sunum, grafik ve tasarım. Ne istediğini söylersin, hazırladığı dosyalar altta, en yenisi başta sıralanır.")}</p></div>
{shot("prism", 2000, 1250, L("Prism: a box to say what ALICE should make, six kinds to start from and the latest files", "Prizma: ALICE'in ne yapacağını yazdığın kutu, altı tür ve son dosyalar"), L("The files in this picture are examples.", "Resimdeki dosyalar örnektir."))}</div></section>

<section class="band"><div class="wrap phone"><div><h2 class="serif">{L("On your phone", "Telefonunda")}</h2>
<p class="lead">{L("The Android app has the same chats and tasks as your computer. She sends you her questions as a notification, and you answer with Allow or Deny.", "Android uygulamasında bilgisayarındaki sohbetler ve işler var. Bir şey soracağında bildirim gelir, İzin ver ya da Reddet dersin.")}</p>
<p>{L("It connects to ALICE on your computer by scanning a code. There is no iPhone app.", "Bilgisayarındaki ALICE'e bir kod okutarak bağlanır. iPhone uygulaması yok.")}</p></div>
{shot("phone-focus", 780, 1544, L("Focus on the phone", "Telefonda Odak"), cls="ph")}{shot("phone-prism", 780, 1544, L("Prism on the phone", "Telefonda Prizma"), cls="ph")}</div></section>

<section class="wrap"><div class="two"><h2 class="serif">{L("Four ways she works on your screen", "Ekranında dört şekilde çalışır")}</h2><p class="lead">{L("You choose the mode in the ALICE Live bar, and change it whenever you like.", "Modu ALICE Live çubuğundan seçersin, istediğin an değiştirirsin.")}</p></div>
<ul class="modes">{moderows}</ul>
<figure class="shot"><img src="{asset('img/guide.webp')}" width="1280" height="310" loading="lazy" alt="{L("Guide mode in Windows' display settings: ALICE's pointer stands on the Scale menu with a sentence beside it", "Windows ekran ayarlarında Rehber modu: ALICE'in imleci Scale menüsünün üstünde, yanında bir cümle var")}">
<figcaption>{L("Guide mode in Windows' settings. ALICE drew the pointer and the note; the sentence is an example.", "Windows ayarlarında Rehber modu. İmleci ve notu ALICE çizdi, cümle örnektir.")}</figcaption></figure></section>

<section class="band"><div class="wrap"><div class="two"><h2 class="serif">{L("You stay in charge", "Kontrol sende")}</h2>
{shot("confirm", 1248, 206, L("ALICE is about to send a mail and waits: Cancel or Confirm, with a countdown from 10", "ALICE bir mail göndermek üzere ve bekliyor: Vazgeç ya da Onayla, 10'dan geri sayım"), L("Before she presses Send, Delete or Pay on your screen, she waits ten seconds for your Confirm. If you don't answer, she doesn't do it.", "Ekranında Gönder, Sil ya da Öde'ye basmadan önce on saniye onayını bekler. Cevap vermezsen yapmaz."), "ask")}</div>
<div class="grid4">{keeps}</div></div></section>

<section class="wrap"><div class="two"><h2 class="serif">{L("What she needs from you", "Neye ihtiyacı var")}</h2><div class="text">
<p>{L("A model to think with. ALICE brings none of her own, so you connect at least one of these:", "Düşünmesi için bir model. ALICE modelsiz gelir, bunlardan en az birini bağlarsın:")}</p>
<ul><li>{L("a subscription you already have: Claude, ChatGPT or Google Antigravity", "kullandığın bir abonelik: Claude, ChatGPT ya da Google Antigravity")}</li>
<li>{L("a free API key, for example from Google Gemini or Groq", "ücretsiz bir API anahtarı, örneğin Google Gemini ya da Groq'tan")}</li>
<li>{L("a model on your own computer, through Ollama or LM Studio", "kendi bilgisayarındaki bir model, Ollama ya da LM Studio ile")}</li></ul>
<p>{L("When one is out of quota, the next one takes over. She also connects to Gmail, Google Calendar and Drive, GitHub, Spotify, Steam and Discord if you want her to.", "Birinin kotası biterse sıradaki devralır. İstersen Gmail, Google Takvim ve Drive, GitHub, Spotify, Steam ve Discord'a da bağlanır.")}</p>
{buttons((L("Go to the download page", "İndirme sayfasına git"), url("download"), True), (L("See the versions", "Sürümlere bak"), url("lumiere/releases"), False))}</div></div></section>"""
    return ("ALICE Lumière", L("An AI agent that uses your computer for you, by voice or text: programs, files, code, and jobs that keep running in the background.",
                              "Bilgisayarını senin yerine kullanan yapay zekâ ajanı, sesle ya da yazıyla: programlar, dosyalar, kod ve arka planda süren işler."), body)


def guide(page: str = "README") -> str:
    return f"{GH}/blob/main/docs/guide/{'tr/' if LANG == 'tr' else ''}{page}.md"


def download() -> tuple[str, str, str]:
    line = "curl -fsSL https://raw.githubusercontent.com/" + CFG["repo"] + "/main/install.sh | bash"
    exe, apk, img, dmg = (file_of(n) for n in KINDS)

    def get(f: dict | None) -> str:
        return f'<p><a class="btn p" href="{e(f["url"])}">{icon("down")}{e(f["name"])}</a><small>{size(f["size"])}</small></p>' if f else ""

    def part(key: str, name: str, left: str, right: str) -> str:
        return f'<section class="os" data-for="{key}"{"" if ONE else f" id={chr(34)}{key}{chr(34)}"}><div><h2 class="serif">{name}</h2>{left}</div><div class="text">{right}</div></section>'

    parts = ""
    if CFG["web_app"]:
        parts += part("web", L("In the browser", "Tarayıcıda"), f'<p><a class="btn p" href="{e(CFG["web_app"])}">{L("Open ALICE", "ALICE\'i aç")}</a></p>',
                      f'<p>{L("Nothing to install. You need an ALICE account.", "Kurulum gerekmez. ALICE hesabı ister.")}</p>')
    if exe:
        parts += part("windows", "Windows", get(exe), f"""<ol><li>{L("Open the file. It needs no admin rights and brings everything it runs on.", "Dosyayı aç. Yönetici izni istemez, çalışması için gereken her şey içinde.")}</li>
<li>{L("Windows shows “Windows protected your PC”, because the file isn't signed. Press <b>More info</b>, then <b>Run anyway</b>.", "Dosya imzalı olmadığı için Windows “Windows kişisel bilgisayarınızı korudu” der. <b>Ek bilgi</b>'ye, sonra <b>Yine de çalıştır</b>'a bas.")}</li>
<li>{L("ALICE opens and asks for your language, a model and the features you want.", "ALICE açılır; dilini, modelini ve istediğin özellikleri sorar.")}</li></ol>
<p class="small">{L("If Smart App Control is on in Windows 11, it blocks unsigned programs and offers no “Run anyway”. ALICE can't be installed on such a PC while it is on.", "Windows 11'de Akıllı Uygulama Denetimi açıksa imzasız programları engeller ve “Yine de çalıştır” seçeneği çıkmaz. O açıkken ALICE o bilgisayara kurulamaz.")}</p>""")
    if apk:
        parts += part("android", "Android", get(apk), f"""<ol><li>{L("Install ALICE on your computer first. The phone app works with her.", "Önce bilgisayarına ALICE'i kur. Telefon uygulaması onunla çalışır.")}</li>
<li>{L("Open the file on the phone. It isn't from the Play Store, so Android asks once whether your browser may install apps. Allow it.", "Dosyayı telefonda aç. Play Store'dan gelmediği için Android bir kez, tarayıcının uygulama kurmasına izin verilsin mi diye sorar. İzin ver.")}</li>
<li>{L("On the computer open Settings, Connections, Cloud and phone, and turn on <b>ALICE on your phone</b>. In the app press <b>Scan the square on my computer</b>. Both must be on the same Wi-Fi.", "Bilgisayarda Ayarlar, Bağlantılar, Bulut ve telefon'da <b>Telefondan ALICE</b>'i aç. Uygulamada <b>Bilgisayarımdaki kareyi okut</b>'a bas. İkisi aynı Wi-Fi'da olmalı.")}</li></ol>
<p class="small">{L("Android 8 or newer. There is no iPhone app.", "Android 8 ya da üstü. iPhone uygulaması yok.")}</p>""")
    linux = f"""<p>{L("You need Python 3.11 or newer and Git. Run this in a terminal:", "Python 3.11 ya da üstü ve Git gerekir. Terminalde şunu çalıştır:")}</p>{cmd(line)}
<p>{L("If a system package is missing, it prints the command that installs it and stops. Run that, then the line above again. Afterwards open ALICE from the menu or with <code>alice app</code>.", "Eksik bir sistem paketi varsa onu kuran komutu yazıp durur. O komutu, sonra yukarıdaki satırı yeniden çalıştır. Bitince ALICE'i menüden ya da <code>alice app</code> ile aç.")}</p>"""
    if img:
        linux += f"<p>{L('Without typing commands: make the AppImage executable and open it. It downloads and installs ALICE once, then you open her from the menu. It needs Python and Git too.', 'Komut yazmadan: AppImage dosyasını çalıştırılabilir yap ve aç. ALICE&#39;i bir kez indirip kurar, sonra menüden açarsın. Python ve Git yine gerekir.')}</p>"
    linux += f'<p class="small">{L("ALICE Live and global shortcuts need an X11 session; Wayland doesn&#39;t allow them.", "ALICE Live ve genel kısayollar X11 oturumu ister, Wayland izin vermiyor.")}</p>'
    parts += part("linux", "Linux", get(img), linux)
    mac = f"""<p>{L("Install Python 3.11 or newer and Git first, for example with <code>brew install python git</code>. Then run this in a terminal and start her with <code>alice app</code>:",
                    "Önce Python 3.11 ya da üstünü ve Git'i kur, örneğin <code>brew install python git</code> ile. Sonra terminalde şunu çalıştır, ALICE'i <code>alice app</code> ile aç:")}</p>{cmd(line)}"""
    if dmg:
        mac = f"""<p>{L("Drag ALICE to Applications. Apple hasn't signed the app, so open it once, then press <b>Open Anyway</b> in System Settings, Privacy &amp; Security.",
                       "ALICE'i Uygulamalar'a sürükle. Uygulama Apple tarafından imzalı değil: bir kez açmayı dene, sonra Sistem Ayarları, Gizlilik ve Güvenlik altında <b>Yine de Aç</b>'a bas.")}</p><p>{L("Or from a terminal:", "Ya da terminalden:")}</p>""" + mac
    else:
        mac = f"<p>{L(f'Version {VER} has no Mac file, so ALICE is installed from the terminal.', f'{VER} sürümünün Mac dosyası yok, ALICE terminalden kurulur.')}</p>" + mac
    mac += f'<p class="small">{L("Few people use her on a Mac yet, and voice is not tested there.", "Mac&#39;te kullananı henüz az, ses orada denenmedi.")}</p>'
    parts += part("mac", "macOS", get(dmg), mac)
    sums = "".join(f"<tr><td>{e(f['name'])}</td><td>{size(f['size'])}</td><td><code>{f['sha256']}</code></td></tr>" for f in NEW["files"] if f["name"] in KINDS and f["sha256"])
    body = f"""<section class="wrap top"><h1 class="serif">{L("Download ALICE Lumière", "ALICE Lumière'i indir")}</h1>
<p class="lead">{L(f"Version {VER}, released on {day(NEW['date'])}. Free, with no trial and no ads.", f"Sürüm {VER}, {day(NEW['date'])}. Ücretsiz; deneme süresi ve reklam yok.")}</p></section>
<div class="wrap oses">{parts}</div>
<section class="band"><div class="wrap"><div class="two"><h2 class="serif">{L("Before you start", "Başlamadan önce")}</h2><div class="text">
<p>{L("ALICE needs a model to think with: a Claude, ChatGPT or Google Antigravity subscription you already have, a free API key, or a model on your own computer. Without one she opens but can't answer.",
      "ALICE'in düşünmek için bir modele ihtiyacı var: kullandığın bir Claude, ChatGPT ya da Google Antigravity aboneliği, ücretsiz bir API anahtarı ya da kendi bilgisayarındaki bir model. Hiçbiri yoksa açılır ama cevap veremez.")}</p>
<p>{L(f'The setup shows where to get a free key. The guide has the details: <a href="{guide("keys")}">connect a model</a>, <a href="{guide("platforms")}">what works on which system</a>, <a href="{guide("troubleshooting")}">when something doesn&#39;t work</a>.',
      f'Ücretsiz anahtarı nereden alacağını kurulum gösterir. Ayrıntısı rehberde: <a href="{guide("keys")}">model bağlamak</a>, <a href="{guide("platforms")}">hangi sistemde ne çalışır</a>, <a href="{guide("troubleshooting")}">bir şey çalışmazsa</a>.')}</p>
<p>{L("She updates herself when a new version is out.", "Yeni sürüm çıkınca kendini günceller.")}</p></div></div></div></section>
<section class="wrap"><div class="two"><h2 class="serif">{L("Check the file", "Dosyayı doğrula")}</h2><div class="text">
<p>{L("The files come from GitHub, where they are built from the public code. If you want to be sure that yours arrived unchanged, compare its SHA256 with this list.", "Dosyalar GitHub'dan iner, orada herkese açık koddan derlenir. Seninkinin değişmeden geldiğinden emin olmak istersen SHA256 değerini bu listeyle karşılaştır.")}</p>
{cmd("Get-FileHash .\\ALICE-Setup.exe")}
<div class="scroll"><table><thead><tr><th>{L("File", "Dosya")}</th><th>{L("Size", "Boyut")}</th><th>SHA256</th></tr></thead><tbody>{sums}</tbody></table></div>
<p><a href="{url('lumiere/releases')}">{L("All versions", "Bütün sürümler")}</a></p></div></div></section>"""
    return (L("Download ALICE Lumière", "ALICE Lumière'i indir"), L(f"ALICE Lumière {VER} for Windows, Android, Linux and macOS, and what you see when you open each file.",
            f"ALICE Lumière {VER}: Windows, Android, Linux ve macOS. Her dosyayı açınca ne göreceğin de burada."), body)


def releases() -> tuple[str, str, str]:
    rows = ""
    for r in RELEASES:
        ver = r["tag"].removeprefix("v")
        kinds = [k for n, k in KINDS.items() if file_of(n, r)]
        link = f'<a href="{url(f"lumiere/releases/{ver}")}">{ver}</a>' if has_notes(r) else f'<a href="{e(r["url"])}">{ver}</a>'
        where = "" if has_notes(r) else L("Notes on GitHub", "Notları GitHub'da")
        rows += f'<li><h2>{link}</h2><span>{day(r["date"])}</span><span>{", ".join(kinds) or L("Source code only", "Yalnız kaynak kod")}</span><span>{where}</span></li>'
    body = f"""<section class="wrap top"><p class="up"><a href="{url('lumiere')}">ALICE Lumière</a></p><h1 class="serif">{L("Versions", "Sürümler")}</h1>
<p class="lead">{L("Everything released so far, newest first. If you are looking for the file to install, it is on the", "Bugüne kadar yayınlananlar, en yenisi üstte. Kuracağın dosya")} <a href="{url('download')}">{L("download page", "indirme sayfasında")}</a>.</p></section>
<section class="wrap"><ul class="vers">{rows}</ul></section>"""
    return (L("Versions of ALICE Lumière", "ALICE Lumière sürümleri"), L("Every released version of ALICE Lumière with its date and files.", "ALICE Lumière'in yayınlanan bütün sürümleri, tarihleri ve dosyalarıyla."), body)


def release(r: dict) -> tuple[str, str, str]:
    ver = r["tag"].removeprefix("v")
    text, own = notes(r)
    files = "".join(f'<tr><td><a href="{e(f["url"])}">{e(f["name"])}</a></td><td>{KINDS[f["name"]]}</td><td>{size(f["size"])}</td></tr>' for f in r["files"] if f["name"] in KINDS)
    lacks = "" if file_of("ALICE-macOS.dmg", r) else f'<p>{L("This version has no Mac file.", "Bu sürümün Mac dosyası yok.")}</p>'
    body = f"""<section class="wrap top"><p class="up"><a href="{url('lumiere/releases')}">{L("Versions", "Sürümler")}</a></p><h1 class="serif">ALICE Lumière {ver}</h1>
<p class="lead">{L("Released on", "Yayın tarihi:")} {day(r['date'])}.</p></section>
<section class="wrap split"><div class="text notes"><h2 class="serif">{L("What is new", "Neler yeni")}</h2>{"" if own else "<p class=small>Bu notlar GitHub'daki İngilizce sürüm notlarından geliyor.</p>"}<div{"" if own else ' lang="en"'}>{text or f"<p>{L('This version has no highlights written.', 'Bu sürüm için öne çıkanlar yazılmamış.')}</p>"}</div>
<p><a href="{e(r['url'])}">{L("The full list of changes on GitHub", "Bütün değişiklikler GitHub'da")}</a></p></div>
<aside><h2 class="serif">{L("Files", "Dosyalar")}</h2><table><tbody>{files}</tbody></table>{lacks}<p><a href="{url('download')}">{L("How to install", "Nasıl kurulur")}</a></p></aside></section>"""
    return (f"ALICE Lumière {ver}", L(f"What is new in ALICE Lumière {ver}, and its files.", f"ALICE Lumière {ver} sürümünde neler yeni ve dosyaları."), body)


def blank() -> str:
    return f'<span class="none">{L("The card doesn&#39;t say", "Kartta yazmıyor")}</span>'


def model_rows(h: str = "h3") -> str:
    rows = "".join(f'<li><{h}><a href="{url("models/" + slug(m["name"]))}">{e(m["name"])}</a>{f" <mark>{L('draft', 'taslak')}</mark>" if m.get("draft") else ""}</{h}>'
                   f'<span>{count(m["params"]) + L(" parameters", " parametre") if m.get("params") else e(m.get("params_label") or "")}</span>'
                   f'<span>{L("From", "Temeli:")} {e(", ".join(b.split("/")[-1] for b in m["base"])) or blank()}</span><span>{day(m["created"])}</span></li>' for m in MODELS)
    return f'<ul class="vers models">{rows}</ul>'


def models() -> tuple[str, str, str]:
    body = f"""<section class="wrap top"><h1 class="serif">{L("Models", "Modeller")}</h1>
<p class="lead">{L("The language models published under the ALICE name. You can run them on your own computer, with or without ALICE Lumière.", "ALICE adıyla yayınlanan dil modelleri. Kendi bilgisayarında çalıştırabilirsin, ALICE Lumière ile ya da onsuz.")}</p></section>
<section class="wrap">{model_rows("h2")}</section>"""
    return (L("Models", "Modeller"), L("Language models published under the ALICE name.", "ALICE adıyla yayınlanan dil modelleri."), body)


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
    run = f"""<h2 class="serif">{L("Run it", "Çalıştır")}</h2><p>{L("With Ollama installed, this downloads and starts it:", "Ollama kuruluysa bu satır indirip başlatır:")}</p>{cmd(f"ollama run hf.co/{m['id']}" + (f":{quant[1]}" if quant else ""))}
<p>{L("ALICE Lumière finds models in Ollama by herself; pick it in the model menu under the message box.", "ALICE Lumière, Ollama'daki modelleri kendisi bulur; yazı kutusunun altındaki model menüsünden seçersin.")}</p>""" if gguf else ""
    note = f'<p class="note"><mark>{L("Draft", "Taslak")}</mark> {L("This model is not public. The facts come from your own files, to show how the page will look.", "Bu model herkese açık değil. Bilgiler kendi dosyalarından geliyor, sayfanın nasıl duracağını göstermek için.")}</p>' if m.get("draft") else ""
    link = "" if m.get("draft") else buttons((L("Files on Hugging Face", "Dosyalar Hugging Face'te"), e(m["url"]), True))
    text = prose(own.read_text("utf-8")) if own.exists() else ""
    body = f"""<section class="wrap top"><p class="up"><a href="{url('models')}">{L("Models", "Modeller")}</a></p><h1 class="serif">{e(m['name'])}</h1>{note}{link}</section>
<section class="wrap split"><div class="text">{text}{run}
<h2 class="serif">{L("Test results", "Test sonuçları")}</h2>{f'<div class="scroll"><table><thead><tr><th>{L("Test", "Test")}</th><th>{L("Measure", "Ölçü")}</th><th>{L("Result", "Sonuç")}</th></tr></thead><tbody>{tests}</tbody></table></div>' if tests else f"<p>{L('The card has no test results.', 'Kartta test sonucu yok.')}</p>"}
<h2 class="serif">{L("Files", "Dosyalar")}</h2><div class="scroll"><table><tbody>{files}</tbody></table></div></div>
<aside><h2 class="serif">{L("Facts", "Bilgiler")}</h2><dl>{dl}</dl></aside></section>"""
    return (e(m["name"]), L(f"{m['name']}: what it is built on, its files and how to run it.", f"{m['name']}: temeli, dosyaları ve nasıl çalıştırıldığı."), body)


def privacy() -> tuple[str, str, str]:
    note = "" if CFG["privacy_approved"] else f'<p class="note"><mark>{L("Draft", "Taslak")}</mark> {L("Not approved yet. Marked words are blanks to fill in.", "Henüz onaylanmadı. İşaretli yerler doldurulacak.")}</p>'
    body = f"""<section class="wrap top"><h1 class="serif">{L("Privacy", "Gizlilik")}</h1>{note}</section><section class="wrap"><div class="text long">{prose((HERE / 'text' / f'privacy.{LANG}.md').read_text('utf-8'))}</div></section>"""
    return (L("Privacy", "Gizlilik"), L("What this site, the app and an ALICE account keep, and who can read it.", "Bu sitenin, uygulamanın ve ALICE hesabının ne sakladığı ve kimin okuyabildiği."), body)


def missing() -> tuple[str, str, str]:
    return (L("Page not found", "Sayfa bulunamadı"), "", f"""<section class="wrap top"><h1 class="serif">{L("This page doesn't exist", "Böyle bir sayfa yok")}</h1>
<p class="lead">{L("The address may be mistyped, or the page has moved.", "Adres yanlış yazılmış ya da sayfa taşınmış olabilir.")}</p>{buttons((L("Go to the home page", "Ana sayfaya git"), url(""), True), (L("Download", "İndir"), url("download"), False))}</section>""")


PAGES = {"": home, "lumiere": lumiere, "download": download, "lumiere/releases": releases,
         **{f"lumiere/releases/{r['tag'].removeprefix('v')}": (lambda r=r: release(r)) for r in RELEASES if has_notes(r)}}
if MODELS:
    PAGES |= {"models": models, **{f"models/{slug(m['name'])}": (lambda m=m: model(m)) for m in MODELS}}
if PRIVACY:
    PAGES["privacy"] = privacy


# ---------------------------------------------------------------- the frame around every page

def frame(page: str, main: str) -> str:
    other = "tr" if LANG == "en" else "en"
    nav = [("lumiere", "Lumière")] + ([("models", L("Models", "Modeller"))] if MODELS else []) + [("download", L("Download", "İndir"))]

    def here(p: str) -> str:
        return ' aria-current="page"' if page == p else (' aria-current="true"' if page.startswith(p + "/") else "")
    links = "".join(f'<a href="{url(p)}"{here(p)}>{t}</a>' for p, t in nav)
    swap = f'<a class="lang" href="{url(page, other)}" lang="{other}" hreflang="{other}" data-lang="{other}">{"Türkçe" if other == "tr" else "English"}</a>'
    foot = [(L("Site", "Site"), [("ALICE", url("")), ("ALICE Lumière", url("lumiere")), *([(L("Models", "Modeller"), url("models"))] if MODELS else []), (L("Download", "İndir"), url("download")), (L("Versions", "Sürümler"), url("lumiere/releases"))]),
            (L("Help", "Yardım"), [(L("Guide", "Rehber"), guide()), (L("Fix a problem", "Sorun giderme"), guide("troubleshooting")), (L("Ask a question", "Soru sor"), GH + "/discussions"), (L("Report a bug", "Hata bildir"), GH + "/issues/new/choose")]),
            (L("Project", "Proje"), [(L("Code on GitHub", "GitHub'da kod"), GH), (L("Report a security problem", "Güvenlik açığı bildir"), GH + "/security/policy"), (L("License (AGPL v3)", "Lisans (AGPL v3)"), GH + "/blob/main/LICENSE"), *([(L("Privacy", "Gizlilik"), url("privacy"))] if PRIVACY else [])])]
    cols = "".join(f"<div><h2>{t}</h2><ul>" + "".join(f'<li><a href="{h}">{n}</a></li>' for n, h in rows) + "</ul></div>" for t, rows in foot)
    return f"""<a class="skip" href="#{'main' if not ONE else f'{LANG}-{(page or "home").replace("/", "-").replace(".", "-")}'}">{L("Skip to the content", "İçeriğe geç")}</a>
<header><div class="wrap bar"><a class="logo" href="{url('')}">ALICE</a><nav aria-label="{L('Pages', 'Sayfalar')}">{links}</nav>{swap}</div></header>
<main{'' if ONE else ' id="main"'}>{main}</main>
<footer><div class="wrap"><div class="cols">{cols}</div><p>{L("ALICE stands for Artificial Logic and Intelligence Computation Engine.", "ALICE'in açılımı Artificial Logic and Intelligence Computation Engine.")}</p></div></footer>"""


def document(page: str, title: str, desc: str, body: str) -> str:
    base = CFG["base"]
    alt = "" if page == "404" else "".join(f'<link rel="alternate" hreflang="{x}" href="{base}{url(page, y)}">' for x, y in (("en", "en"), ("tr", "tr"), ("x-default", "en"))) + f'<link rel="canonical" href="{base}{url(page)}">'
    full = title if title.startswith("ALICE") else f"{title} | ALICE"
    return f"""<!DOCTYPE html>
<html lang="{LANG}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{full}</title><meta name="description" content="{e(desc)}">{'<meta name="robots" content="noindex">' if DRAFT or page == "404" else ''}
{alt}<meta property="og:type" content="website"><meta property="og:site_name" content="ALICE"><meta property="og:title" content="{full}"><meta property="og:description" content="{e(desc)}"><meta property="og:image" content="{base}/static/img/share.jpg"><meta name="twitter:card" content="summary_large_image">
<meta name="color-scheme" content="light dark"><meta name="theme-color" media="(prefers-color-scheme: light)" content="#ffffff"><meta name="theme-color" media="(prefers-color-scheme: dark)" content="#191919">
<link rel="icon" href="/static/favicon.svg" type="image/svg+xml"><link rel="preload" href="/static/fonts/Geist.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="/static/site.css"><script src="/static/site.js" defer></script></head><body>
{body}
</body></html>
"""


def main() -> None:
    global LANG
    out = Path(sys.argv[1])
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(HERE / "static", out / "static")
    seen, whole = [], []
    for LANG in ("en", "tr"):
        for page, make in PAGES.items():
            title, desc, body = make()
            if ONE:
                pid = url(page)[1:]
                whole.append(f'<div class="view" id="{pid}" lang="{LANG}" data-title="{e(title)}" hidden>{frame(page, body)}</div>')
                continue
            f = out / ("tr" if LANG == "tr" else "") / page / "index.html"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(document(page, title, desc, frame(page, body)), "utf-8")
            seen.append(CFG["base"] + url(page))
    if ONE:
        (out / "index.html").write_text(
            '<!DOCTYPE html>\n<html lang="tr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>alicelabs.app taslağı</title>'
            '<meta name="claude:search" content="Private draft of the ALICE website in Turkish and English: home page, ALICE Lumière, download, versions, models and privacy. Click through it like the real site; the links between pages work.">'
            '<link rel="stylesheet" href="static/site.css"></head><body>\n' + "\n".join(whole) + '\n<script src="static/site.js"></script></body></html>\n', "utf-8")
        print(f"one page, {len(whole)} views")
        return
    LANG = "en"
    title, desc, body = missing()
    (out / "404.html").write_text(document("404", title, desc, frame("404", body)).replace(url("404", "tr"), url("", "tr")), "utf-8")
    (out / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(f"<url><loc>{u}</loc></url>" for u in seen) + "</urlset>\n", "utf-8")
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {CFG['base']}/sitemap.xml\n", "utf-8")
    print(f"{len(seen)} pages")


main()
