"""CLIProxyAPI runtime paths the card tests don't reach: the live model list over HTTP, the management requests,
starting the proxy, config upgrades that fail, quota and cooldown edge cases, and the sign-in/remove errors.
HTTP and the proxy process are faked."""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import httpx
import pytest

from alice import procgroup
from alice.app import cliproxy

# conftest swaps start_in_background for a no-op in every test; keep the real one, taken at import time.
REAL_START_IN_BACKGROUND = cliproxy.start_in_background


@pytest.fixture
def proxy_home(tmp_path, monkeypatch):
    home = tmp_path / "cliproxy"
    home.mkdir()
    (home / "config.yaml").write_text("server:\n  port: 9999\nrouting:\n  strategy: round-robin\n", encoding="utf-8")
    (home / "keys.txt").write_text("api_key=client-key\nmanagement_key=mgmt-key\n", encoding="utf-8")
    (home / cliproxy.binary_name()).write_bytes(b"")
    monkeypatch.setattr(cliproxy, "home", lambda: home)
    monkeypatch.setattr(cliproxy, "_models_cache", {"at": 0.0, "ids": [], "owners": {}})
    monkeypatch.setattr(cliproxy, "_ready_cache", {"at": 0.0, "groups": {}, "used": {}})
    monkeypatch.setattr(cliproxy, "_last_start", 0.0)
    return home


def fake_http(monkeypatch, handler: Callable[[httpx.Request], httpx.Response]) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    transport = httpx.MockTransport(record)
    monkeypatch.setattr(cliproxy, "httpx", SimpleNamespace(Client=lambda timeout: httpx.Client(transport=transport,
                                                                                               timeout=timeout)))
    return seen


# ---------------------------------------------------------------- home and settings


def test_home_is_under_alice_home(isolated_home):
    assert cliproxy.home() == Path(isolated_home) / "cliproxy"


def test_settings_without_any_files(isolated_home):
    s = cliproxy.settings()
    assert s["port"] == 8317 and s["key"] == "" and s["installed"] is False


# ---------------------------------------------------------------- live models


def test_live_models_reads_the_proxy_with_the_client_key(proxy_home, monkeypatch):
    seen = fake_http(monkeypatch, lambda r: httpx.Response(200, json={"data": [
        {"id": "claude-opus-5", "owned_by": "claude"}, {"id": "gemini-image-gen", "owned_by": "antigravity"},
        {"id": "kimi-k3"}, {"id": ""}, "junk"]}))
    assert cliproxy.live_models() == ["claude-opus-5", "kimi-k3"]
    assert str(seen[0].url) == "http://127.0.0.1:9999/v1/models"
    assert seen[0].headers["Authorization"] == "Bearer client-key"
    assert cliproxy._models_cache["owners"] == {"claude-opus-5": "claude", "gemini-image-gen": "antigravity"}


def test_live_models_is_cached_for_a_while(proxy_home, monkeypatch):
    seen = fake_http(monkeypatch, lambda r: httpx.Response(200, json={"data": [{"id": "kimi-k3"}]}))
    assert cliproxy.live_models() == ["kimi-k3"]
    assert cliproxy.live_models() == ["kimi-k3"]
    assert len(seen) == 1


def test_live_models_keeps_the_last_list_when_the_proxy_fails(proxy_home, monkeypatch):
    cliproxy._models_cache.update(at=0.0, ids=["claude-opus-5"])
    seen = fake_http(monkeypatch, lambda r: httpx.Response(500, text="down"))
    assert cliproxy.live_models() == ["claude-opus-5"]
    assert len(seen) == 1
    assert cliproxy.live_models() == ["claude-opus-5"] and len(seen) == 1  # no retry on every menu open


def test_model_group_falls_back_to_other():
    assert cliproxy.model_group("mystery-model")[0] == "other"
    assert cliproxy.model_group("mystery-model")[2] == ""


# ---------------------------------------------------------------- management requests


def test_req_needs_the_management_key(proxy_home):
    (proxy_home / "keys.txt").write_text("api_key=x\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="management key"):
        cliproxy._req("GET", "/v8/management/credentials")


def test_req_sends_the_management_key_and_reads_json(proxy_home, monkeypatch):
    seen = fake_http(monkeypatch, lambda r: httpx.Response(200, json={"files": []}))
    assert cliproxy._req("DELETE", "/v8/x?y=1") == {"files": []}
    assert seen[0].method == "DELETE" and str(seen[0].url) == "http://127.0.0.1:9999/v8/x?y=1"
    assert seen[0].headers["Authorization"] == "Bearer mgmt-key"


def test_req_reports_http_errors_and_tolerates_non_json(proxy_home, monkeypatch):
    fake_http(monkeypatch, lambda r: httpx.Response(403, text="x" * 500))
    with pytest.raises(RuntimeError, match=r"^proxy 403: x{160}$"):
        cliproxy._req("GET", "/v8/a")
    fake_http(monkeypatch, lambda r: httpx.Response(200, text="not json"))
    assert cliproxy._req("GET", "/v8/a") == {}


def test_running_follows_the_management_api(proxy_home, monkeypatch):
    fake_http(monkeypatch, lambda r: httpx.Response(200, json={}))
    assert cliproxy.running() is True
    fake_http(monkeypatch, lambda r: httpx.Response(502))
    assert cliproxy.running() is False


# ---------------------------------------------------------------- config upgrades


class Unwritable:
    """A path that reads but cannot be written."""

    def __init__(self, text: str):
        self.text = text

    def read_text(self, encoding="utf-8"):
        return self.text

    def write_text(self, text, encoding="utf-8"):
        raise OSError("read-only")


def test_affinity_with_a_missing_or_read_only_config(tmp_path):
    assert cliproxy.ensure_affinity(tmp_path / "none.yaml") is False
    assert cliproxy.ensure_affinity(Unwritable("routing:\n  strategy: x\n")) is False


def test_routing_retry_with_a_missing_or_read_only_config(tmp_path):
    assert cliproxy.ensure_routing_retry(tmp_path / "none.yaml") is False
    assert cliproxy.ensure_routing_retry(Unwritable("routing:\n  session-affinity: true\n")) is False


def test_routing_retry_leaves_a_config_without_routing(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("server:\n  port: 1\n", encoding="utf-8")
    assert cliproxy.ensure_routing_retry(p) is False
    assert p.read_text(encoding="utf-8") == "server:\n  port: 1\n"


# ---------------------------------------------------------------- starting the proxy


@pytest.fixture
def process(monkeypatch):
    state: dict[str, Any] = {"up": [], "popen": [], "fail": None}

    def running():
        return state["up"].pop(0) if state["up"] else False

    def popen(args, **kwargs):
        if state["fail"]:
            raise state["fail"]
        state["popen"].append((args, kwargs))
        return SimpleNamespace(pid=1)

    monkeypatch.setattr(cliproxy, "running", running)
    monkeypatch.setattr(cliproxy.subprocess, "Popen", popen)
    monkeypatch.setattr(cliproxy.time, "sleep", lambda s: None)
    return state


def test_start_when_not_installed(proxy_home, process):
    (proxy_home / cliproxy.binary_name()).unlink()
    assert cliproxy.start() == {"ok": False, "error": "CLIProxyAPI is not installed"}


def test_start_when_it_came_up_meanwhile(proxy_home, process):
    process["up"] = [False, True]
    assert cliproxy.start() == {"ok": True, "already": True}
    assert process["popen"] == []


def test_start_launches_with_the_config_and_upgrades_it(proxy_home, process):
    process["up"] = [False, False, False, True]
    assert cliproxy.start(wait_seconds=5) == {"ok": True, "started": True}
    [(args, kwargs)] = process["popen"]
    assert args == [str(proxy_home / cliproxy.binary_name()), "-config", str(proxy_home / "config.yaml")]
    assert kwargs["cwd"] == str(proxy_home) and kwargs["stdin"] is subprocess.DEVNULL
    assert (proxy_home / "server.out.log").exists()
    text = (proxy_home / "config.yaml").read_text(encoding="utf-8")
    assert "session-affinity: true" in text and "request-retry: 8" in text


def test_start_waits_a_minute_before_trying_again(proxy_home, process):
    assert cliproxy.start(wait_seconds=0)["error"] == "the proxy started but didn't answer (server.out.log)"
    assert cliproxy.start(wait_seconds=0) == {"ok": False, "error": "just tried; will try again in a bit"}
    assert len(process["popen"]) == 1


def test_start_when_the_binary_vanished(proxy_home, process, monkeypatch):
    real = cliproxy.settings
    monkeypatch.setattr(cliproxy, "settings", lambda: {**real(), "installed": True})
    (proxy_home / cliproxy.binary_name()).unlink()
    assert cliproxy.start() == {"ok": False, "error": f"{cliproxy.binary_name()} not found"}


def test_start_reports_a_launch_failure_and_runs_without_a_log(proxy_home, process, monkeypatch):
    import builtins

    real_open = builtins.open

    def no_log(path, *a, **k):
        if str(path).endswith("server.out.log"):
            raise OSError("disk full")
        return real_open(path, *a, **k)

    monkeypatch.setattr(builtins, "open", no_log)
    process["fail"] = OSError("permission denied")
    assert cliproxy.start() == {"ok": False, "error": "could not start: permission denied"}
    process["fail"] = None
    monkeypatch.setattr(cliproxy, "_last_start", 0.0)
    process["up"] = [False, False, True]
    assert cliproxy.start()["ok"] is True
    assert process["popen"][0][1]["stdout"] is subprocess.DEVNULL


def test_start_is_alices_child_on_windows(proxy_home, process, monkeypatch):
    monkeypatch.setattr(cliproxy.os, "name", "nt")
    exe = proxy_home / "cli-proxy-api.exe"
    exe.write_bytes(b"")
    process["up"] = [False, False, True]
    assert cliproxy.start()["ok"] is True
    # No DETACHED_PROCESS: the proxy ALICE starts ends with ALICE (#1198); one already running is left alone.
    assert process["popen"][0][1]["creationflags"] & ~procgroup.CREATE_SUSPENDED == 0x08000000


def test_ensure_started(proxy_home, monkeypatch):
    monkeypatch.setattr(cliproxy, "running", lambda: True)
    assert cliproxy.ensure_started() == {"ok": True, "already": True}
    monkeypatch.setattr(cliproxy, "running", lambda: False)
    monkeypatch.setattr(cliproxy, "start", lambda: {"ok": True, "started": True})
    assert cliproxy.ensure_started() == {"ok": True, "started": True}
    (proxy_home / cliproxy.binary_name()).unlink()
    assert cliproxy.ensure_started() == {"ok": True, "skipped": "not installed"}


@pytest.mark.parametrize("install, fails", [(False, False), (True, False), (True, True)])
def test_start_in_background(monkeypatch, install, fails):
    from alice.app import cliproxy_setup

    done = threading.Event()
    calls: list[str] = []

    def ensure_installed(version):
        calls.append(f"install {version}")
        if fails:
            raise RuntimeError("download failed")

    monkeypatch.setattr(cliproxy_setup, "ensure_installed", ensure_installed)
    monkeypatch.setattr(cliproxy, "ensure_started", lambda: calls.append("start") or done.set())
    REAL_START_IN_BACKGROUND(install=install, version="6.1")
    assert done.wait(5)
    assert calls == (["install 6.1", "start"] if install else ["start"])


# ---------------------------------------------------------------- quota and cooldown text


@pytest.mark.parametrize("minutes, label", [(300, "5 hours"), (10080, "7 days"), (30, "30 min")])
def test_window_label_from_minutes(minutes, label):
    sig = {"X-Codex-Primary-Window-Minutes": str(minutes)}
    assert cliproxy._window_label(sig, "X-Codex-Primary", "short term") == label


def test_iso_timestamps():
    assert cliproxy._iso_ts("") == 0.0
    assert cliproxy._iso_ts("not a date") == 0.0
    assert cliproxy._iso_ts("1970-01-01T00:01:00.123456789Z") == pytest.approx(60.123456)


def test_quota_reset_after_seconds_counts_from_the_observation():
    q = {"observed_at": "2026-01-01T00:00:00Z",
         "signals": {"X-Codex-Secondary-Used-Percent": "40", "X-Codex-Secondary-Reset-After-Seconds": "3600"}}
    obs = cliproxy._iso_ts("2026-01-01T00:00:00Z")
    s = cliproxy._quota_summary(q, now=obs + 60)
    assert s["windows"] == [{"label": "week", "percent": 40, "reset": int(obs + 3600), "stale": False, "span": "long"}]
    assert s["observed"] == int(obs)


def test_quota_without_known_windows():
    assert cliproxy._quota_summary({"signals": {"Other": "1"}}) == {}
    assert cliproxy._quota_summary({"signals": {"X-Codex-Primary-Used-Percent": "n/a"}}) == {}
    assert cliproxy._quota_summary("junk") == {}


def test_cooldown_reads_the_retry_time_and_ignores_junk():
    now = 1_000_000.0
    assert cliproxy._cooldown_summary({"retry_at": now + 3 * 86400}, now=now) == "3 days"
    assert cliproxy._cooldown_summary(["junk", {"remaining_seconds": 0}], now=now) == ""
    assert cliproxy._cooldown_summary([], now=now) == ""


# ---------------------------------------------------------------- account rows


def test_restricted_account_needs_sign_in():
    acc = cliproxy._account({"id": "claude-a.json", "requires_sign_in": True,
                             "status_message": "Account RESTRICTED by provider"})
    assert acc["needs_sign_in"] and acc["error"] == "the account is restricted (the provider refuses the sign-in)"
    assert acc["provider"] == "claude"


def test_an_error_without_a_message_still_blocks():
    acc = cliproxy._account({"id": "kimi-a.json", "status": "error"})
    assert acc["error"] and not acc["ready"] and not acc["needs_sign_in"]


def test_an_error_message_is_squeezed():
    acc = cliproxy._account({"id": "xai-a.json", "status": "error", "status_message": "bad\n\n  thing " + "y" * 200})
    assert acc["error"].startswith("bad thing y") and len(acc["error"]) == 120


@pytest.mark.parametrize("name, provider", [("meta-1.json", "meta"), ("vertex-x.json", "vertex"), ("odd.json", "")])
def test_provider_from_the_file_name(name, provider):
    assert cliproxy._provider_of(name, "") == provider
    assert cliproxy._provider_of(name, " Codex ") == "codex"


# ---------------------------------------------------------------- service readiness


def test_groups_are_cached_and_unknown_when_the_proxy_is_down(proxy_home, monkeypatch):
    calls: list[int] = []

    def req(method, path):
        calls.append(1)
        return {"files": [{"id": "codex-1.json", "status": "active"}, "junk", {"id": "odd.json"}]}

    monkeypatch.setattr(cliproxy, "_req", req)
    assert cliproxy.groups_ready() == {"codex": True}
    assert cliproxy.groups_used() == {"codex": 0}
    assert len(calls) == 1

    def down():
        raise RuntimeError("closed")

    assert cliproxy.groups_ready(down) == {}


# ---------------------------------------------------------------- status


def test_status_when_not_installed(proxy_home):
    (proxy_home / cliproxy.binary_name()).unlink()
    d = cliproxy.status()
    assert d["installed"] is False and d["error"] == "CLIProxyAPI is not installed" and d["accounts"] == []


def test_status_starts_a_stopped_proxy(proxy_home, monkeypatch):
    answers: list[Any] = [RuntimeError("closed"), {"files": [{"id": "kimi-1.json", "email": "k@x"}, "junk"]}]

    def req(method, path):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    monkeypatch.setattr(cliproxy, "_req", req)
    monkeypatch.setattr(cliproxy, "start", lambda: {"ok": True, "started": True})
    d = cliproxy.status()
    assert d["running"] and [a["email"] for a in d["accounts"]] == ["k@x"]


def test_status_reports_why_the_proxy_is_not_running(proxy_home, monkeypatch):
    def closed(method, path):
        raise RuntimeError("closed")

    monkeypatch.setattr(cliproxy, "_req", closed)
    monkeypatch.setattr(cliproxy, "start", lambda: {"ok": False, "error": "could not start: denied"})
    assert cliproxy.status()["error"] == "could not start: denied"
    monkeypatch.setattr(cliproxy, "start", lambda: {"ok": False})
    assert cliproxy.status()["error"] == "closed"
    monkeypatch.setattr(cliproxy, "start", lambda: {"ok": True})
    d = cliproxy.status()
    assert d["error"] == "closed" and not d["running"]


# ---------------------------------------------------------------- sign-in and remove


@pytest.fixture
def mgmt(monkeypatch):
    state: dict[str, Any] = {"paths": [], "answer": {}, "fail": None}

    def req(method, path):
        state["paths"].append((method, path))
        if state["fail"]:
            raise state["fail"]
        return state["answer"]

    monkeypatch.setattr(cliproxy, "_req", req)
    return state


def test_login_url(mgmt):
    mgmt["answer"] = {"url": "https://auth.example/x", "state": "s1"}
    assert cliproxy.login_url(" Kimi ") == {"ok": True, "url": "https://auth.example/x", "state": "s1",
                                             "provider": "kimi"}
    assert mgmt["paths"] == [("GET", "/v8/management/oauth/auth-url?provider=kimi&is_webui=1")]
    assert cliproxy.login_url("devin")["ok"] is True


def test_login_url_errors(mgmt):
    mgmt["answer"] = {}
    assert cliproxy.login_url("claude") == {"ok": False, "error": "could not get the sign-in link"}
    mgmt["fail"] = RuntimeError("proxy 500: " + "z" * 300)
    res = cliproxy.login_url("claude")
    assert res["ok"] is False and len(res["error"]) == 200


def test_login_state(mgmt):
    assert cliproxy.login_state("  ")["ok"] is False and mgmt["paths"] == []
    mgmt["answer"] = {"status": "wait"}
    assert cliproxy.login_state("a b") == {"ok": True, "status": "wait", "error": ""}
    assert mgmt["paths"] == [("GET", "/v8/management/oauth/status?state=a%20b")]
    mgmt["fail"] = RuntimeError("closed")
    assert cliproxy.login_state("s") == {"ok": False, "error": "closed"}


def test_cancel_login(mgmt):
    assert cliproxy.cancel_login("")["ok"] is False
    assert cliproxy.cancel_login("s1") == {"ok": True}
    assert mgmt["paths"] == [("DELETE", "/v8/management/oauth/session?state=s1")]
    mgmt["fail"] = RuntimeError("closed")
    assert cliproxy.cancel_login("s1") == {"ok": False, "error": "closed"}


@pytest.mark.parametrize("name", ["", "a.txt", "x/claude.json", "x\\claude.json", "..claude.json"])
def test_remove_refuses_odd_names(mgmt, name):
    got = cliproxy.remove(name)
    assert got == {"ok": False, "error": "invalid account name"}
    assert mgmt["paths"] == []


def test_remove(mgmt):
    got = cliproxy.remove("claude-a@b.com.json")
    assert got == {"ok": True}
    assert mgmt["paths"] == [("DELETE", "/v8/management/credentials?name=claude-a%40b.com.json")]
    mgmt["fail"] = RuntimeError("proxy 404: none")
    got = cliproxy.remove("claude-a@b.com.json")
    assert got == {"ok": False, "error": "proxy 404: none"}


def test_settings_reads_the_port_and_key(proxy_home):
    s = cliproxy.settings()
    assert s["port"] == 9999 and s["key"] == "mgmt-key" and s["installed"] is True
    assert json.dumps(str(s["dir"]))
