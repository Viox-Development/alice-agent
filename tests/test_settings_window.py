"""#1095: the desktop Settings window is ALICE Atelier's own (settings.js, settings.css): grouped list of pages with
tinted icons, a tinted head per page, rows in rounded groups, a segmented control with a thumb and switches. ui.js's
pages and what they save are unchanged."""

import json
import re
import shutil
import subprocess

import pytest

from alice.app.server import STATIC, STATIC_FILES

HTML = (STATIC / "index.html").read_text(encoding="utf-8")
JS = (STATIC / "settings.js").read_text(encoding="utf-8")
CSS = (STATIC / "settings.css").read_text(encoding="utf-8")
UI = (STATIC / "ui.js").read_text(encoding="utf-8")


def test_the_window_is_served_and_loaded_after_what_it_builds_on():
    assert STATIC_FILES["settings.js"] == "text/javascript" and STATIC_FILES["settings.css"] == "text/css"
    assert (
        HTML.index('src="/static/ui.js"')
        < HTML.index('src="/static/duet.js"')
        < HTML.index('src="/static/settings.js"')
    )
    assert HTML.index('src="/static/settings.js"') < HTML.index('src="/static/main.js"')
    assert (
        HTML.index('href="/static/atelier.css"')
        < HTML.index('href="/static/duet.css"')
        < HTML.index('href="/static/settings.css"')
    )


def test_the_old_cloned_window_is_gone():
    for tpl in ("tplSetRow", "tplSeg", "tplSegOpt", "tplSetSw", "tplSetBtn", "tplSetOn", "tplSetOff"):
        assert f'id="{tpl}"' not in HTML, tpl
    duet = (STATIC / "duet.js").read_text(encoding="utf-8")
    for name in ("function segmented(", "function setRow(", "dSetButtons", "SET_ORDER", "dFilterSet"):
        assert name not in duet, name
    for ident in ("setLayer", "setDlg", "setSearch", "setNav", "setRows", "setClose"):
        assert HTML.count(f'id="{ident}"') == 1, ident


def _tabs() -> list[str]:
    block = UI[UI.index("const SETTINGS_TABS = [") : UI.index("];", UI.index("const SETTINGS_TABS = ["))]
    return re.findall(r'\["([a-z]+)", _\(', block)


def test_every_page_is_in_the_list_once_with_a_tint_the_account_page_included():
    listed = re.findall(r'"([a-z]+)"', JS[JS.index("const ST_GROUPS") : JS.index("];", JS.index("const ST_GROUPS"))])
    tabs = _tabs()
    assert "account" in tabs
    assert sorted(listed) == sorted(tabs)
    tints = JS[JS.index("const ST_TINT") : JS.index("};", JS.index("const ST_TINT"))]
    for t in tabs:
        assert re.search(rf"\b{t}: \"(blue|orange|aqua|yellow|violet|pink|green|red|gray)\"", tints), t


def test_the_window_uses_the_design_language_and_no_colour_of_its_own():
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b(?![\w-])", re.sub(r"#set[A-Za-z]+", "", CSS))
    assert not re.search(r"rgba?\(", CSS)
    for cls in (
        "at-seg",
        "at-seg-o",
        "at-seg-th",
        "at-switch",
        "at-row",
        "at-row-t",
        "at-row-c",
        "at-group",
        "at-hero",
        "at-ic",
    ):
        assert f'"{cls}' in JS or f" {cls}" in JS, cls
    assert "prefers-reduced-motion" in CSS


def test_the_language_row_no_longer_says_the_translation_is_unfinished():
    assert "translation is in progress" not in UI
    tr = json.loads((STATIC.parent.parent / "locales" / "tr.json").read_text(encoding="utf-8"))
    assert tr["The language of the interface and ALICE's messages"]
    assert "Windows light/dark" not in UI


NODE = shutil.which("node")


def _part(start: str, end: str) -> str:
    i = JS.index(start)
    return JS[i : JS.index(end, i) + len(end)]


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_on_off_choices_become_a_switch_that_hands_back_the_same_values():
    dom = """
class El {
  constructor(tag, cls, text) { this.tag = tag; this.className = cls || ""; this.attrs = {}; this.children = []; this.listeners = {};
    this.textContent = text || ""; this.dataset = {}; this.style = {}; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(t, f) { this.listeners[t] = f; }
  appendChild(c) { this.children.push(c); return c; }
  querySelector() { return null; }
  focus() {}
}
function el(tag, cls, text) { return new El(tag, cls, text); }
function requestAnimationFrame() {}
function stThumb() {}
"""
    code = (
        dom
        + _part("function stSwitch(on, onPick) {", "\n  return sw;\n}")
        + _part("function segmented(options, value, onPick) {", "\n  return seg;\n}")
        + """
const got = [];
const a = segmented([["1", "On"], ["0", "Off"]], "0", (v) => got.push(v));
a.listeners.click();
const b = segmented([[true, "On"], [false, "Off"]], true, (v) => got.push(v));
b.listeners.click();
const c = segmented([["off", "Off"], ["auto", "Automatic"], ["on", "Always"]], "auto", (v) => got.push(v));
const radios = c.children.filter((x) => x.attrs.role === "radio");
radios[2].listeners.click();
radios[0].listeners.keydown({ key: "ArrowLeft", preventDefault() {} });
console.log(JSON.stringify({ got, a: [a.attrs.role, a.attrs["aria-checked"]], b: [b.attrs.role, b.attrs["aria-checked"]],
  c: c.attrs.role, checked: radios.map((x) => x.attrs["aria-checked"]) }));
"""
    )
    out = subprocess.run([str(NODE), "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    r = json.loads(out.stdout)
    assert r["a"] == ["switch", "true"] and r["b"] == ["switch", "false"]
    assert r["c"] == "radiogroup"
    # "1" turned on, true turned off, "Always" picked, then the left arrow from "Off" wraps round to "Always"
    assert r["got"] == ["1", False, "on", "on"]
    assert r["checked"] == ["false", "false", "true"]


def test_every_design_token_the_window_uses_exists():
    atelier = (STATIC / "atelier.css").read_text(encoding="utf-8")
    used = set(re.findall(r"var\((--at-[a-z0-9-]+)", CSS))
    assert used
    assert not [v for v in used if f"{v}:" not in atelier]
