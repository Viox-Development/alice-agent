"""#548: the settings page's on/off switches had no accessible name, so a screen reader read each one as just "switch".
An accessibility check (axe) of the desktop app's chat, settings, setup, sections and menus found no other unnamed
button or field. A settings row now names its switch or field with the row's own title."""

import json
import shutil
import subprocess

import pytest

from alice.app.server import STATIC

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def _part(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i:src.index(end, i) + len(end)]


# Just enough DOM for setRow and dSwitch: elements keep their attributes, children and listeners.
FAKE_DOM = """
class El {
  constructor(role) { this.attrs = role ? { role } : {}; this.children = []; this.listeners = {}; this.textContent = ""; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k in this.attrs; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, f) { this.listeners[t] = f; }
  appendChild(c) { this.children.push(c); return c; }
  remove() { this.removed = true; }
  querySelectorAll() { return []; }
  matches(sel) {
    const tag = this.tag || "span";
    return sel.split(",").map((s) => s.trim()).some((s) =>
      s === tag || (s.startsWith("[role=") && s.slice(7, -2) === this.attrs.role));
  }
}
class Row extends El {
  constructor() { super(); this.title = new El(); this.desc = new El(); this.ctl = new El(); }
  querySelector(sel) {
    return sel === ".settings-row-title" ? this.title : sel === "[data-settings-desc]" ? this.desc : this.ctl;
  }
}
function dClone(id) { return id === "tplSetRow" ? new Row() : new El(id === "tplSetSw" ? "switch" : ""); }
function field(tag, attrs) { const e = new El(); e.tag = tag; Object.assign(e.attrs, attrs || {}); return e; }
"""


def _run(body: str):
    js = (STATIC / "duet.js").read_text(encoding="utf-8")
    code = (FAKE_DOM + _part(js, "function dSwitch(on, onPick) {", "\n  return sw;\n}")
            + _part(js, "function setRow(title, sub, control) {", "\n  return r;\n}") + body)
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_a_settings_switch_is_named_by_its_row():
    got = _run('const sw = dSwitch(true, () => {}); setRow("Auto-update", "Updates by itself", sw);'
               'console.log(JSON.stringify(sw.attrs));')
    assert got["role"] == "switch" and got["aria-label"] == "Auto-update"


def test_a_field_in_a_row_is_named_and_an_own_name_is_kept():
    got = _run('const a = field("input"), b = field("select", { "aria-label": "Model" }),'
               ' c = field("textarea", { "aria-labelledby": "x" }), d = field("button");'
               'setRow("Port", "", a); setRow("Brain", "", b); setRow("Notes", "", c); setRow("Run", "", d);'
               'console.log(JSON.stringify([a.attrs, b.attrs, c.attrs, d.attrs]));')
    assert got[0]["aria-label"] == "Port"
    assert got[1]["aria-label"] == "Model"  # its own name stays
    assert "aria-label" not in got[2]  # already labelled by another element
    assert "aria-label" not in got[3]  # a button is named by its own text
