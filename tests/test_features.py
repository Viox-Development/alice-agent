"""Optional features: catalog, dependency closure, background install, wizard state and the /api/features panel."""

from __future__ import annotations

import sys
from types import SimpleNamespace

from alice import features
from alice.app.features_panel import FeaturesPanel
from tests.conftest import make_config


def test_with_needs_adds_dependencies_in_catalog_order():
    assert features.with_needs(["phone"]) == ["core", "phone"]
    assert features.with_needs(["voice", "computer"]) == ["voice", "computer", "core"]  # voice runs in the core
    assert features.with_needs(["nope", "browser", "browser"]) == ["browser"]
    assert features.with_needs([]) == []


def test_pip_command_installs_the_repo_editable_with_extras():
    cmd = features.pip_command(["voice", "computer", "voice"])
    assert cmd[1:4] == ["-m", "pip", "install"]
    assert cmd[-2] == "-e" and cmd[-1].endswith("[computer,voice]")


def test_catalog_marks_installed_features(monkeypatch):
    monkeypatch.setattr(features, "installed", lambda f, cfg=None: f.id == "computer")
    cat = {c["id"]: c for c in features.catalog("tr")}
    assert cat["computer"]["installed"] and not cat["voice"]["installed"]
    assert cat["voice"]["title"] == "Ses" and cat["phone"]["needs"] == ["core"]
    assert features.catalog("xx")[0]["title"] == "Voice"  # unknown language falls back to English


def test_wizard_state_round_trip():
    assert features.wizard_state() == {}
    features.set_wizard_state(wizard="pending")
    features.set_wizard_state(lang="tr")
    assert features.wizard_state() == {"wizard": "pending", "lang": "tr"}


def _installer(monkeypatch, ok=True, have=()):
    """An installer whose pip "installs" by marking modules importable."""
    have = set(have)
    monkeypatch.setattr(features, "installed", lambda f, cfg=None: f.id in have)
    monkeypatch.setattr(features, "has_system_browser", lambda: True)
    calls, turned_on = [], []

    def runner(cmd, say):
        calls.append(cmd)
        say("Collecting something")
        if ok:
            have.update(i for i in ("voice", "computer", "browser", "core", "phone")
                        if any(f"{e}" in cmd[-1] for e in features.BY_ID[i].extras))
        return 0 if ok else 1

    inst = features.Installer(runner=runner, after=lambda ids, opts: turned_on.append((ids, opts)) or ["on"])
    return inst, calls, turned_on


def test_installer_runs_pip_once_then_turns_features_on(monkeypatch):
    inst, calls, turned_on = _installer(monkeypatch)
    assert inst.start(["phone"], {"autostart": False}) == {"ok": True, "ids": ["core", "phone"], "remove": []}
    inst._thread.join(5)
    v = inst.view()
    assert v["state"] == "done" and v["done"] == ["core", "phone"], v
    assert len(calls) == 1 and calls[0][-1].endswith("[core,home]")
    assert turned_on == [(["core", "phone"], {"autostart": False})]
    assert "Collecting something" in v["lines"] and "on" in v["lines"]


def test_installer_skips_installed_and_reports_pip_failure(monkeypatch):
    inst, calls, turned_on = _installer(monkeypatch, have={"computer"})
    inst.start(["computer"])
    inst._thread.join(5)
    assert inst.view()["state"] == "done" and calls == []  # nothing to download

    inst, calls, turned_on = _installer(monkeypatch, ok=False)
    inst.start(["voice"])
    inst._thread.join(5)
    v = inst.view()
    assert v["state"] == "error" and "pip exited" in v["error"] and turned_on == []
    assert inst.start([])["ok"] is False


class FakeSystem:
    def __init__(self):
        self.calls = []

    def action(self, a, d):
        self.calls.append((a, d))
        return {"ok": True}


def _panel(monkeypatch):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    pc = SimpleNamespace(api_key_env="GEMINI_API_KEY", enabled=False, needs_key=True, api_key="")
    state = SimpleNamespace(cfg=cfg, pc_keys=SimpleNamespace(hint=lambda: ""), router=SimpleNamespace(providers_cfg={"gemini": pc}), system=FakeSystem(),
                            set_key=lambda k, v: {"ok": True})
    monkeypatch.setattr("alice.config.set_config_value", lambda *a: None)
    return FeaturesPanel(state), state


def test_panel_language_wizard_and_bad_actions(monkeypatch):
    p, _ = _panel(monkeypatch)
    assert p.view()["wizard"] == {"pending": False, "lang": "en"}
    assert p.action("open", {})["ok"] and p.view()["wizard"]["pending"]
    assert p.action("lang", {"lang": "tr"})["ok"] and p.lang() == "tr"
    assert not p.action("lang", {"lang": "xx"})["ok"]
    assert p.action("done", {})["ok"] and not p.view()["wizard"]["pending"]
    assert not p.action("nope", {})["ok"]
    assert not p.action("key", {"key": "NOT_A_KEY", "value": "x"})["ok"]
    assert [k["key"] for k in p.view()["keys"]] == ["GEMINI_API_KEY"]


def test_panel_key_runs_a_probe_of_that_provider_only(monkeypatch):
    p, _ = _panel(monkeypatch)
    seen = {}

    def probe(cfg, emit=None, only=None, **kw):
        seen["only"] = only
        return [{"name": "gemini", "status": "ok", "model": "gemini:x", "detail": ""}]

    monkeypatch.setattr("alice.doctor.probe_providers", probe)
    assert p.action("key", {"key": "GEMINI_API_KEY", "value": "abc"})["ok"]
    p.key_test._thread.join(5)
    assert seen["only"] == {"gemini"}
    assert p.view()["key_test"]["result"]["status"] == "ok"


def test_turn_on_enables_voice_phone_and_starts_core(monkeypatch):
    p, state = _panel(monkeypatch)
    monkeypatch.setattr("alice.core.service.read_state", lambda: {"running": False})
    lines = p._turn_on(["voice", "core", "phone"], {"autostart": True})
    assert p.cfg.data["voice"]["enabled"] and p.cfg.data["phone"]["enabled"]
    assert [a for a, _ in state.system.calls] == ["autostart", "start"]
    assert any("core" in line for line in lines)
    state.system.calls.clear()
    p._turn_on(["core"], {"autostart": False})
    assert [a for a, _ in state.system.calls] == ["start"]


def test_python_prefers_console_python_over_pythonw(monkeypatch, tmp_path):
    (tmp_path / "pythonw.exe").write_text("")
    (tmp_path / "python.exe").write_text("")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "pythonw.exe"))
    assert features._python() == str(tmp_path / "python.exe")


def test_phone_counts_as_installed_only_when_switched_on(monkeypatch):
    monkeypatch.setattr(features.importlib.util, "find_spec", lambda m: object())
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    phone = features.BY_ID["phone"]
    assert features.installed(phone) and not features.installed(phone, cfg)
    cfg.data.setdefault("phone", {})["enabled"] = True
    assert features.installed(phone, cfg)


def test_with_dependents_removes_what_builds_on_a_feature():
    assert features.with_dependents(["voice"]) == ["voice"]
    assert features.with_dependents(["core"]) == ["voice", "core", "phone"]
    assert features.with_dependents(["browser", "nope"]) == ["browser"]


def test_apply_turns_off_switches_and_uninstalls_packages(monkeypatch):
    inst, calls, turned_on = _installer(monkeypatch, have={"voice", "computer"})
    off = []
    inst.turn_off = lambda ids: off.append(list(ids)) or ["voice: off"]
    assert inst.start(["browser"], {}, remove=["voice", "computer"]) == {"ok": True, "ids": ["browser"],
                                                                         "remove": ["voice", "computer"]}
    inst._thread.join(5)
    v = inst.view()
    assert v["state"] == "done" and v["removed"] == ["voice", "computer"], v
    assert off == [["voice", "computer"]]
    uninstall = calls[0]
    assert uninstall[1:5] == ["-m", "pip", "uninstall", "-y"] and "pyautogui" in uninstall
    assert "sounddevice" not in uninstall and "faster-whisper" not in uninstall  # voice is only switched off
    assert calls[1][-1].endswith("[browser]")


def test_remove_only_needs_no_install(monkeypatch):
    inst, calls, _ = _installer(monkeypatch, have={"computer"})
    assert inst.start([], {}, remove=["computer"])["ok"]
    inst._thread.join(5)
    assert inst.view()["state"] == "done" and len(calls) == 1 and "pyautogui" in calls[0]


def test_turn_off_stops_core_and_switches(monkeypatch):
    p, state = _panel(monkeypatch)
    monkeypatch.setattr("alice.core.service.read_state", lambda: {"running": True})
    p.cfg.data.setdefault("voice", {})["enabled"] = True
    p._turn_off(["voice"])
    assert p.cfg.data["voice"]["enabled"] is False and [a for a, _ in state.system.calls] == ["restart"]
    state.system.calls.clear()
    p._turn_off(["core", "phone"])
    assert [(a, d) for a, d in state.system.calls] == [("autostart", {"on": False}), ("stop", {})]


def test_a_subscription_through_the_proxy_counts_as_a_model(monkeypatch):
    """The wizard's Next button opens once a Claude / ChatGPT / Antigravity account is signed in through the proxy
    (#459). The proxy's own local key alone is not a model."""
    from alice.app import cliproxy
    from alice.providers import chatgpt

    panel, state = _panel(monkeypatch)
    state.router.providers_cfg["cliproxy"] = SimpleNamespace(name="cliproxy", api_key_env="CLIPROXY_API_KEY",
                                                             enabled=True, needs_key=True, api_key="local")
    monkeypatch.setattr(chatgpt, "logged_in", lambda: False)
    monkeypatch.setattr(cliproxy, "settings", lambda: {"installed": True})
    monkeypatch.setattr(cliproxy, "groups_ready", lambda: {})
    assert not panel.has_model()  # proxy installed, no account
    monkeypatch.setattr(cliproxy, "groups_ready", lambda: {"claude": False, "antigravity": True})
    assert panel.has_model()
    monkeypatch.setattr(cliproxy, "settings", lambda: {"installed": False})
    assert not panel.has_model()


# ------------------------------------------------------------------ #1189: picking Voice gives a working voice
def _voice_extra() -> list[str]:
    import re
    import tomllib
    from pathlib import Path

    data = tomllib.loads((Path(features.ROOT) / "pyproject.toml").read_text(encoding="utf-8"))
    return [re.split(r"[<>=;\[ ]", d, maxsplit=1)[0].lower() for d in data["project"]["optional-dependencies"]["voice"]]


def test_voice_extra_has_what_the_default_voice_config_loads():
    """The default [voice] config checks "Hey Alice", transcribes without Groq and detects speech with faster-whisper,
    so the voice extra (what the wizard and ALICE-Setup.exe install) must carry it."""
    assert "faster-whisper" in _voice_extra()


def test_voice_counts_as_installed_only_with_every_package_of_its_extra():
    # Import names of the voice extra's packages: a half-finished install must not show a checkmark.
    import_name = {"webrtcvad-wheels": "webrtcvad", "edge-tts": "edge_tts", "sherpa-onnx": "sherpa_onnx",
                   "faster-whisper": "faster_whisper"}
    voice = features.BY_ID["voice"]
    assert {import_name.get(p, p) for p in _voice_extra()} == set(voice.modules)


def test_voice_needs_the_core_it_runs_in():
    assert features.BY_ID["voice"].needs == ("core",)
    assert "voice_local" not in features.BY_ID  # folded into voice
    assert features.with_needs(["voice"]) == ["voice", "core"]


def test_voice_models_follow_the_config_the_graphics_card_and_groq():
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    # Groq hears you; only the "Hey Alice" check runs locally.
    assert features.voice_models(cfg, gpu=False, groq_key=True) == ["base"]
    assert features.voice_models(cfg, gpu=True, groq_key=True) == ["base", "small"]
    # Without Groq the local Whisper is the speech recognition.
    assert features.voice_models(cfg, gpu=False, groq_key=False) == ["base", "small"]
    assert features.voice_models(cfg, gpu=True, groq_key=False) == ["base", "small", "large-v3-turbo"]
    cfg.data["voice"] = {"wake_local": "", "stt": ["local:medium"], "stt_cpu_model": "tiny"}
    assert features.voice_models(cfg, gpu=True, groq_key=True) == ["small", "tiny", "medium"]
    cfg.data["voice"] = {"stt": ["groq:x"]}
    assert features.voice_models(cfg, gpu=False, groq_key=False) == ["base"]  # no local engine to feed
    assert features.voice_models(None, gpu=False, groq_key=True) == ["base"]


def test_voice_models_reads_the_groq_key_from_the_environment(monkeypatch):
    monkeypatch.setattr(features, "has_nvidia", lambda: False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert features.voice_models(None) == ["base", "small"]
    monkeypatch.setenv("GROQ_API_KEY", "gsk")
    assert features.voice_models(None) == ["base"]


def test_has_nvidia(monkeypatch):
    monkeypatch.setattr(features.shutil, "which", lambda n: None)
    assert not features.has_nvidia()
    monkeypatch.setattr(features.shutil, "which", lambda n: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(features.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0))
    assert features.has_nvidia()

    def boom(*a, **k):
        raise OSError("no")

    monkeypatch.setattr(features.subprocess, "run", boom)
    assert not features.has_nvidia()


def _voice_installer(monkeypatch, platform="win32", fail=()):
    """Voice already in place (ALICE-Setup.exe ships it): no pip, but the checks and downloads still run."""
    monkeypatch.setattr(features, "installed", lambda f, cfg=None: True)
    monkeypatch.setattr(features.sys, "platform", platform)
    calls, turned_on = [], []

    def runner(cmd, say):
        calls.append(cmd)
        return 1 if any(f in " ".join(cmd) for f in fail) else 0

    inst = features.Installer(runner=runner, after=lambda ids, opts: turned_on.append(ids) or ["voice: on"],
                              models=lambda: ["base", "small"])
    return inst, calls, turned_on


def test_installing_voice_downloads_its_whisper_models(monkeypatch):
    inst, calls, turned_on = _voice_installer(monkeypatch)
    inst.start(["voice"])
    inst._thread.join(5)
    v = inst.view()
    assert v["state"] == "done" and v["done"] == ["voice", "core"], v
    assert [c[-1] for c in calls] == ["base", "small"] and "download_model" in calls[0][2]
    assert turned_on == [["voice", "core"]]
    assert any("Whisper model base" in line for line in v["lines"])


def test_a_failed_model_download_does_not_fail_the_install(monkeypatch):
    inst, calls, turned_on = _voice_installer(monkeypatch, fail=("small",))
    inst.start(["voice"])
    inst._thread.join(5)
    v = inst.view()
    assert v["state"] == "done" and turned_on, v
    assert any("will fetch it when first used" in line for line in v["lines"])


def test_missing_portaudio_on_linux_stops_voice_with_the_fix(monkeypatch):
    inst, calls, turned_on = _voice_installer(monkeypatch, platform="linux", fail=("import sounddevice",))
    inst.start(["voice"])
    inst._thread.join(5)
    v = inst.view()
    assert v["state"] == "error" and "libportaudio2" in v["error"] and turned_on == [], v
    assert v["done"] == ["core"] and len(calls) == 1  # no model downloads for a voice that can't hear
    inst, calls, turned_on = _voice_installer(monkeypatch, platform="linux")
    inst.start(["voice"])
    inst._thread.join(5)
    assert inst.view()["state"] == "done" and calls[0] == features.sound_check_command() and len(calls) == 3


def test_not_importable_after_install_is_still_reported(monkeypatch):
    monkeypatch.setattr(features, "installed", lambda f, cfg=None: f.id != "browser")
    monkeypatch.setattr(features, "has_system_browser", lambda: True)
    inst = features.Installer(runner=lambda cmd, say: 0)
    inst.start(["browser"])
    inst._thread.join(5)
    v = inst.view()
    assert v["state"] == "error" and v["error"] == "not importable after install: browser", v


def test_panel_downloads_the_models_of_its_config(monkeypatch):
    p, _ = _panel(monkeypatch)
    seen = []
    monkeypatch.setattr(features, "voice_models", lambda cfg: seen.append(cfg) or ["base"])
    assert p.installer.models() == ["base"] and seen == [p.cfg]
