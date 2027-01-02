"""ALICE's own pages: the files of static/, the pages with their token, language and translations filled in, and the
translations as a script. The app's server (server.py) sends them to the window and the phone, the account server
(alice/account/web.py) to a browser: one interface, one copy. Nothing here knows a chat, a model or an account, so the
account server loads only this and not the whole app.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import threading
from pathlib import Path
from typing import Any

from alice.i18n import language as ui_language

STATIC = Path(__file__).parent / "static"
STATIC_FILES = {"app.js": "text/javascript", "kasa.js": "text/javascript", "kasa.css": "text/css", "g2plot.min.js": "text/javascript", "js-yaml.min.js": "text/javascript", "papaparse.min.js": "text/javascript", "projects.js": "text/javascript", "tasks.js": "text/javascript", "procs.js": "text/javascript", "watches.js": "text/javascript", "watches.css": "text/css", "ui.js": "text/javascript", "wizard.js": "text/javascript", "buddy.js": "text/javascript",
                "main.js": "text/javascript", "cloud.js": "text/javascript", "app.css": "text/css", "lumiere.css": "text/css", "parts.css": "text/css", "parts.js": "text/javascript", "prism.css": "text/css", "prism.js": "text/javascript", "pane.js": "text/javascript", "mode.js": "text/javascript", "place.js": "text/javascript", "push-worker.js": "text/javascript", "web-push.js": "text/javascript", "web-mic.js": "text/javascript", "web-files.js": "text/javascript", "web-address.js": "text/javascript", "window-rest.js": "text/javascript", "lumiere.js": "text/javascript",
                "marked.min.js": "text/javascript",
                "purify.min.js": "text/javascript", "md.js": "text/javascript", "highlight.js": "text/javascript", "icon.svg": "image/svg+xml", "alice.png": "image/png", "quick.js": "text/javascript", "live-view.js": "text/javascript", "live.js": "text/javascript", "window-api.js": "text/javascript", "mic-worklet.js": "text/javascript", "live.css": "text/css", "linked.css": "text/css",
                "quick.css": "text/css", "m.css": "text/css", "m.js": "text/javascript", "dm.css": "text/css", "dm.js": "text/javascript", "dm-more.js": "text/javascript", "dm-more.css": "text/css", "dm-create.css": "text/css", "atelier.css": "text/css", "atelier.js": "text/javascript", "settings.css": "text/css", "settings.js": "text/javascript", "settings-alice.js": "text/javascript", "settings-auto.js": "text/javascript", "settings-connect.js": "text/javascript", "settings-cloud.js": "text/javascript", "settings-system.js": "text/javascript", "dm-create.js": "text/javascript", "m-kasa.js": "text/javascript", "m-settings.js": "text/javascript", "m-account.js": "text/javascript", "m-settings.css": "text/css", "kb.js": "text/javascript", "i18n.js": "text/javascript",
                "attach.js": "text/javascript", "backend.js": "text/javascript",
                "workview.js": "text/javascript", "side.js": "text/javascript", "side.css": "text/css", "dm-work.js": "text/javascript", "dm-work.css": "text/css",
                "Geist.woff2": "font/woff2", "GeistMono.woff2": "font/woff2",
                "icons.js": "text/javascript",
                "SourceSerif4-latin.woff2": "font/woff2", "SourceSerif4-latin-ext.woff2": "font/woff2",
                "loader.webp": "image/webp", "loader-light.webp": "image/webp"}
# media-src: "Listen" sample in Settings → ALICE → Voice is played from a data: URL. Missing; default-src 'none' caused
# the browser was silently blocking audio.
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "media-src 'self' data: blob:; "
       "connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "
       "frame-src 'self' blob:; worker-src 'self' blob:")
# frame-src blob: In file preview, a PDF opens in an iframe from a blob: URL; 'self' does not cover blob:, so the PDF
# preview stayed blank. Only the page itself can generate blob: URLs.
# worker-src blob: G2Plot (Memory charts) starts its label-layout worker from a blob: URL; without it the
# browser blocked the worker on load.


# Static files the server may compress: text formats only (fonts, PNG and WebP are already compressed).
_COMPRESSIBLE = ("text/", "image/svg+xml", "application/json", "application/manifest+json")
# Smaller bodies fit in one packet anyway; compressing them costs time and saves nothing.
_GZIP_MIN = 1400
# name -> (mtime_ns, size, etag, raw, gzipped or None). Every page load asked for ~1.6 MB of scripts and styles
# with no-store, so the browser and the phone WebView downloaded all of it again each time. Now each file is read
# and compressed once per change on disk, and a reload with the same ETag gets an empty 304.
_STATIC_CACHE: dict[str, tuple[int, int, str, bytes, bytes | None]] = {}
_STATIC_LOCK = threading.Lock()


def _static_entry(name: str, ctype: str) -> tuple[str, bytes, bytes | None]:
    """ETag, bytes and gzipped bytes (None if not worth it) of static/<name>; re-read only when the file changes,
    so an edit to a static file still shows on the next load. Only names of STATIC_FILES are served: the path is
    built from the list's own entry, never from the requested text."""
    known = next((k for k in STATIC_FILES if k == name), None)
    if known is None:
        raise KeyError(name)
    name = known
    f = STATIC / known
    st = f.stat()
    with _STATIC_LOCK:
        hit = _STATIC_CACHE.get(name)
    if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2], hit[3], hit[4]
    raw = f.read_bytes()
    etag = '"' + hashlib.blake2b(raw, digest_size=12).hexdigest() + '"'
    packed = None
    if ctype.startswith(_COMPRESSIBLE) and len(raw) >= _GZIP_MIN:
        packed = gzip.compress(raw, 6, mtime=0)
        if len(packed) >= len(raw):
            packed = None
    with _STATIC_LOCK:
        _STATIC_CACHE[name] = (st.st_mtime_ns, st.st_size, etag, raw, packed)
    return etag, raw, packed


def _accepts_gzip(header: str | None) -> bool:
    """True if Accept-Encoding allows gzip; "gzip;q=0" is a refusal."""
    for part in (header or "").split(","):
        token, *params = [p.strip() for p in part.split(";")]
        if token.lower() not in ("gzip", "*"):
            continue
        for param in params:
            key, _sep, value = param.partition("=")
            if key.strip().lower() == "q":
                try:
                    return float(value) > 0
                except ValueError:
                    return False
        return True
    return False


# lang -> (the catalog dict it was built from, ETag, script bytes, gzipped bytes or None)
_CATALOG_CACHE: dict[str, tuple[dict[str, str], str, bytes, bytes | None]] = {}


def _catalog_script(lang: str) -> tuple[str, bytes, bytes | None]:
    """static/i18n/<lang>.js: the language's translations as a script that sets window.ALICE_CATALOG for i18n.js.

    The catalog used to be written into every page (#1045): ~300 KB of the Turkish pages, downloaded again on each
    load because pages are no-store. As its own file the browser keeps it; the page asks for it by its ETag, so a
    changed catalog (an update) is a new address. Built once per catalog: i18n.catalog() keeps its dict, so the
    same dict means the same script."""
    from alice.i18n import catalog

    cat = catalog(lang)
    with _STATIC_LOCK:
        hit = _CATALOG_CACHE.get(lang)
    if hit is not None and hit[0] is cat:
        return hit[1], hit[2], hit[3]
    raw = ("window.ALICE_CATALOG = " + json.dumps(cat, ensure_ascii=False).replace("</", "<\\/") + ";\n").encode("utf-8")
    etag = '"' + hashlib.blake2b(raw, digest_size=12).hexdigest() + '"'
    packed = gzip.compress(raw, 6, mtime=0) if len(raw) >= _GZIP_MIN else None
    if packed is not None and len(packed) >= len(raw):
        packed = None
    with _STATIC_LOCK:
        _CATALOG_CACHE[lang] = (cat, etag, raw, packed)
    return etag, raw, packed


def _page(name: str, token: str, lang: str = "", place: str = "", base: str = "") -> str:
    """An app page with its token, language and translations filled in (static/i18n.js reads the JSON block, and
    the catalog from the script tag that follows it, see _catalog_script). lang: the reader's, where one process has
    many (the account server); place: "web" for a page in a browser, which mode.js and the pages read; base: the path under
    which /static/ and /api/ lie there."""
    from alice.i18n import DEFAULT, languages, locale

    lang = lang or ui_language()
    data = json.dumps({"lang": lang, "locale": locale(lang), "catalog": {},
                       "languages": [[c, m["name"], bool(m["voice"])] for c, m in languages().items()]},
                      ensure_ascii=False).replace("</", "<\\/")
    if lang != DEFAULT:
        # Right after the JSON block, so it runs before i18n.js (the next script in every page) reads it.
        version = _catalog_script(lang)[0].strip('"')
        data += f'</script>\n<script src="/static/i18n/{lang}.js?v={version}">'
    page = (STATIC / name).read_text(encoding="utf-8")
    if place:
        page = page.replace("<html ", f'<html data-place="{place}" data-base="{base}" ', 1).replace('"/m.webmanifest"', '"/app.webmanifest"')
    if base:
        page = page.replace('"/static/', f'"{base}/static/').replace('"/app.webmanifest"', f'"{base}/app.webmanifest"')
        data = data.replace('src="/static/', f'src="{base}/static/')
    return page.replace("{{TOKEN}}", token).replace("{{LANG}}", lang).replace("{{I18N}}", data)


def static_answer(name: str, version: str, headers: Any) -> tuple[int, bytes, dict[str, str]]:
    """The answer to /static/<name>: (status, body, headers with the content type and how long to keep it). headers:
    the request's. "no-cache" lets the browser keep a file but ask each time, so a changed one is never served stale and
    an unchanged one costs a 304 with no body. A catalog (i18n/<lang>.js, #1045) asked for with ?v=<its ETag> names one
    exact text, so the browser keeps it a year without asking again."""
    from alice.i18n import DEFAULT, languages

    cache = "no-cache"
    if name.startswith("i18n/"):
        lang = name[5:].removesuffix(".js")
        if not name.endswith(".js") or lang == DEFAULT or lang not in languages():
            return 404, b"not found", {"Content-Type": "text/plain"}
        etag, raw, packed = _catalog_script(lang)
        ctype = "text/javascript; charset=utf-8"
        if version == etag.strip('"'):
            cache = "max-age=31536000, immutable"
    elif name in STATIC_FILES:
        ctype = STATIC_FILES[name]
        etag, raw, packed = _static_entry(name, ctype)
    else:
        return 404, b"not found", {"Content-Type": "text/plain"}
    out = {"ETag": etag, "Cache-Control": cache}
    if etag in [t.strip() for t in (headers.get("If-None-Match") or "").split(",")]:
        return 304, b"", out
    out.update({"Content-Type": ctype, "Vary": "Accept-Encoding"})
    if packed is not None and _accepts_gzip(headers.get("Accept-Encoding")):
        return 200, packed, {**out, "Content-Encoding": "gzip"}
    return 200, raw, out
