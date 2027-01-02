"""HTTP hooks (#1969): an event goes to the user's own address, and nothing goes anywhere else."""

from __future__ import annotations

import http.server
import json
import os
import threading
from types import SimpleNamespace as NS

import pytest

from alice import hook_http as hh
from alice import hook_runs
from alice import hooks as hk
from alice.app.automations import Automations
from alice.config import read_env
from alice.tools.base import ToolContext
from alice.tools.hooks_usage import HooksTool
from tests.conftest import make_config
from tests.test_agent_internals import make_agent

ON = NS(data={"agent": {"http_hooks": True}})
SECRET = "https://discord.com/api/webhooks/123/sk-test-0000"


@pytest.fixture(autouse=True)
def no_names_left():
    """Settings puts an address in .env and in this process: the next test starts without it."""
    yield
    for k in [k for k in os.environ if k.startswith("HOOK_URL_")]:
        del os.environ[k]


@pytest.fixture
def server():
    """A server on this computer that keeps what it gets; /to/<code> answers with that code, a redirect points to /hit."""
    got: list[tuple[str, str, bytes]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            got.append((self.path, self.headers["Content-Type"], self.rfile.read(int(self.headers["Content-Length"]))))
            code = int(self.path.split("/")[2]) if self.path.startswith("/to/") else 200
            self.send_response(code)
            self.send_header("Content-Length", "0")
            if 300 <= code < 400:
                self.send_header("Location", "/hit")
            self.end_headers()

        do_GET = do_POST

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield NS(url=f"http://127.0.0.1:{srv.server_address[1]}", got=got)
    srv.shutdown()
    srv.server_close()


def fire(hook: hk.Hook, payload: dict, cfg=ON, tool: str = "") -> dict:
    assert hk.Hooks([hook], cfg=cfg).run(hook.event, payload, tool) == []
    assert hook_runs.later.wait({hook.key}, 15)
    return hook.last()


# ------------------------------------------------------------------------------------------------ what is sent
def test_only_the_chosen_fields_are_sent(server):
    hook = hk.Hook("PostToolUse", "", url=server.url + "/x", fields=("tool", "args.path", "reply", "args.path.deep"))
    row = fire(hook, {"args": {"path": "a.py", "content": "private"}, "result": "private"}, tool="save")
    assert row["code"] == 0 and row["fails"] == 0
    ((path, kind, body),) = server.got
    assert path == "/x" and kind == "application/json"
    assert json.loads(body) == {"event": "PostToolUse", "tool": "save", "args.path": "a.py"}


def test_without_fields_only_the_event_is_sent(server):
    fire(hk.Hook("TaskEnd", "", url=server.url), {"name": "private", "ok": True})
    assert json.loads(server.got[0][2]) == {"event": "TaskEnd"}


def test_text_and_discord(server):
    payload = {"name": "build", "ok": True, "result": "@everyone " + "ü" * 5000}
    fire(hk.Hook("TaskEnd", "", url=server.url, fields=("name", "ok"), format="text"), payload)
    assert server.got[0][1].startswith("text/plain") and server.got[0][2].decode() == "event: TaskEnd\nname: build\nok: true"
    fire(hk.Hook("TaskEnd", "", url=server.url, fields=("result",), format="discord"), payload)
    body = json.loads(server.got[1][2])
    assert len(body["content"]) <= 2000 and body["allowed_mentions"] == {"parse": []}


def test_keys_are_masked_and_long_or_deep_values_cut(monkeypatch):
    monkeypatch.setattr("alice.config.read_env", lambda *a: {"MY_TOKEN": "correct-horse-battery", "SHORT": "on"})
    deep: dict = {"a": {"b": {"c": {"d": {"e": 1}}}}}
    out = hh.chosen({"event": "E", "args": {"command": "curl -H 'x: correct-horse-battery' -H 'Authorization: Bearer "
                                            "abcdefghijklmnop'", "deep": deep, "rows": list(range(99)), "n": None},
                     "result": "on " + "x" * 9000, "cwd": object()}, ("args", "result", "cwd"))
    text = json.dumps(out)
    assert "correct-horse" not in text and "abcdefghijklmnop" not in text and out["result"].startswith("on x")
    assert len(out["result"]) == hh.MAX_TEXT + 1 and len(out["args"]["rows"]) == hh.MAX_ITEMS and '"e"' not in text


# ------------------------------------------------------------------------------------------------ where it goes
@pytest.mark.parametrize("cfg", [None, NS(data=None), NS(data={}), NS(data={"agent": {"http_hooks": "yes"}})])
def test_it_is_off_until_the_user_turns_it_on(server, cfg):
    hook = hk.Hook("TaskEnd", "", url=server.url)
    assert fire(hook, {}, cfg) == {} and not server.got
    assert "turned off" in hk.Hooks([hook], cfg=cfg)._run_one(hook, {}, "").stderr and not server.got  # Try in Settings
    assert make_config({"brain": ["a:m"]}).data["agent"]["http_hooks"] is False


@pytest.mark.parametrize("code", [301, 302, 307, 308])
def test_a_redirect_is_not_followed(server, code):
    row = fire(hk.Hook("TaskEnd", "", url=f"{server.url}/to/{code}"), {})
    assert [p for p, _k, _b in server.got] == [f"/to/{code}"] and "redirect" in row["error"]


def test_an_error_never_holds_the_address(server, monkeypatch):
    row = fire(hk.Hook("TaskEnd", "", url=server.url + "/to/404"), {})
    assert row["error"] == "answered with 404" and row["fails"] == 1

    def refuse(*a, **k):
        raise hh.urllib.error.URLError(ConnectionRefusedError(SECRET))

    monkeypatch.setattr(hh._opener, "open", refuse)
    hook = hk.Hook("TaskEnd", "", url=SECRET)
    assert fire(hook, {})["error"] == "no answer (ConnectionRefusedError)"
    monkeypatch.setattr(hh._opener, "open", lambda *a, **k: (_ for _ in ()).throw(TimeoutError(SECRET)))
    assert fire(hook, {})["error"] == "no answer (TimeoutError)"
    assert "sk-test" not in hook_runs.path().read_text("utf-8")


def test_the_address_can_come_from_the_env_file(server, monkeypatch):
    hook = hk.Hook("TaskEnd", "", url="${MY_HOOK}")
    assert fire(hook, {})["error"] == "MY_HOOK is not set in ~/.alice/.env"
    monkeypatch.setenv("MY_HOOK", "http://example.com/x")  # what it holds is checked too
    assert "https://" in fire(hook, {})["error"] and not server.got
    monkeypatch.setenv("MY_HOOK", server.url + "/env")
    assert fire(hook, {})["code"] == 0 and server.got[0][0] == "/env"


@pytest.mark.parametrize(("url", "why"), [
    ("http://example.com/x", "https://"), ("ftp://example.com", "https://"), ("file:///etc/passwd", "not valid"),
    ("https://", "not valid"), ("https://a b.com", "not valid"), ("https://me:pw@example.com", "password"),
    ("https://[bad", "not valid"), ("https://x.dev/it's", "not valid"), ("https://x.dev:port/", "not valid"), ("http://10.evil.com", "https://"),
    ("http://127.0.0.1.evil.com", "https://"), ("  ", "empty")])
def test_addresses_that_are_refused(url, why):
    with pytest.raises(ValueError, match=why):
        hh.check(url, (), "json")


def test_addresses_that_are_fine():
    for url in (SECRET, "http://127.0.0.1:8080/x", "http://192.168.1.5/x", "http://[::1]/x", "http://nas.local/x",
                "http://localhost", "${HOOK}", "https://ntfy.sh/${TOPIC}"):
        hh.check(url, ("name", "args.path"), "text")
    for bad in ("nope", "args.", "args.a b"):
        with pytest.raises(ValueError, match="unknown field"):
            hh.check(SECRET, (bad,), "json")
    with pytest.raises(ValueError, match="unknown format"):
        hh.check(SECRET, (), "xml")


# ------------------------------------------------------------------------------------------------ config, Settings, the tool
def test_it_never_blocks_and_survives_the_file():
    for event in hk.EVENTS:
        h = hk.add_hook(event, "ignored", url=SECRET, fields=("name", "ok"), format="discord", on_failure="block")
        assert not h.waited and h.command == "" and h.on_failure == "ignore"
    assert hk.file_hooks()[-1] == h and len(hk.file_hooks()) == len(hk.EVENTS)
    assert hk._parse({"Stop": [{"type": "http", "command": "calc"}]}) == []  # no address: not a command instead
    (h,) = hk._parse({"Stop": [{"type": "http", "url": SECRET, "fields": "name"}]})
    assert h.fields == ("name",)


def test_two_windows_saving_at_once_keep_both_addresses():
    a = Automations(None, NS(data={}))
    threads = [threading.Thread(target=a.action, args=("hook_add", {"event": "TaskEnd", "url": f"https://x.dev/{n}"}))
               for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    hooks = hk.file_hooks()
    assert {hh._filled(h.url) for h in hooks} == {f"https://x.dev/{n}" for n in range(8)}
    a.action("hook_rm", {"index": 0})
    assert len(read_env()) == 8  # Undo still needs it
    assert a.action("hook_add", {"event": "TaskEnd", "url": "https://x.dev/new"})["ok"] and len(read_env()) == 8


def test_a_hook_that_is_turned_off_costs_nothing(workdir):
    agent, _, _ = make_agent(workdir)
    agent.tools["peek"].parallel_safe = True
    prep = (agent.tools["peek"], {"path": "a"}, "peek")
    for cfg, free in ((None, True), (ON, False)):
        agent.hooks = hk.Hooks([hk.Hook("PreToolUse", "", url=SECRET)], cfg=cfg)
        assert agent._parallel_ok(prep) is free


def test_a_hook_written_wrong_by_hand_says_so_and_sends_nothing(server):
    for bad, why in ((dict(format="JSON"), "unknown format"), (dict(fields=("nmae",)), "unknown field")):
        assert why in fire(hk.Hook("TaskEnd", "", url=server.url, **bad), {})["error"]
    assert not server.got


def test_the_own_network_is_not_reached_through_a_proxy(server, monkeypatch):
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    assert fire(hk.Hook("TaskEnd", "", url=server.url + "/x"), {})["code"] == 0 and server.got[0][0] == "/x"


def test_every_call_is_told_before_it_runs(workdir, server):
    """Calls side by side skip PreToolUse, so such a hook keeps them in order."""
    agent, _, _ = make_agent(workdir)
    agent.hooks = hk.Hooks([hk.Hook("PreToolUse", "", url=server.url)], cfg=ON)
    agent.tools["peek"].parallel_safe = True
    assert not agent._parallel_ok((agent.tools["peek"], {"path": "a"}, "peek"))


def test_switching_it_off_reaches_a_core_that_runs_by_itself(monkeypatch):
    from alice.config import alice_home, load_config, set_config_value
    from alice.core.service import Core

    set_config_value("agent", "http_hooks", True)
    core = Core.__new__(Core)
    core.cfg, core.modes, core.notifier = load_config(), NS(quiet_hours=None), NS()
    hooks = hk.Hooks.from_config(core.cfg)
    core._reload_config_if_changed()
    assert hooks.http_on
    set_config_value("agent", "http_hooks", False)
    os.utime(alice_home() / "config.toml", (1, 1))
    core._reload_config_if_changed()
    assert not hooks.http_on


def test_settings_add_show_and_undo(server):
    a = Automations(None, NS(data={"agent": {"http_hooks": True}}))
    assert a.view()["hook_http_on"] is True and "args" in a.view()["hook_fields"]
    add = {"event": "TaskEnd", "url": SECRET, "fields": " name, ok,, name", "format": "discord"}
    assert a.action("hook_add", add)["ok"]
    (row,) = a.view()["hooks"]
    assert row["http"] and row["fields"] == ["name", "ok"] and row["command"] == "POST https://discord.com/… (${HOOK_URL_1})"
    # hooks.toml can be read by the model and is easily shared: the address itself is in .env
    assert "sk-test" not in json.dumps(a.view()) + hk.hooks_path().read_text("utf-8") and read_env()["HOOK_URL_1"] == SECRET
    undo = a.action("hook_rm", {"index": 0})["undo"]
    assert undo["url"] == "${HOOK_URL_1}" and a.action("hook_add", undo)["ok"]
    assert hk.file_hooks()[0].url == "${HOOK_URL_1}"
    assert hh.keep(SECRET) == "${HOOK_URL_1}" and hh.keep(server.url) == "${HOOK_URL_2}" and hh.keep("${X}") == "${X}"
    assert not a.action("hook_add", {**add, "url": "http://example.com"})["ok"]
    assert not a.action("hook_add", {**add, "url": "https://x.dev/1", "matcher": "("})["ok"]
    assert set(read_env()) == {"HOOK_URL_1"}  # the refused one left nothing behind
    hk.add_hook("TaskEnd", "", url=server.url, fields=("name",))
    assert a.action("hook_test", {"index": 1}) == {"ok": True, "code": 0, "stdout": "", "stderr": ""}
    assert json.loads(server.got[0][2])["name"] == "pytest -q"


def test_the_model_can_not_add_one_or_see_the_address(workdir):
    t, ctx = HooksTool(), ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    assert "url" not in t.parameters["properties"]
    with pytest.raises(TypeError):
        t.run(ctx, "add", event="TaskEnd", command="", url=SECRET)
    hk.add_hook("TaskEnd", "", url=SECRET)
    hk.add_hook("TaskEnd", "", url="${DISCORD_WEBHOOK}")
    text = t.run(ctx, "list").text
    assert "POST https://discord.com/…" in text and "POST ${DISCORD_WEBHOOK}" in text and "sk-test" not in text
    assert "turned off" in t.run(ctx, "test", index=0).text
    assert "sk-test" not in t.run(ctx, "remove", index=0).text


def test_turning_it_on_is_a_safety_setting():
    from alice.app.server import AppState
    from alice.config_scope import HOST, scope

    assert scope("agent.http_hooks") == HOST  # `alice config set` asks for it, and it doesn't sync to another computer
    assert AppState.ASSISTANT_SETTINGS["agent", "http_hooks"] == (True, False)
