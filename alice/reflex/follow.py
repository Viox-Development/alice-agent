"""Requests that lean on the one before them, without a model: "YouTube'u aç", then only "lofi ara"; "sesi 50 yap", then "70 yap";
"Spotify'ı aç", then "onu sağa yasla"; "bir de Discord".

What was opened is kept for a short while, but the screen decides: "onu" is a window only while the one that was opened is in front, and
a site is searched while it is the page that is seen, whoever opened it. Where that can't be told, the request goes to the model, which
has the last requests in front of it (alice/voice/live_mind.py story).
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from alice.reflex.target import norm

if TYPE_CHECKING:
    from alice.reflex.instant import InstantPlan

KEEP = 180.0  # s: how long what was opened is what they are busy with
SOON = 60.0  # s: how long "70 yap" is about the volume, and "bir de X" about the request before it
LOADING = 10.0  # s: a page that was just opened has no title yet

_turned = False  # has a request gone to the model since something was opened?
_last: dict[str, tuple[float, "InstantPlan", str]] = {}  # "open" | "volume" -> when, what, and the path or address it was


def note(plan: "InstantPlan", target: str = "") -> None:
    """This was done just now."""
    global _turned
    if plan.kind == "open":
        _turned = False
        _last["open"] = (time.monotonic(), plan, target)
    elif plan.kind == "volume" or plan.kind == "key" and plan.arg.startswith("volume"):
        _last["volume"] = (time.monotonic(), plan, target)


def forget() -> None:
    _last.clear()


def turned() -> None:
    """Another request came in between, for the model: "70 yap" is about that one now, not about the volume, and "bir de X"
    is not one more app to open. What is in front still decides "onu" and "lofi ara"."""
    global _turned
    _turned = True
    _last.pop("volume", None)


def _before(kind: str, within: float) -> tuple["InstantPlan", str] | None:
    got = _last.get(kind)
    return (got[1], got[2]) if got is not None and time.monotonic() - got[0] <= within else None


# ------------------------------------------------------------------ the words
_JOIN = frozenset("de da bide birde ayrica peki tamam also then and".split())  # "bir de": the "bir" is gone by then
_ALSO = frozenset("de da bide birde ayrica also and".split())
_SEARCH = [re.compile(r"^(?P<q>.+?)(?: (?:da|de))? (?:ara|arat)$"), re.compile(r"^search (?:for |up )?(?P<q>.+)$")]
_WEB = re.compile(r"^(?:internette|internetten|webde|nette) (?P<q>.+) (?:ara|arat)$|^search the (?:web|internet) for (?P<en>.+)$")
# What is looked for somewhere else than on the page: "notlarımda ... ara", "Spotify'da ... ara"
_ELSEWHERE = re.compile(r"^\S{3,}[dt][ae]n? |^\S{3,}'[dt][ae]n?$|\b(dosya|klasor|bilgisayar|sayfa|sohbet|mesaj|mail|kasa|proje|file|folder|computer|page|chat|message|email)")
_SOMEONE = re.compile(r"^(\S+'[yn]?[iu]|(anne|baba|abi|abla|kardes|dede|teyze|hala|amca|dayi|sevgili|arkadas)\w*|polisi|ambulansi|itfaiyeyi|beni|\d+)$")
# "Ara" is also "call" and "a break": "doktoru ara", "yarın ara", "kısa bir ara", "yemeğe ara"
_NOT_LOOKED_FOR = re.compile(
    r"^(taksi|(doktor|mudur|hoca|ogretmen|patron|komsu|avukat|usta|muhasebeci|eczane|hastane|okul|ofis|servis|kuafor|berber|kurye|ev|is)"
    r"(y?[iu]|m[iu]|[iu]m[iu])?|(biraz|yarin|bugun|simdi|sonra|birazdan|aksam|sabah|hemen|tekrar|yemege|derse|ise|oyuna))$|(^| )(bir|bi)$")
# ... and what says who is to be called, when, or for how long: "beni sonra ara", "işin bitince ara", "10 dakika ara"
_CALL_OR_BREAK = re.compile(
    r"(^| )(beni|bizi|seni)( |$)|^(me|us|up)$|(^| )(sonra|once|yarin|birazdan|simdi|istersen|sakin|later|tomorrow|olunca|gelince|"
    r"bitince|cikinca|donunce)$|(^| )(\d+|bir|iki|uc|dort|bes|on|yirmi|otuz) (dk|dakika|dakikalik|saniye)$")
_LEVEL = re.compile(r"^(?:yuzde |%)?(?P<n>\d{1,3}) (?:yap|olsun)$|^make it (?P<en>\d{1,3})(?: ?%| percent)?$")
_AGAIN = re.compile(r"^(?:(?:onu|bunu|sunu) )?(?:tekrar|yeniden|yine|bir daha) ac$|^(?:re)?open (?:it|that)(?: again)?$")
_IT_TR = re.compile(r"^(?:onu|bunu|sunu) (?P<do>kapat|kucult|buyut|asagi al|(?:sola|saga|sol tarafa|sag tarafa) (?:yasla|al|koy|daya|tasi|cek)|"
                    r"(?:obur|diger|oteki|ikinci) (?:ekran|monitor)[ae] (?:al|tasi|gonder|koy|at|gecir))$")
_IT_EN = re.compile(r"^close (?:it|that)$")
_INSIDE = re.compile(r"^(?:(?:onun|bunun) )?(?:icindeki|oradaki|ordaki|buradaki|burdaki) (?P<name>.+?)(?:'?n?[iu]n)?(?: klasor(?:u|unu|une))? (?:ac|gir|git)$|"
                     r"^open (?:the )?(?P<en>.+?) folder (?:in there|inside|in it)$")
_EXPLORER = re.compile(r" - (file explorer|dosya gezgini|windows gezgini|explorer)$")
# "Bir de ..." that is a request of its own and not a name
_NO_NAME = frozenset("""ac kapat ara arat bul yaz oku ozetle cevir gonder yolla sil bak soyle anlat acikla yap at ver et ekle cal oynat izle dinle kaydet
indir yukle hatirla kur goster git gir gec don al koy tasi kopyala yapistir bas tikla sor iste duzelt degistir hazirla ciz say olsun lazim var yok ne
neden nasil kim nerede nerde hangi kac mi mu bu su o bunu sunu onu bana ben sen biz sey seyi seyler it this that me you what why how who where open
close write read send find search show tell make play delete click type""".split())


def _name_only(low: list[str]) -> bool:
    return 1 <= len(low) <= 3 and not any(w in _NO_NAME for w in low) and not re.search(r"(sana|sene|[ae]lim|misin|musun)$", low[-1])


# ------------------------------------------------------------------ what is in front
def _site_seen(front: Any) -> str:
    """The searchable site of the page in front, by the part of its title where a site writes its name: "(2) lofi - YouTube - Opera"."""
    from alice.reflex import instant, places

    if not instant._is_browser(front):
        return ""
    found = ""
    for part in re.split(r"\s+[-–—|·•]\s+", re.sub(r"^\(\d+\+?\)\s*", "", front.title or "")):
        name = re.sub(r"(?<=^google)('da ara| search)$", "", norm(part).strip())
        found = name if name in places._SEARCH else found
    return found


def _site(front: Any) -> str:
    """Where "lofi ara" searches: the site in front, or the one that was just opened and is still loading."""
    from alice.reflex import instant, places

    if seen := _site_seen(front):
        return seen
    if (last := _before("open", KEEP)) is None:
        return ""
    kind, _sep, rest = last[0].place.partition(":")
    site = rest.partition(":")[0] if kind in ("site", "search") else ""
    if site not in places._SEARCH:
        return ""
    title = norm(getattr(front, "title", "") or "").strip()
    here = instant._is_browser(front) and places.in_front(site, title)
    return site if here or title == "alice" or _before("open", LOADING) is not None else ""


def _in_front(front: Any) -> str:
    """What "onu" is: "window" or "tab" when the thing that was opened last is what is in front, else ""."""
    from alice.reflex import here, instant, places

    if (last := _before("open", KEEP)) is None or front is None:
        return ""
    plan = last[0]
    kind, _sep, rest = plan.place.partition(":")
    if kind in ("site", "search"):
        return "tab" if instant._is_browser(front) and places.in_front(rest.partition(":")[0], norm(front.title or "")) else ""
    if kind in ("folder", "dir"):
        explorer = norm(front.process or "") == "explorer.exe" and front.title != "Program Manager"  # that one is the desktop
        return "window" if explorer or _EXPLORER.search(norm(front.title or "").strip()) else ""
    return "window" if not kind and here.window_called(norm(plan.arg), [front]) is not None else ""


def _inside(name: str) -> "InstantPlan | None":
    """The folder of that name in the folder that was opened last."""
    from alice.reflex.instant import InstantPlan

    last = _before("open", KEEP)
    if last is None or last[0].place.partition(":")[0] not in ("folder", "dir") or not last[1]:
        return None
    tries = {name, re.sub(r"'?[yn]?[iu]$", "", name)}
    try:
        found = [p for p in Path(last[1]).iterdir() if norm(p.name) in tries and not p.name.startswith(".") and p.is_dir()]
    except OSError:
        return None
    return InstantPlan("open", found[0].name, f"open {found[0].name}", place=f"dir:{found[0]}") if len(found) == 1 else None


# ------------------------------------------------------------------ the request, whole
def joined(said: list[str], low: list[str]) -> int:
    """How many words in front only tie this request to the one before: "bir de", "peki"."""
    n = 0
    while n < len(low) - 1 and low[n].rstrip(",") in _JOIN:
        n += 1
    return n


def match(said: list[str], low: list[str], also: bool = False) -> "InstantPlan | str | None":
    """What this request is with the one before it in mind: a plan, or the same request in full words. None: it stands alone.
    `also`: it began with "bir de"."""
    from alice.reflex import instant, places

    t = " ".join(low)
    if _AGAIN.match(t):
        return last[0] if (last := _before("open", KEEP)) is not None else None
    if m := _LEVEL.match(t):
        return f"sesi {m['n'] or m['en']} yap" if _before("volume", SOON) is not None else None
    if (m := _IT_TR.match(t)) or _IT_EN.match(t):
        what, do = _in_front(instant.front_window()), m["do"] if m else "kapat"
        return f"pencereyi {do}" if what == "window" else "sekmeyi kapat" if what == "tab" and do == "kapat" else f"pencereyi {do}" if what else None
    if m := _INSIDE.match(t):
        return _inside(m["name"] or m["en"])
    if (m := places._FOLDER_TR.match(t) or places._FOLDER_EN.match(t)) and not m["root"] and m["name"] not in places._FOLDER:
        return _inside(m["name"])
    if m := _WEB.match(t):
        return _search("google", said, low, m["q"] or m["en"])
    for rx in _SEARCH:
        if m := rx.match(t):
            q = m["q"]
            if _ELSEWHERE.search(q) or _SOMEONE.match(q) or _NOT_LOOKED_FOR.search(q) or _CALL_OR_BREAK.search(q) or q.split()[0] in _NO_NAME:
                return None
            return _search(_site(instant.front_window()), said, low, q)
    bare = low[:-1] if len(low) > 1 and low[-1] in ("da", "de") else low if also else []
    if bare and _name_only(bare) and (last := _before("open", SOON)) is not None and not _turned:
        words = said[:len(bare)]
        if last[0].place.startswith("search:"):
            return _search(_site(instant.front_window()), words, bare, " ".join(bare), grows=True) if also else None
        return " ".join(words) + " aç"
    return None


def _search(site: str, said: list[str], low: list[str], q: str, grows: bool = False) -> "InstantPlan | None":
    from alice.reflex import places
    from alice.reflex.instant import InstantPlan

    if not site or places._NOT_A_QUERY.search(q) or len(q) > places.MAX_QUERY:
        return None
    words = places._spoken(said, low, q)
    return InstantPlan("open", f"{site}: {words}", f"open {site}: {words}", place=f"search:{site}:{words}", grows=grows)
