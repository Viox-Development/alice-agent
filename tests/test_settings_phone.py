"""#1095: the phone's More screen and its pages, written from scratch in dm-more.js. Plain like the desktop
Settings window: no icon tiles or stat boxes, sections under a rule, switches that say their state and go back
when the change fails, and every page uses the new pieces."""

import json
import re
import shutil
import subprocess

import pytest

from alice.app.server import STATIC, STATIC_FILES

M = (STATIC / "m.js").read_text(encoding="utf-8")
DM = (STATIC / "dm.js").read_text(encoding="utf-8")
DMCSS = (STATIC / "dm.css").read_text(encoding="utf-8")
JS = (STATIC / "dm-more.js").read_text(encoding="utf-8")
CSS = (STATIC / "dm-more.css").read_text(encoding="utf-8")
HTML = (STATIC / "m.html").read_text(encoding="utf-8")
ATELIER = (STATIC / "atelier.css").read_text(encoding="utf-8")


def body(src: str, name: str) -> str:
    i = re.search(rf"(?:async )?function {name}\(", src).start()
    j = re.compile(r"\n(?:async )?function \w+\(").search(src, i + 10)
    return src[i : j.start() if j else len(src)]


def test_the_old_more_code_is_gone():
    for name in (
        "renderMore",
        "drawMoreTop",
        "toggleRow",
        "navRow",
        "openAutomations",
        "openNotes",
        "openHealth",
        "themeSheet",
        "appRow",
    ):
        assert not re.search(rf"function {name}\(", M), name
    assert "dmShapeMore" not in DM and "DM_MORE_TINT" not in DM and "_dmRenderMore" not in DM
    assert "#v-more" not in DMCSS and "dm-more-g" not in DMCSS
    for old in (".pl ", ".tg ", ".me ", ".today ", ".rule ", ".notep ", ".chk "):
        assert "body.dm " + old not in DMCSS, old


def test_the_new_files_are_loaded_and_served():
    assert HTML.index("/static/dm.js") < HTML.index("/static/dm-more.js")
    assert "/static/dm-more.css" in HTML
    assert "dm-more.js" in STATIC_FILES and "dm-more.css" in STATIC_FILES
    # m.js's tab table is built before dm-more.js loads, so it must not hold the function itself
    assert "more: () => renderMore()" in M and "RENDER.more = () => renderMore();" in JS


def test_no_tiles_no_stat_boxes():
    top = body(JS, "drawMoreTop")
    assert "at-ic" not in JS and "data-tint" not in JS and "dataset.tint" not in JS
    assert '"today"' not in top and '"me"' not in top
    assert "mx-lead" in top and "mxToday()" in top


def test_every_class_the_script_uses_has_a_rule():
    used = set(re.findall(r'["\s](mx-[a-z-]+)', JS))
    missing = [c for c in used if f".{c}" not in CSS]
    assert used and not missing, missing


def test_the_css_uses_only_atelier_tokens():
    rules = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", rules)
    assert not re.search(r"\b(?:rgba?|hsla?)\(", rules)
    for v in set(re.findall(r"var\((--at-[a-z0-9-]+)", CSS)):
        assert f"{v}:" in ATELIER, v
    assert "prefers-reduced-motion: reduce" in CSS


def test_the_model_row_is_translated():
    assert 'mxGo(phone, _("Model")' in JS


def test_every_string_has_turkish():
    tr = json.loads((STATIC.parent.parent / "locales" / "tr.json").read_text(encoding="utf-8"))
    keys = set(re.findall(r'_\("((?:[^"\\]|\\.)*)"', JS))
    assert not [k for k in keys if k not in tr]


def test_the_pages_use_the_new_pieces():
    for name in ("openAutomations", "openNotes", "openHealth"):
        b = body(JS, name)
        assert "mxPage(entry)" in b and "mxSec(" in b, name
        assert '"rule"' not in b and '"notep"' not in b and '"chk ' not in b and '"tg' not in b, name
    # a task can be deleted too, not only a rule
    assert '"task_rm"' in body(JS, "openAutomations")


node = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")


def run(script: str) -> str:
    return subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, timeout=30).stdout.strip()


FAKE = r"""
class E { constructor(t){ this.tagName=t; this.attrs={}; this.children=[]; this.listeners={}; this.disabled=false; this.className=""; }
  setAttribute(k,v){ this.attrs[k]=String(v); } getAttribute(k){ return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(k,f){ this.listeners[k]=f; } appendChild(c){ this.children.push(c); return c; } append(...c){ this.children.push(...c); } }
global.document = { createElement: (t) => new E(t) };
global.el = (t, c, x) => { const e = new E(t); if (c) e.className = c; if (x != null) e.textContent = x; return e; };
global.svg = () => new E("svg"); global.haptic = () => {}; global.toast = () => {};
"""


@node
def test_a_switch_says_its_new_state_and_goes_back_when_the_change_fails():
    out = run(
        FAKE
        + body(JS, "mxSwitch")
        + r"""
(async () => {
  const seen = [];
  const ok = mxSwitch(false, "Quiet", async (v) => { seen.push(v); });
  await ok.listeners.click();
  const bad = mxSwitch(true, "Voice", async () => false);
  await bad.listeners.click();
  const boom = mxSwitch(false, "Boom", async () => { throw new Error("x"); });
  await boom.listeners.click();
  console.log(JSON.stringify([ok.attrs.role, ok.attrs["aria-label"], ok.attrs["aria-checked"], seen, bad.attrs["aria-checked"],
    boom.attrs["aria-checked"], boom.disabled]));
})();
"""
    )
    assert json.loads(out) == ["switch", "Quiet", "true", [True], "true", "false", False]


@node
def test_today_is_one_sentence():
    out = run(
        FAKE
        + body(JS, "mxToday")
        + r"""
global._ = (s, a) => s.replace(/\{(\w+)\}/g, (m, k) => (a && k in a ? a[k] : m));
global.S = { remote: { today: { warnings: 2 } }, status: { today_requests: 1 }, projects: [{ active: true }, { active: true }, {}] };
const a = mxToday();
S.remote = {}; S.status = {}; S.projects = [];
console.log(JSON.stringify([a, mxToday()]));
"""
    )
    assert json.loads(out) == ["1 request today, 2 projects running, 2 warnings.", "no warnings."]
