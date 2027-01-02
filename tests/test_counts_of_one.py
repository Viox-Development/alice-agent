"""One is not many: "1 error", not "1 errors", wherever a number goes into a text, on both sides (#1763)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from alice import i18n

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "alice" / "app" / "static"
ENGLISH = list(json.loads((ROOT / "alice" / "locales" / "tr.json").read_text(encoding="utf-8")))  # every text of the app

CASES = [
    ("{n} errors", {"n": 1}, "1 error"),
    ("{n} errors", {"n": 0}, "0 errors"),
    ("{n} errors", {"n": 11}, "11 errors"),
    ("{n} errors", {"n": "1"}, "1 error"),
    ("{n} web searches", {"n": 1}, "1 web search"),
    ("{n} system queries", {"n": 1}, "1 system query"),
    ("{n} days ago", {"n": 1}, "1 day ago"),
    ("{n} jobs are red: {names}.", {"n": 1, "names": "2 files are"}, "1 job is red: 2 files are."),
    ("{n} agree", {"n": 1}, "1 agrees"),
    ("{done} of {n} steps done", {"done": 1, "n": 4}, "1 of 4 steps done"),
    ("{done} of {n} steps done", {"done": 0, "n": 1}, "0 of 1 step done"),
    ("{requests} requests · {errors} errors · {k}k input", {"requests": 7, "errors": 1, "k": 3}, "7 requests · 1 error · 3k input"),
]


@pytest.mark.parametrize(("text", "values", "want"), CASES)
def test_in_python(monkeypatch, text, values, want):
    monkeypatch.setenv("ALICE_LANG", "en")
    assert i18n._(text, **values) == want


def test_a_number_with_a_format_of_its_own(monkeypatch):
    monkeypatch.setenv("ALICE_LANG", "en")
    assert i18n._("{n:>3} files", n=1) == "  1 file" and i18n._("{v:.1f} minutes", v=1.0) == "1.0 minutes"


def test_a_translation_stays_as_it_is(monkeypatch):
    monkeypatch.setenv("ALICE_LANG", "tr")
    assert i18n._("{n} errors", n=1) == "1 hata" and i18n._("{n} errors", n=3) == "3 hata"


def _page(lang: str, script: str) -> str:
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node here")
    catalog = "{}" if lang == "en" else json.dumps({"{n} errors": "{n} hata"})
    head = (f"global.window = globalThis; window.ALICE_CATALOG = {catalog};"
            f"global.document = {{getElementById: () => ({{textContent: '{{\"lang\": \"{lang}\"}}'}}), addEventListener() {{}}}};")
    done = subprocess.run([node, "-e", head + (STATIC / "i18n.js").read_text(encoding="utf-8") + "\n;" + script],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_on_the_pages():
    said = _page("en", f"console.log(JSON.stringify({json.dumps(CASES)}.map(([t, v]) => window._(t, v))))")
    assert json.loads(said) == [want for _text, _values, want in CASES]
    assert _page("tr", "console.log(window._('{n} errors', {n: 1}))").strip() == "1 hata"


def test_both_sides_know_the_same_words():
    js = (STATIC / "i18n.js").read_text(encoding="utf-8")
    block = js.split("const COUNTED = (", 1)[1].split(").split", 1)[0]
    assert " ".join(re.findall(r'"([^"]*)"', block)).split() == i18n.COUNTED


# words after a number or a name that end in s and are no plural
NO_PLURAL = set("appears asks brings carries does ends exists expects fills goes graphics has is its looks ms needs reports sees sends stays this unless uses vs was works".split())


def test_every_counted_word_is_known():
    """A new text with a number in it: its plural goes into COUNTED (alice/i18n.py and static/i18n.js)."""
    new = {m[1]: t for t in ENGLISH for m in re.finditer(r"\{\w+[^{}]*\} (?:[A-Za-z-]+ ){0,2}?([a-z-]+s)\b", t)
           if m[1] not in i18n.COUNTED and m[1] not in NO_PLURAL}
    assert new == {}


def test_no_text_leaves_the_plural_open():
    assert [t for t in ENGLISH if re.search(r"[a-z]\(s\)", t) and "http(s)" not in t] == []


def test_no_ending_hangs_on_a_number_or_a_time():
    """"{pct}'i", "{time}'de": which ending is right in Turkish depends on how the number is read, so none is written."""
    turkish = json.loads((ROOT / "alice" / "locales" / "tr.json").read_text(encoding="utf-8")).values()
    assert [t for t in turkish if re.search(r"\}['’][a-zçğıöşü]", t)] == []


def test_updated_says_how_long_ago():
    """rel() is a bare length ("3 min"), for lists; a sentence needs luAgo() ("3 min ago")."""
    for f in STATIC.glob("*.js"):
        assert not re.search(r"\{ago\}\", \{ ago: (?!luAgo\()", f.read_text(encoding="utf-8")), f.name
