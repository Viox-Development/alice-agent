"""Instant-command fast path (issue #1357): unambiguous one-step commands run with zero model calls.

"scroll down", "next tab", "open Notepad", "switch to Chrome", "volume up", "what window is active" are fully
determined by their words. Sending them through the screen agent costs a decision-engine round-trip per step
(~0.5-2 s) for an action the code already knows. `match_instant_command` recognises them with a strict,
high-precision grammar (English and Turkish); anything else, however close ("open the report inside Notion and
delete row 2"), returns None and goes to the planner/reflex loop as before. A false trigger is worse than a miss, so
the matcher refuses on any sign of a second job, a qualifier or a destructive word.

People rarely speak in bare imperatives (#1594): "biraz aşağı kaydırır mısın", "could you scroll down a bit" and
"asagi kaydir" are the same command, so politeness, verb forms, small amounts and missing Turkish letters are folded
away before the grammar looks at the words. "Biraz daha" and "tekrar" repeat the last scroll or volume change, for
`REPEAT_FOR` seconds only.

Folders, sites, Windows' own pages and a search on a site open the same way ("downloads klasörünü aç", "youtube'da lofi ara");
which words name one, and where it is, is in alice/reflex/places.py.

`resolvable` says whether a plan can run here without guessing: an app that exists, a browser in front for "back", a
player that is playing for "pause the video". ALICE Live asks both before any model (alice/app/live_voice.py).

`run_instant` executes a plan under the active execution mode:

- ``guide``: acting commands are refused (Guide mode never touches the screen); read-only queries still answer;
- ``dry_run``: nothing is sent, the plan is only described;
- irreversible commands (``close tab``, ``close window``) still go through the safety gate: without
  ``allow_irreversible`` they stop at ``needs_confirmation``, exactly like the screen agent's irreversible-button gate.

Each run writes a Six Clocks row (task type ``instant``) with ``llm_calls == 0``.
"""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass, replace
from typing import Any, Callable

from alice.reflex import follow, here, places
from alice.reflex.target import norm

_IS_MAC = sys.platform == "darwin"
_IS_WIN = sys.platform == "win32"
_MOD = "command" if _IS_MAC else "ctrl"
_MAX_NAME_WORDS = 3
REPEAT_FOR = 15.0  # s: how long "biraz daha" and "tekrar" still mean the last scroll


@dataclass(frozen=True)
class InstantPlan:
    """What an instant command does. kind: scroll | key | open | focus | window | media | volume | lock | again | query."""

    kind: str
    # scroll direction, key combination, app name, window title, window action (close, minimize...) or media action
    arg: str = ""
    label: str = ""  # readable name of the command ("next tab")
    mutating: bool = True  # changes what is on screen (queries do not)
    irreversible: bool = False  # cannot be taken back (close tab): needs the user's explicit ask
    amount: str = ""  # "small" ("biraz", "a bit") | "large" ("çok", "a lot") | ""
    browser: bool = False  # only with a browser in front
    place: str = ""  # open: a folder, site or page instead of an app (alice/reflex/places.py)
    grows: bool = False  # ends in words that may still go on ("search youtube for lofi" ... "hip hop")
    name: str = ""  # window: the app whose window is meant ("chrome"); show: what kind of thing it is ("dugmesi")
    game: bool = False  # arrow keys for the game in front, one or several (alice/reflex/play.py)

    def describe(self) -> str:
        much = {"small": " a little", "large": " a lot"}.get(self.amount, "")
        if self.kind == "scroll":
            return f"scroll {self.arg}{much}"
        if self.kind == "key":
            return f"{self.label}{much} ({self.arg})"
        if self.kind == "open":
            return f"open {self.arg}"
        if self.kind == "focus":
            return f"bring '{self.arg}' to the front"
        return self.label


@dataclass
class InstantResult:
    status: str  # done | acted | needs_confirmation | refused | preview | error
    detail: str
    plan: InstantPlan
    llm_calls: int = 0
    first_action_ms: float | None = None

    def report(self) -> str:
        return f"instant command ({self.plan.describe()}): {self.status}: {self.detail} [0 model calls]"


# ------------------------------------------------------------------ the words
# Everything below matches words as `norm` leaves them: lower case, with plain letters for the Turkish ones, because
# speech recognition and hurried typing both lose the dots ("asagi kaydir").

# Words that mean the request is more than one unambiguous step: conjunctions, sequencing, qualifiers and anything
# destructive or content-bearing. If one appears, the fast path stays out of it.
_COMPOUND = re.compile(
    r"(,|;|\band\b|\bthen\b|\balso\b|\bafter\b|\bbefore\b|\binside\b|\bin the\b|\bwith\b|\bfrom\b|\bto the\b|"
    r"\bdelete\b|\bremove\b|\bsend\b|\btype\b|\bwrite\b|\bsave\b|\bclick\b|\bfind\b|\bsearch\b|\brow\b|\bfile\b|"
    r"\bve\b|\bsonra\b|\bardindan\b|\bicinde\b|\bicindeki\b|\bile\b|\bsil\b|\bgonder\b|\byaz\b|\bkaydet\b|"
    r"\btikla\b|\byeniden\b|\brestart\b|\bara\b|\bbul\b|\bdosya)")
# Said before or after a command without changing it. "Bir" and "bi" ("bi aşağı in") count only in front.
_BEFORE = {"please", "lutfen", "alice", "hey", "hadi", "haydi", "simdi", "now", "bana", "bir", "bi", "just", "okay", "ok"}
_AFTER = {"please", "lutfen", "alice", "bana", "simdi", "hemen", "now", "hadi", "ya", "artik"}
_ASKING = {("can", "you"), ("could", "you"), ("would", "you"), ("will", "you")}


def _verb_forms() -> dict[str, str]:
    """How a request says these verbs -> the plain imperative: "kaydırır mısın", "kaydırabilir misin", "kaydırsana",
    "kaydırıver" -> "kaydır". The question word is joined on, as speech recognition often writes it."""
    aorist = {"kaydir": "ir", "ac": "ar", "gec": "er", "don": "er", "git": "gider", "in": "er", "cik": "ar", "kis": "ar", "dusur": "ur",
              "artir": "ir", "yukselt": "ir", "azalt": "ir", "kapat": "ir", "kapa": "r", "baslat": "ir", "calistir": "ir",
              "yap": "ar", "bas": "ar", "goster": "ir", "durdur": "ur", "duraklat": "ir", "yenile": "r", "tekrarla": "r",
              "yinele": "r", "ara": "r", "arat": "ir", "gir": "er", "getir": "ir", "ayarla": "r", "cek": "er", "indir": "ir",
              "cikar": "ir", "yapistir": "ir", "kopyala": "r", "sec": "er", "kilitle": "r", "yakinlastir": "ir", "uzaklastir": "ir", "al": "ir", "ettir": "ir", "kucult": "ur", "buyut": "ur", "atla": "r", "degistir": "ir",
              "yasla": "r", "tasi": "r", "koy": "ar"}
    out: dict[str, str] = {}
    for verb, end in aorist.items():
        plain = "kapat" if verb == "kapa" else verb
        soft = "gid" if verb == "git" else verb
        link = soft + ("y" if verb[-1] in "ae" else "")
        says = [end if len(end) > 2 else verb + end, link + "abilir", link + "ebilir"]
        out[verb] = plain
        out.update({s + q: plain for s in says for q in ("misin", "musun", "misiniz", "musunuz")})
        out.update({verb + e: plain for e in ("sana", "sene", "saniza", "senize")})
        out.update({link + e: plain for e in ("iver", "uver")})
    return out


_FORMS = _verb_forms()
_QUESTION = {"misin", "musun", "misiniz", "musunuz"}


def _words(text: str) -> tuple[list[str], list[str]]:
    """The words of a request without its politeness, as said and normalised (same length)."""
    said = (text or "").replace("’", "'").replace("`", "'").split()
    if said:
        said[-1] = said[-1].rstrip(".!?… ")
    said = [w for w in said if w]
    low = [norm(w) for w in said]
    while len(low) > 1:
        first = low[0].rstrip(",")
        if first in _BEFORE:
            said, low = said[1:], low[1:]
        elif len(low) > 2 and (low[0], low[1]) in _ASKING:
            said, low = said[2:], low[2:]
        elif low[-1] in _AFTER:
            said, low = said[:-1], low[:-1]
            said[-1], low[-1] = said[-1].rstrip(","), low[-1].rstrip(",")
        elif len(low) > 2 and low[-2:] == ["for", "me"]:
            said, low = said[:-2], low[:-2]
        else:
            break
    low = [re.sub(r"^arttir", "artir", w) for w in low]  # as many people write "artır"
    if len(low) > 1 and low[-1] in _QUESTION and low[-2] + low[-1] in _FORMS:
        said, low = said[:-1], [*low[:-2], _FORMS[low[-2] + low[-1]]]
    elif low and low[-1] in _FORMS:
        low = [*low[:-1], _FORMS[low[-1]]]
    if len(low) > 2 and low[-2] == "bana":  # "Spotify'ı bana aç"
        said, low = [*said[:-2], said[-1]], [*low[:-2], low[-1]]
    return said, low


# How much, taken out of the sentence before the scroll and volume patterns look at it.
_SMALL = re.compile(r"\b(biraz(cik)?|azicik|bir tik|bi tik|hafif(ce)?|a (little|tiny) bit|a (bit|little|touch)|slightly)\b")
_LARGE = re.compile(r"\b(cok|iyice|epey|bayagi|a lot|way)\b")
_MORE = re.compile(r"\b(bir daha|bi daha|daha|tekrar|yine|once more|one more time|some more|again|more|further)\b")
_AGAIN = re.compile(r"^(tekrarla|bunu tekrarla|repeat( that)?|do (that|it))?$")


def _amount(t: str) -> tuple[str, str, bool]:
    """(the sentence without its amount, "small" | "large" | "", whether it asks for more of the same)"""
    small, large, more = _SMALL.search(t), _LARGE.search(t), _MORE.search(t)
    for rx in (_SMALL, _LARGE, _MORE):
        t = rx.sub(" ", t)
    return " ".join(t.split()), "small" if small else "large" if large else "", bool(more)


_TR_WAY = {"asagi": "down", "yukari": "up", "sola": "left", "saga": "right"}
_WAY = r"(?P<way>asagi|yukari|sola|saga)(ya)?( dogru)?"
_IT = r"((bu )?sayfayi |ekrani |bunu )?"
_SCROLL = [
    re.compile(r"^scroll( (the|this) page)?( (?P<way>down|up|left|right))?( (the|this) page)?$"),
    re.compile(rf"^{_IT}{_WAY} kaydir$"),
    re.compile(rf"^{_IT}kaydir( {_WAY})?$"),
    re.compile(r"^(?P<way>asagi|yukari)(ya)?( dogru)? (in|cik|git)$"),
    re.compile(r"^go (?P<way>down|up)$"),  # the whole request: "go down the list and click X" is the screen's
]
# "Biraz aşağı", "a bit down": without a verb only an amount makes it a scroll.
_SCROLL_BARE = re.compile(rf"^({_WAY}|(go )?(?P<way_en>down|up))$")
_VOLUME = [
    # "Ses aç" is "sesi aç" without its ending; the key also ends a mute. "Sesini kıs" is the sound of what was just talked
    # about, an app's or a video's: only the model knows which.
    (re.compile(r"^(sesi|ses) (ac|artir|yukselt)$|^volume up$|^turn (the )?(volume|sound) up$|"
                r"^turn up the (volume|sound)$"), "volumeup", "volume up"),
    (re.compile(r"^(sesi|ses) (kis|azalt|dusur)$|^volume down$|^turn (the )?(volume|sound) down$|"
                r"^turn down the (volume|sound)$"), "volumedown", "volume down"),
]

_THING = r"(videoyu|sarkiyi|muzigi|parcayi|filmi|diziyi|video|sarki|muzik|parca|film|dizi)"
_THING_EN = r"(the |this )?(video|music|song|movie|playback)"
_KEYS: list[tuple[re.Pattern[str], str, str]] = [
    # pattern, key combination, label
    (re.compile(r"^(page down|pagedown|sayfa asagi)$"), "pagedown", "page down"),
    (re.compile(r"^(page up|pageup|sayfa yukari)$"), "pageup", "page up"),
    (re.compile(r"^((switch|go) to the )?next tab$|^sonraki sekme(ye gec)?$"), "ctrl+tab", "next tab"),
    (re.compile(r"^(prev|previous|last) tab$|^(switch|go) to the previous tab$|^onceki sekme(ye (gec|don|git))?$"),
     "ctrl+shift+tab", "previous tab"),
    (re.compile(r"^(open )?(a )?new tab$|^yeni (bir |bi )?sekme( ac)?$"), f"{_MOD}+t", "new tab"),
    (re.compile(r"^(mute|unmute|sesi? kapat)$"), "volumemute", "mute"),
    (re.compile(r"^(bunu |son (islemi|yaptigimi|yaptigini) )?geri al$|^undo( (that|it|this))?$"), f"{_MOD}+z", "undo"),
    (re.compile(r"^(secili (olani|metni|yaziyi) |secileni )?kopyala$|^copy( the selection| the selected text)?$"), f"{_MOD}+c", "copy"),
    (re.compile(r"^(buraya |bunu buraya )?yapistir$|^paste( (it|that))?( here)?$"), f"{_MOD}+v", "paste"),
    (re.compile(r"^(hepsini|tumunu|tum metni) sec$|^select (all|everything)( the text)?$"), f"{_MOD}+a", "select all"),
    (re.compile(r"^yinele$|^redo( (that|it|this))?$"), "command+shift+z" if _IS_MAC else "ctrl+y", "redo"),
    (re.compile(r"^(sayfanin )?en (alta|altina|asagi|asagiya|sona|sonuna) (in|git|kaydir|don)$|"
                r"^sayfanin (altina|sonuna) (in|git|kaydir|don)$|"
                r"^(scroll|go|jump) (all the way |down )?to the (bottom|end)( of the page)?$|^scroll all the way down$"),
     "command+down" if _IS_MAC else "ctrl+end", "bottom of the page"),
    (re.compile(r"^(sayfanin )?en (uste|ustune|yukari|yukariya|basa|basina) (cik|git|kaydir|don)$|"
                r"^sayfanin (basina|ustune) (cik|git|kaydir|don)$|"
                r"^(scroll|go|jump) (all the way |up |back )?to the (top|start)( of the page)?$|^scroll all the way up$"),
     "command+up" if _IS_MAC else "ctrl+home", "top of the page"),
]
# Only with a browser in front: elsewhere these keys do something else, or nothing.
_BROWSER_KEYS: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"^geri( (git|don))?$|^onceki sayfaya (git|don|gec)$|^(go )?back( (a|one) page)?$|"
                r"^(go (back )?to the )?previous page$"), "command+[" if _IS_MAC else "alt+left", "back"),
    (re.compile(r"^ileri( git)?$|^(go )?forward( (a|one) page)?$"), "command+]" if _IS_MAC else "alt+right", "forward"),
    (re.compile(rf"^{_IT}yenile$|^(reload|refresh)( (it|the page|this page))?$"), f"{_MOD}+r", "reload"),
    (re.compile(r"^(kapattigim|kapanan|son kapanan|son kapattigim) sekmeyi (geri )?ac$|"
                r"^reopen (the )?(last |closed |last closed )?tab$"), f"{_MOD}+shift+t", "reopen the closed tab"),
    (re.compile(rf"^{_IT}yakinlastir$|^zoom in$"), "command+=" if _IS_MAC else "ctrl+add", "zoom in"),
    (re.compile(rf"^{_IT}uzaklastir$|^zoom out$"), "command+-" if _IS_MAC else "ctrl+subtract", "zoom out"),
    (re.compile(r"^tam ekran( yap| ac)?$|^tam ekrana (gec|al)$|^tam ekrandan cik$|"
                r"^(go |make it |enter |exit )?full ?screen$"), "command+ctrl+f" if _IS_MAC else "f11", "full screen"),
]
_WINDOW: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^(bu )?pencereyi kapat$|^close (this |that |the )?window$"), "close"),
    (re.compile(r"^(bu )?pencereyi (kucult|asagi al)$|^minimi[sz]e( (it|this|the window|this window))?$"), "minimize"),
    (re.compile(r"^(bu )?pencereyi buyut$|^maximi[sz]e( (it|this|the window|this window))?$"), "maximize"),
]
_APP_WINDOW = re.compile(r"^(?P<name>\S+(?: \S+){0,2}?)(?: penceresini| uygulamasini)? (?P<do>kucult|buyut)$")  # "Spotify'ı küçült"; to quit an app is the model's
_CALL_BACK = re.compile(r"\bbana geri don|\bgeri don\w* bana\b")  # "let me know", not the browser's back
_DESKTOP = re.compile(r"^masaustunu (goster|ac)$|^masaustune (git|don|gec)$|^show (me )?(the |my )?desktop$")
_MEDIA: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(rf"^{_THING} (durdur|duraklat)$|^(pause|stop) {_THING_EN}$"), "pause", "pause"),
    (re.compile(rf"^{_THING} devam ettir$|^(resume|unpause) {_THING_EN}$"), "play", "resume"),
    (re.compile(r"^(sonraki|siradaki) (sarki|parca)(yi|ya)?( (gec|ac))?$|^(sarkiyi|parcayi) (gec|atla|degistir)$|"
                r"^(skip (this |the )?|next )(song|track)$"), "next", "next track"),
    (re.compile(r"^onceki (sarki|parca)(yi|ya)?( (gec|don|ac))?$|^previous (song|track)$"), "previous", "previous track"),
]
# "Enter'a bas", "press escape". Only keys that move or answer: a key that deletes is left to the model.
_KEY_NAMES = {"enter": "enter", "escape": "escape", "esc": "escape", "space": "space", "bosluk": "space",
              "boslug": "space", "tab": "tab", "home": "home", "end": "end", "up arrow": "up", "down arrow": "down",
              "left arrow": "left", "right arrow": "right", "yukari ok": "up", "asagi ok": "down", "sol ok": "left",
              "sag ok": "right"}
_PRESS = re.compile(rf"^((press|hit) (the )?(?P<en>{'|'.join(_KEY_NAMES)})( key)?|"
                    rf"(?P<tr>{'|'.join(_KEY_NAMES)})('?y?[aeiu]| tusuna)? bas)$")

# "Ctrl C'ye bas", "press ctrl+shift+t": only combinations that close, delete and send nothing.
_CHORDS = frozenset("ctrl+a ctrl+c ctrl+v ctrl+z ctrl+y ctrl+f ctrl+s ctrl+t ctrl+l ctrl+tab ctrl+shift+t ctrl+shift+tab alt+tab "
                    "win win+d win+e win+i win+v win+tab f5 f11".split())
_CHORD = r"(?P<{0}>(?:(?:ctrl|control|kontrol|alt|shift|win|windows)(?: ?\+ ?| |$))*(?:f\d\d?|tab|win|windows|[a-z])?)"
_PRESS_CHORD = [re.compile(rf"^(?:press|hit) (?:the )?{_CHORD.format('keys')}(?: keys?)?$"),
                re.compile(rf"^{_CHORD.format('keys')}(?:'?y?[ae]| y[ae]| tusuna| tuslarina)? bas$")]
_LOCK = re.compile(r"^(bilgisayari|pc'?yi|ekrani) kilitle$|^lock (the |my )?(computer|pc|screen)$")

# "Sesi yüzde 30 yap", "set the volume to 40": the level, not a step.
_TENS = {"sifir": 0, "on": 10, "yirmi": 20, "otuz": 30, "kirk": 40, "elli": 50, "altmis": 60, "yetmis": 70, "seksen": 80, "doksan": 90,
         "yuz": 100, "yari": 50}
_ONES = {"bir": 1, "iki": 2, "uc": 3, "dort": 4, "bes": 5, "alti": 6, "yedi": 7, "sekiz": 8, "dokuz": 9}
_TO = r"(?P<to>'?y?[ae])?"
_LEVEL_TR = re.compile(rf"^(?:bilgisayarin )?(?:sesi|sesini|ses|ses seviyesini) (?:%|yuzde )?(?P<n>\d{{1,3}}|(?:{'|'.join(_TENS)})(?: (?:{'|'.join(_ONES)}))?|"
                       rf"{'|'.join(_ONES)}){_TO} (?P<do>yap|ayarla|getir|al|cek|indir|cikar|kis|dusur|azalt|artir|yukselt)$")
_LEVEL_EN = re.compile(r"^(?:(?:set|change|turn|put) (?:the |my )?(?:volume|sound) (?:up |down )?(?:to|at) |volume )(?P<n>\d{1,3}) ?(?:%|percent)?$")


def _level(t: str) -> int | None:
    m = _LEVEL_TR.match(t)
    if m is not None:
        if m["to"] is None and m["do"] not in ("yap", "ayarla"):
            return None  # "sesi 10 artır" is a step, not a level
        if t.startswith("sesini"):
            return None  # an app's or a video's
        if m["n"] == "bir" and m["to"] is None and not re.search(r"%|yuzde", t):
            return None  # "sesi bir ayarla": "bir" only softens the request there, and the volume went to 1 %
    elif (m := _LEVEL_EN.match(t)) is None:
        return None
    words = m["n"].split()
    n = int(words[0]) if words[0].isdigit() else sum(_TENS.get(w, _ONES.get(w, 0)) for w in words)
    return n if 0 <= n <= 100 else None


def _chord(t: str) -> str:
    for rx in _PRESS_CHORD:
        if (m := rx.match(t)) is not None:
            names = [{"control": "ctrl", "kontrol": "ctrl", "windows": "win"}.get(k, k) for k in re.split(r"[ +]+", m["keys"].strip()) if k]
            keys = "+".join(names)
            return keys if keys in _CHORDS and not (_IS_MAC and names[0] in ("ctrl", "win", "alt")) else ""
    return ""


_QUERY = re.compile(r"^(what|which) (window|app|application) is (active|open|in front|focused)$|"
                    r"^(hangi|ne) (pencere|uygulama) (aktif|acik|onde)$|^(aktif|onde(ki)?) pencere (ne|hangisi)$")

_OPEN_EN = {"open", "launch"}
_OPEN_TR = {"ac", "baslat", "calistir"}
_FOCUS_TR = {"gec", "don"}
_TR_CASE = {"open": re.compile(r"'(y[iıuü]|n[iıuü]|[iıuü])$", re.I), "focus": re.compile(r"'(y[ae]|n[ae]|[ae])$", re.I)}
# Article / filler words that may precede an app name ("open the calculator", "switch to my browser").
_LEADING = re.compile(r"^(the|my|an?|uygulama(sı)?) ", re.I)
_NAME_OK = re.compile(r"^[\w .+#&-]+$")
_GENERIC = {"it", "this", "that", "window", "app", "application", "program", "tab", "page", "bunu", "sunu", "onu",
            "pencere", "uygulama", "sekme", "sayfa", "here", "there", "pencereyi", "sekmeyi", "sayfayi", "dosyayi",
            "menuyu", "ayarlari", "geri", "ileri", "basa", "sona", "eve", "yukari", "asagi", "settings", "menu",
            "back", "home", "ayarlar", "secenekler", "tercihler", "options", "preferences", "video", "videoyu", "muzik",
            "muzigi", "sarki", "sarkiyi", "ses", "sesi", "sesini", "resim", "resmi", "link", "linki", "ekrani", "isigi"}


def _app_name(raw: str) -> str | None:
    name = _LEADING.sub("", raw.strip(" '\"")).strip()
    name = re.sub(r" (app|application|uygulaması|uygulamasını|programı|programını)$", "", name, flags=re.I).strip()
    if not name or not _NAME_OK.match(name) or len(name.split()) > _MAX_NAME_WORDS:
        return None
    if norm(name) in _GENERIC:
        return None
    return name


# The same endings when nobody writes the apostrophe, as speech recognition never does: "spotifyı aç", "discorda geç".
_ENDING = {"open": re.compile(r"[ıiuü]$", re.I), "focus": re.compile(r"[ae]$", re.I)}


def _without_ending(plan: InstantPlan) -> list[str]:
    """What the app may be called when the last letters of its name are a Turkish case ending: "Spotifyı" -> "Spotify",
    "hesap makinesini" -> "hesap makinesi". The words alone don't say; whether there is such an app does."""
    rx = _ENDING.get(plan.kind)
    stem = rx.sub("", plan.arg) if rx is not None else plan.arg
    if stem == plan.arg:
        return []
    return [n for n in (stem, stem[:-1] if stem[-1:].lower() in ("y", "n") else "") if len(n.split()[-1] if n.split() else "") >= 3
            and norm(n) not in _GENERIC]


def _named(said: list[str], low: list[str]) -> InstantPlan | None:
    """"Open X", "X'i aç", "switch to X", "X'e geç": the name stays as it was written."""
    if len(low) < 2:
        return None
    if low[0] in _OPEN_EN:
        kind, words = "open", said[1:]
    elif low[:2] == ["switch", "to"] or low[:2] == ["focus", "on"] or low[:2] == ["bring", "up"]:
        kind, words = "focus", said[2:]
    elif low[0] == "focus":
        kind, words = "focus", said[1:]
    elif low[-1] in _OPEN_TR or low[-1] in _FOCUS_TR:
        kind, words = "open" if low[-1] in _OPEN_TR else "focus", said[:-1]
        words = [*words[:-1], _TR_CASE[kind].sub("", words[-1])]
    else:
        return None
    name = _app_name(" ".join(words))
    return InstantPlan(kind, name, f"{kind} {name}") if name else None


def match_instant_command(text: str) -> InstantPlan | None:
    """The instant plan for an unambiguous one-step command, or None (the request goes to the planner). With what was done just
    before in mind (alice/reflex/follow.py): after "YouTube'u aç", "lofi ara" searches there."""
    if len(text or "") <= 80:
        said, low = _words(text)
        n = 0 if {"yaz", "type"} & set(low) else follow.joined(said, low)
        got = follow.match(said[n:], low[n:], also=n > 0 and low[n - 1].rstrip(",") in follow._ALSO) if low else None
        if isinstance(got, InstantPlan):
            return got
        if got or n:
            return _alone(got or " ".join(said[n:]))
    return _alone(text)


def _alone(text: str) -> InstantPlan | None:
    """The plan for a request that says all of it itself."""
    if len(text or "") > here.TYPED + 40:
        return None
    if (got := here.match(text, _words(text)[1])) is not None:
        kind, arg, name = got
        label = {"window": f"move the window: {arg.replace('_', ' ')}", "type": "type the dictated text", "show": f"show where '{arg}' is"}[kind]
        return InstantPlan(kind, arg, label, mutating=kind != "show", grows=kind == "type", name=name)
    if len(text or "") > 80:
        return None
    from alice.reflex import play

    if ways := play.moves(text):
        return InstantPlan("key", " ".join(ways), "move " + ", ".join(ways), game=True)
    said, low = _words(text)
    if not low:
        return None
    if (got := places.match(said, low)) is not None:
        place, name, grows = got
        return InstantPlan("open", name, f"open {name}", place=place, grows=grows)
    if len(low) > 7 or _CALL_BACK.search(norm(text)):
        return None
    t = " ".join(low)
    if _QUERY.match(t):
        return InstantPlan("query", "", "active window", mutating=False)
    core, amount, more = _amount(t)
    if (more or amount == "small") and _AGAIN.match(core):
        # "biraz" alone says nothing; "biraz daha", "tekrar", "again" do
        return InstantPlan("again", "", "the same again", amount=amount) if more else None
    for rx in _SCROLL:
        if m := rx.match(core):
            way = m.group("way") or "down"
            way = _TR_WAY.get(way, way)
            return InstantPlan("scroll", way, f"scroll {way}", amount=amount)
    if (amount or more) and (m := _SCROLL_BARE.match(core)):
        way = m.group("way_en") or _TR_WAY[m.group("way")]
        return InstantPlan("scroll", way, f"scroll {way}", amount=amount)
    for rx, combo, label in _VOLUME:
        if rx.match(core):
            return InstantPlan("key", combo, label, amount=amount)
    if (level := _level(t)) is not None:
        return InstantPlan("volume", str(level), f"volume {level}%", grows=t[-1].isdigit())
    if _LOCK.match(t):
        return InstantPlan("lock", "", "lock the computer")
    for rx, combo, label in _KEYS:
        if rx.match(t):
            return InstantPlan("key", combo, label)
    for rx, combo, label in _BROWSER_KEYS:
        if rx.match(t):
            return InstantPlan("key", combo, label, browser=True)
    if re.match(r"^close (this |the )?tab$|^(bu )?sekmeyi kapat$", t):
        return InstantPlan("key", f"{_MOD}+w", "close tab", irreversible=True)
    for rx, op in _WINDOW:
        if rx.match(t):
            return InstantPlan("window", op, f"{op} window", irreversible=op == "close")
    if (m := _APP_WINDOW.match(t)) and norm(m["name"]) not in _GENERIC and not here._NOT_A_WINDOW.search(m["name"]):
        op = {"kucult": "minimize", "buyut": "maximize"}[m["do"]]
        return InstantPlan("window", op, f"{op} {m['name']}", name=m["name"])
    if _DESKTOP.match(t):
        return InstantPlan("window", "desktop", "show the desktop")
    for rx, action, label in _MEDIA:
        if rx.match(t):
            video = re.search(r"\b(videoyu|filmi|diziyi|video|film|dizi|movie)\b", t)
            return InstantPlan("media", action, label + (" the video" if video else ""))
    if m := _PRESS.match(t):
        key = _KEY_NAMES[m.group("en") or m.group("tr")]
        return InstantPlan("key", key, f"press {key}")
    if keys := _chord(t):
        return InstantPlan("key", keys, f"press {keys}")
    if len(low) > 6 or _COMPOUND.search(t):
        return None  # a second job or a qualifier: the planner decides
    return _named(said, low)


# ------------------------------------------------------------------ "biraz daha"
_last: tuple[float, InstantPlan] | None = None


def _repeatable(plan: InstantPlan) -> bool:
    return plan.kind == "scroll" or plan.game or (plan.kind == "key" and plan.arg in ("pageup", "pagedown", "volumeup", "volumedown"))


def last_plan() -> InstantPlan | None:
    """The scroll or volume change "biraz daha" repeats now, if there was one just before."""
    return _last[1] if _last is not None and time.monotonic() - _last[0] <= REPEAT_FOR else None


def forget() -> None:
    """Something else was asked for: "tekrar" no longer means the scroll before it."""
    global _last
    _last = None
    follow.turned()


def _remember(plan: InstantPlan) -> None:
    global _last
    _last = (time.monotonic(), plan) if _repeatable(plan) else None


# ------------------------------------------------------------------ resolution
def _open_windows() -> list[str]:
    try:
        from alice.tools.desktop import list_windows

        return [w for w in list_windows() if w.strip()]
    except Exception:  # noqa: BLE001 - no window list: nothing resolves
        return []


# Everyday words that also begin an app's name: "ses aç" is not Ses Kaydedicisi, "film aç" not Filmler ve TV.
_NOT_AN_APP = frozenset("ses film filmler muzik video videolar sarki oyun kitap resim foto fotograf not hava saat takvim yeni "
                        "sound volume music movie game book picture photo new news "
                        "hesap gorev karakter hizli disk dosya task account character quick disk file".split())
# ... and words of everyday sentences that end like "go to X": "çok geç", "özet geç", "işe dön", "focus on work".
_NOT_A_TITLE = frozenset("cok saat ozet is ise isi hizli erken bos vaz bunu work task job time focus".split())


_MAKERS = frozenset("google microsoft mozilla adobe apple".split())  # nobody says "Google" before "Chrome"


def _plain_name(name: str) -> list[str]:
    """The words of an app's name without its maker: "Google Chrome" -> chrome."""
    words = norm(name).split()
    return words[1:] if len(words) > 1 and words[0] in _MAKERS else words


def _start_app(name: str, apps: list[tuple[str, str]]) -> bool:
    """Is there a Start-menu app called `name`, or whose name begins with that word? A piece of a word is not enough."""
    want = norm(name).split()
    if not want:
        return False
    names = [norm(n).split() for n, _id in apps]
    return want in names or want in [_plain_name(n) for n, _id in apps] or (not (len(want) == 1 and want[0] in _NOT_AN_APP) and any(n[:len(want)] == want for n in names))


def _app_window(name: str, windows: list[Any]) -> bool:
    """Is one of the open windows this app's own? Its title ends with the app's name, or its process has it. A word in a
    title is not an app: with a YouTube tab open "kitap aç" started a program called "kitap" and said it was done."""
    from alice.reflex.observers import app_name

    want = norm(name).strip()
    for w in windows:
        title, process = (w, "") if isinstance(w, str) else (w.title or "", getattr(w, "process", "") or "")
        own = norm(app_name(title)).strip()
        if want and (own == want or " ".join(_plain_name(own)) == want or norm(process).strip().removesuffix(".exe") == want
                     or own.startswith(want + " ") and own == norm(title).strip() and want not in _NOT_AN_APP
                     and len(own.split()) <= 2):
            return True
    return False


def _as_called(plan: InstantPlan, app_known: Callable[[str], bool] | None = None, windows: list[str] | None = None) -> InstantPlan:
    """The plan with the app's own name, where what was said is that name with an ending. Only a name in the Start menu or
    of an open app counts: a piece of a word that some window's title or a command also has is a guess."""
    names = [] if plan.place else _without_ending(plan)
    if not names or (_window_named(plan.arg, windows) if plan.kind == "focus" else (app_known or known_app)(plan.arg)):
        return plan
    open_now = [*(_open_windows() if windows is None else windows), *(_windows() if windows is None else [])]
    apps = _start_apps() if plan.kind == "open" else []
    name = next((n for n in names if _app_window(n, open_now) or _start_app(n, apps)), "")
    return replace(plan, arg=name, label=f"{plan.kind} {name}") if name else plan


def _start_apps() -> list[tuple[str, str]]:
    """The Start menu as far as it is known: building the list runs PowerShell for seconds."""
    try:
        from alice.tools import desktop

        return getattr(desktop, "_START_APPS", None) or []
    except Exception:  # noqa: BLE001
        return []


def _window_named(name: str, windows: list[str] | None = None) -> bool:
    """Whole words of a title: "work" is not in "Homework - Notepad"."""
    if norm(name).strip() in _NOT_A_TITLE:
        return False
    rx = re.compile(rf"(?<!\w){re.escape(norm(name).strip())}(?!\w)")
    return any(rx.search(norm(w)) for w in (_open_windows() if windows is None else windows))


def known_app(name: str) -> bool:
    """Is `name` an app this machine can open, known without a slow lookup? The Start-menu list counts only once it is
    cached (building it runs PowerShell for seconds); then the PATH, macOS /Applications, and the open windows' apps."""
    import shutil
    from pathlib import Path

    if _start_app(name, _start_apps()):
        return True
    if shutil.which(name) or shutil.which(name.lower()):
        return True
    if _IS_MAC and Path("/Applications", f"{name}.app").exists():
        return True
    return _app_window(name, [*_open_windows(), *_windows()])


# How a browser signs its window title: "Inbox - Google Chrome", "Mozilla Firefox".
_BROWSER = re.compile(r"(^|[-–—] )(google chrome( [-–—] .{1,30})?|chromium|microsoft\W{0,3}edge|(mozilla )?firefox"
                      r"( private browsing| gizli gezinti)?|opera( gx)?|brave|vivaldi|yandex( browser)?|safari)$")
_BROWSER_PROCESS = re.compile(r"^(google chrome|chrome|chromium|msedge|microsoft edge|firefox|opera|brave|vivaldi|yandex|"
                              r"safari|browser)\b")
_VIDEO_SITE = re.compile(r"\b(youtube|twitch|vimeo|dailymotion|netflix|kick|puhutv|prime video|disney)\b")
_MUSIC_APP = re.compile(r"spotify|music|muzik|tidal|deezer|foobar|winamp|itunes")


def _windows() -> list[Any]:
    from alice.reflex import observers

    if sys.platform not in ("win32", "darwin") and not sys.platform.startswith("linux"):
        return []
    try:
        return observers._top_windows()
    except Exception:  # noqa: BLE001 - no list: the keys go to whatever is in front, as before
        return []


def front_window(windows: list[Any] | None = None) -> Any:
    """The window the user means (safety.privacy.WindowInfo): the one in front, or the one behind the ALICE Live bar
    they just spoke to. None where the system doesn't tell."""
    from alice.reflex import observers

    windows = _windows() if windows is None else windows
    front = next((w for w in windows if w.foreground), None)
    if front is None and not _IS_WIN:
        return None  # this system's list doesn't say which one is in front
    if front is not None and (front.title or "").strip() != observers.BAR_TITLE:
        return front
    return next(iter(observers.user_windows(windows)), None)


def _is_browser(window: Any) -> bool:
    if window is None:
        return False
    return bool(_BROWSER.search(norm(window.title or "").strip())
                or _BROWSER_PROCESS.match(norm(getattr(window, "process", "") or "")))


def _playing() -> dict[str, Any] | None:
    from alice.extras import nowplaying

    try:
        return nowplaying.now()
    except Exception:  # noqa: BLE001 - no media control here
        return None


def _target(plan: InstantPlan, front: Any = None) -> str:
    """What opens for a plan with a place; "" when that can't be told. A site that is on this computer as an app is that app."""
    kind, _sep, name = plan.place.partition(":")
    if kind == "site" and any(norm(app).strip() == name for app, _id in _start_apps()):  # "github" is not GitHub Desktop
        return name
    return places.find(plan.place, front or front_window())


SIDES = ("left", "right", "other_screen")


def _meant(plan: InstantPlan, front: Any = None) -> Any:
    """The window to move: the one of the app that was named, or the one in front."""
    if plan.name:
        return here.window_called(plan.name, _windows())
    front = front or front_window()
    return front if front is not None and (front.title or "").strip() not in ("", "ALICE", "Program Manager") else None


def resolvable(plan: InstantPlan, *, windows: list[str] | None = None,
               app_known: Callable[[str], bool] | None = None, front: Any = None) -> bool:
    """Can this plan run without guessing? "open X" / "switch to X" in a reflex goal often name something inside a
    window ("open Privacy", "Ayarlar'ı aç"), so they take the fast path only when X is a real app or an open window;
    otherwise the screen agent looks for it on screen. "Back" and "reload" need a browser in front, "tekrar" a scroll
    just before, and "pause the video" something that plays. `front`: the window in front, when it is known."""
    if plan.place:
        return bool(_target(plan, front))
    if plan.kind == "lock":
        return _IS_WIN
    if plan.kind == "show":
        return here.spot(plan.arg, plan.name, front or front_window()) is not None
    if plan.kind == "type":
        front = front or front_window()
        # With the bar in front the field is asked once its window is there again (run_instant)
        return _IS_WIN and front is not None and (not front.foreground or here.field_ready())
    if plan.kind == "window" and (plan.arg in SIDES or plan.name):
        return (_IS_WIN or plan.arg not in SIDES) and _meant(plan, front) is not None
    if plan.kind in ("focus", "open"):
        named = _as_called(plan, app_known, windows)
        return named is not plan or (_window_named(plan.arg, windows) if plan.kind == "focus"
                                     else bool((app_known or known_app)(plan.arg)))
    if plan.kind == "again":
        return last_plan() is not None
    if plan.kind == "media":
        now = _playing()
        if not now:
            return False
        if plan.arg == "pause" and now.get("status") != "playing" or plan.arg == "play" and now.get("status") == "playing":
            return False
        # "Videoyu durdur" while Spotify is what the system would pause: the video is somewhere else.
        return not (plan.label.endswith("video") and _MUSIC_APP.search(norm(str(now.get("app") or ""))))
    if plan.kind == "window" and plan.arg == "desktop":
        return not _IS_MAC  # no key for it that works on every Mac
    if plan.kind == "window" or plan.browser:
        front = front or front_window()
        if plan.kind == "window":
            return front is not None and (front.title or "").strip() not in ("", "ALICE", "Program Manager")
        if not _is_browser(front):
            return False
        # On a video site "tam ekran" means the player, whose own button the screen agent finds.
        return plan.label != "full screen" or not _VIDEO_SITE.search(norm(front.title or ""))
    return True


# ------------------------------------------------------------------ execution
NOTCHES = {"small": 2, "": 5, "large": 15}  # of the mouse wheel
VOLUME_PRESSES = {"small": 2, "": 5, "large": 10}  # one press is about 2%


def _wheel(direction: str, notches: int, named: bool = False) -> None:
    """Turn the wheel. It goes to the window under the pointer, so a pointer that rests on the bar's microphone button
    (or on the desktop) is first put over the window in front.
    named: the window in front was asked for by name, so a pointer over any other one is moved too."""
    from alice.tools.computer import _pyautogui, mouse_position

    from alice.reflex import observers

    pg = _pyautogui()
    windows, at = _windows(), mouse_position()
    window = front_window(windows)
    if window is not None and window.rect is not None and at is not None:
        bars = [w.rect for w in windows if (w.title or "").strip() == observers.BAR_TITLE]
        seen = [window.rect, *(w.rect for w in observers.user_windows(windows))]

        def on(rects: list[Any]) -> bool:
            return any(r and r[0] <= at[0] < r[2] and r[1] <= at[1] < r[3] for r in rects)

        if on(bars) or not on([window.rect] if named else seen):
            left, top, right, bottom = window.rect
            pg.moveTo((left + right) // 2, (top + bottom) // 2)
    # Wheel delta unit: 120 = one notch on Windows, one notch on X11, one line on macOS (as in tools/computer.py).
    unit = {"win32": 120, "darwin": 5}.get(sys.platform, 1) * notches
    if direction in ("left", "right"):
        pg.hscroll(-unit if direction == "left" else unit)
    else:
        pg.scroll(-unit if direction == "down" else unit)


def _default_actions() -> dict[str, Callable[..., Any]]:
    def key(combo: str) -> None:
        from alice.tools.computer import press_keys

        press_keys(combo)

    def game_key(way: str) -> None:
        from alice.tools.computer import press_keys_game

        press_keys_game(way)

    def open_app(name: str) -> str:
        from alice.tools.desktop import focus_window, running_window
        from alice.tools.desktop import open_app as _open

        if open_already := running_window(name):  # as the `windows` tool does: an app that runs is not started twice
            return f"already open, brought to the front: {focus_window(open_already)}"
        return _open(name)

    def focus(name: str) -> str:
        from alice.tools.desktop import focus_window

        return focus_window(name)

    def active() -> str:
        from alice.tools.desktop import active_title

        return active_title()

    def window(title: str, op: str) -> str:
        from alice.tools.desktop import window_op

        return window_op(title, op)

    def media(action: str) -> bool:
        from alice.extras.nowplaying import control

        return control(action)

    def volume(level: int) -> str:
        from alice.extras.media import set_volume

        return set_volume(level)

    def lock() -> bool:
        import ctypes

        return bool(ctypes.windll.user32.LockWorkStation())  # type: ignore[attr-defined]

    def show(name: str, thing: str) -> str:
        return _show(None, name, thing)

    return {"move": here.move, "type": here.write, "show": show, "volume": volume, "lock": lock, "scroll": _wheel, "key": key, "game_key": game_key, "open": open_app, "focus": focus, "active": active, "window": window,
            "media": media}


def _show(ctx: Any, name: str, thing: str) -> str:
    from alice.tools.base import ToolError

    rect = here.spot(name, thing, front_window())
    if rect is None:
        raise ToolError(f"'{name}' is not there any more")
    return here.show(ctx, rect, name)


def run_instant(plan: InstantPlan, *, mode: str = "drive", allow_irreversible: bool = False, title: str | None = None,
                actions: dict[str, Callable[..., Any]] | None = None, trace_dir: Any = None,
                goal: str = "", stopped: Callable[[], bool] | None = None) -> InstantResult:
    """Execute an instant plan with zero model calls. `actions` replaces the OS calls (tests, other backends).
    `stopped`: asked between repeated presses, so that Stop ends them."""
    from alice.telemetry.clocks import SixClocksTracker, exception_status

    acts = {**_default_actions(), **(actions or {})}
    plan = _as_called(plan)
    if plan.kind == "again":
        before = last_plan()
        if before is None:
            return InstantResult("error", "nothing was scrolled just before, so there is nothing to repeat", plan)
        plan = replace(before, amount=plan.amount or before.amount)
    clocks = SixClocksTracker("instant", goal or plan.describe(), trace_dir=trace_dir)
    clocks.mark_intent()  # a deterministic route: no model tier, no call counted
    t0 = time.perf_counter()

    def finish(res: InstantResult) -> InstantResult:
        clocks.add_step(1, ms=(time.perf_counter() - t0) * 1000, action=plan.kind, item=plan.arg, mode=mode,
                        outcome="verified" if res.status == "done" else res.status)
        clocks.finalize(status={"done": "verified", "acted": "unverified", "preview": "unverified",
                                "needs_confirmation": "needs_confirmation", "refused": "stopped"}.get(res.status, "failed"),
                        error=res.detail if res.status == "error" else "", meta={"instant": plan.describe()})
        return res

    def halted(sent: int, of: int) -> InstantResult:
        forget()
        return finish(InstantResult("refused", f"the user stopped ALICE after {sent} of {of} presses", plan))

    try:
        mode = (mode or "drive").strip().lower()
        if plan.mutating and mode == "guide":
            return finish(InstantResult("refused", "guide mode: ALICE only shows, it does not act on the screen", plan))
        if plan.irreversible and not allow_irreversible:
            return finish(InstantResult("needs_confirmation", f"'{plan.label}' cannot be undone; ask the user first",
                                        plan))
        if plan.mutating and mode in ("dry_run", "dry-run", "preview"):
            return finish(InstantResult("preview", f"would {plan.describe()} (dry run: nothing was sent)", plan))
        if plan.kind == "query":
            title_now = str(acts["active"]() or "")
            clocks.mark_verified_done()
            return finish(InstantResult("done", f"the active window is '{title_now}'" if title_now
                                        else "no active window could be read", plan))
        if plan.kind == "show":
            clocks.mark_first_action()
            return finish(InstantResult("done", str(acts["show"](plan.arg, plan.name)), plan))
        if title and plan.kind in ("scroll", "key", "type"):
            acts["focus"](title)  # keys and the wheel go to the foreground window: the one asked for
        if plan.mutating:
            _remember(plan)
        clocks.mark_first_action()
        first_ms = round((time.perf_counter() - t0) * 1000, 3)
        if plan.kind == "scroll":
            acts["scroll"](plan.arg, NOTCHES[plan.amount], *([True] if title else []))
            return finish(InstantResult("acted", f"scrolled {plan.arg}", plan, first_action_ms=first_ms))
        if plan.kind == "key" and plan.game:
            from alice.reflex.play import GAP

            ways = plan.arg.split()
            for i, way in enumerate(ways):
                if i:
                    time.sleep(GAP)
                    if stopped is not None and stopped():
                        return halted(i, len(ways))
                acts["game_key"](way)
            return finish(InstantResult("acted", f"pressed {plan.arg}", plan, first_action_ms=first_ms))
        if plan.kind == "key":
            times = VOLUME_PRESSES[plan.amount] if plan.arg in ("volumeup", "volumedown") else 1
            for i in range(times):
                if i and stopped is not None and stopped():
                    return halted(i, times)
                acts["key"](plan.arg)
            follow.note(plan)
            return finish(InstantResult("acted", f"pressed {plan.arg} ({plan.label})", plan, first_action_ms=first_ms))
        if plan.kind == "open":
            target = _target(plan) if plan.place else plan.arg
            if not target:
                return finish(InstantResult("error", f"'{plan.arg}' was not found here", plan))
            out = str(acts["open"](target) or "")
            follow.note(plan, target)
            return finish(InstantResult("acted", out or f"opened {plan.arg}", plan, first_action_ms=first_ms))
        if plan.kind == "volume":
            told = str(acts["volume"](int(plan.arg)) or "")
            follow.note(plan)
            return finish(InstantResult("acted", told, plan, first_action_ms=first_ms))
        if plan.kind == "lock":
            if not acts["lock"]():
                return finish(InstantResult("error", "Windows did not lock", plan))
            return finish(InstantResult("acted", "locked the computer", plan, first_action_ms=first_ms))
        if plan.kind == "focus":
            got = str(acts["focus"](plan.arg) or "")
            front = str(acts["active"]() or "")
            if front and _window_named(plan.arg, [front]):
                clocks.mark_verified_done()  # the window asked for is in front: read back, not assumed
                return finish(InstantResult("done", f"'{front}' is in front", plan, first_action_ms=first_ms))
            return finish(InstantResult("acted", f"asked to bring '{got or plan.arg}' to the front; the front window "
                                        f"is '{front}'", plan, first_action_ms=first_ms))
        if plan.kind == "type":
            return finish(InstantResult("acted", str(acts["type"](plan.arg)), plan, first_action_ms=first_ms))
        if plan.kind == "window" and plan.arg in SIDES:
            meant = _meant(plan)
            if meant is None:
                return finish(InstantResult("error", "the window to move is not there", plan))
            return finish(InstantResult("done", f"'{(meant.title or '')[:80]}': {acts['move'](meant.handle, plan.arg)}", plan, first_action_ms=first_ms))
        if plan.kind == "window":
            if plan.arg == "desktop":
                # Win+M, not Win+D: Win+D hides every window, the ALICE Live bar too
                acts["key"]("win+m" if _IS_WIN else "win+d")
                return finish(InstantResult("acted", "asked for the desktop", plan, first_action_ms=first_ms))
            named = _meant(plan) if plan.name else None
            name = named.title if named is not None else "" if plan.name else title or str(acts["active"]() or "")
            if not name:
                return finish(InstantResult("error", "no window in front could be read", plan))
            got = str(acts["window"](name, plan.arg) or name)
            return finish(InstantResult("acted", f"{plan.arg}: '{got}'", plan, first_action_ms=first_ms))
        if plan.kind == "media":
            if not acts["media"](plan.arg):
                return finish(InstantResult("error", "nothing connected to media control took it", plan))
            return finish(InstantResult("acted", f"{plan.label} sent to the player", plan, first_action_ms=first_ms))
        return finish(InstantResult("error", f"unknown instant command kind: {plan.kind}", plan))
    except BaseException as e:
        if not clocks.finalized:
            clocks.finalize(status=exception_status(e), error=f"{type(e).__name__}: {e}")
        forget()  # it did not happen, so there is nothing to repeat
        if isinstance(e, Exception):
            return InstantResult("error", f"{type(e).__name__}: {e}", plan)
        raise


# ------------------------------------------------------------------ the end of a turn that was one plain command
_REPORT = re.compile(r"^instant command \(.*?\): (acted|done|declined): (.*) \[0 model calls\]", re.S)
_ACTIVE = re.compile(r"^the active window is '(.*)'$")


def closing_words(result: str) -> str:
    """What to say after a plain command the user asked for, from the reflex tool's result; "" when it was not done
    and the chat model should go on. A model call would only find words for this."""
    from alice.i18n import _

    m = _REPORT.match(result or "")
    if m is None or "NOT CONFIRMED" in result:
        return ""
    if m.group(1) == "declined":
        return _("Okay, I left it.")
    if "was not found among installed programs" in m.group(2):
        return ""  # a start command was sent for a name nobody knows: not "Done."
    if m.group(2).startswith("circled '"):
        return _("Here, I circled it.")
    if window := _ACTIVE.match(m.group(2)):
        return _("The window in front is “{title}”.", title=window.group(1))
    return _("Done.")
