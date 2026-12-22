"""ALICE Atelier's design language (alice/app/static/atelier.css, docs/DESIGN.md): one set of tokens and components
that the desktop and the phone both load, and that every screen draws from."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from alice.app.server import STATIC, STATIC_FILES

CSS = (STATIC / "atelier.css").read_text(encoding="utf-8")
JS = (STATIC / "atelier.js").read_text(encoding="utf-8")
DOC = (Path(__file__).resolve().parents[1] / "docs" / "DESIGN.md").read_text(encoding="utf-8")
AGENTS = (Path(__file__).resolve().parents[1] / "AGENTS.md").read_text(encoding="utf-8")
TINTS = ("blue", "orange", "aqua", "yellow", "violet", "pink", "green", "red", "gray")


def _defined_tokens() -> set[str]:
    return set(re.findall(r"(--at-[a-z0-9-]+)\s*:", CSS))


def _components() -> set[str]:
    """The component classes atelier.css defines (modifiers are is-* classes and don't count)."""
    return set(re.findall(r"\.(at-[a-z0-9-]+)", CSS))


def test_both_pages_load_the_design_language_after_the_base_styles():
    assert STATIC_FILES.get("atelier.css") == "text/css"
    for page in ("index.html", "m.html"):
        html = (STATIC / page).read_text(encoding="utf-8")
        assert html.count('href="/static/atelier.css"') == 1, page
        # before the screens' own stylesheets, which build on it
        for own in re.findall(r'href="/static/((?:lumiere|kasa|dm|dm-create|side|settings)\.css)"', html):
            assert html.index('href="/static/atelier.css"') < html.index(f'href="/static/{own}"'), (page, own)


def test_every_token_a_screen_uses_is_defined():
    defined = _defined_tokens()
    for f in sorted(STATIC.glob("*.css")) + sorted(STATIC.glob("*.js")):
        if f.name.endswith(".min.js"):
            continue
        used = set(re.findall(r"var\((--at-[a-z0-9-]+)", f.read_text(encoding="utf-8")))
        assert not used - defined, (f.name, sorted(used - defined))


def test_dark_mode_redefines_the_colours_that_change():
    dark = re.search(r':root\[data-mode="dark"\] \{(.*?)\n\}', CSS, re.S)
    assert dark
    for token in ("--at-ghost", "--at-ghost-sel", "--at-primary", "--at-on-primary", "--at-red", "--at-green"):
        assert token + ":" in dark.group(1), token


def test_the_tint_palette_lives_only_in_atelier():
    hexes = {name: re.search(rf"--at-tint-{name}:\s*(#[0-9a-f]{{6}})", CSS).group(1) for name in TINTS}  # type: ignore[union-attr]
    for name in TINTS:
        assert re.search(rf"\[data-tint={name}\] \{{ --k: var\(--at-tint-{name}\); \}}", CSS), name
    for f in STATIC.glob("*.css"):
        if f.name == "atelier.css":
            continue
        text = f.read_text(encoding="utf-8").lower()
        for name, value in hexes.items():
            assert value not in text, f"{f.name} repeats the {name} tint ({value}); use var(--at-tint-{name})"


def test_every_component_and_token_group_is_described():
    for cls in sorted(_components()):
        assert f".{cls}" in DOC or f"`{cls}`" in DOC, f".{cls} is not described in docs/DESIGN.md"
    for token in ("--at-text", "--at-ghost", "--at-primary", "--at-r-lg", "--at-fs-row", "--at-ease"):
        assert token in DOC, token
    assert "docs/DESIGN.md" in AGENTS and "atelier.css" in AGENTS


def test_motion_stops_for_people_who_ask_for_less():
    reduced = CSS[CSS.index("@media (prefers-reduced-motion: reduce)"):]
    for cls in (".at-in", ".at-pop", ".at-skel", ".at-switch", ".at-enter", ".at-stagger > *", ".at-scrim", ".at-sheet",
                ".at-dialog", ".at-menu", ".is-leaving", ".at-reveal"):
        assert cls in reduced, cls
    assert "atQuiet()" in JS and "prefers-reduced-motion: reduce" in JS


def test_motion_has_one_set_of_lengths_and_curves():
    defined = _defined_tokens()
    for token in ("--at-ease", "--at-spring", "--at-ease-in", "--at-fast", "--at-base", "--at-slow", "--at-out",
                  "--at-step"):
        assert token in defined, token
        assert token in DOC, token
    # leaving is quicker than arriving
    secs = {t: float(re.search(rf"{t}:\s*([.\d]+)s;", CSS).group(1)) for t in ("--at-out", "--at-base", "--at-slow")}  # type: ignore[union-attr]
    assert secs["--at-out"] < secs["--at-base"] < secs["--at-slow"]


def test_motion_moves_only_transform_and_opacity():
    """An entrance that animated height, margins or top/left would lay the page out again on every frame."""
    for name, body in re.findall(r"@keyframes (at-[a-z-]+) \{(.*?)\}\s*\}", CSS, re.S):
        props = set(re.findall(r"([a-z-]+)\s*:", body))
        assert props <= {"opacity", "transform", "background-position"}, (name, props)


def test_each_screen_can_choose_its_own_movement():
    for cls in (".at-enter.is-fade", ".at-enter.is-slide", ".at-enter.is-grow", ".at-stagger.is-grow"):
        assert cls in CSS, cls
    for word in ("is-slide", "is-grow", "is-fade", "Each screen its own movement"):
        assert word in DOC, word


def test_both_pages_load_the_motion_script_before_the_screens():
    assert STATIC_FILES.get("atelier.js") == "text/javascript"
    for page in ("index.html", "m.html"):
        html = (STATIC / page).read_text(encoding="utf-8")
        assert html.count('src="/static/atelier.js"') == 1, page
        first_screen = min(html.index(f'src="/static/{s}"') for s in ("ui.js", "m.js", "lumiere.js", "dm.js") if f'src="/static/{s}"' in html)
        assert html.index('src="/static/atelier.js"') < first_screen, page


_FAKE_DOM = r"""
const classes = () => { const s = new Set(); return { add: (c) => s.add(c), remove: (c) => s.delete(c),
  contains: (c) => s.has(c), toggle: (c, on) => (on ? s.add(c) : s.delete(c)), list: s }; };
const node = () => ({ classList: classes(), isConnected: true, hidden: false, offsetWidth: 0, listeners: {},
  addEventListener(t, f) { this.listeners[t] = f; }, removeEventListener(t) { delete this.listeners[t]; } });
global.window = { matchMedia: () => ({ matches: process.argv[3] === "reduced" }) };
global.setTimeout = (f) => { timers.push(f); return timers.length; };
global.clearTimeout = () => {};
const timers = [];
eval(require("fs").readFileSync(process.argv[2], "utf8") + ";global.atEnter=atEnter;global.atLeave=atLeave;global.atStay=atStay;");
const out = {};
const a = node();
out.first = atEnter(a, "tab:1");
out.firstOn = a.classList.contains("at-enter");
out.redraw = atEnter(a, "tab:1");
out.reopen = atEnter(a, "tab:2");
atEnter(a, "tab:3", "slide");
out.slide = a.classList.contains("is-slide") && !a.classList.contains("is-fade");
atEnter(a, "tab:4", "fade");
out.fade = a.classList.contains("is-fade") && !a.classList.contains("is-slide");
const b = node();
let done = 0;
atLeave(b, () => { done += 1; });
out.leaving = b.classList.contains("is-leaving");
out.doneEarly = done;
if (b.listeners.animationend) b.listeners.animationend({ target: b });
out.done = done;
out.leftOff = !b.classList.contains("is-leaving");
const c = node();
atLeave(c, () => { done += 10; });
atStay(c);
out.stayed = !c.classList.contains("is-leaving") && done === 1;
timers.forEach((f) => f());
out.afterTimers = done;
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node yok")
def test_an_entrance_plays_once_per_opening_and_a_way_out_ends_in_done(tmp_path):
    js = tmp_path / "fake.js"
    js.write_text(_FAKE_DOM, encoding="utf-8")
    p = subprocess.run(["node", str(js), str(STATIC / "atelier.js"), "full"], capture_output=True, text=True,
                       encoding="utf-8")
    assert p.returncode == 0, p.stderr[-800:]
    out = json.loads(p.stdout)
    assert out["first"] and out["firstOn"]
    assert out["redraw"] is False  # the same opening redrawn doesn't jump again
    assert out["reopen"] is True
    assert out["slide"] and out["fade"]  # how a page moves is the screen's choice, one modifier at a time
    assert out["leaving"] and out["doneEarly"] == 0 and out["done"] == 1 and out["leftOff"]
    assert out["stayed"]  # called off: done never runs
    assert out["afterTimers"] == 1


@pytest.mark.skipif(shutil.which("node") is None, reason="node yok")
def test_with_less_motion_nothing_plays_and_done_runs_at_once(tmp_path):
    js = tmp_path / "fake.js"
    js.write_text(_FAKE_DOM, encoding="utf-8")
    p = subprocess.run(["node", str(js), str(STATIC / "atelier.js"), "reduced"], capture_output=True, text=True,
                       encoding="utf-8")
    assert p.returncode == 0, p.stderr[-800:]
    out = json.loads(p.stdout)
    assert out["first"] is False and not out["firstOn"]
    assert out["leaving"] is False and out["doneEarly"] == 1


def test_prism_colours_each_kind_through_the_shared_tints():
    prism = (STATIC / "prism.js").read_text(encoding="utf-8")
    for kind, tint in (("doc", "blue"), ("site", "orange"), ("sheet", "aqua"), ("deck", "yellow"), ("data", "violet"),
                       ("design", "pink")):
        assert re.search(rf'^  {kind}: \{{ label:.* tint: "{tint}", icon: ', prism, re.M), kind
    assert "fill: var(--k); stroke: none;" in (STATIC / "prism.css").read_text(encoding="utf-8")


# The first interface was drawn after another app's page and carried its markup and names. The pages are ALICE's own now.
OLD_NAMES = re.compile(r"data-cds|\bcds-|--cds|cds[A-Z]\w*\(|df-link|data-reply-sheet|data-testid=.messages-|messages-phone-|\bduet\b", re.I)


def test_no_page_script_or_style_carries_the_old_names_back():
    root = STATIC.parents[2]
    files = [f for f in STATIC.rglob("*") if f.suffix in {".html", ".js", ".css", ".json"} and ".min." not in f.name]
    files += [*(root / "alice").rglob("*.py"), *(root / "scripts").glob("*.*"), *(root / "docs").rglob("*.md")]
    files += [f for f in (root / "android").rglob("*") if f.suffix in {".java", ".xml", ".html"}]
    assert len(files) > 100
    found = [f"{f.relative_to(root)}: {m.group(0)}" for f in files if "node_modules" not in f.parts
             for m in OLD_NAMES.finditer(f.read_text(encoding="utf-8", errors="replace"))]
    assert not found, found[:10]


_FAKE_PARTS = r"""
const classes = () => { const s = new Set(); return { add: (c) => s.add(c), remove: (c) => s.delete(c),
  contains: (c) => s.has(c), toggle: (c, on) => (on ? s.add(c) : s.delete(c)) }; };
const part = () => { const p = { classList: classes(), style: {} }; p.classList.add("at-in"); return p; };
let parts = [];
const host = { querySelectorAll: () => parts };
let clock = 0;
global.performance = { now: () => clock };
global.window = { matchMedia: () => ({ matches: false }) };
eval(require("fs").readFileSync(process.argv[2], "utf8") + ";global.atParts=atParts;global.atPartsForget=atPartsForget;");
const out = {};
parts = [part(), part()];
out.first = atParts(host, "w:1");
out.firstRises = parts.every((p) => p.classList.contains("at-in") && !p.style.animationDelay);
clock = 120; parts = [part(), part()];
out.early = atParts(host, "w:1");
out.earlyGoesOn = parts.every((p) => p.classList.contains("at-in")) && parts[0].style.animationDelay.includes("- 120ms");
clock = 2000; parts = [part()];
out.late = atParts(host, "w:1");
out.lateStill = !parts[0].classList.contains("at-in");
clock = 2100; parts = [part()];
out.other = atParts(host, "w:2");
out.otherRises = parts[0].classList.contains("at-in");
atPartsForget(host);
clock = 2200; parts = [part()];
out.reopened = atParts(host, "w:2") && parts[0].classList.contains("at-in");
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node yok")
def test_a_page_redrawn_keeps_its_parts_still_and_a_redraw_mid_rise_goes_on(tmp_path):
    js = tmp_path / "parts.js"
    js.write_text(_FAKE_PARTS, encoding="utf-8")
    p = subprocess.run(["node", str(js), str(STATIC / "atelier.js")], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stderr[-800:]
    out = json.loads(p.stdout)
    assert out["first"] is True and out["firstRises"]
    assert out["early"] is False and out["earlyGoesOn"]  # data came while the parts rose: the rise goes on, no jump
    assert out["late"] is False and out["lateStill"]  # a later redraw doesn't rise again
    assert out["other"] is True and out["otherRises"]  # another task or chat rises
    assert out["reopened"]  # closed and opened again: it rises again
