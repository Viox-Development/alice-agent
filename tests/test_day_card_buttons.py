"""Every button on ALICE's day cards does something on screen (#1178).

On the phone, "Show me" on the "Tool of the day" card for channels called show("chat"), the tab the card already
sits on, so nothing happened; the phone card opened Settings on the phone itself, and "Not now" gave no sign at all.
Each "go" in work.TOOLS_OF_DAY must reach a real action on the desktop (lumiere.js luToolGo) and on the phone
(dm.js dmToolGo), and an answer that fails must say so and give the buttons back.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from alice import work

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
GOES = sorted({t["go"] for t in work.TOOLS_OF_DAY if "go" in t})


def _function(src: str, name: str) -> str:
    m = re.search(rf"^function {name}\(card\) {{\n.*?^}}\n", src, re.M | re.S)
    assert m, name
    return m.group(0)


_RUN = r"""
const calls = [];
const rec = (name) => (...a) => { calls.push([name, ...a.map((x) => (typeof x === "string" ? x : typeof x))]); };
const q = { value: "" }, go = { classList: { add: rec("pulse"), remove: () => {} } };
global.$ = (sel) => (sel === "#q" ? q : sel === "#go" ? go : sel === "#micBtn" ? go : sel === "#input" ? { focus: rec("focus") } : null);
for (const n of ["show", "send", "submit", "toast", "dmChannelSheet", "dmSay", "luSceneDialog", "goSection", "showSettings"]) global[n] = rec(n);
global._ = (s) => s;
global.ALICE_WEB = false;
global.setTimeout = () => 0;
eval(require("fs").readFileSync(process.argv[2], "utf8") + ";global.f=" + process.argv[3] + ";");
const out = {};
for (const card of JSON.parse(process.argv[4])) { calls.length = 0; f(card); out[card.go || "send"] = calls.slice(); }
console.log(JSON.stringify(out));
"""


def _run(tmp_path, file: str, name: str) -> dict:
    src = (STATIC / file).read_text(encoding="utf-8")
    fn = tmp_path / f"{name}.js"
    fn.write_text(_function(src, name), encoding="utf-8")
    runner = tmp_path / "run.js"
    runner.write_text(_RUN, encoding="utf-8")
    cards = [{"go": g} for g in GOES] + [{"send": "What do you remember about me?"}]
    p = subprocess.run(["node", str(runner), str(fn), name, json.dumps(cards)], capture_output=True, text=True,
                       encoding="utf-8")
    assert p.returncode == 0, p.stderr[-800:]
    return json.loads(p.stdout)


def test_every_tool_of_the_day_has_a_go_both_screens_know():
    for file, name in (("dm.js", "dmToolGo"), ("lumiere.js", "luToolGo")):
        body = _function((STATIC / file).read_text(encoding="utf-8"), name)
        for g in GOES:
            assert f'card.go === "{g}"' in body, (file, g)


@pytest.mark.skipif(shutil.which("node") is None, reason="node yok")
def test_show_me_on_the_phone_changes_something_for_every_tool(tmp_path):
    out = _run(tmp_path, "dm.js", "dmToolGo")
    for g in GOES:
        assert out[g], g
        assert ["show", "chat"] not in out[g], g  # the chat is where the card already is: a dead button
    assert out["channels"] == [["dmChannelSheet"]]
    assert out["create"] == [["show", "proj"]]
    assert out["phone"][0][0] == "toast"  # not Settings on the phone itself
    assert ["pulse", "dm-pulse"] in out["voice"] and out["voice"][-1][0] == "toast"
    assert out["send"] == [["dmSay", "What do you remember about me?"]]  # and what is typed stays in the box


@pytest.mark.skipif(shutil.which("node") is None, reason="node yok")
def test_show_me_on_the_desktop_changes_something_for_every_tool(tmp_path):
    out = _run(tmp_path, "lumiere.js", "luToolGo")
    for g in GOES:
        assert out[g], g
    assert out["channels"] == [["luSceneDialog", "object"]]
    assert out["send"] == [["submit", "What do you remember about me?"]]


def test_an_answer_shows_at_once_and_a_failed_one_gives_the_buttons_back():
    phone = _function((STATIC / "dm.js").read_text(encoding="utf-8"), "dmTool")
    assert "delete DM_CHOICE[card.id]; redraw(); toast(" in phone
    assert phone.index("redraw();") < phone.index('api("/api/feed/answer"')  # the choice line shows before the answer
    desk = (STATIC / "lumiere.js").read_text(encoding="utf-8")
    m = re.search(r"^async function luAnswerCard\(card, choice\) {\n.*?^}\n", desk, re.M | re.S)
    assert m and "delete LU_CHOICE[card.id]; redraw(); toast(" in m.group(0)


def test_not_now_says_it_was_heard():
    for file, name in (("dm.js", "dmTool"), ("lumiere.js", "luToolCard")):
        body = _function((STATIC / file).read_text(encoding="utf-8"), name)
        assert "toast(_(\"Okay. There's a new one tomorrow\"))" in body, file
