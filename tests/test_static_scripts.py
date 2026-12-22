"""UI scripts share one global scope: declaring `const x` in one file while declaring `function x` in another
makes the WHOLE file fail to load (e.g. a showUsage clash once broke the entire side panel). The scripts are
concatenated in the order they appear in index.html and parsed as one script."""

from __future__ import annotations

import re
import shutil
import subprocess

import pytest

from alice.app.server import STATIC


@pytest.mark.skipif(shutil.which("node") is None, reason="node yok")
def test_app_scripts_share_scope_without_conflicts(tmp_path):
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    names = [n for n in re.findall(r'src="/static/([^"]+\.js)', html) if not n.endswith(".min.js")]
    assert "ui.js" in names and "app.js" in names
    bundle = tmp_path / "all.js"
    bundle.write_text("\n;\n".join((STATIC / n).read_text(encoding="utf-8") for n in names), encoding="utf-8")
    p = subprocess.run(["node", "--check", str(bundle)], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stderr[-800:]


@pytest.mark.skipif(shutil.which("node") is None, reason="node yok")
def test_highlighter_survives_unclosed_shell_variable():
    """While streaming, a half-arrived "${" (shell/PowerShell) used to crash the highlighter with a TypeError."""
    js = ("global.window = {}; require(process.argv[1]); const H = window.AliceHL;"
          "console.log(H.highlight('echo ${HO', 'bash') + '|' + H.highlight('$x ${a} <b>', 'ps1'));")
    p = subprocess.run(["node", "-e", js, str(STATIC / "highlight.js")], capture_output=True, text=True,
                       encoding="utf-8")
    assert p.returncode == 0, p.stderr[-800:]
    assert "${HO" in p.stdout and '<span class="tk-v">${a}</span>' in p.stdout and "&lt;b&gt;" in p.stdout


def _css_z_index(css: str, selector_re: str) -> int:
    m = re.search(rf"{selector_re}\s*\{{[^}}]*?\bz-index:\s*(?:(\d+)|var\((--at-z-[a-z]+)\))\s*;", css, re.S)
    assert m is not None, f"z-index not found for {selector_re}"
    if m.group(1):
        return int(m.group(1))
    token = re.search(rf"{m.group(2)}:\s*(\d+);", (STATIC / "atelier.css").read_text(encoding="utf-8"))
    assert token is not None, f"{m.group(2)} is not in atelier.css"
    return int(token.group(1))


def test_what_opens_over_the_settings_window_is_above_it():
    """The model list opened behind Settings: #menu was raised above #overlay (40), but Settings has its own layer."""
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    z_settings = _css_z_index((STATIC / "settings.css").read_text(encoding="utf-8"), r"#setLayer")
    z_overlay = _css_z_index(css, r"#overlay")
    z_menu = _css_z_index(css, r"#menu")
    z_palette = _css_z_index(css, r"#palette")
    z_dropzone = _css_z_index(css, r"#dropzone")
    z_toast = _css_z_index(css, r"#toast\b")
    # the search window (Ctrl+K) shares the palette's layer
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "z-index: var(--at-z-palette);" in html[html.index('id="findLayer"') : html.index('id="findDlg"')]
    assert z_settings < z_overlay < z_menu < z_palette < z_dropzone < z_toast
    menu_block = re.search(r"#menu\s*\{([^}]*)\}", css, re.S)
    assert menu_block is not None
    assert "overflow-y: auto" in menu_block.group(1)
    assert "calc(var(--vh) * 100 - 16px)" in menu_block.group(1)


@pytest.mark.skipif(shutil.which("node") is None, reason="node yok")
def test_open_menu_clamps_to_viewport():
    ui_js = (STATIC / "ui.js").read_text(encoding="utf-8")
    m = re.search(r"function openMenu\(anchor, build, align, below\)\s*\{.*?\n\}", ui_js, re.S)
    assert m is not None
    fn_src = m.group(0)
    script = f"""
const menu = {{
  hidden: true,
  offsetHeight: 200,
  offsetWidth: 260,
  style: {{}},
  replaceChildren() {{}},
}};
const composer = {{ getBoundingClientRect: () => ({{ top: 500, bottom: 580, left: 200, right: 700 }}) }};
const $ = (sel) => sel === "#menu" ? menu : composer;
const window = {{ innerHeight: 600, innerWidth: 800 }};
{fn_src}

// 1. Bottom-anchored trigger (e.g. modeMenu in composer)
openMenu({{ getBoundingClientRect: () => ({{ top: 550, bottom: 580, left: 20, right: 120 }}) }}, () => {{}});
const t1 = parseFloat(menu.style.top);
if (!(t1 >= 8 && t1 + menu.offsetHeight <= window.innerHeight - 8)) {{
  throw new Error("Bottom trigger out of viewport: top=" + t1);
}}

// 2. Below=true trigger near bottom -> flips above
openMenu({{ getBoundingClientRect: () => ({{ top: 520, bottom: 550, left: 20, right: 120 }}) }}, () => {{}}, null, true);
const t2 = parseFloat(menu.style.top);
if (!(t2 >= 8 && t2 + menu.offsetHeight <= window.innerHeight - 8)) {{
  throw new Error("Below trigger out of viewport: top=" + t2);
}}

// 3. Right-edge trigger -> left clamped
openMenu({{ getBoundingClientRect: () => ({{ top: 100, bottom: 130, left: 720, right: 790 }}) }}, () => {{}});
const l3 = parseFloat(menu.style.left);
if (!(l3 >= 8 && l3 + menu.offsetWidth <= window.innerWidth - 8)) {{
  throw new Error("Right trigger out of viewport: left=" + l3);
}}

// 4. A list longer than either side stays on the roomier side, next to the row that opened it, and scrolls there
let full = 2000;
Object.defineProperty(menu, "offsetHeight", {{ get: () => Math.min(full, parseFloat(menu.style.maxHeight) || window.innerHeight - 16) }});
openMenu({{ getBoundingClientRect: () => ({{ top: 200, bottom: 230, left: 20, right: 120 }}) }}, () => {{}}, "right", true);
const t4 = parseFloat(menu.style.top);
if (t4 < 230 || t4 + menu.offsetHeight > window.innerHeight - 8) throw new Error("Long list below: top=" + t4 + " height=" + menu.offsetHeight);
openMenu({{ getBoundingClientRect: () => ({{ top: 400, bottom: 430, left: 20, right: 120 }}) }}, () => {{}}, "right", true);
const t5 = parseFloat(menu.style.top);
if (t5 < 8 || t5 + menu.offsetHeight > 400) throw new Error("Long list above: top=" + t5 + " height=" + menu.offsetHeight);
// 5. The next, short menu is not held to the long one's height
full = 150;
openMenu({{ getBoundingClientRect: () => ({{ top: 200, bottom: 230, left: 20, right: 120 }}) }}, () => {{}}, "right", true);
if (menu.style.maxHeight || parseFloat(menu.style.top) !== 234) throw new Error("Short menu after a long one: " + JSON.stringify(menu.style));
// 6. A command's menu has no button on screen: it opens at the composer, and drawn again it stays with its button
const none = {{ getBoundingClientRect: () => ({{ top: 0, bottom: 0, left: 0, right: 0 }}) }};
menu.hidden = true;
openMenu(none, () => {{}});
if (menu.style.left !== "200px" || menu.style.top !== "344px") throw new Error("No button: " + JSON.stringify(menu.style));
openMenu({{ getBoundingClientRect: () => ({{ top: 200, bottom: 230, left: 20, right: 120 }}) }}, () => {{}}, null, true);
openMenu(none, () => {{}}, null, true);
if (menu.style.left !== "20px" || menu.style.top !== "234px") throw new Error("Drawn again: " + JSON.stringify(menu.style));
console.log("OK");
"""
    p = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stderr or p.stdout
    assert p.stdout.strip() == "OK"


@pytest.mark.skipif(shutil.which("node") is None, reason="node yok")
def test_the_list_at_the_composer_opens_where_the_room_is():
    """An empty chat's composer stands high: the list for / ran out of the window's top (#1642)."""
    ui_js = (STATIC / "ui.js").read_text(encoding="utf-8")
    m = re.search(r"const BAR_FADE = .*?\nfunction besideComposer\(p, tall\)\s*\{.*?\n\}", ui_js, re.S)
    assert m is not None
    script = """
let composer, band = 0, full = 400;
const $ = () => ({ getBoundingClientRect: () => composer });
const window = { innerHeight: 560 };
const p = { style: {}, offsetParent: { getBoundingClientRect: () => ({ top: band }) },
  getBoundingClientRect() {
    const h = Math.min(full, parseFloat(p.style.maxHeight)), top = p.style.top ? band + parseFloat(p.style.top) : composer.top - 6 - h;
    return { top, bottom: top + h };
  } };
const open = (top, tall) => { composer = { top, bottom: top + 44 }; band = top; full = tall; besideComposer(p, 300); return p.getBoundingClientRect(); };
""" + m.group(0) + """
const say = (what, r) => { throw new Error(what + ": " + JSON.stringify([r, p.style])); };
let r = open(476, 400);  // a chat with messages: above, as ever
if (r.bottom !== 470 || r.top !== 170) say("low composer", r);
r = open(170, 400);  // an empty one: below, inside the window
if (r.top !== 220 || r.bottom > 552) say("high composer", r);
r = open(170, 50);  // a short list fits above even there
if (r.bottom !== 164 || p.style.top) say("short list", r);
r = open(300, 400);  // the middle: no higher than the bar, no lower than the window
if (r.top < BAR_FADE || r.bottom > 552) say("middle", r);
console.log("OK");
"""
    p = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stderr or p.stdout
    assert p.stdout.strip() == "OK"


@pytest.mark.skipif(shutil.which("node") is None, reason="node yok")
def test_keys_do_not_reach_the_chat_behind_what_is_open():
    """With Settings or the search open, a letter went to the chat box, a digit answered a permission card and
    Ctrl+Shift+O opened a new chat, all behind it (#1610)."""
    ui_js = (STATIC / "ui.js").read_text(encoding="utf-8")
    covered = re.search(r"const chatCovered = .*?;\n", ui_js, re.S)
    keys = re.search(r'\ndocument\.addEventListener\("keydown", \(e\) => \{\n  const mod.*?\n\}\);\n', ui_js, re.S)
    back = re.search(r'\nwindow\.addEventListener\("focus", \(\) => \{\n  if \(!chatCovered.*?\n\}\);\n', ui_js, re.S)
    assert covered and keys and back
    script = """
const LAYERS = ["#palette", "#overlay", "#menu", "#findLayer", "#setLayer"];
const nodes = Object.fromEntries(LAYERS.map((id) => [id, { hidden: true }]));
let wizard = null, did = [], onKey, onFocus;
const $ = (id) => id === "#wizard:not([hidden])" ? wizard : nodes[id];
const card = { _acts: { querySelectorAll: () => [{ click: () => did.push("allowed") }] } };
const input = { value: "", focus: () => did.push("chat box") };
const body = { tagName: "BODY" };
const document = { activeElement: body, addEventListener: (_n, f) => { onKey = f; }, querySelector: () => null };
const window = { addEventListener: (_n, f) => { onFocus = f; } };
const S = {}, winZoom = () => null, pendingPerm = () => card, newChat = () => did.push("new chat");
const [toggleWide, setZoom, openPalette, closePalette, togglePanel, toggleVerbose, showSettings, closeFind, closeMenu, closeDialog, stop, toggleSide] =
  Array(12).fill(() => {});
""" + covered.group(0) + keys.group(0) + back.group(0) + """
const run = () => {
  did = [];
  for (const [key, mod] of [["a", false], ["1", false], ["O", true]])
    onKey({ key, code: "", ctrlKey: mod, shiftKey: mod, metaKey: false, altKey: false, preventDefault() {} });
  onFocus();
  return did.join(", ");
};
const open = "chat box, allowed, new chat, chat box";
if (run() !== open) throw new Error("nothing open: " + run());
for (const id of LAYERS) {
  nodes[id].hidden = false;
  if (run()) throw new Error(id + " open: " + run());
  nodes[id].hidden = true;
}
wizard = {};
if (run()) throw new Error("setup open: " + run());
console.log("OK");
"""
    p = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0 and p.stdout.strip() == "OK", p.stderr or p.stdout


def test_the_phones_picture_viewer_has_white_buttons_in_both_themes():
    """#1617: the page's own button color (body.dm .dmc-ib) used to win, black on the viewer's black in the light theme."""
    css = (STATIC / "dm-create.css").read_text(encoding="utf-8")
    page, viewer = css.index("body.dm .dmc-ib {"), css.index("body.dm .dmc-viewer .dmc-ib {")
    assert page < viewer and "color: #fff" in css[viewer:css.index("}", viewer)]


@pytest.mark.skipif(shutil.which("node") is None, reason="node yok")
def test_zoom_is_the_windows_own_and_a_browser_keeps_its_own():
    """#1609: the keys changed a number and nothing on the screen."""
    ui_js = (STATIC / "ui.js").read_text(encoding="utf-8")
    zoom = re.search(r"\nconst ZOOM_MIN = .*?\n\}, \{ passive: false \}\);\n", ui_js, re.S)
    keys = re.search(r'\n(document\.addEventListener\("keydown", \(e\) => \{\n  const mod.*?)\n  if \(mod && !e\.shiftKey', ui_js, re.S)
    assert zoom and keys
    script = """
const on = {}, asked = [], said = [];
const window = { addEventListener: (n, f) => { on[n] = f; } };
const document = { addEventListener: (_n, f) => { on.keydown = f; } };
const toast = (t) => said.push(t), closeMenu = () => {}, toggleWide = () => {};
const _ = (t, v) => v ? t.replace("{pct}", v.pct) : t;
let ready;
const winApi = () => window.pywebview ? window.pywebview.api : null, whenWinApi = (fn) => { ready = fn; };
""" + zoom.group(0) + keys.group(1) + """
});
let kept = 0;
const press = (key) => on.keydown({ key, code: "", ctrlKey: true, shiftKey: false, metaKey: false, altKey: false, preventDefault() { kept += 1; } });
const wait = () => new Promise((r) => setTimeout(r, 0));
(async () => {
  press("+");  // a browser: its own zoom, not touched
  on.wheel({ ctrlKey: true, deltaY: -1, timeStamp: 1000, preventDefault() { kept += 1; } });
  if (kept || said.length) throw new Error("a browser's own zoom was taken over");
  window.pywebview = { api: { zoom: (z) => { asked.push(z); setTimeout(() => zoomIs(z || 1.2, Boolean(z)), 0); return new Promise(() => {}); } } };
  ready(); await wait();  // the choice from the last launch
  press("+"); await wait(); press("-"); await wait(); press("-"); await wait();
  on.wheel({ ctrlKey: true, deltaY: -1, timeStamp: 2000, preventDefault() { kept += 1; } }); await wait();
  press("0"); await wait();
  if (asked.join() !== "0,1.3,1.2,1.1,1.2,1" || kept !== 5) throw new Error(asked.join() + " " + kept);
  if (said[0] !== "Zoom 130% · Ctrl+0 to reset" || said[4] !== "Zoom 100%") throw new Error(said.join("|"));
  window.pywebview.api.zoom = () => { zoomIs(0, true); };
  press("+"); await wait();
  if (said[5] !== "this window can't zoom" || zoom !== 1) throw new Error("claimed a zoom that did not happen");
  console.log("OK");
})().catch((e) => { console.error(e); process.exit(1); });
"""
    p = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0 and p.stdout.strip() == "OK", p.stderr or p.stdout
