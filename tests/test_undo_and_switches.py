"""Undo of one file, the tool switches, and saving a text from the web page."""

import hashlib
import threading
from pathlib import Path

from alice import config
from alice.app import own_files
from tests.test_app import app  # noqa: F401 (fixture)


def test_undo_that_cannot_write_says_why(app, workdir):  # noqa: F811
    state, _srv, client, _prov = app
    stuck = workdir / "stuck.txt"
    stuck.mkdir()  # writing bytes over a folder is refused by every system
    state.chat.agent.checkpoints[1] = {str(stuck): b"old"}
    r = client.post("/api/changes/revert", json={"path": str(stuck)})
    assert r.status_code == 500 and not r.json()["ok"] and "stuck.txt" in r.json()["error"]


def test_undo_keeps_the_chat_it_was_pressed_in():
    js = (Path(own_files.__file__).parent / "static" / "dm-work.js").read_text(encoding="utf-8")
    body = js[js.index("async function dmwUndo"):js.index("function dmwChangesPage")]
    assert body.index("const sid = S.sid") < body.index("await confirmSheet")
    assert body.count("S.sid") == 1


def test_a_tool_switch_waits_for_the_settings_lock(app):  # noqa: F811
    state = app[0]
    name = next(iter(state.agent.tools))
    t = threading.Thread(target=state.tools_switch, args=({"name": name, "on": False},))
    with config._WRITE_LOCK:
        t.start()
        t.join(0.5)
        assert t.is_alive() and name not in state.agent.tools_off()
    t.join(10)
    assert name in state.agent.tools_off()


def test_saving_from_the_web_keeps_windows_line_ends(tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(b"one\r\ntwo\r\n")
    out = own_files.save(f, "one\nthree\n", hashlib.sha256(f.read_bytes()).hexdigest())
    assert f.read_bytes() == b"one\r\nthree\r\n"
    assert out["sha256"] == hashlib.sha256(f.read_bytes()).hexdigest()
