"""The desktop Settings window, written from scratch (settings.js, settings.css, settings-*.js). A plain list of pages,
each page a document: a serif title, a sentence, sections set apart by a hairline, one line per setting. No icon tiles,
no tints, no boxes inside boxes; colour only for state. What each page reads and saves is the server's API, unchanged."""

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
PAGES = ("settings-alice.js", "settings-auto.js", "settings-connect.js", "settings-cloud.js", "settings-system.js")
PAGE_JS = {n: (STATIC / n).read_text(encoding="utf-8") for n in PAGES}
ALL_JS = JS + "".join(PAGE_JS.values())


def test_the_window_and_its_pages_are_served_and_loaded_in_order():
    assert STATIC_FILES["settings.js"] == "text/javascript" and STATIC_FILES["settings.css"] == "text/css"
    order = [HTML.index('src="/static/ui.js"'), HTML.index('src="/static/lumiere.js"'), HTML.index('src="/static/settings.js"')]
    order += [HTML.index(f'src="/static/{n}"') for n in PAGES] + [HTML.index('src="/static/main.js"')]
    assert order == sorted(order)
    for n in PAGES:
        assert STATIC_FILES[n] == "text/javascript" and HTML.count(f'src="/static/{n}"') == 1
    assert HTML.index('href="/static/atelier.css"') < HTML.index('href="/static/settings.css"')


def test_the_old_settings_code_is_gone():
    assert not (STATIC / "models.js").exists() and not (STATIC / "models.css").exists()
    assert "models.js" not in STATIC_FILES and "models.js" not in HTML and "models.css" not in HTML
    for name in ("function segmented(", "function toolsPage(", "function assistantPane(", "function keysPane(",
                 "function accountPane(", "function setupPane(", "function usagePane(", "const SETTINGS_TABS",
                 "async function showSettings("):
        assert name not in UI, name
    window = HTML[HTML.index('id="setLayer"') : HTML.index('id="setClose"')]
    assert "st-" not in window
    for ident in ("setLayer", "setDlg", "setSearch", "setNav", "setRows", "setClose"):
        assert HTML.count(f'id="{ident}"') == 1, ident


def _tabs() -> list[str]:
    block = JS[JS.index("const SX_PAGES = [") : JS.index("];", JS.index("const SX_PAGES = ["))]
    return re.findall(r'\["([a-z]+)", _\(', block)


def test_every_page_is_listed_once_and_has_a_builder():
    tabs = _tabs()
    assert len(tabs) == len(set(tabs)) == 17 and "account" in tabs
    built = re.findall(r"^SX_DRAW\.([a-z]+) = async", "".join(PAGE_JS.values()), re.M)
    assert sorted(built) == sorted(tabs)
    # the command palette still lists [tab, label] pairs
    assert "const SETTINGS_TABS = SX_PAGES.flatMap(" in JS


def test_the_pages_draw_no_icon_tiles_tints_or_borrowed_rows():
    for name, src in PAGE_JS.items():
        for old in ("at-ic", "dataset.tint", "at-hero", "at-group", "at-row", "list-row", "setRow(", "segmented("):
            assert old not in src, (name, old)


def test_the_window_uses_tokens_only_and_holds_still_when_asked():
    assert not re.search(r"rgba?\(|hsla?\(", CSS)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b(?![\w-])", CSS.replace("#setDlg", "").replace("#setRows", ""))
    assert "prefers-reduced-motion: reduce" in CSS
    atelier = (STATIC / "atelier.css").read_text(encoding="utf-8")
    used = set(re.findall(r"var\((--at-[a-z0-9-]+)", CSS))
    assert used and not [v for v in used if f"{v}:" not in atelier]


def test_every_class_the_pages_use_has_a_rule():
    used = set(re.findall(r"\bsx-[a-z0-9-]+", ALL_JS))
    styled = set(re.findall(r"\.(sx-[a-z0-9-]+)", CSS))
    assert not sorted(used - styled)


def test_the_language_line_no_longer_says_the_translation_is_unfinished():
    assert "translation is in progress" not in ALL_JS and "Windows light/dark" not in ALL_JS
    tr = json.loads((STATIC.parent.parent / "locales" / "tr.json").read_text(encoding="utf-8"))
    assert tr["The language of the interface and ALICE's messages"]


def test_the_window_opens_before_the_page_has_its_data_and_the_last_click_wins():
    fn = JS[JS.index("async function showSettings(") :]
    fn = fn[: fn.index("\n}\n")]
    assert fn.index('$("#setLayer").hidden = false') < fn.index("await SX_DRAW[tab]()")
    assert "const seq = ++SX.seq;" in fn and "if (SX.seq !== seq) return;" in fn
    # a page that fails to draw says so in the window instead of leaving it blank
    assert '_("This page could not be opened: {error}"' in fn


NODE = shutil.which("node")
KIT = JS[JS.index("function sxText(") : re.search(r"/\* =+ the window \*/", JS).start()]
DOM = """
class El {
  constructor(tag, cls, text) { this.tag = tag; this.className = cls || ""; this.attrs = {}; this.children = []; this.listeners = {};
    this.textContent = text || ""; this.dataset = {}; this.hidden = false; this.value = ""; this.tabIndex = 0; this.isConnected = true; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k in this.attrs; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, f) { this.listeners[t] = f; }
  appendChild(c) { this.children.push(c); return c; }
  append(...c) { this.children.push(...c.filter((x) => typeof x === "object")); }
  matches(sel) { return sel.split(",").map((s) => s.trim()).some((s) => s === this.tag ||
    (s.startsWith("[role=") && s.slice(6, -1) === this.attrs.role)); }
  focus() {}
}
function el(tag, cls, text) { return new El(tag, cls, text); }
function _(s, v) { return v ? s.replace(/\\{(\\w+)\\}/g, (m, k) => v[k]) : s; }
const SX = { polls: new Set() };
"""


def run_kit(body: str):
    tail = "\nPromise.resolve(out).then((o) => console.log(JSON.stringify(o)));"
    out = subprocess.run([str(NODE), "-e", DOM + KIT + body + tail],
                         capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_a_switch_puts_itself_back_when_the_change_is_refused():
    out = run_kit("""
const out = (async () => {
  const got = [];
  const ok = sxSwitch(false, (v) => { got.push(v); }, "Tool details");
  await ok.listeners.click();
  const no = sxSwitch(true, (v) => { got.push(v); return false; });
  await no.listeners.click();
  return { got, ok: [ok.attrs.role, ok.attrs["aria-checked"], ok.attrs["aria-label"]], no: no.attrs["aria-checked"] };
})();
""")
    assert out["got"] == [True, False]
    assert out["ok"] == ["switch", "true", "Tool details"] and out["no"] == "true"


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_choices_hand_back_the_values_they_were_given():
    out = run_kit("""
const got = [];
const g = sxOptions([["off", "Off"], ["auto", "Automatic"], ["on", "Always"]], "auto", (v) => got.push(v), "Sandbox");
const r = g.children;
r[2].listeners.click();
r[2].listeners.click();  // already chosen: nothing again
r[0].listeners.keydown({ key: "ArrowLeft", preventDefault() {} });
const b = sxOptions([[true, "On"], [false, "Off"]], true, (v) => got.push(v));
b.children[1].listeners.click();
const out = { got, role: g.attrs.role, label: g.attrs["aria-label"], checked: r.map((x) => x.attrs["aria-checked"]) };
""")
    assert out["role"] == "radiogroup" and out["label"] == "Sandbox"
    # "Always" picked once, the left arrow from "Off" wraps round to "Always" (already chosen: not saved again),
    # then the boolean comes back a boolean
    assert out["got"] == ["on", False]
    assert out["checked"] == ["false", "false", "true"]


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_a_choice_that_was_refused_comes_back_and_lazy_arrows_only_move():  # #1144
    out = run_kit("""
const out = (async () => {
  const got = [];
  const g = sxOptions([["a", "A"], ["b", "B"]], "a", (v) => { got.push(v); return false; }, "Refused");
  await g.children[1].listeners.click();
  await new Promise((r) => setTimeout(r, 0));
  const lazy = sxOptions([["x", "X"], ["y", "Y"]], "x", (v) => got.push(v), "Lazy", { lazy: true });
  lazy.children[0].listeners.keydown({ key: "ArrowRight", preventDefault() {} });
  return { got, refused: g.children.map((x) => x.attrs["aria-checked"]), lazy: lazy.children.map((x) => x.attrs["aria-checked"]),
    focus: lazy.children.map((x) => x.tabIndex) };
})();
""")
    assert out["got"] == ["b"]
    assert out["refused"] == ["true", "false"]
    assert out["lazy"] == ["true", "false"] and out["focus"] == [-1, 0]


def _pages_by_group() -> dict[str, set[str]]:
    block = JS[JS.index("const SX_PAGES = [") : JS.index("\n];", JS.index("const SX_PAGES = ["))]
    groups = re.findall(r'\[_\("([^"]+)"\), \[(.*?\])\]\]', block, re.S)
    return {g: set(re.findall(r'\["[a-z]+", _\("([^"]+)"\)\]', body)) for g, body in groups}


def test_settings_paths_in_the_code_name_pages_that_exist():
    """#1259: a "Connections → Services" or "Settings → ALICE → Voice" in a message, a comment or a connection file
    names a page of SX_PAGES, not one the reorganization (#1154) removed."""
    from alice.app.server import STATIC as static

    pages = _pages_by_group()
    assert set(pages) == {"ALICE", "Automations", "Connections", "System"} and "Voice" in pages["ALICE"]
    every = set(pages).union(*pages.values())
    starts = lambda rest, names: any(re.match(re.escape(n) + r"(?!\w)", rest) for n in names)  # noqa: E731
    root = static.parent.parent
    wrong = []
    for p in sorted(root.rglob("*")):
        if p.suffix not in (".py", ".js", ".toml") or "locales" in p.parts or p.name.endswith(".min.js"):
            continue
        text = p.read_text(encoding="utf-8")
        # Most files name no page at all: skip them before the per-line regexes, which took 37 s on Windows (#1468).
        if " → " not in text:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            where = f"{p.relative_to(root)}:{n}"
            for m in re.finditer(r"\b(ALICE|Automations|Connections|System) → ", line):
                if not starts(line[m.end():], pages[m.group(1)]) and "were System → Setup" not in line:
                    wrong.append(f"{where}: {line[m.start():m.end() + 30]}")
            for m in re.finditer(r"(?<!System )\bSettings → ", line):
                # Windows' own Settings app is named the same way
                if not starts(line[m.end():], every) and "Windows" not in line:
                    wrong.append(f"{where}: {line[m.start():m.end() + 30]}")
    assert not wrong, wrong


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_escape_and_a_click_outside_close_what_is_over_the_window_first():
    start = JS.index("(() => {\n  if (SX_PHONE) return;  // the phone has no window")
    block = JS[start : JS.index("})();", start) + len("})();")]
    script = f"""
const nodes = {{}};
const $ = (id) => nodes[id] ||= {{ hidden: true, on: {{}}, classList: {{ contains: () => false }}, addEventListener(k, f) {{ this.on[k] = f; }} }};
const keys = [];
const document = {{ addEventListener: (k, f) => keys.push(f) }};
const SX_PHONE = false, sxFilter = () => {{}};
let closed = 0;
const closeSettingsWindow = () => {{ closed++; }};
{block}
const esc = () => keys.forEach((f) => f({{ key: "Escape", stopPropagation() {{}} }}));
const outside = () => $("#setLayer").on.mousedown({{ target: {{ closest: () => null }} }});
$("#setLayer").hidden = false;
["#overlay", "#menu", "#findLayer", "#palette"].forEach((id) => {{
  $(id).hidden = false;
  esc(); outside();
  if (closed) throw new Error("Settings closed under an open " + id);
  $(id).hidden = true;
}});
esc();
outside();
if (closed !== 2) throw new Error("Settings did not close: " + closed);
"""
    p = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stderr or p.stdout
