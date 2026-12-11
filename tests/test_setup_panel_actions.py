"""System → Setup panel actions that had no tests: jobs, QR, ChatGPT sign-in and accounts, Google client, phone,
DCS, plugins and the shortcut. Everything external is faked."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from alice.app import setup_panel
from alice.app.setup_panel import Job, SetupPanel, qr_svg
from tests.conftest import make_config


class Router:
    def __init__(self, providers: dict | None = None):
        self.reloaded: list[Any] = []
        self.providers_cfg = providers if providers is not None else {"chatgpt": SimpleNamespace(name="chatgpt")}
        self.cooldown_until = {"chatgpt:gpt-5": 1.0, "a:m": 2.0}
        self.cooldown_kind = {"chatgpt:gpt-5": "rate_limit", "a:m": "server"}
        self.dead_providers = {"chatgpt", "b"}

    def reload_auto(self, cache):
        self.reloaded.append(cache)


class System:
    def __init__(self):
        self.calls: list[str] = []

    def action(self, a, d):
        self.calls.append(a)
        return {"ok": True, "did": a}


def make_panel(router=None, system=None) -> SetupPanel:
    return SetupPanel(make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]}),
                      router or Router(), system)


def wait_done(job: Job, timeout: float = 5.0) -> dict[str, Any]:
    end = time.monotonic() + timeout
    while job.view()["state"] == "running" and time.monotonic() < end:
        time.sleep(0.01)
    return job.view()


# ---------------------------------------------------------------- Job and QR


def test_job_refuses_a_second_start_while_running():
    job, gate = Job(), threading.Event()
    assert job.start(lambda j: gate.wait(5)) == {"ok": True}
    assert job.start(lambda j: None) == {"ok": False, "error": "already running"}
    gate.set()
    assert wait_done(job)["state"] == "done"


def test_job_error_without_a_message_shows_the_type():
    job = Job()

    def fail(j):
        raise KeyError()

    job.start(fail)
    v = wait_done(job)
    assert v["state"] == "error" and v["error"] == "KeyError"


def test_job_view_keeps_the_last_twelve_lines():
    job = Job()
    for i in range(20):
        job.say(f"l{i}")
    assert job.view()["lines"] == [f"l{i}" for i in range(8, 20)]


def test_qr_svg_draws_the_matrix(monkeypatch):
    added: list[str] = []

    class QRCode:
        def __init__(self, border):
            assert border == 2

        def add_data(self, text):
            added.append(text)

        def make(self):
            pass

        def get_matrix(self):
            return [[True, False], [False, True]]

    mod = ModuleType("qrcode")
    mod.QRCode = QRCode  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "qrcode", mod)
    svg = qr_svg("http://192.168.1.2:8765/m?t=x")
    assert added == ["http://192.168.1.2:8765/m?t=x"]
    assert 'viewBox="0 0 2 2"' in svg
    assert svg.count('width="1" height="1"') == 2 and '<rect x="1" y="1"' in svg and '<rect x="1" y="0"' not in svg


def test_qr_svg_without_the_package(monkeypatch):
    monkeypatch.setitem(sys.modules, "qrcode", None)
    assert qr_svg("x") == ""


# ---------------------------------------------------------------- action dispatch


def test_action_turns_value_and_os_errors_into_messages():
    p = make_panel()
    assert p.action("google_open", {"step": "two"})["ok"] is False
    assert p.action("nope", {}) == {"ok": False, "error": "unknown action: nope"}


def test_doctor_job_reports_a_working_decider(monkeypatch):
    import alice.decider as decider_mod
    import alice.doctor as doctor_mod

    class Dec:
        names = ["llm:fast"]

        def decide(self, prompt, schema):
            return Result()

    class Result(dict):
        latency, engine = 0.0123, "llm"

        def __init__(self):
            super().__init__(next=SimpleNamespace(value="click_signin", confidence=0.91))

    monkeypatch.setattr(doctor_mod, "probe_providers", lambda cfg, emit: [{"name": "a"}])
    monkeypatch.setattr(doctor_mod, "run_all", lambda cfg, cwd: [])
    monkeypatch.setattr(decider_mod.Decider, "from_config", classmethod(lambda c, cfg, router: Dec()))
    monkeypatch.setattr(decider_mod, "image_check", lambda d: {"status": "off"})
    p = make_panel()
    assert p.action("doctor_run", {}) == {"ok": True}
    v = wait_done(p.doctor)
    assert v["state"] == "done", v
    assert v["result"]["decider_ok"] is True
    assert v["result"]["decider"] == "llm:fast: next=click_signin (0.91), 12 ms, llm"


# ---------------------------------------------------------------- weights and auto roles


def test_weights_need_a_role():
    assert make_panel().action("weights_set", {"weights": {}}) == {"ok": False, "error": "rol gerekli"}


def test_models_auto_reloads_the_router_when_a_cache_exists(monkeypatch):
    import alice.cli
    from alice.providers import ranking

    written: list[dict] = []
    monkeypatch.setattr(alice.cli, "write_roles", lambda chains: written.append(chains))
    monkeypatch.setattr(ranking, "load_cache", lambda: {"chains": {"brain": ["a:m"]}})
    p = make_panel()
    assert p.action("models_auto", {}) == {"ok": True}
    assert p.router.reloaded == [{"chains": {"brain": ["a:m"]}}]
    assert p.cfg.roles["brain"][0] == "auto" and written


# ---------------------------------------------------------------- ChatGPT


@pytest.fixture
def chatgpt(monkeypatch):
    from alice.providers import chatgpt as mod

    state: dict[str, Any] = {"logged_in": True, "cached": [], "usage_fail": None, "removed": [], "used": [],
                             "retried": [], "added": [], "models": [{"id": "gpt-5"}, {"id": "gpt-5-mini"}],
                             "models_fail": None}
    monkeypatch.setattr(mod, "login", lambda emit: emit("waiting for the browser") or
                        {"email": "me@example.com", "plan": "plus"})
    monkeypatch.setattr(mod, "remove", lambda key: state["removed"].append(key) or True)
    monkeypatch.setattr(mod, "use", lambda key: state["used"].append(key) or key == "acc2")
    monkeypatch.setattr(mod, "logged_in", lambda: state["logged_in"])
    monkeypatch.setattr(mod, "retry_models", lambda pc: state["retried"].append(pc))
    monkeypatch.setattr(mod, "add_model", lambda name: state["added"].append(name) or [name])
    monkeypatch.setattr(mod, "cached_models", lambda: state["cached"])

    def fetch_usage():
        if state["usage_fail"]:
            raise state["usage_fail"]
        return {"5h": 40}

    monkeypatch.setattr(mod, "fetch_usage", fetch_usage)

    class Provider:
        def __init__(self, pc):
            self.pc = pc

        def list_models(self):
            if state["models_fail"]:
                raise state["models_fail"]
            return state["models"]

    monkeypatch.setattr(mod, "ChatGPTProvider", Provider)
    return state


def assert_reset(router: Router):
    assert router.cooldown_until == {"a:m": 2.0} and router.cooldown_kind == {"a:m": "server"}
    assert router.dead_providers == {"b"}


def test_chatgpt_login_signs_in_resets_and_lists_models(chatgpt):
    p = make_panel()
    assert p.action("chatgpt_login", {}) == {"ok": True}
    v = wait_done(p.chatgpt)
    assert v["state"] == "done"
    assert v["result"] == {"email": "me@example.com", "plan": "plus", "models": ["gpt-5", "gpt-5-mini"]}
    assert "waiting for the browser" in v["lines"]
    assert any(line.startswith("signed in: me@example.com (plus)") for line in v["lines"])
    assert any(line.startswith("2 models available: gpt-5, gpt-5-mini") for line in v["lines"])
    assert_reset(p.router)


def test_chatgpt_login_survives_a_usage_failure_and_unknown_account(monkeypatch, chatgpt):
    from alice.providers import chatgpt as mod

    monkeypatch.setattr(mod, "login", lambda emit: {})
    chatgpt["usage_fail"] = RuntimeError("429")
    chatgpt["models_fail"] = RuntimeError("401")
    p = make_panel()
    p.action("chatgpt_login", {})
    v = wait_done(p.chatgpt)
    assert v["state"] == "done" and v["result"]["models"] == []
    assert "signed in: ChatGPT account (plan unknown)" in v["lines"]
    assert "could not get the model list: 401" in v["lines"]


def test_chatgpt_models_without_the_provider(chatgpt):
    assert make_panel(Router(providers={}))._chatgpt_models() == []
    assert make_panel(SimpleNamespace())._chatgpt_models() == []


def test_chatgpt_models_quiet_without_a_job(chatgpt):
    chatgpt["models_fail"] = RuntimeError("down")
    assert make_panel()._chatgpt_models() == []
    chatgpt["models_fail"] = None
    assert make_panel()._chatgpt_models() == ["gpt-5", "gpt-5-mini"]


def test_chatgpt_logout(chatgpt):
    p = make_panel()
    assert p.action("chatgpt_logout", {"key": "acc1"}) == {"ok": True}
    assert p.action("chatgpt_logout", {}) == {"ok": True}
    assert chatgpt["removed"] == ["acc1", None]
    assert_reset(p.router)


def test_chatgpt_use(chatgpt):
    p = make_panel()
    assert p.action("chatgpt_use", {"key": "missing"}) == {"ok": False, "error": "hesap yok"}
    assert p.router.dead_providers == {"chatgpt", "b"}
    assert p.action("chatgpt_use", {"key": "acc2"}) == {"ok": True}
    assert_reset(p.router)


def test_chatgpt_status_fills_models_only_when_signed_in(monkeypatch, chatgpt):
    from alice.providers import chatgpt as mod

    ensured: list[Any] = []
    monkeypatch.setattr(mod, "ensure_models", lambda pc: ensured.append(pc))
    monkeypatch.setattr(mod, "status", lambda: {"accounts": []})
    p = make_panel()
    assert p._chatgpt_status(mod) == {"accounts": []} and len(ensured) == 1
    chatgpt["logged_in"] = False
    p._chatgpt_status(mod)
    assert len(ensured) == 1


def test_chatgpt_model_add(chatgpt):
    p = make_panel()
    assert p.action("chatgpt_model_add", {"name": " gpt-5.5 "}) == {"ok": True, "models": ["gpt-5.5"]}
    assert p.action("chatgpt_model_add", {"name": "two words"})["ok"] is False
    assert p.action("chatgpt_model_add", {})["ok"] is False
    assert chatgpt["added"] == ["gpt-5.5"]


def test_chatgpt_models_retry(chatgpt):
    p = make_panel()
    assert p.action("chatgpt_models_retry", {}) == {"ok": True} and len(chatgpt["retried"]) == 1
    chatgpt["logged_in"] = False
    assert p.action("chatgpt_models_retry", {}) == {"ok": False, "error": "sign in first"}
    assert make_panel(Router(providers={})).action("chatgpt_models_retry", {})["ok"] is False


def test_chatgpt_usage(chatgpt):
    p = make_panel()
    assert p.action("chatgpt_usage", {}) == {"ok": True, "limits": {"5h": 40}}
    chatgpt["cached"] = ["gpt-5"]
    assert p.action("chatgpt_usage", {})["ok"] is True
    chatgpt["usage_fail"] = RuntimeError("timeout")
    assert p.action("chatgpt_usage", {}) == {"ok": False, "error": "could not read the limit: timeout"}


def test_chatgpt_reset_with_a_plain_router():
    p = make_panel(SimpleNamespace(cooldown_until=None, dead_providers=["chatgpt"]))
    p._chatgpt_reset()  # nothing to clear, nothing breaks
    assert p.router.dead_providers == ["chatgpt"]


# ---------------------------------------------------------------- Google client


@pytest.fixture
def env_writes(monkeypatch):
    import alice.config

    written: dict[str, str] = {}
    monkeypatch.setattr(alice.config, "set_env_value", lambda k, v: written.__setitem__(k, v))
    return written


def test_google_client_from_downloads(monkeypatch, tmp_path, env_writes):
    import alice.setup_google as sg

    f = tmp_path / "client_secret_1.json"
    f.write_text('{"installed": {"client_id": "1-a.apps.googleusercontent.com", "client_secret": "s3"}}',
                 encoding="utf-8")
    monkeypatch.setattr(sg, "find_downloaded_json", lambda: f)
    assert make_panel().action("google_client", {"use_download": True}) == {"ok": True}
    assert env_writes == {"GOOGLE_CLIENT_ID": "1-a.apps.googleusercontent.com", "GOOGLE_CLIENT_SECRET": "s3"}


def test_google_client_without_a_download(monkeypatch, env_writes):
    import alice.setup_google as sg

    monkeypatch.setattr(sg, "find_downloaded_json", lambda: None)
    res = make_panel().action("google_client", {"use_download": True})
    assert res["ok"] is False and "Downloads" in res["error"] and env_writes == {}


def test_google_client_pasted_json(env_writes):
    text = '{"web": {"client_id": "2-b.apps.googleusercontent.com", "client_secret": "w"}}'
    assert make_panel().action("google_client", {"text": text}) == {"ok": True}
    assert env_writes["GOOGLE_CLIENT_ID"] == "2-b.apps.googleusercontent.com"


def test_google_client_id_needs_the_secret(env_writes):
    res = make_panel().action("google_client", {"text": "3-c.apps.googleusercontent.com"})
    assert res == {"ok": False, "error": "Paste the Client secret too"} and env_writes == {}


# ---------------------------------------------------------------- phone


@pytest.fixture
def phone_env(monkeypatch):
    import alice.config
    import alice.core.service as service

    state: dict[str, Any] = {"running": False, "set": []}
    monkeypatch.setattr(alice.config, "set_config_value", lambda *a: state["set"].append(a))
    monkeypatch.setattr(service, "read_state", lambda: {"running": state["running"]})
    return state


def test_phone_enable_restarts_a_running_core(phone_env):
    phone_env["running"] = True
    p = make_panel(system=System())
    assert p.action("phone_enable", {"on": True}) == {"ok": True, "did": "restart"}
    assert p.cfg.data["phone"]["enabled"] is True and phone_env["set"] == [("phone", "enabled", True)]


def test_phone_disable_with_the_core_stopped_does_nothing_more(phone_env):
    p = make_panel(system=System())
    assert p.action("phone_enable", {"on": False}) == {"ok": True}
    assert p.system.calls == []


def test_phone_new_token_restarts_a_running_core(monkeypatch, phone_env):
    import alice.app.phone as phone

    made: list[bool] = []
    monkeypatch.setattr(phone, "token", lambda new=False: made.append(new) or "t")
    p = make_panel(system=System())
    p.cfg.data["phone"] = {"enabled": True}
    assert p.action("phone_new_token", {}) == {"ok": True}  # core stopped
    phone_env["running"] = True
    assert p.action("phone_new_token", {}) == {"ok": True, "did": "restart"}
    assert made == [True, True]


# ---------------------------------------------------------------- DCS


def test_dcs_kneeboard_without_saved_games(monkeypatch):
    from alice.sims import dcs

    monkeypatch.setattr(dcs, "saved_games_dirs", lambda: [])
    assert make_panel().action("dcs_kneeboard", {}) == {"ok": False, "error": "DCS Saved Games folder not found"}


def test_dcs_kneeboard_without_a_mission(monkeypatch, tmp_path):
    from alice.sims import dcs
    from alice.sims import kneeboard as kb

    monkeypatch.setattr(dcs, "saved_games_dirs", lambda: [tmp_path])
    monkeypatch.setattr(dcs, "latest_mission", lambda dirs: None)
    monkeypatch.setattr(kb, "load_notes", lambda: "")
    monkeypatch.setattr(kb, "render", lambda info, notes: ["page"])
    monkeypatch.setattr(kb, "kneeboard_dirs", lambda dirs: [tmp_path])
    monkeypatch.setattr(kb, "write", lambda pages, dirs: [tmp_path / "1.png"])
    assert make_panel().action("dcs_kneeboard", {}) == {"ok": True, "pages": 1, "mission": ""}


# ---------------------------------------------------------------- plugins


@pytest.fixture
def plugin_dir(monkeypatch, tmp_path):
    from alice import plugins

    folder = tmp_path / "plugins"
    monkeypatch.setattr(plugins, "plugin_dir", lambda: folder)
    return folder


def test_plugin_new_keeps_the_file_when_it_cannot_be_opened(monkeypatch, plugin_dir):
    def cannot_open(path):
        raise OSError("no opener")

    monkeypatch.setattr(setup_panel, "open_file", cannot_open)
    res = make_panel().action("plugin_new", {"name": "my-tool"})
    assert res == {"ok": True, "path": str(plugin_dir / "my_tool.py")}
    assert (plugin_dir / "my_tool.py").read_text(encoding="utf-8")


def test_plugin_folder_is_made_and_opened(monkeypatch, plugin_dir):
    opened: list[Path] = []
    monkeypatch.setattr(setup_panel, "open_file", opened.append)
    assert make_panel().action("plugin_folder", {}) == {"ok": True}
    assert opened == [plugin_dir] and plugin_dir.is_dir()


def test_plugin_folder_that_cannot_be_opened(monkeypatch, plugin_dir):
    def cannot_open(path):
        raise OSError("no file manager")

    monkeypatch.setattr(setup_panel, "open_file", cannot_open)
    assert make_panel().action("plugin_folder", {}) == {"ok": False, "error": "no file manager"}


# ---------------------------------------------------------------- shortcut


@pytest.fixture
def window_mod(monkeypatch):
    mod = ModuleType("alice.app.window")
    monkeypatch.setitem(sys.modules, "alice.app.window", mod)
    import alice.app

    monkeypatch.setattr(alice.app, "window", mod, raising=False)
    return mod


def test_shortcut_made(window_mod, tmp_path):
    window_mod.create_shortcut = lambda: [tmp_path / "ALICE.lnk"]  # type: ignore[attr-defined]
    assert make_panel().action("shortcut", {}) == {"ok": True, "paths": [str(tmp_path / "ALICE.lnk")]}


def test_shortcut_not_on_this_system(window_mod):
    window_mod.create_shortcut = lambda: []  # type: ignore[attr-defined]
    assert make_panel().action("shortcut", {}) == {"ok": False,
                                                    "error": "could not create the shortcut (Windows only)"}


def test_shortcut_failure(window_mod):
    import subprocess

    def fail():
        raise subprocess.CalledProcessError(1, ["powershell"])

    window_mod.create_shortcut = fail  # type: ignore[attr-defined]
    res = make_panel().action("shortcut", {})
    assert res["ok"] is False and "powershell" in res["error"]
