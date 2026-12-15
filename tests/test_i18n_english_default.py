"""English is the default interface language (#486): with no Turkish chosen in Settings, the app must not show Turkish.

Turkish text belongs in alice/locales/tr.json, behind an English key in _(). These checks look for Turkish written
straight into the app's pages and scripts, and into the panels' messages that the app shows as they are.
"""

import ast
import json
import re
from pathlib import Path

from alice import i18n

ROOT = Path(i18n.__file__).parent
STATIC = ROOT / "app" / "static"

# Letters only Turkish uses, and Turkish words that leaked into the app without them.
TR_LETTERS = re.compile(r"[çğışöüÇĞİŞÖÜ]")
TR_WORDS = re.compile(
    r"\b(hata|kaydedildi|kaydedilemedi|eklendi|eklenemedi|silindi|silinemedi|bilinmiyor|bilinmeyen|vaka|istek|"
    r"girdi|taslak|yedek|kota|kurulu|dinliyor|dinliyorum|notlar|kurallar|modeller|sesler|tamam|tur|durdu|itiraz|"
    r"madde|bulgular|onay|bekleyenler|bildirimler|eylemler|sekmeler|enerji|keyif|sv|bekle|eksik|ettirildi|"
    r"deneniyor|gerekince|bozulanlar|kilitlendi|bilgisayar|telefonda|mesajlar|bildirim|birikti|siz|sohbet|sayfa|"
    r"genel|orta|kapat|sn)\b", re.IGNORECASE)


def _turkish(text: str) -> bool:
    return bool(TR_LETTERS.search(text) or TR_WORDS.search(text))


# Turkish that is a value, not text on screen: what older versions stored or sent, matched so old data still works.
JS_VALUES = {
    "kullanıcı", "sistem", "kurul", "genel",  # team message senders and the default agent area (alice/team.py)
    "Görevine başla.", "[olaylar]", "[takım mesaj", "Devam et.",  # old team prompts, still read from saved chats
    "tepki",  # score key of the model test (alice/providers/arena.py)
    '[aria-label="Kapat"], [aria-label="Close"]',  # the close button of a captured Duet panel, in either language
}
JS_LITERAL = re.compile(r'"((?:[^"\\\n]|\\.)*)"|\'((?:[^\'\\\n]|\\.)*)\'|`((?:[^`\\]|\\.)*)`')
JS_CALL = re.compile(r'(?<![\w.$])_\(\s*(?:"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'|`(?:[^`\\]|\\.)*`)')
# A regex literal (/^Sorduğun .../) or a beyin folder name mapped to English (kasa.js KASA_EN) is not shown either.
JS_SKIP_LINE = re.compile(r"^\s*(//|\*|/\*)|^\s*\"[^\"]+\": \"")


def _js_hits() -> list[str]:
    hits = []
    for p in sorted(STATIC.glob("*.js")):
        if p.name.endswith(".min.js") or p.name == "highlight.js":
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if JS_SKIP_LINE.search(line):
                continue
            code = JS_CALL.sub("_()", re.sub(r"\s//\s.*$", "", line))
            code = re.sub(r"\.replace\(/(?:[^/\\\n]|\\.)+/", ".replace(", code)
            for m in JS_LITERAL.finditer(code):
                text = next(g for g in m.groups() if g is not None)
                if text.strip() in JS_VALUES or not _turkish(re.sub(r"\$\{[^}]*\}", "", text)):
                    continue
                if re.search(r"^\s*\{?\s*\"?[\w-]+\"?\s*:\s*$", code[:m.start()][-40:]) and code[m.end():].lstrip().startswith(":"):
                    continue  # an object key
                hits.append(f"static/{p.name}:{n}: {text[:80]!r}")
    return hits


def test_app_scripts_have_no_turkish_outside_the_catalog():
    hits = _js_hits()
    assert not hits, "write these in English inside _() and add the Turkish to alice/locales/tr.json:\n" + "\n".join(hits)


def _html_hits(page: Path) -> list[str]:
    html = page.read_text(encoding="utf-8")
    html = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", html, flags=re.S)
    hits = []
    for m in re.finditer(r'\s([\w:-]+)="([^"]*)"', html):
        name, value = m.groups()
        if name not in ("class", "style", "d", "id", "viewbox", "viewBox") and _turkish(value):
            hits.append(f"{page.name}: {name}={value[:80]!r}")
    for m in re.finditer(r">([^<>]+)<", html):
        if m.group(1).strip() and _turkish(m.group(1)):
            hits.append(f"{page.name}: text {m.group(1).strip()[:80]!r}")
    return hits


def test_app_pages_and_their_templates_are_english():
    """The pages' templates (tplTaskRow, tplSess, ...) are filled in by the scripts, but whatever a script doesn't
    overwrite (an aria-label on the row, a placeholder time) is shown or read out as it is in the page."""
    hits = [h for page in sorted(STATIC.glob("*.html")) for h in _html_hits(page)]
    assert not hits, "write these in English (data-i18n / data-i18n-attr where the user sees them):\n" + "\n".join(hits)


# Panels whose returned messages the app shows as they are; Python side of the same rule.
PANELS = ["app/remote.py", "app/tasks_panel.py", "app/cliproxy.py", "app/system.py", "app/automations.py",
          "app/setup_panel.py", "app/journal.py", "home/phone_watch.py"]
PY_VALUES = {"kaldır", "yardım"}  # remote.py: words in a Start-menu entry's name that mark an uninstaller or help file


def test_panel_messages_are_english_or_translated():
    hits = []
    for rel in PANELS:
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        inside = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_":
                inside |= {id(x) for a in node.args for x in ast.walk(a)}
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
                first = node.body[0]
                if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                    inside.add(id(first.value))  # docstrings
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in inside
                    and node.value not in PY_VALUES and _turkish(node.value)):
                hits.append(f"{rel}:{node.lineno}: {node.value[:80]!r}")
    assert not hits, "write these in English inside _() and add the Turkish to alice/locales/tr.json:\n" + "\n".join(hits)


def test_download_is_the_verb_on_buttons():
    """#1036: "Download" labels buttons and menu items, so Turkish wants the verb."""
    tr = json.loads((ROOT / "locales" / "tr.json").read_text(encoding="utf-8"))
    assert tr["Download"] == "İndir"
