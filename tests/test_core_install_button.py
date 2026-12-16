"""#1158 item 16: a missing optional package has an Install button on Core, as on Voice, instead of a pip command. The
server installs only the packages Core lists, under their pip names, and says how the last install went."""

from __future__ import annotations

import time

from alice.app import system
from alice.app.server import STATIC
from alice.config import Config, default_config_dict


def panel():
    return system.SystemPanel(Config(default_config_dict()))


def wait_idle(p, timeout=5.0):
    end = time.monotonic() + timeout
    while p._busy and time.monotonic() < end:
        time.sleep(0.01)
    return not p._busy


def test_every_listed_package_has_a_pip_name():
    assert {m for m, _why in system.OPTIONAL} == set(system.PIP_NAMES)


def test_a_name_core_does_not_list_is_refused(monkeypatch):
    ran = []
    monkeypatch.setattr(system, "pip_install", lambda pkg, say=None: ran.append(pkg) or 0)
    p = panel()
    for name in ("", "requests", "pystray; rm -rf /", "--index-url=http://x"):
        r = p.action("install", {"name": name})
        assert not r["ok"] and "unknown package" in r["error"]
    assert ran == []


def test_install_uses_the_pip_name_and_reports_success(monkeypatch):
    ran = []
    monkeypatch.setattr(system, "pip_install", lambda pkg, say=None: ran.append(pkg) or 0)
    monkeypatch.setattr(system.importlib.util, "find_spec", lambda m: object())
    p = panel()
    assert p.action("install", {"name": "webrtcvad"})["ok"]
    assert wait_idle(p)
    assert ran == ["webrtcvad-wheels"]
    assert p.installed == {"name": "webrtcvad", "ok": True, "error": ""}


def test_a_failed_install_says_why(monkeypatch):
    def fail(pkg, say):
        say("Collecting sherpa-onnx")
        say("ERROR: No matching distribution found for sherpa-onnx")
        return 1

    monkeypatch.setattr(system, "pip_install", fail)
    p = panel()
    assert p.action("install", {"name": "sherpa_onnx"})["ok"]
    assert wait_idle(p)
    assert p.installed["ok"] is False and p.installed["error"].startswith("ERROR: No matching distribution")


def test_one_install_at_a_time(monkeypatch):
    import threading

    gate = threading.Event()
    monkeypatch.setattr(system, "pip_install", lambda pkg, say=None: gate.wait(5) and 0)
    p = panel()
    assert p.action("install", {"name": "pystray"})["ok"]
    second = p.action("install", {"name": "pynput"})
    gate.set()
    assert not second["ok"] and "please wait" in second["error"]
    assert wait_idle(p)


def test_pip_install_runs_alices_own_python(monkeypatch, tmp_path):
    from alice import features

    seen = []
    monkeypatch.setattr(features, "ROOT", tmp_path)
    monkeypatch.setattr(features, "run_streaming", lambda cmd, say: seen.append(cmd) or 0)
    assert system.pip_install("pystray") == 0
    assert seen[0][1:4] == ["-m", "pip", "install"] and seen[0][-1] == "pystray" and "-c" not in seen[0]
    (tmp_path / "constraints.txt").write_text("pystray==0.19\n", encoding="utf-8")
    system.pip_install("pystray")
    assert seen[1][seen[1].index("-c") + 1] == str(tmp_path / "constraints.txt")


def test_the_core_page_offers_the_button_not_a_command():
    page = (STATIC / "settings-system.js").read_text(encoding="utf-8")
    core = page[page.index("SX_DRAW.system = async") : page.index("SX_DRAW.usage = async")]
    assert 'act("install", { name: p.name }' in core
    assert "pip install" not in core
