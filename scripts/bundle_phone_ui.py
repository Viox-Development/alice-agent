"""Bundle the phone UI into the Android app (#1214).

    python scripts/bundle_phone_ui.py OUT_DIR

The phone interface (alice/app/static/m.html and what it loads: scripts, styles, fonts, pictures, translations) is
copied into OUT_DIR so the APK carries it and opens it instantly, without the PC:

    OUT_DIR/ui/index.html          m.html with its placeholders filled for the app (no key: the app gives it)
    OUT_DIR/static/<file>          every file the page uses, found by following its references
    OUT_DIR/static/i18n/<lang>.js  each language's catalog, as the core serves it (window.ALICE_CATALOG = {...})
    OUT_DIR/static/bundle-boot.js  picks the language before i18n.js reads it
    OUT_DIR/bundle.json            what is in the bundle (core version, files and their SHA-256)

The Android build runs this (android/app/build.gradle, task bundlePhoneUi) and the app serves OUT_DIR at
https://appassets.androidplatform.net/ui/ and /static/ (WebViewAssetLoader). Standard library only: the Android CI job
has Python but not ALICE's dependencies.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "alice" / "app" / "static"
LOCALES = ROOT / "alice" / "locales"
PAGE = "m.html"
APP_ORIGIN = "https://appassets.androidplatform.net"
# Read from the page, the styles and the scripts: /static/<name> and CSS url(<name>) next to the stylesheet.
STATIC_REF = re.compile(r"/static/([A-Za-z0-9_.\-]+\.[A-Za-z0-9]+)")
CSS_URL = re.compile(r"url\(\s*['\"]?(?!data:|https?:|/)([A-Za-z0-9_.\-]+)['\"]?\s*\)")
FOLLOW = (".html", ".css", ".js")
# The licences of the fonts and libraries the page carries travel with them.
ALWAYS = ("GEIST-LICENSE.txt", "LUCIDE-LICENSE.txt", "SOURCE-SERIF-LICENSE.md")
# The bundled page reaches its backend across origins (http on the home network, https through the relay or a cloud).
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: http: https:; "
       "media-src 'self' data: blob: http: https:; connect-src http: https:; font-src 'self'; "
       "frame-src 'self' blob: http: https:; worker-src 'self' blob:; base-uri 'none'; form-action 'none'")

BOOT = """\
"use strict";
// The bundled phone UI (#1214, scripts/bundle_phone_ui.py): picks the interface language before i18n.js reads it. The
// one the computer's hello gave last time (backend.js keeps it), else the phone's own when the bundle has it, else
// English. A language other than English loads its catalog right here, so every later script can call _().
(function () {
  const LOCALES = __LOCALES__;
  const el = document.getElementById("alice-i18n");
  let data = {};
  try { data = JSON.parse(el.textContent || "{}"); } catch (e) { /* English */ }
  let lang = "", locale = "";
  try {
    const h = JSON.parse(localStorage.getItem("alice.hello") || "null");
    if (h && h.lang) { lang = h.lang; locale = h.locale || ""; }
  } catch (e) { /* private storage */ }
  if (!lang) lang = String(navigator.language || "en").slice(0, 2).toLowerCase();
  if (!(lang in LOCALES)) { lang = "en"; locale = ""; }
  data.lang = lang;
  data.locale = locale || LOCALES[lang];
  el.textContent = JSON.stringify(data);
  document.documentElement.lang = lang;
  if (lang !== "en") document.write('<script src="/static/i18n/' + lang + '.js"><\\/script>');
})();
"""


def core_version() -> str:
    m = re.search(r'^__version__\s*=\s*"([^"]+)"', (ROOT / "alice" / "__init__.py").read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else "0"


def languages() -> list[list]:
    """[[code, own name, has a voice], ...] like the core's page block: English, then every locale file."""
    try:
        meta = tomllib.loads((LOCALES / "languages.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        meta = {}
    codes = ["en"] + sorted(p.stem for p in LOCALES.glob("*.json") if re.fullmatch(r"[a-z]{2,3}", p.stem) and p.stem != "en")
    out = []
    for code in codes:
        m = meta.get(code) if isinstance(meta.get(code), dict) else {}
        out.append([code, str(m.get("name") or code), bool(m.get("voice")), str(m.get("locale") or code)])
    return out


def referenced(name: str) -> set[str]:
    """The static files one page, stylesheet or script refers to."""
    text = (STATIC / name).read_text(encoding="utf-8")
    found = set(STATIC_REF.findall(text))
    if name.endswith(".css"):
        found |= set(CSS_URL.findall(text))
    return {f for f in found if (STATIC / f).is_file()}


def collect() -> list[str]:
    """Every static file the phone page needs: what m.html refers to, and on through its styles and scripts."""
    seen: set[str] = set()
    todo = [PAGE]
    while todo:
        name = todo.pop()
        for f in referenced(name):
            if f not in seen:
                seen.add(f)
                if f.endswith(FOLLOW):
                    todo.append(f)
    seen.discard(PAGE)
    return sorted(seen | {f for f in ALWAYS if (STATIC / f).is_file()})


def catalog_script(lang: str) -> str:
    """The same text the core serves at /static/i18n/<lang>.js (alice/app/server.py _catalog_script)."""
    cat = json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))
    return "window.ALICE_CATALOG = " + json.dumps(cat, ensure_ascii=False).replace("</", "<\\/") + ";\n"


def page(langs: list[list]) -> str:
    """m.html for the app: no key in it, English until bundle-boot.js picks the language, the app's own CSP, and no
    web-app manifest (the app is the installed app)."""
    html = (STATIC / PAGE).read_text(encoding="utf-8")
    data = json.dumps({"lang": "en", "locale": "en-US", "catalog": {}, "languages": [x[:3] for x in langs]},
                      ensure_ascii=False).replace("</", "<\\/")
    i18n = '<script id="alice-i18n" type="application/json">{{I18N}}</script>'
    if i18n not in html:
        raise SystemExit(f"{PAGE}: the translations block is missing: {i18n}")
    html = html.replace(i18n, i18n + '\n<script src="/static/bundle-boot.js"></script>', 1)
    html = html.replace("{{TOKEN}}", "").replace("{{LANG}}", "en").replace("{{I18N}}", data)
    html = re.sub(r'<link[^>]*rel="manifest"[^>]*>\n?', "", html)
    charset = '<meta charset="utf-8">'
    if charset not in html:  # without it the app's page would run with no Content-Security-Policy at all
        raise SystemExit(f"{PAGE}: {charset} is missing, the Content-Security-Policy goes after it")
    html = html.replace(charset, charset + f'\n<meta http-equiv="Content-Security-Policy" content="{CSP}"/>'
                        f'\n<meta name="alice-bundle" content="{core_version()}"/>', 1)
    if "{{" in html:
        raise SystemExit(f"{PAGE}: a placeholder was left unfilled")
    return html


def clear(folder: Path, tries: int = 30, wait: float = 0.1) -> None:
    """Remove the old bundle. On Windows a virus scanner or the indexer may hold a file that was written a moment ago, and
    until it lets go neither the file nor its folder can be removed (#1662)."""
    for left in range(tries - 1, -1, -1):
        try:
            if folder.exists():
                shutil.rmtree(folder)
            return
        except OSError:
            if not left:
                raise
            time.sleep(wait)


def build(out: Path) -> dict:
    out = Path(out)
    clear(out)
    (out / "ui").mkdir(parents=True)
    (out / "static" / "i18n").mkdir(parents=True)
    langs = languages()
    files: dict[str, str] = {}

    def write(rel: str, data: bytes) -> None:
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        files[rel] = hashlib.sha256(data).hexdigest()

    write("ui/index.html", page(langs).encode("utf-8"))
    for name in collect():
        write(f"static/{name}", (STATIC / name).read_bytes())
    locales = {code: loc for code, _name, _voice, loc in langs}
    write("static/bundle-boot.js", BOOT.replace("__LOCALES__", json.dumps(locales)).encode("utf-8"))
    for code, *_rest in langs:
        if code != "en":
            write(f"static/i18n/{code}.js", catalog_script(code).encode("utf-8"))
    info = {"core_version": core_version(), "origin": APP_ORIGIN, "entry": "ui/index.html", "files": files}
    (out / "bundle.json").write_text(json.dumps(info, indent=1, sort_keys=True), encoding="utf-8")
    return info


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    info = build(Path(argv[0]))
    print(f"phone UI bundled: {len(info['files'])} files, core {info['core_version']} -> {argv[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
