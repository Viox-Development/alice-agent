"""What on the screen does the user mean? 

"Ekrandaki videoya tıkla", "click the second link", "Kaydet'e bas", "şuna tıkla": one click on something the user can
already see. The decision engine used to be asked for all of these. It got a flat list of up to 60 items and a goal
translated to English, with nothing saying which of them is a video or where the pointer is, so it guessed, and a wrong
guess is a click on something else entirely.

`parse` reads such a request (Turkish or English, with Turkish suffixes) into a `Spec`: the name, the kind of thing, a
position ("the second", "on the right") and whether it points ("şu", "this"). `resolve` finds it among the items the
screen agent has read:

- ``clear``: exactly one thing fits, it is clicked with no model call;
- ``which``: several things of that kind fit equally and nothing says which. Nothing is clicked, the user is asked;
- ``already``: what was asked for is the case ("play the video", and it is playing);
- ``none``: nothing here fits by these rules. The decision engine looks, as before.

It is strict on purpose: a question costs a second, a wrong click costs the user's trust. Everything here is a pure
function of what was read, so it takes about a millisecond.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field, replace

from alice.reflex.perceive import QUOTED_RX, Item, Screen, _overlap

Rect = tuple[float, float, float, float]
Point = tuple[float, float]

_ASCII = str.maketrans("çğıöşüâîû", "cgiosuaiu")
_WORD = re.compile(r"[^\W_]+", re.U)
_SUFFIX = re.compile(r"['’`]([a-zçğıöşü]{1,6})\b", re.I)


def norm(text: str) -> str:
    """Lower case, Turkish letters to plain ones: speech recognition and OCR both lose the dots."""
    return (text or "").replace("İ", "i").replace("I", "ı").lower().replace("\u0307", "").translate(_ASCII)


def tokens(text: str) -> list[str]:
    """Words of `text`, normalised, without the suffix after an apostrophe ("Impossible'a" -> "impossible")."""
    return _WORD.findall(norm(_SUFFIX.sub("", text or "")))


# ------------------------------------------------------------------ the request
# Only the forms that ask for it. Any ending used to do, and "Kaydet'e tıklama" (don't), "tıkladın mı" (did you) and
# "tıklayamıyorum" (I can't) were clicked too.
_TIKLA = r"tikla(r|sana|sene|yin|yiniz|yiver|yabilir)?"
_OYNAT = r"(oynat|baslat)(ir|sana|sene|in|iniz|iver|abilir)?"
_TR_VERB = re.compile(rf"^({_TIKLA}|bas(ar|sana|in|iver|abilir)?|sec(er|sana|in|ebilir)?|ac(ar|sana|in|iver|abilir)?|{_OYNAT})$")
# English says it with other words: "don't click it", "should I click this", "what happens if I click this".
_NOT_ASKED = re.compile(r"\b(do not|don['’]?t|never|without|should (i|we)|shall (i|we)|(did|do|have|had) you|if (i|we|you)|when (i|we|you)|"
                        r"(can|could|may|must) (i|we)|why|sakin)\b")
_EN_VERB = re.compile(r"^(click|clicking|tap|press|push|hit|select|choose|pick|open|play|start)$")
_OPENS = re.compile(r"^(ac(ar|sana|in|iver|abilir)?|open)$")
_PLAYS = re.compile(rf"^({_OYNAT}|play|start)$")
_CLICKS = re.compile(rf"^({_TIKLA}|bas(ar|sana|in|iver|abilir)?|click|clicking|tap|press|push|hit)$")
_ANY_ONE = {"a", "an", "bir", "bi", "any", "some", "herhangi"}
# Another kind of action, a second job or a key press: not one plain click, the screen agent plans it.
_NOT_A_CLICK = re.compile(
    r"\b(yaz(?!an\b|ili\b)\w*|gir|doldur\w*|gonder\w*|kopyala\w*|yapistir\w*|surukle\w*|kaydir\w*|sonra|ardindan|ve|ya da|veya|"
    r"cift|sag tikla\w*|sag tus\w*|basili|uzun|tuslari\w*|enter|escape|type|write|enter|fill|drag|scroll|then|and|or|"
    r"double|right[- ]click\w*|hold|shortcut|kisayol\w*|arat\w*|search for|ctrl|alt|shift|f\d{1,2})\b|[,;>]")
# "Gönder düğmesine bas", "the Enter button": there the word is what the button is called.
_BUTTON_NAME = re.compile(r"\b[^\W_]+['’`]? (?=(dugme|buton|sekme|simge|ikon|button|tab|icon)\w*\b)")
_KEY_PRESS = re.compile(r"\b(tusuna|tusa|key)\b")
_POINTS = {"su", "suna", "sunu", "sundaki", "surada", "suradaki", "suraya", "bu", "buna", "bunu", "bundaki", "burada",
           "buradaki", "buraya", "o", "ona", "onu", "this", "that", "here", "there"}
_FILLER = _POINTS | {
    "ekran", "ekranda", "ekrandaki", "ekranimda", "ekranimdaki", "ekrana", "gorunen", "gordugun", "gorulen", "cikan",
    "duran", "olan", "yazan", "yer", "yere", "yeri", "sey", "seye", "seyi", "sen", "bana", "bir", "tane", "tanesi",
    "tanesine", "lutfen", "alice", "hey", "hadi", "simdi", "hemen", "ya", "yaa", "mi", "misin", "musun", "misiniz",
    "bi", "biraz", "ustune", "uzerine", "adli", "isimli", "adinda", "the", "a", "an", "on", "in", "at", "of", "to",
    "my", "me", "for", "it", "one", "please", "screen", "visible", "shown", "showing", "named", "called", "titled",
    "labeled", "labelled", "can", "you", "could", "now", "with", "says", "saying", "thing", "item", "is", "which",
    "hangi", "kendi", "kendisine", "da", "de"}
_ORDINAL = {"ilk": 1, "birinci": 1, "ikinci": 2, "ucuncu": 3, "dorduncu": 4, "besinci": 5, "altinci": 6, "yedinci": 7,
            "sekizinci": 8, "dokuzuncu": 9, "onuncu": 10, "son": -1, "sonuncu": -1, "sondaki": -1, "bastaki": 1,
            "first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5,
            "5th": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "last": -1}
_SIDE = {"sagdaki": "right", "sagda": "right", "soldaki": "left", "solda": "left", "ustteki": "top", "ustte": "top",
         "yukaridaki": "top", "alttaki": "bottom", "altta": "bottom", "asagidaki": "bottom", "ortadaki": "middle",
         "ortada": "middle", "right": "right", "left": "left", "top": "top", "upper": "top", "bottom": "bottom",
         "lower": "bottom", "middle": "middle", "center": "middle", "centre": "middle"}
# What Turkish adds to a noun in such a sentence. "settings" is not "set" with a suffix.
_CASE = r"(i|u|a|e|[sy][iu]|[yn][iuae]|s?[iu]n[iuae]|n?[iu]n|[dt][ae](n|ki)?|y?l[ae]|[iu]?m[iuae]?|c[iu][kg][iuae]?)?$"
_CASES = re.compile(r"^(lar|ler)?" + _CASE)


def _noun(*stems: str) -> re.Pattern[str]:
    """The singular of a noun with its cases. "Videolar" and "Videos" are what a tab or a menu entry is called."""
    return re.compile(rf"^({'|'.join(stems)}){_CASE}")


_KINDS: list[tuple[str, re.Pattern[str]]] = [
    ("video", _noun("video", "klip", "klib", "clip")),
    ("link", _noun("link", "baglanti", "hyperlink")),
    ("button", _noun("dugme", "buton", "button")),
    ("tab", _noun("sekme", "tab")),
    ("menu", _noun("menu")),
    ("field", _noun("kutu", "alan", "field", "box", "input")),
    ("song", _noun("sarki", "parca", "muzik", "muzig", "song", "track")),
    ("image", _noun("resim", "resm", "gorsel", "fotograf", "fotograg", "foto", "picture", "image", "photo")),
    ("icon", _noun("simge", "ikon", "icon", "logo")),
]
# Words that say what the thing is and are rarely written on it ("genel kanalına", "the Projects folder").
_SORT = _noun("kanal", "klasor", "dosya", "kisi", "sohbet", "grup", "grub", "sunucu", "liste", "sayfa", "site",
              "uygulama", "secenek", "seceneg", "yazi", "baslik", "baslig", "sonuc", "sonuca", "oyun", "film", "dizi",
              "kart", "satir", "hesap", "hesab", "profil", "mesaj", "bolum", "channel", "folder", "file", "chat",
              "group", "server", "page", "option", "text", "title", "card", "row", "result", "entry", "movie", "game",
              "account", "message", "section", "app", "renk", "reng", "arac", "color", "colour", "tool", "swatch")
# What each kind is called in the accessibility tree and the DOM.
_ROLES = {"link": {"hyperlink", "link", "a"}, "button": {"button", "splitbutton", "input[submit]", "input[button]"},
          "tab": {"tabitem", "tab"}, "menu": {"menuitem", "menubar", "menu", "button", "splitbutton"},
          "field": {"edit", "combobox", "textbox", "searchbox", "input", "textarea", "input[text]", "input[search]"}}
_KEY_NAMES = {"enter", "escape", "esc", "space", "bosluk", "tab", "delete", "backspace", "home", "end"}


@dataclass(frozen=True)
class Spec:
    """One click request. `name`: the words that must be on the thing itself."""

    name: tuple[str, ...] = ()
    sort: tuple[str, ...] = ()  # "kanal", "folder": what it is, looked for on the thing only to settle a tie
    exact: str = ""  # the text between quotes, normalised
    kind: str = ""  # video | link | button | tab | menu | field | song | image | icon | ""
    ordinal: int = 0  # 1 = the first, -1 = the last, 0 = not said
    side: str = ""  # left | right | top | bottom | middle | ""
    points: bool = False  # "şu", "this": the pointer says which one
    opens: bool = False  # "aç", "open"
    plays: bool = False  # "oynat", "play"
    place: tuple[str, ...] = ()  # where it is ("YouTube'daki"): a word of the window title


@dataclass
class Match:
    status: str  # clear | which | already | none
    item: Item | None = None
    why: str = ""
    candidates: list[Item] = field(default_factory=list)


def parse(goal: str) -> Spec | None:
    """The request as a `Spec`, or None when it is not one plain click (typing, keys, a double click, two jobs)."""
    from alice.reflex.agent import no_touch_goal

    goal = " ".join((goal or "").split()).rstrip(".!?… ").replace("''", '"')
    if not goal or len(goal) > 200 or no_touch_goal(goal):
        return None
    goal = re.sub(r"(?:(?<=\s)|^)(\d{1,2})\.\s*(?=[^\W\d_])", r"\1inci ", goal)  # "3. videoya"
    quoted = QUOTED_RX.findall(goal)
    if not quoted:  # 'Save' in single quotes, but not the apostrophe of a Turkish suffix
        quoted = re.findall(r"(?:(?<=\s)|^)'([^']{2,60})'(?=\s|$)", goal)
    bare = goal
    for part in quoted:
        bare = bare.replace(part, " ")
    plain = _BUTTON_NAME.sub("", norm(bare))
    if _NOT_ASKED.search(norm(bare)):
        return None
    if _NOT_A_CLICK.search(plain) or (_KEY_PRESS.search(plain) and not quoted):
        return None
    place = tuple(norm(w) for w, s in re.findall(r"([^\W_]+)['’`]([a-zçğıöşü]+)\b", bare)
                  if norm(s) in ("da", "de", "ta", "te", "daki", "deki", "taki", "teki"))
    words = tokens(bare)
    said = [n for n, w in enumerate(words) if w not in _FILLER]
    # Turkish ends with its verb, English starts with it. Any other verb is part of a name ("Oynat düğmesine bas",
    # "click the Open button").
    if said and _TR_VERB.match(words[said[-1]]):
        verb = said[-1]
    else:
        verb = next((n for n in said if _EN_VERB.match(words[n])), -1)
    if verb < 0:
        return None
    if _ANY_ONE & set(words) and not _CLICKS.match(words[verb]):
        return None  # "pick a tech", "bir video aç": any one will do, that is a job and not the name of a thing
    kind, ordinal, side, name = "", 0, "", []
    points = any(w in _POINTS for w in words)
    kinds = [(n, k) for n, w in enumerate(words) for k, rx in _KINDS if rx.match(w)]
    if kinds:
        kind = kinds[-1][1]  # "video sekmesi": the last kind word is what it is, an earlier one is its name
    for n, w in enumerate(words):
        if n == verb or w in _FILLER or w in place or any(n == m and k == kind for m, k in kinds):
            continue
        if w in _ORDINAL:
            ordinal = _ORDINAL[w]
        elif w in _SIDE:
            side = _SIDE[w]
        elif (m := re.fullmatch(r"(\d{1,2})(inci|nci|uncu|ncu|th)", w)) and kind:
            ordinal = int(m.group(1))
        else:
            name.append(w)
    exact = " ".join(tokens(quoted[0])) if quoted else ""
    sort = [w for w in name if _SORT.match(w)]
    if len(sort) < len(name) or exact or kind:
        name = [w for w in name if w not in sort]
    else:
        sort = []  # "Dosya'ya tıkla": that is its name
    if any(w in _KEY_NAMES for w in name) and not kind:
        return None
    if not (name or exact or kind or points):
        return None
    return Spec(tuple(name), tuple(sort), exact, kind, ordinal, side, points, bool(_OPENS.match(words[verb])),
                bool(_PLAYS.match(words[verb])), place)


# Words that say the thing is already on the screen, in what was heard (not in a retelling by a model).
_ON_SCREEN = re.compile(
    r"\b(ekran(da|daki|imda|imdaki)|on (the|my) screen|tikla\w*|click\w*|(sag|sol|ust|alt|orta|asagi|yukari)(da|ta|ida)?"
    r"(ki|deki|taki|daki|teki)|su(nu|na|ndaki|radaki)|bu(nu|na|ndaki|radaki)|(su|bu|this|that) (video|klip|clip|sarki|"
    r"song|link|baglanti|dugme|buton|button|resim|sekme|tab|simge|icon)\w*)\b")
_ELSEWHERE = re.compile(r"\b(ara|arat\w*|bul|bulup|search\w*|find|google\w*|yeni (sekme|pencere)\w*|new (tab|window)|"
                        r"kapat\w*|close)\b")


def on_screen_request(heard: str) -> bool:
    """Did the user ask, in one plain click, for something they already see? Used to keep a "click the video on the
    screen" from becoming a YouTube search."""
    said = norm(heard)
    return bool(_ON_SCREEN.search(said)) and not _ELSEWHERE.search(said) and parse(heard) is not None


def about_the_screen(heard: str) -> bool:
    """Did the user ask for something on their screen, however many steps it takes? Then the window is worth reading
    before the first step is chosen (alice/tools/meta.py prepare_screen)."""
    said = norm(heard)
    return bool(_ON_SCREEN.search(said)) and not _ELSEWHERE.search(said)


# ------------------------------------------------------------------ matching names
_SOFT = {"b": "p", "d": "t", "g": "k"}  # kitap -> kitabı, renk -> rengi


def same_word(said: str, shown: str) -> bool:
    """Is `said` the word `shown`, perhaps with a Turkish suffix or one misheard letter?"""
    if said == shown:
        return True
    if len(shown) >= 3 and said.startswith(shown) and _CASES.match(said[len(shown):]):
        return True
    stem = len(shown) - 1
    if (len(shown) >= 4 and len(said) > stem and said[:stem] == shown[:stem] and _SOFT.get(said[stem]) == shown[-1]
            and _CASES.match(said[len(shown):])):
        return True
    return (min(len(said), len(shown)) >= 5 and said[0] == shown[0] and not (said.isdigit() or shown.isdigit())
            and difflib.SequenceMatcher(None, said, shown).ratio() >= 0.86)


# What a button is called in one language and in the other. Only words that mean the same on every button.
_CALLED = [{norm(w) for w in row.split(", ")} for row in (
    "gönder, send", "kaydet, save", "iptal, iptal et, vazgeç, cancel", "sil, delete", "kapat, close", "sonraki, ileri, next",
    "önceki, previous", "geri, back", "ara, search", "ayarlar, settings", "kopyala, copy", "yapıştır, paste", "paylaş, share",
    "indir, download", "yükle, upload", "duraklat, pause", "oynat, play", "yenile, refresh, reload", "düzenle, edit", "ekle, add",
    "beğen, like", "yanıtla, reply", "abone ol, subscribe", "giriş yap, oturum aç, sign in, log in, login", "devam, devam et, continue",
    "yazdır, print", "geri al, undo", "yinele, redo", "sesi kapat, mute", "ana sayfa, home")]


def also_called(name: str) -> list[str]:
    """What the button with this name is called in the other language: "Gönder" is "Send" in an English app. [] = not known."""
    said = " ".join(tokens(name))
    return next((sorted(row - {said}) for row in _CALLED if said in row), [])


def _label(item: Item) -> list[str]:
    return tokens(item.full or item.label)


def _fits_kind(item: Item, kind: str) -> bool:
    roles = _ROLES.get(kind)
    if kind == "field":
        return item.editable or item.role.lower() in (roles or ())
    return roles is None or item.role.lower() in roles


def _same_place(a: Item, b: Item) -> bool:
    return bool(a.rect and b.rect and (_overlap(a.rect, b.rect) > 0.5 or _overlap(b.rect, a.rect) > 0.5))


def _merge(items: list[Item]) -> list[Item]:
    """One entry per thing: a control and the text read inside it are the same target (the control is kept)."""
    out: list[Item] = []
    for i in items:
        twin = next((n for n, o in enumerate(out) if _same_place(i, o)), None)
        if twin is None:
            out.append(i)
        elif out[twin].source == "ocr" and i.source != "ocr":
            out[twin] = i
    return out


def _reading_order(items: list[Item]) -> list[Item]:
    """Rows from top to bottom, each from left to right."""
    left = sorted((i for i in items if i.center), key=lambda i: i.center[1])  # type: ignore[index]
    rows: list[list[Item]] = []
    for i in left:
        if rows and abs(rows[-1][0].center[1] - i.center[1]) < 0.06:  # type: ignore[index]
            rows[-1].append(i)
        else:
            rows.append([i])
    return [i for row in rows for i in sorted(row, key=lambda i: i.center[0])]  # type: ignore[index]


def _on_side(item: Item, side: str) -> bool:
    if item.center is None:
        return False
    x, y = item.center
    return {"left": x < 0.45, "right": x > 0.55, "top": y < 0.45, "bottom": y > 0.55,
            "middle": 0.25 <= x <= 0.75 and 0.2 <= y <= 0.8}[side]


def _under(items: list[Item], at: Point | None) -> Item | None:
    """The smallest item the pointer is on."""
    if at is None:
        return None
    hits = [i for i in items if i.rect and i.rect[0] <= at[0] <= i.rect[2] and i.rect[1] <= at[1] <= i.rect[3]]
    return min(hits, key=lambda i: (i.rect[2] - i.rect[0]) * (i.rect[3] - i.rect[1]), default=None)  # type: ignore[index]


def _choose(cands: list[Item], spec: Spec, pointer: Point | None, what: str) -> Match:
    """One of several things that fit: by position, by the pointer, else the user is asked."""
    pool = _reading_order(cands)
    if spec.side:
        pool = [i for i in pool if _on_side(i, spec.side)] or pool
    if spec.ordinal:
        n = spec.ordinal - 1 if spec.ordinal > 0 else len(pool) - 1
        if 0 <= n < len(pool):
            return Match("clear", pool[n], f"{what} number {n + 1} of {len(pool)}", pool)
        return Match("which", None, f"only {len(pool)} {what}(s) on screen", pool)
    if len(pool) == 1:
        return Match("clear", pool[0], f"the only {what} that fits", pool)
    under = _under(pool, pointer)
    if under is not None:
        return Match("clear", under, f"the {what} under the pointer", pool)
    return Match("which", None, f"{len(pool)} {what}s fit", pool)


def _by_name(spec: Spec, items: list[Item], pointer: Point | None, of_kind: list[Item]) -> Match:
    want = tuple(spec.exact.split()) or spec.name
    scored: list[tuple[float, float, bool, Item]] = []
    for i in items:
        if i.editable and spec.kind != "field":
            continue  # the search box holding the same words is not the thing itself
        have = _label(i)
        if not have:
            continue
        if spec.exact:
            text = " ".join(have)
            cover = 1.0 if text == spec.exact or f" {spec.exact} " in f" {text} " else 0.0
        else:
            cover = sum(any(same_word(w, h) for h in have) for w in want) / len(want)
        if cover == 1.0 or (len(want) >= 3 and cover >= 0.66):
            close = min(1.0, len(want) * cover / len(have))  # how much of the label is what was said
            fits = _fits_kind(i, spec.kind) if spec.kind != "video" else any(i is v for v in of_kind)
            scored.append((cover, close, fits, i))
    if not scored:
        return Match("none", why="nothing on screen has that name")
    if any(k for *_r, k, _i in scored):
        scored = [s for s in scored if s[2]]
    top = max(s[0] for s in scored)
    scored = [s for s in scored if s[0] == top]
    best = max(s[1] for s in scored)
    near = _merge([i for _c, close, _k, i in sorted(scored, key=lambda s: -s[1]) if close >= best - 0.3])
    if len(near) > 1 and spec.sort:
        near = [i for i in near if any(same_word(w, h) for w in spec.sort for h in _label(i))] or near
    return _choose(near, spec, pointer, spec.kind or "item")


# ------------------------------------------------------------------ videos
_LENGTH = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")
_LIVE_BADGE = {"live", "canli", "live now"}
# "12 dakika, 34 saniye", "1.234 görüntüleme", "3 views"; not "3 dakika önce" / "5 minutes ago" (a message's age).
_VIDEO_LABEL = re.compile(r"\b\d+ ?(saat|dakika|dk|saniye|sn|hours?|minutes?|mins?|seconds?|secs?)\b(?!,? ?(once|ago))|"
                          r"\d ?(bin|mn|b|k|m)? ?(goruntuleme|izlenme|kez izlendi|izleyici|views?|watching)\b")
_VIDEO_SITE = re.compile(r"youtube|twitch|vimeo|dailymotion|netflix|tiktok|kick\b|puhutv|prime video|disney|crunchyroll")
_PLAY = re.compile(r"^(oynat|devam ettir|play|resume)\b(?! ?(list|all|now|next))")
_PAUSE = re.compile(r"^(duraklat|pause)\b")
_FULL = re.compile(r"^(tam ekran|full ?screen|enter full ?screen|exit full ?screen|sinema modu|theater mode)\b")


def _links(items: list[Item]) -> list[Item]:
    return [i for i in items if i.rect and i.source != "ocr" and i.role.lower() in ("hyperlink", "link", "a", "button",
                                                                                   "listitem", "dataitem", "image")]


def _one_video(a: Item, b: Item) -> bool:
    """The picture and the title of one video: the same words, or one right under or beside the other."""
    if a.rect is None or b.rect is None:
        return False
    x, y = norm(a.full or a.label), norm(b.full or b.label)
    if x and y and (x.startswith(y[:40]) or y.startswith(x[:40])) and min(len(x), len(y)) >= 6:
        return True
    if x != y and _VIDEO_LABEL.search(x) and _VIDEO_LABEL.search(y):
        return False  # each says its own length: two videos of a list, however close
    top, low = (a.rect, b.rect) if a.rect[1] <= b.rect[1] else (b.rect, a.rect)
    across = min(top[2], low[2]) - max(top[0], low[0])
    if across > 0.5 * min(top[2] - top[0], low[2] - low[0]) and -0.01 <= low[1] - top[3] < 0.06:
        return True
    left, right = (a.rect, b.rect) if a.rect[0] <= b.rect[0] else (b.rect, a.rect)
    down = min(left[3], right[3]) - max(left[1], right[1])
    return down > 0.5 * min(left[3] - left[1], right[3] - right[1]) and -0.01 <= right[0] - left[2] < 0.03


def videos(screen: Screen) -> list[Item]:
    """The videos on the page: links whose name carries a length or a view count, links with a length badge in their
    lower part, and on a video site a badge with a title under it."""
    links = _links(screen.items)
    found = [i for i in links if _VIDEO_LABEL.search(norm(i.full or i.label)) and i.role.lower() != "button"]
    badges = [i for i in screen.items if i.rect and (_LENGTH.match(i.label.strip()) or norm(i.label.strip()) in _LIVE_BADGE)]
    loose = []
    for b in badges:
        bw, bh = b.rect[2] - b.rect[0], b.rect[3] - b.rect[1]  # type: ignore[index]
        hosts = [i for i in links if i is not b and i.role.lower() != "listitem" and _overlap(b.rect, i.rect) > 0.8  # type: ignore[arg-type]
                 and (i.rect[2] - i.rect[0]) > 2 * bw and (i.rect[3] - i.rect[1]) > 2.5 * bh  # type: ignore[index]
                 and b.center[1] > (i.rect[1] + i.rect[3]) / 2]  # type: ignore[index]
        if hosts:
            found.append(min(hosts, key=lambda i: (i.rect[2] - i.rect[0]) * (i.rect[3] - i.rect[1])))  # type: ignore[index]
        else:
            loose.append(b)
    if not found and _VIDEO_SITE.search(norm(f"{screen.title} {screen.location}")):
        for b in loose:
            x, y = b.center  # type: ignore[misc]
            under = [i for i in screen.items if i.rect and i is not b and i not in badges and len(_label(i)) >= 2
                     and 0 <= i.rect[1] - b.rect[3] < 0.08 and i.rect[0] - 0.02 <= x and x - i.rect[0] < 0.35]  # type: ignore[index]
            if under:
                found.append(min(under, key=lambda i: (i.rect[1], x - i.rect[0])))  # type: ignore[index]
    out: list[Item] = []
    for i in found:
        twin = next((n for n, o in enumerate(out) if o is i or _one_video(i, o)), None)
        if twin is None:
            out.append(i)
        elif len(_label(i)) > len(_label(out[twin])):
            out[twin] = i  # the one that carries the title: the user is told a name, not a blank picture
    return out


def player(screen: Screen) -> Item | None:
    """The play / pause button of an open video (a player also has a full screen button: a music bar does not)."""
    ax = [i for i in screen.items if i.rect and i.source != "ocr"]
    if not any(_FULL.match(norm(i.label)) for i in ax):
        return None
    return next((i for i in ax if _PLAY.match(norm(i.label)) or _PAUSE.match(norm(i.label))), None)


def _the_video(spec: Spec, screen: Screen, pointer: Point | None) -> Match:
    pool = videos(screen)
    if not (spec.ordinal or spec.side):
        under = _under(pool, pointer) if pointer is not None else None
        if under is not None and len(pool) > 1:
            return Match("clear", under, "the video under the pointer", pool)
        button = player(screen)
        if button is not None:
            if spec.plays and _PAUSE.match(norm(button.label)):
                return Match("already", button, "the video is already playing")
            return Match("clear", button, "the open video", [button])
    if not pool:
        return Match("none", why="no video was recognised on screen")
    return _choose(pool, spec, pointer, "video")


# ------------------------------------------------------------------ the answer
def resolve(spec: Spec, screen: Screen, pointer: Point | None = None) -> Match:
    """The one item of `screen` that `spec` means. pointer: where the mouse is, as fractions of the window."""
    if screen.rest:  # a page has more than the list the decision engine gets: the target may be past its end
        screen = replace(screen, items=screen.items + screen.rest, rest=[])
    items = [i for i in screen.items if i.rect or i.source == "dom"]
    if spec.name or spec.exact:
        found = _by_name(spec, items, pointer, videos(screen) if spec.kind == "video" else [])
    elif spec.kind == "video":
        found = _the_video(spec, screen, pointer)
    elif spec.kind in _ROLES:
        pool = _merge([i for i in items if i.rect and _fits_kind(i, spec.kind)])
        if not pool:
            return Match("none", why=f"no {spec.kind} on screen")
        if len(pool) > 1 and not spec.ordinal and _under(pool, pointer) is None:
            return Match("none", why=f"{len(pool)} {spec.kind}s and no name")  # the decision engine has the context
        found = _choose(pool, spec, pointer, spec.kind)
    elif spec.points and pointer is not None:
        under = _under(items, pointer)
        if under is None:
            half = 0.004
            under = Item("", "ocr", "text", "the place under the pointer",
                         (pointer[0] - half, pointer[1] - half, pointer[0] + half, pointer[1] + half))
        return Match("clear", under, "what the pointer is on")
    else:
        return Match("none", why="nothing says what it is called")
    if found.item is not None and spec.opens and found.item.role.lower() in ("listitem", "dataitem", "treeitem"):
        return replace(found, status="none", why="opening a list entry may need a double click")
    return found


def which(match: Match, limit: int = 5) -> str:
    """The candidates in words, for the question to the user."""
    rows = [f"{n}. '{(i.full or i.label)[:70]}' ({i.where()})" for n, i in enumerate(match.candidates[:limit], 1)]
    more = len(match.candidates) - limit
    return "; ".join(rows) + (f"; and {more} more" if more > 0 else "")

