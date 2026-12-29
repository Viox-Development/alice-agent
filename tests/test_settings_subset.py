"""Settings lists with a switch per entry (KAIROS's sources, the picture makers) save the whole list. A second switch
pressed while the first save was still on its way built its list without the first one, and undid it."""

import shutil

import pytest

from tests.test_settings_names import FAKE_DOM, _part, STATIC, json, subprocess

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def _run(body: str):
    js = (STATIC / "settings.js").read_text(encoding="utf-8")
    code = (
        FAKE_DOM
        + _part(js, "function sxSwitch(on, onChange, label) {", "\n  return sw;\n}")
        + _part(js, "function sxSubset(", "\n}\n")
        + """
const saved = [], answers = [], switches = [];
function sxSet(section, key, value) { saved.push(value); return new Promise((done) => answers.push(done)); }
function sxLine(title, help, sw) { switches.push(sw); return sw; }
const tick = () => new Promise((r) => setTimeout(r, 0));
sxSubset({ "k.s": [] }, "k", "s", "Where", [["a", "A"], ["b", "B"]], new El("div"));
const press = (i) => switches[i].listeners.click();
const on = () => switches.map((s) => s.attrs["aria-checked"]);
(async () => {
"""
        + body
        + "\nconsole.log(JSON.stringify({ saved, on: on() }));\n})();"
    )
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_two_switches_pressed_quickly_are_both_saved():
    got = _run("press(0); press(1); await tick(); answers[0](true); await tick(); answers[1](true); await tick();")
    assert got == {"saved": [["a"], ["a", "b"]], "on": ["true", "true"]}


def test_a_refused_change_is_not_carried_into_the_next_one():
    got = _run("press(0); press(1); await tick(); answers[0](false); await tick(); answers[1](true); await tick();")
    assert got == {"saved": [["a"], ["b"]], "on": ["false", "true"]}
