"""Places that open at once, without a model: folders, sites, Windows' own pages, and a search on a site.

"Downloads klasörünü aç", "open my OS folder on the desktop", "youtube'u aç", "github.com'a gir", "bluetooth ayarlarını aç",
"youtube'da lofi ara": the words name the place, so there is nothing to decide. alice/reflex/instant.py asks `match` for the
request and `find` for the target, and as there a wrong guess is worse than a miss:

- A folder is one of the user's own (Downloads, Desktop...), or the only folder of that name right in one of these.
- A site is one of `SITES`, or an address with a well known ending. "report.pdf" and "main.py" are no sites.
- "Ayarları aç" is usually the app in front, so only pages that nothing but Windows has are taken without the word "Windows".
- With an "Open file" window in front, a folder is the one to choose in there.

Every address is built here from a fixed list, a plain host name or a quoted search: no other scheme, port or query.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from alice.reflex.target import norm

_IS_WIN = sys.platform == "win32"
MAX_QUERY = 80

# ------------------------------------------------------------------ folders
FOLDERS = {
    "Downloads": ("downloads", "download", "indirilenler", "indirilen", "indirmeler", "indirme", "indirdiklerim"),
    "Desktop": ("desktop", "masaustu"),
    "Documents": ("documents", "belgeler", "belge", "belgelerim", "dokumanlar", "dokumanlarim"),
    "Pictures": ("pictures", "photos", "resimler", "resim", "resimlerim", "fotograflar", "fotograf", "fotograflarim"),
    "Music": ("music", "muzik", "muzikler", "muziklerim"),
    "Videos": ("videos", "video", "videolar", "videolarim"),
    "Screenshots": ("screenshots", "screenshot", "ekran goruntuleri", "ekran goruntusu", "ekran goruntulerim"),
    "Home": ("home", "user", "kullanici"),
}
_FOLDER = {word: name for name, words in FOLDERS.items() for word in words}
_IDS = {"Downloads": "374DE290-123F-4565-9164-39C4925E467B", "Desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
        "Documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7", "Pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
        "Music": "4BD8D571-6D19-48D3-BE97-422220080E43", "Videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
        "Screenshots": "B7BEDE81-DF94-4682-A7D8-57A52620B86F"}
_ROOTS = ("Desktop", "Documents", "Downloads", "Home", "Pictures", "Videos", "Music")  # where a folder is looked for by its name
# "Bu klasörü aç" is something on the screen, "yeni klasör aç" makes one.
_NO_NAME = frozenset("bu su o bunu sunu onu yeni bir bos ayni ilk son diger ust alt this that the a an new same last first other "
                     "parent it proje project klasor folder".split())

_GO = r"(ac|git|gir|gec)"
_FOLDER_TR = re.compile(rf"^(?:(?P<root>\S+(?: \S+)?)[dt]eki )?(?P<name>.+?)(?:'n?[iu]n)? klasor(?:u|unu|une|umu|ume|lerini)? {_GO}$")
_FOLDER_EN = re.compile(r"^(?:open(?: up)?|go to|show)(?: me)?(?: the| my)? (?P<name>.+?) folder(?: (?:on|in)(?: the| my)? (?P<root>\S+))?$")
_FOLDER_BARE = re.compile(rf"^(?:(?P<tr>downloads|indirilenler|indirmeler|belgelerim)(?:'?[iu]|'?[ae])? {_GO}|"
                          r"open(?: up)? (?:(?:the |my )?(?P<en>downloads)|my (?P<my>documents|pictures)))$")

# ------------------------------------------------------------------ Windows' own places
_SYSTEM: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(rf"^((dosya|windows) gezgini(ni|ne)? {_GO}|(open|launch) (the )?(file|windows) explorer)$"), "File Explorer", "explorer.exe"),
    (re.compile(rf"^((geri donusum|cop) kutusu(nu|na)? {_GO}|open (the |my )?(recycle|trash) bin)$"), "Recycle Bin", "shell:RecycleBinFolder"),
    (re.compile(rf"^((bu bilgisayar(i|a)?|bilgisayarim(i|a)?) {_GO}|open (this pc|my computer))$"), "This PC", "shell:MyComputerFolder"),
    (re.compile(rf"^(gorev yoneticisi(ni|ne)? {_GO}|(open|launch) (the )?task manager)$"), "Task Manager", "taskmgr.exe"),
    (re.compile(rf"^(denetim masasi(ni|na)? {_GO}|(open|launch) (the )?control panel)$"), "Control Panel", "control.exe"),
]
# Pages no app has a page of its own for; the others only after the word "Windows".
_PAGES_ALWAYS = {"bluetooth": "bluetooth", "wifi": "network-wifi", "wi-fi": "network-wifi", "kablosuz ag": "network-wifi",
                 "windows update": "windowsupdate", "windows guncelleme": "windowsupdate"}
_PAGES = {"ses": "sound", "sound": "sound", "ekran": "display", "display": "display", "goruntu": "display", "bildirim": "notifications",
          "notification": "notifications", "guc": "powersleep", "power": "powersleep", "pil": "batterysaver", "battery": "batterysaver",
          "gizlilik": "privacy", "privacy": "privacy", "mikrofon": "privacy-microphone", "microphone": "privacy-microphone",
          "kamera": "privacy-webcam", "camera": "privacy-webcam", "fare": "mousetouchpad", "mouse": "mousetouchpad",
          "klavye": "typing", "keyboard": "typing", "ag": "network", "network": "network", "depolama": "storagesense",
          "storage": "storagesense", "uygulama": "appsfeatures", "apps": "appsfeatures", "baslangic": "startupapps", "startup": "startupapps",
          "varsayilan uygulama": "defaultapps", "default apps": "defaultapps", "gece isigi": "nightlight", "night light": "nightlight",
          "tarih ve saat": "dateandtime", "dil": "regionlanguage", "language": "regionlanguage", "arka plan": "personalization-background",
          "background": "personalization-background", "yazici": "printers", "printer": "printers"}
_SETTINGS_TR = re.compile(rf"^(?P<win>(?:windows|bilgisayar)(?:'?[iu]n)? )?(?P<page>.*?) ?ayar(?:lari|larini|larina|i|ini) {_GO}$")
_SETTINGS_EN = re.compile(r"^(?:open|go to|show)(?: me)?(?: the| my)? (?P<win>(?:windows|pc|computer) )?(?P<page>.*?) ?settings$")

# ------------------------------------------------------------------ sites
SITES = {
    "youtube": "https://www.youtube.com/", "youtube music": "https://music.youtube.com/", "google": "https://www.google.com/",
    "gmail": "https://mail.google.com/", "google drive": "https://drive.google.com/", "google docs": "https://docs.google.com/",
    "google sheets": "https://sheets.google.com/", "google maps": "https://maps.google.com/", "google haritalar": "https://maps.google.com/",
    "google takvim": "https://calendar.google.com/", "google calendar": "https://calendar.google.com/",
    "google translate": "https://translate.google.com/", "google ceviri": "https://translate.google.com/",
    "github": "https://github.com/", "wikipedia": "https://www.wikipedia.org/", "vikipedi": "https://tr.wikipedia.org/",
    "reddit": "https://www.reddit.com/", "linkedin": "https://www.linkedin.com/", "twitter": "https://x.com/",
    "instagram": "https://www.instagram.com/", "facebook": "https://www.facebook.com/", "tiktok": "https://www.tiktok.com/",
    "twitch": "https://www.twitch.tv/", "netflix": "https://www.netflix.com/", "prime video": "https://www.primevideo.com/",
    "whatsapp web": "https://web.whatsapp.com/", "pinterest": "https://www.pinterest.com/", "stack overflow": "https://stackoverflow.com/",
    "chatgpt": "https://chatgpt.com/", "claude": "https://claude.ai/", "gemini": "https://gemini.google.com/",
    "amazon": "https://www.amazon.com/", "trendyol": "https://www.trendyol.com/", "hepsiburada": "https://www.hepsiburada.com/",
    "sahibinden": "https://www.sahibinden.com/", "n11": "https://www.n11.com/", "eksi sozluk": "https://eksisozluk.com/",
}
_SEARCH = {
    "google": "https://www.google.com/search?q=", "youtube": "https://www.youtube.com/results?search_query=",
    "youtube music": "https://music.youtube.com/search?q=", "github": "https://github.com/search?q=",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search=", "vikipedi": "https://tr.wikipedia.org/w/index.php?search=",
    "google maps": "https://www.google.com/maps/search/?api=1&query=", "google haritalar": "https://www.google.com/maps/search/?api=1&query=",
    "reddit": "https://www.reddit.com/search/?q=", "amazon": "https://www.amazon.com/s?k=", "trendyol": "https://www.trendyol.com/sr?q=",
    "hepsiburada": "https://www.hepsiburada.com/ara?q=",
}
# Endings that are surely a site's. Not .py, .sh, .md, .zip, .mov: those are files.
_ENDINGS = r"(?:com|org|net|io|dev|app|ai|tv|gg|me|co|info|xyz|edu|gov|tr|uk|de|fr|eu|us)"
_ADDRESS = re.compile(rf"^(?:https?://)?((?:[a-z0-9](?:[a-z0-9-]{{0,61}}[a-z0-9])?\.)+{_ENDINGS})(/[A-Za-z0-9_~/-]*)?$", re.I)
_SITE_TR = re.compile(r"^(?P<name>.+?)(?: (?:web ?)?sitesi(?:ni|ne)?)? (?:ac|gir|git)$")
_SITE_EN = re.compile(r"^(?:open(?: up)?|go to|visit|launch) (?P<name>.+?)(?: web ?site)?$")
_CASE = re.compile(r"(?:'(?:y|n)?[iuae]|(?<=[a-z0-9])(?:y|n)?[iuae])$")

_ENGINE = "|".join(sorted(_SEARCH, key=len, reverse=True))
_SEARCH_TR = re.compile(rf"^(?P<site>{_ENGINE})(?:(?:'?[dt][ae]n?| [dt][ae](?! vinci))|(?:'?y?[iu])? (?:ac(?: ve)?|acip)) (?P<q>.+) (?:ara|arat)$")
_SEARCH_EN = [re.compile(rf"^search (?:on )?(?P<site>{_ENGINE}) for (?P<q>.+)$"),
              re.compile(rf"^(?:open|go to) (?P<site>{_ENGINE}) and search (?:for )?(?P<q>.+)$"),
              re.compile(rf"^search (?:for )?(?P<q>.+) on (?P<site>{_ENGINE})$")]
# What is searched is said by something else, or there is more to do than to search.
_NOT_A_QUERY = re.compile(r"^(?:bunu|sunu|onu|bir sey|bir seyler|this|that|it|something)$|"
                          r"\b(?:ac|acip|tikla|oynat|sonra|ardindan|then|click|play|open)\b|\band (?:play|open|click|tell|show|turn|set|send|read|close|pause|save|download|subscribe)\b")


def _root(said: str) -> str:
    """"masaustun" of "masaüstündeki", "indirilenler", "desktop" -> the folder's name; "" when it is none."""
    return next((_FOLDER[w] for w in (said, said.removesuffix("n"), said.removesuffix("im")) if w in _FOLDER), "")


def _folder(name: str, root: str | None, said: str) -> tuple[str, str] | None:
    if root:
        root = _root(root)
        if not root:
            return None
    elif name in _FOLDER:
        return f"folder:{_FOLDER[name]}", _FOLDER[name]
    words = name.split()
    if len(words) > 4 or any(w in _NO_NAME for w in words[:1]) or re.search(r"[\\/:*?\"<>|]|\.\.", name):
        return None
    return f"folder:{root or '?'}/{name}", (f"{name} ({root})" if root else name)


def _site(name: str) -> str:
    """The key of `SITES` that `name` is, with or without a Turkish ending; "" when it is none."""
    bare = _CASE.sub("", name)
    return next((n for n in (name, bare) if n in SITES), "")


def _address(name: str) -> str:
    """"github.com'a" -> https://github.com/. "" when it is no plain address."""
    m = _ADDRESS.match(re.sub(r"'(?:y|n)?[iuaeıüİ]$", "", name, flags=re.I))
    return f"https://{m[1].lower()}{m[2] or '/'}" if m else ""


def _spoken(said: list[str], low: list[str], part: str) -> str:
    """The words of `part`, a run of `low`, as they were said."""
    want = part.split()
    at = next((i for i in range(len(low) - len(want) + 1) if low[i:i + len(want)] == want), None)
    return " ".join(said[at:at + len(want)] if at is not None else want).strip(" \"'“”")


def match(said: list[str], low: list[str]) -> tuple[str, str, bool] | None:
    """(place, its name, whether more words may still follow) for a request that only opens one, else None. `said` and `low`
    are the same words, as said and as `norm` leaves them."""
    t = " ".join(low).replace("web site", "website")
    for rx in (_SEARCH_TR, *_SEARCH_EN):
        if (m := rx.match(t)) is not None:
            q = m["q"]
            if _NOT_A_QUERY.search(q) or len(q) > MAX_QUERY:
                return None
            words = _spoken(said, low, q)
            return f"search:{m['site']}:{words}", f"{m['site']}: {words}", rx is not _SEARCH_TR
    if len(low) > 8:
        return None
    for rx, name, target in _SYSTEM:
        if rx.match(t):
            return f"system:{target}", name, False
    if (m := _FOLDER_BARE.match(t)) is not None:
        name = _FOLDER[m["tr"] or m["en"] or m["my"]]
        return f"folder:{name}", name, False
    if (m := _FOLDER_TR.match(t) or _FOLDER_EN.match(t)) is not None:
        got = _folder(m["name"], m["root"], t)
        return (*got, rx is _FOLDER_EN) if got else None
    if (m := _SETTINGS_TR.match(t) or _SETTINGS_EN.match(t)) is not None:
        page, windows = m["page"].strip(), bool(m["win"])
        if not page:
            return ("system:ms-settings:", "Windows settings", False) if windows else None
        uri = _PAGES_ALWAYS.get(page) or _PAGES_ALWAYS.get(f"windows {page}" if windows else "") or (_PAGES.get(page) if windows else None)
        return (f"system:ms-settings:{uri}", f"Windows settings: {uri}", False) if uri else None
    if (m := _SITE_TR.match(t) or _SITE_EN.match(t)) is not None:
        if key := _site(m["name"]):
            return f"site:{key}", key, False
        if len(m["name"].split()) == 1 and (url := _address(_spoken(said, low, m["name"]))):
            return f"url:{url}", url.removeprefix("https://").rstrip("/"), False
    return None


def web(place: str) -> bool:
    """Does it open an address?"""
    return place.split(":", 1)[0] in ("site", "url", "search")


# ------------------------------------------------------------------ where it is
def known_dir(name: str) -> Path | None:
    """The user's own folder of that name, where Windows says it is: OneDrive or another drive may hold it."""
    if name == "Home":
        return Path.home()
    if _IS_WIN:
        try:
            import ctypes
            import uuid

            guid = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(_IDS[name]).bytes_le)
            got = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(got)) == 0 and got.value:  # type: ignore[attr-defined]
                path = Path(got.value)
                ctypes.windll.ole32.CoTaskMemFree(got)  # type: ignore[attr-defined]
                return path if path.is_dir() else None
        except Exception:  # noqa: BLE001 - the usual place then
            pass
    path = Path.home() / ("Pictures/Screenshots" if name == "Screenshots" else name)
    return path if path.is_dir() else None


def _named_dir(root: str, name: str) -> Path | None:
    """The one folder called `name` right in `root` ("?": in any of the user's own folders)."""
    found: dict[str, Path] = {}
    for where in _ROOTS if root == "?" else (root,):
        base = known_dir(where)
        if base is None:
            continue
        try:
            for entry in base.iterdir():
                if norm(entry.name) == name and not entry.name.startswith(".") and entry.is_dir():
                    found[str(entry.resolve()).lower()] = entry
        except OSError:
            continue
    return next(iter(found.values())) if len(found) == 1 else None


def _choosing_a_file(front: Any) -> bool:
    """Is one of Windows' own dialogs in front, as "Open" or "Save as"?"""
    handle = int(getattr(front, "handle", 0) or 0)
    if not _IS_WIN or not handle:
        return False
    import ctypes

    name = ctypes.create_unicode_buffer(64)
    ctypes.windll.user32.GetClassNameW(ctypes.c_void_p(handle), name, 64)  # type: ignore[attr-defined]
    return name.value == "#32770"


_MAIL = re.compile(r"\b(gmail|outlook|mail|e-posta|drive|onedrive|dropbox|photos|fotograflar)\b")


def find(place: str, front: Any = None) -> str:
    """What to open for it: a path, an address or one of Windows' own names. "" when it isn't here, or when the words may
    mean something in the window in front."""
    kind, _sep, what = place.partition(":")
    title = norm(getattr(front, "title", "") or "")
    if kind == "folder":
        if _choosing_a_file(front):
            return ""
        root, _sep, name = what.partition("/")
        path = _named_dir(root, name) if name else known_dir(root)
        return str(path) if path is not None else ""
    if kind == "dir":  # a folder in the one that was opened before (alice/reflex/follow.py)
        return what if Path(what).is_dir() and not _choosing_a_file(front) else ""
    if kind == "system":
        if not _IS_WIN or "RecycleBin" in what and _MAIL.search(title):
            return ""
        if not what.endswith(".exe"):
            return what
        windows = Path(os.environ.get("SystemRoot") or r"C:\Windows")  # with its folder: a file of that name may lie in the working folder
        return str(windows / what if what == "explorer.exe" else windows / "System32" / what)
    if kind == "site":
        # It is in front already: what is meant is for the model, which sees it
        return "" if in_front(what, title) else SITES[what]
    if kind == "search":
        site, _sep, words = what.partition(":")
        return _SEARCH[site] + quote_plus(words) if words else ""
    return what if kind == "url" else ""


def in_front(site: str, title: str) -> bool:
    return re.search(rf"(^|\W){re.escape(site)}(\W|$)", title) is not None
