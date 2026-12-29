"""Settings controls put back a value the server refused; the quick bar's microphone stops when it was let go early."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="needs node")

STUBS = r"""
class El {
  constructor(tag) { this.tagName = tag; this.children = []; this.heard = {}; this.attrs = {}; this.dataset = {}; this.value = ""; this.hidden = false; }
  addEventListener(t, f) { this.heard[t] = f; }
  appendChild(c) { this.children.push(c); return c; }
  append(...c) { this.children.push(...c); }
  setAttribute(k, v) { this.attrs[k] = v; }
  removeAttribute(k) { delete this.attrs[k]; }
  focus() {}
}
const el = (tag) => new El(tag);
const sxText = (tag, cls, text) => Object.assign(el(tag), { textContent: text });
const _ = (s) => s;
const tick = () => new Promise((r) => setImmediate(r));
"""


def run(code: str, script: str) -> dict:
    r = subprocess.run([str(NODE), "-e", STUBS + code + "(async () => {" + script + "})();"], capture_output=True,
                       text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def kit() -> str:
    js = (STATIC / "settings.js").read_text(encoding="utf-8")
    start = js.index("function sxOptions(")
    options = js[start : js.index("\n}\n", start) + 3]
    start = js.index("function sxSelect(")
    return options + js[start : js.index("// One delete rule", start)]


def test_a_refused_choice_in_a_list_is_put_back():
    out = run(kit(), """
  const s = sxSelect([["a", "A"], ["b", "B"]], "a", async () => false, "x");
  s.value = "b"; s.heard.change(); await tick();
  console.log(JSON.stringify({ value: s.value }));""")
    assert out == {"value": "a"}


def test_a_refused_number_is_not_shown_as_chosen():
    out = run(kit(), """
  let ok = false;
  const wrap = sxNumber([["1", "one"], ["2", "two"]], "1", async () => ok, { min: 0, max: 99 });
  const [opts, field] = wrap.children;
  const checked = () => opts.children.map((b) => b.attrs["aria-checked"]);
  opts.children[1].heard.click(); await tick(); await tick();
  const preset = checked();
  opts.children[2].heard.click(); await tick();
  field.value = "7"; field.heard.change(); await tick();
  const own = field.attrs["aria-invalid"] || "";
  ok = true; field.heard.change(); await tick();
  console.log(JSON.stringify({ preset, own, after: field.attrs["aria-invalid"] || "" }));""")
    assert out == {"preset": ["true", "false", "false"], "own": "true", "after": ""}


def test_the_microphone_let_go_before_the_permission_does_not_record():
    js = (STATIC / "quick.js").read_text(encoding="utf-8")
    mic = js[js.index("let rec = null") : js.index('mic.addEventListener("pointerdown"')]
    out = run(mic, """
  let allow, started = 0, stopped = 0;
  const track = { stop() { stopped += 1; } };
  Object.defineProperty(globalThis, "navigator", { value: { mediaDevices: { getUserMedia: () => new Promise((r) => { allow = r; }) } } });
  globalThis.MediaRecorder = class { start() { started += 1; this.state = "recording"; } stop() { this.state = "inactive"; } };
  globalThis.mic = { classList: { add() {}, remove() {} } };
  globalThis.setStatus = () => {};
  globalThis.addErr = (e) => { throw new Error(e); };
  const first = startRec();
  stopRec();
  allow({ getTracks: () => [track] }); await first;
  const early = { started, stopped };
  const second = startRec(); allow({ getTracks: () => [track] }); await second;
  console.log(JSON.stringify({ early, started }));""")
    assert out == {"early": {"started": 0, "stopped": 1}, "started": 1}
