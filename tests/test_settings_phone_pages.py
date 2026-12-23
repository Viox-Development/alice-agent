"""#1154 and #1158 item 41: the phone has every page of the computer's Settings window, with the same names, drawn by
the same builders (settings*.js) inside More. m-settings.js gives those builders the phone's own pieces; a line that
only means something on the computer is left out there (SX_PHONE)."""

import json
import re
import shutil
import subprocess

import pytest

from alice.app.server import STATIC, STATIC_FILES

HTML = (STATIC / "m.html").read_text(encoding="utf-8")
DESK = (STATIC / "index.html").read_text(encoding="utf-8")
MS = (STATIC / "m-settings.js").read_text(encoding="utf-8")
KIT = (STATIC / "settings.js").read_text(encoding="utf-8")
MORE = (STATIC / "dm-more.js").read_text(encoding="utf-8")
PAGES = ["settings.js", "settings-alice.js", "settings-auto.js", "settings-connect.js", "settings-system.js"]


def scripts(html: str) -> list[str]:
    return re.findall(r'<script[^>]* src="/static/([\w.-]+\.js)"', html)


def defined(files: list[str]) -> set[str]:
    out: set[str] = set()
    for f in files:
        src = (STATIC / f).read_text(encoding="utf-8")
        out |= set(re.findall(r"^(?:async\s+)?function\s+(\w+)", src, re.M))
        out |= set(re.findall(r"^(?:const|let|var)\s+(\w+)", src, re.M))
    return out


def code(src: str) -> str:
    """The source without comments and strings, so a word in a sentence isn't taken for a call."""
    src = re.sub(r"//[^\n]*|/\*.*?\*/", " ", src, flags=re.S)
    return re.sub(r'"(?:\\.|[^"\\\n])*"', '""', src)


def guarded(src: str) -> str:
    """The source with the parts that only run on the computer (if (!SX_PHONE) { ... }) taken out."""
    out, i = [], 0
    for m in re.finditer(r"if \(!SX_PHONE\) \{", src):
        if m.start() < i:
            continue
        depth, j = 0, m.end() - 1
        while True:
            depth += {"{": 1, "}": -1}.get(src[j], 0)
            if depth == 0:
                break
            j += 1
        out.append(src[i : m.start()])
        i = j + 1
    out.append(src[i:])
    return "".join(out)


def test_the_phone_loads_the_settings_pages_after_its_own_pieces():
    s = scripts(HTML)
    for f in PAGES + ["m-settings.js"]:
        assert f in s, f
        assert STATIC_FILES.get(f) == "text/javascript", f
    # m-settings.js says it is the phone before settings.js reads it; the pages come after the kit
    assert s.index("m-settings.js") < s.index("settings.js") < s.index("settings-alice.js")
    assert s.index("dm-more.js") < s.index("m-settings.js")
    for css in ("settings.css", "m-settings.css"):
        assert f'href="/static/{css}"' in HTML and STATIC_FILES.get(css) == "text/css"
    assert HTML.index('href="/static/settings.css"') < HTML.index('href="/static/m-settings.css"')
    assert "m-settings.js" not in scripts(DESK)


def test_the_kit_hands_over_to_the_phone():
    assert "const SX_PHONE = !!window.ALICE_PHONE;" in KIT
    assert MS.index("window.ALICE_PHONE = true;") < MS.index("function ")
    show = KIT[KIT.index("async function showSettings(") :]
    assert show.index("if (SX_PHONE) return sxPhoneOpen(tab);") < show.index('$("#setLayer")')
    redraw = KIT[KIT.index("async function sxRedraw(") :]
    assert redraw.index("if (SX_PHONE) return sxPhoneRedraw();") < redraw.index('$("#setLayer")')
    assert "if (SX_PHONE) return;  // the phone has no window" in KIT


def test_every_name_the_pages_use_is_there_on_the_phone():
    """What the computer's app.js and ui.js give the pages, the phone's own files or m-settings.js give them too, unless
    the line that uses it is left out on the phone."""
    desk_only = defined([f for f in scripts(DESK) if f not in PAGES]) - defined(scripts(HTML))
    missing = {}
    for f in PAGES:
        src = guarded(code((STATIC / f).read_text(encoding="utf-8")))
        if f == "settings.js":  # the window's own code never runs on the phone
            src = src[: src.index("function sxNav(")]
        locals_ = set(re.findall(r"(?:const|let|var)\s+(?:\[)?(\w+)", src)) | set(re.findall(r"\((\w+)\)\s*=>", src))
        for params in re.findall(r"function\s*\w*\(([^)]*)\)", src):
            locals_ |= set(re.findall(r"\w+", params))
        used = set(re.findall(r"(?<![.\w$])([A-Za-z_]\w*)\b", src))
        gone = sorted(n for n in used & desk_only if n not in locals_)
        if gone:
            missing[f] = gone
    assert not missing, missing


def test_the_lines_of_the_computer_window_stay_on_the_computer():
    alice = (STATIC / "settings-alice.js").read_text(encoding="utf-8")
    general = alice[alice.index("SX_DRAW.general") : alice.index("function updateHelp")]
    kept = guarded(general)
    for gone in ("PREFS", "askCwd", "toggleVerbose", "openPanel", '_("Text size")', '_("Working folder")'):
        assert gone in general and gone not in kept, gone
    assert '_("Language / Dil")' in kept and "checkUpdate()" in kept
    system = (STATIC / "settings-system.js").read_text(encoding="utf-8")
    for gone in ("openFeatures", "openWizard", '"shortcut"'):
        assert gone in system and gone not in guarded(system), gone
    # on the phone the bridge is the line it talks through: no switch that would cut it
    connect = (STATIC / "settings-connect.js").read_text(encoding="utf-8")
    acct = connect[connect.index("SX_DRAW.account") :]
    assert acct.index("if (SX_PHONE)") < acct.index("else await sxPhoneBridge(phone);")


def test_more_opens_settings_with_the_same_groups_and_names():
    assert 'mxGo(alice, _("Settings"), "", openSettings);' in MORE
    opener = MS[MS.index("function openSettings(") : MS.index("function sxPhoneOpen(")]
    assert "for (const [group, pages] of SX_PAGES)" in opener and "mxGo(sec, label" in opener
    page = MS[MS.index("function sxPhoneOpen(") :]
    assert "SX_DRAW[tab]()" in page and "entry.refresh = draw" in page
    css = (STATIC / "m-settings.css").read_text(encoding="utf-8")
    assert ".mx-sx .sx-head > .sx-title { display: none; }" in css


def test_the_provider_names_are_in_the_kit_both_screens_load():
    ui = (STATIC / "ui.js").read_text(encoding="utf-8")
    assert "const PROV_LABEL" in KIT and "function provLabel(" in KIT
    assert "const PROV_LABEL" not in ui and "function provLabel(" not in ui
    assert scripts(DESK).index("ui.js") < scripts(DESK).index("settings.js")


RUN = r"""
const vm = require("vm"), fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const calls = [];
const node = () => ({ children: [], classList: { add() {} }, appendChild(c) { this.children.push(c); return c; },
  replaceChildren(...c) { this.children = c; }, addEventListener() {}, scrollTop: 0 });
const ctx = {
  window: {}, ALICE_LOCALE: "tr-TR", console, ALICE_WEB: false,
  _: (s, a) => s.replace(/\{(\w+)\}/g, (m, k) => (a && k in a ? a[k] : m)),
  S: { sid: "s1", status: { thinking_kind: "levels", thinking: "high", thinking_levels: ["low", "high", "default"] } },
  THINK: { low: ["Low", "Quick"], high: ["High", "Hard"], default: ["Auto", "Own"] },
  THINK_BINARY: { off: ["Off", "No"], high: ["On", "Yes"] },
  STACK: { more: [] },
  SX_PAGES: [["ALICE", [["general", "General"], ["models", "Models"]]]],
  SETTINGS_TABS: [["general", "General"], ["models", "Models"]],
  SX_DRAW: {},
  el: () => node(), svg: () => node(), haptic() {}, mxPage() {}, mxSec: () => node(),
  mxGo: (sec, label) => calls.push(["go", label]),
  sxText: () => node(), sxPage: () => node(), sxNote: () => node(),
  openNotes: () => calls.push(["notes"]),
  confirmSheet: async () => null,
  api: async (path, body) => { calls.push(["api", path, body]); return { ok: true }; },
  applyStatus() {}, toast: (t) => calls.push(["toast", t]), shortModel: (r) => r,
  thinkOpts: () => [["low", "Low", "Quick"], ["high", "High", "Hard"]],
  push: (tab, title, build, back) => { const e = { pg: node(), body: node() }; ctx.STACK[tab].push(e); build(e.body, e); return e; },
};
vm.createContext(ctx);
vm.runInContext(src, ctx);
const out = {};
(async () => {
  out.phone = ctx.window.ALICE_PHONE;
  out.decimal = vm.runInContext('decimal("1.5")', ctx);
  out.think = vm.runInContext("thinkOptions()", ctx);
  out.label = vm.runInContext("thinkLabel()", ctx);
  out.confirm = await vm.runInContext('confirmDialog("t", "x", "ok")', ctx);
  await vm.runInContext('setMode("ask")', ctx);
  await vm.runInContext('setThinking("low")', ctx);
  vm.runInContext("openSettings()", ctx);
  vm.runInContext('sxPhoneOpen("notes")', ctx);
  let drawn = 0;
  ctx.SX_DRAW.general = async () => { drawn++; return { page: drawn }; };
  vm.runInContext('sxPhoneOpen("nonsense")', ctx);
  await new Promise((r) => setTimeout(r, 10));
  const top = ctx.STACK.more[ctx.STACK.more.length - 1];
  out.tab = top.sxTab;
  out.first = top.body.children[0];
  top.body.scrollTop = 300;
  await vm.runInContext("sxPhoneRedraw()", ctx);
  out.second = top.body.children[0];
  out.scroll = top.body.scrollTop;
  ctx.STACK.more.push({ refresh: () => calls.push(["not a settings page"]) });
  vm.runInContext("sxPhoneRedraw()", ctx);
  out.calls = calls;
  console.log(JSON.stringify(out));
})();
"""


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_phone_pieces_work(tmp_path):
    script = tmp_path / "run.js"
    script.write_text(RUN, encoding="utf-8")
    r = subprocess.run(["node", str(script), str(STATIC / "m-settings.js")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["phone"] is True
    assert out["decimal"] == "1,5"  # the phone's locale, as the computer's decimal() gives it
    assert out["think"] == [["low", ["Low", "Quick"]], ["high", ["High", "Hard"]]]
    assert out["label"] == ["High", "Hard"]
    assert out["confirm"] is False  # a sheet closed without an answer is a no
    sent = [c for c in out["calls"] if c[0] == "api"]
    assert ["api", "/api/mode", {"mode": "ask", "sid": "s1"}] in sent
    assert ["api", "/api/thinking", {"level": "low", "sid": "s1"}] in sent
    assert ["go", "General"] in out["calls"] and ["go", "Models"] in out["calls"]
    assert ["notes"] in out["calls"]  # notes live on More → Notes on the phone
    # an unknown page opens General; a redraw draws the page again and keeps the place
    assert out["tab"] == "general" and out["first"] == {"page": 1} and out["second"] == {"page": 2}
    assert out["scroll"] == 300
    assert ["not a settings page"] not in out["calls"]


TOAST_RUN = r"""
const fs = require("fs"), vm = require("vm");
const src = fs.readFileSync(process.argv[2], "utf8");
const start = src.indexOf("let toastTimer"), end = src.indexOf("function rel(");
const t = { hidden: true, kids: [], set textContent(v) { this.kids = [v]; }, append(...k) { this.kids.push(...k); } };
const made = [];
const ctx = {
  $: () => t, setTimeout: () => 1, clearTimeout() {},
  document: { createElement: () => { const b = { on: {}, addEventListener(n, f) { this.on[n] = f; } }; made.push(b); return b; } },
};
vm.createContext(ctx);
vm.runInContext(src.slice(start, end) + "\nthis.toast = toast;", ctx);
ctx.toast("plain");
const plain = t.kids.length === 1 && !t.hidden && made.length === 0;
let ran = 0;
ctx.toast("Deleted", { label: "Undo", run: () => { ran++; } });
const b = made[0];
b.on.click();
console.log(JSON.stringify({ plain, label: b.textContent, kind: b.className, ran, hidden: t.hidden }));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_phone_toast_offers_undo_like_the_computer(tmp_path):
    """settings.js sxGone hands toast() an {label, run}: on the phone that is a button on the toast too (#1151)."""
    script = tmp_path / "toast.js"
    script.write_text(TOAST_RUN, encoding="utf-8")
    r = subprocess.run(["node", str(script), str(STATIC / "m.js")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"plain": True, "label": "Undo", "kind": "toast-act", "ran": 1, "hidden": True}
