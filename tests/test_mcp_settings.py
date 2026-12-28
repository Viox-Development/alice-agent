"""MCP servers added and removed from Settings → Tools (#1158): the form's fields are checked, the server is started
and asked for its tools before config.toml is touched, its tools join the open chats at once, and removing it stops
the program and takes its table and tools away. The server is tests/fixtures/fake_mcp.py, run with this Python."""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

import httpx
import pytest

from alice import mcp
from alice.app.server import AppServer, AppState
from alice.config import alice_home
from tests.conftest import FakeProvider, make_config

FIXTURE = Path(__file__).parent / "fixtures" / "fake_mcp.py"


# --------------------------------------------------------------------------------------------- the form's fields


def test_arguments_are_split_like_a_shell_line():
    spec = mcp.server_spec("gh", " npx ", '-y @modelcontextprotocol/server-github "a b"', "")
    assert spec == {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github", "a b"]}


def test_on_windows_backslashes_stay_and_the_quotes_go(monkeypatch):
    # posix=False keeps a typed path like C:\Users\me as it is, but on its own it also keeps the quotes around a word
    monkeypatch.setattr(mcp.sys, "platform", "win32")
    line = '-y server-fs C:\\Users\\me\\Docs "C:\\My Files" \'it is\' ""'
    spec = mcp.server_spec("files", "npx", line, "")
    assert spec["args"] == ["-y", "server-fs", "C:\\Users\\me\\Docs", "C:\\My Files", "it is", ""]


def test_a_list_of_arguments_is_kept_and_env_lines_become_a_table():
    spec = mcp.server_spec("db", "uvx", ["mcp-server-sqlite", "--db", "x.db"], "DEBUG=1\n\n  GITHUB_TOKEN=${GITHUB_TOKEN} \n")
    assert spec["args"] == ["mcp-server-sqlite", "--db", "x.db"]
    assert spec["env"] == {"DEBUG": "1", "GITHUB_TOKEN": "${GITHUB_TOKEN}"}


@pytest.mark.parametrize("name,command,args,env,word", [
    ("", "npx", "", "", "the name"), ("a b", "npx", "", "", "the name"), ("x" * 41, "npx", "", "", "the name"),
    ("-gh", "npx", "", "", "the name"), ("gh", "  ", "", "", "the command is empty"),
    ("gh", "npx", '"open', "", "can't be read"), ("gh", "npx", ["a", 3], "", "must be words"),
    ("gh", "npx", "", "DEBUG", "NAME=value"), ("gh", "npx", "", "1X=2", "NAME=value"),
])
def test_a_bad_field_is_refused_with_a_reason(name, command, args, env, word):
    if word == "can't be read" and sys.platform == "win32":
        pytest.skip("Windows splits arguments without POSIX quoting, so a lone quote is kept as a word")
    with pytest.raises(ValueError, match=word):
        mcp.server_spec(name, command, args, env)


def test_a_token_written_as_it_is_is_refused():
    # config.toml is plain text people paste into issues: the token belongs in .env and the line names it
    with pytest.raises(ValueError, match=r"GITHUB_TOKEN=\$\{GITHUB_TOKEN\}"):
        mcp.server_spec("gh", "npx", "", "GITHUB_TOKEN=sk-test-0000")
    with pytest.raises(ValueError, match="DB_PASSWORD"):
        mcp.server_spec("gh", "npx", "", "DB_PASSWORD=hunter2")
    assert mcp.server_spec("gh", "npx", "", "TOKENIZERS_PARALLELISM=false")["env"] == {"TOKENIZERS_PARALLELISM": "false"}


def test_the_tool_prefix_is_the_one_the_tools_get():
    assert mcp.tool_prefix("fake") == "mcp__fake__"


# ------------------------------------------------------------------------------------------------ config.toml


def test_a_server_is_appended_and_the_rest_of_the_file_stays(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("# mine\n[agent]\nmax_steps = 9  # keep\n", encoding="utf-8")
    mcp.save_server("gh", {"command": "C:\\tools\\npx.cmd", "args": ["-y", 'say "hi"'], "env": {"A": "${A}"}}, p)
    text = p.read_text(encoding="utf-8")
    assert text.startswith("# mine\n[agent]\nmax_steps = 9  # keep\n")
    got = tomllib.loads(text)
    assert got["agent"]["max_steps"] == 9
    assert got["mcp"]["servers"]["gh"] == {"command": "C:\\tools\\npx.cmd", "args": ["-y", 'say "hi"'], "env": {"A": "${A}"}}


def test_a_new_file_gets_just_the_table(tmp_path):
    p = tmp_path / "config.toml"
    mcp.save_server("x", {"command": "run", "args": []}, p)
    assert p.read_text(encoding="utf-8") == '[mcp.servers.x]\ncommand = "run"\nargs = []\n'


def test_a_file_that_cant_take_a_new_table_is_left_alone(tmp_path):
    p = tmp_path / "config.toml"
    before = '[mcp]\nservers = { old = { command = "a" } }\n'
    p.write_text(before, encoding="utf-8")
    with pytest.raises(ValueError, match="can't take it"):
        mcp.save_server("gh", {"command": "npx", "args": []}, p)
    assert p.read_text(encoding="utf-8") == before and not (tmp_path / "config.toml.tmp").exists()


def test_connect_starts_a_server_and_names_its_tools_apart_from_taken_ones():
    taken = {"mcp__fake__echo"}
    srv, made = mcp.connect("fake", {"command": sys.executable, "args": [str(FIXTURE)], "timeout": 30}, taken)
    try:
        names = [t.name for t in made]
        assert "mcp__fake__fail" in names and "mcp__fake__echo" not in names and len(names) == 2
    finally:
        srv.close()


def test_connect_leaves_nothing_running_when_the_program_is_missing():
    with pytest.raises(Exception):  # noqa: B017 - the start error is whatever the OS says
        mcp.connect("bad", {"command": "no-such-command-xyz", "args": [], "timeout": 5}, set())


# ------------------------------------------------------------------------------------------------- the endpoints


@pytest.fixture
def app(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", lambda *a, **k: "ok")
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(state, owns_state=False).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=40)
    yield state, client
    client.close()
    srv.stop()
    state.shutdown()


def add_fake(client, name="fake"):
    return client.post("/api/mcp/add", json={"name": name, "command": sys.executable, "args": [str(FIXTURE)],
                                             "env": "DEBUG=1"})


def test_add_starts_it_writes_it_and_gives_the_tools_to_the_chat(app):
    state, client = app
    assert client.get("/api/mcp").json() == {"servers": []}
    r = add_fake(client)
    assert r.status_code == 200 and sorted(r.json()["tools"]) == ["mcp__fake__echo", "mcp__fake__fail"]
    saved = tomllib.loads((alice_home() / "config.toml").read_text(encoding="utf-8"))["mcp"]["servers"]["fake"]
    assert saved == {"command": sys.executable, "args": [str(FIXTURE)], "env": {"DEBUG": "1"}}
    assert "mcp__fake__echo" in state.agent.tools and any(t.name == "mcp__fake__echo" for t in state.tools)
    view = client.get("/api/mcp").json()["servers"]
    assert view == [{"name": "fake", "command": sys.executable, "args": [str(FIXTURE)], "enabled": True,
                     "running": True, "tools": 2}]
    assert any(t["name"] == "mcp__fake__echo" for t in client.get("/api/tools").json())
    assert state.agent.tools["mcp__fake__echo"].run(state.ctx, text="hi").text == "echo: hi"


def test_the_same_name_twice_is_refused(app):
    _state, client = app
    assert add_fake(client).status_code == 200
    r = add_fake(client)
    assert r.status_code == 400 and "already a server named fake" in r.json()["error"]


def test_a_server_that_doesnt_start_is_not_written(app):
    state, client = app
    r = client.post("/api/mcp/add", json={"name": "bad", "command": "no-such-command-xyz", "args": ""})
    assert r.status_code == 400 and "bad didn't start" in r.json()["error"]
    cfg = alice_home() / "config.toml"
    assert not cfg.exists() or "bad" not in tomllib.loads(cfg.read_text(encoding="utf-8")).get("mcp", {}).get("servers", {})
    assert client.get("/api/mcp").json() == {"servers": []} and not state._mcp_servers


def test_a_token_goes_to_the_keys_and_not_to_config_toml(app):
    from alice.config import read_env

    state, client = app
    form = {"name": "my-gh", "command": sys.executable, "args": [str(FIXTURE)], "env": "DEBUG=1\nGITHUB_TOKEN=sk-test-0000"}
    assert client.post("/api/mcp/add", json={**form, "command": "no-such-command-xyz"}).status_code == 400
    assert not read_env().get("MCP_MY_GH_GITHUB_TOKEN")  # it didn't start: nothing is kept
    assert client.post("/api/mcp/add", json=form).status_code == 200
    text = (alice_home() / "config.toml").read_text(encoding="utf-8")
    assert "sk-test-0000" not in text and 'GITHUB_TOKEN = "${MCP_MY_GH_GITHUB_TOKEN}"' in text
    assert read_env()["MCP_MY_GH_GITHUB_TOKEN"] == "sk-test-0000"
    assert client.post("/api/mcp/remove", json={"name": "my-gh"}).status_code == 200
    assert not read_env().get("MCP_MY_GH_GITHUB_TOKEN")


def test_a_bad_field_answers_400(app):
    _state, client = app
    r = client.post("/api/mcp/add", json={"name": "a b", "command": "npx"})
    assert r.status_code == 400 and "the name must be" in r.json()["error"]


def test_remove_stops_it_and_takes_its_table_and_tools_away(app):
    state, client = app
    assert add_fake(client).status_code == 200
    srv = state._mcp_servers[0]
    r = client.post("/api/mcp/remove", json={"name": "fake"})
    assert r.status_code == 200 and r.json() == {"ok": True}
    text = (alice_home() / "config.toml").read_text(encoding="utf-8")
    assert "mcp.servers.fake" not in text
    assert not any(n.startswith("mcp__fake__") for n in state.agent.tools)
    assert not any(t.name.startswith("mcp__fake__") for t in state.tools)
    assert not state._mcp_servers and client.get("/api/mcp").json() == {"servers": []}
    assert srv.proc is None or srv.proc.poll() is not None


def test_remove_an_unknown_server_is_404(app):
    _state, client = app
    r = client.post("/api/mcp/remove", json={"name": "nope"})
    assert r.status_code == 404 and "no such server: nope" in r.json()["error"]


def test_a_server_written_by_hand_in_another_shape_is_left_to_the_file(app):
    state, client = app
    path = alice_home() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[mcp]\nservers = { hand = { command = "x" } }\n', encoding="utf-8")
    state.cfg.data["mcp"] = {"servers": {"hand": {"command": "x"}}}
    r = client.post("/api/mcp/remove", json={"name": "hand"})
    assert r.status_code == 400 and "written by hand" in r.json()["error"]
    assert path.read_text(encoding="utf-8") == '[mcp]\nservers = { hand = { command = "x" } }\n'
    view = client.get("/api/mcp").json()["servers"]
    assert view == [{"name": "hand", "command": "x", "args": [], "enabled": True, "running": False, "tools": 0}]


# ------------------------------------------------------------------------------------- two names, one key in .env
def entry(name, key="k", url=""):
    return mcp.remote_spec(name, url or f"https://{name.replace('_', '-u-')}.example/mcp", key, {})


def test_a_name_whose_key_would_replace_another_servers_is_refused(app):
    from alice.config import read_env

    _state, client = app
    form = {"command": sys.executable, "args": [str(FIXTURE)]}
    assert client.post("/api/mcp/add", json={**form, "name": "my-gh", "env": "API_TOKEN=sk-one"}).status_code == 200
    r = client.post("/api/mcp/add", json={**form, "name": "my_gh", "env": "API_TOKEN=sk-two"})
    assert r.status_code == 400 and "my-gh" in r.json()["error"]
    assert read_env()["MCP_MY_GH_API_TOKEN"] == "sk-one"
    # without a key of its own it takes nothing from the other, not when it goes either
    assert client.post("/api/mcp/add", json={**form, "name": "my_gh"}).status_code == 200
    assert client.post("/api/mcp/remove", json={"name": "my_gh"}).status_code == 200
    assert read_env()["MCP_MY_GH_API_TOKEN"] == "sk-one"


def test_the_names_are_compared_with_what_they_become():
    assert mcp.same_key("my", mcp.server_spec("my", "x", "", "GH_TOKEN=a", {}),
                        {"my-gh": mcp.server_spec("my-gh", "x", "", "TOKEN=b", {})}) == "my-gh"
    assert mcp.same_key("a", entry("a"), {"b": entry("b"), "bad": 3, "own": {"url": "https://c.example"}}) == ""


def test_two_that_share_a_key_already_only_the_last_added_gets_it(monkeypatch):
    from types import SimpleNamespace

    started: list[str] = []
    said: list[str] = []
    monkeypatch.setattr(mcp, "connect", lambda name, *a: (started.append(name), (SimpleNamespace(name=name), []))[1])
    servers = {"my-db": entry("my-db"), "other": entry("other"), "my_db": entry("my_db")}
    mcp.load_mcp(SimpleNamespace(data={"mcp": {"servers": servers}}), lambda s: said.append(str(s)))
    assert started == ["other", "my_db"] and "my-db" in said[0] and "my_db" in said[0]
    started.clear()
    twice = {"my-db": entry("my-db", url="https://a.example/mcp"), "my_db": entry("my_db", url="https://a.example/mcp")}
    mcp.load_mcp(SimpleNamespace(data={"mcp": {"servers": twice}}))
    assert started == ["my-db", "my_db"]  # the same server: its key goes nowhere else
    assert mcp.own_keys("my_db", twice) == mcp.own_keys("my-db", twice) == set() and mcp.own_keys("my-db", {"x": 3, **servers}) == set()


@pytest.mark.parametrize("gone,left", [("my-db", "k-last"), ("my_db", "")])
def test_removing_one_of_them_leaves_the_key_only_to_its_owner(app, gone, left):
    from alice.config import read_env, set_env_value

    state, client = app
    for name in ("my-db", "my_db"):
        mcp.save_server(name, entry(name))
    state.cfg.data["mcp"] = {"servers": {n: entry(n) for n in ("my-db", "my_db")}}
    set_env_value("MCP_MY_DB_KEY", "k-last")
    assert client.post("/api/mcp/remove", json={"name": gone}).status_code == 200
    assert (read_env().get("MCP_MY_DB_KEY") or "") == left


# --------------------------------------------------------------------------------------------- signing in again
def test_a_sign_in_that_isnt_finished_leaves_the_running_server_alone(app, monkeypatch):
    from alice import mcp_login

    state, client = app
    assert add_fake(client).status_code == 200
    old = state._mcp_servers[0]
    spec = state.cfg.data["mcp"]["servers"]["fake"]
    spec["url"] = "https://fake.example/mcp"

    def closed(*a, **k):
        assert "mcp__fake__echo" in state.agent.tools  # also while the page is open
        raise ValueError("the page was closed")

    monkeypatch.setattr(mcp_login, "sign_in", closed)
    r = client.post("/api/mcp/signin", json={"name": "fake"})
    assert r.status_code == 400 and "the page was closed" in r.json()["error"]
    assert state._mcp_servers == [old] and state.agent.tools["mcp__fake__echo"].run(state.ctx, text="hi").text == "echo: hi"

    monkeypatch.setattr(mcp_login, "sign_in", lambda *a, **k: None)
    real = mcp.connect
    monkeypatch.setattr(mcp, "connect", lambda name, spec, *a: real(name, {k: v for k, v in spec.items() if k != "url"}, *a))
    r = client.post("/api/mcp/signin", json={"name": "fake"})
    assert r.status_code == 200 and sorted(r.json()["tools"]) == ["mcp__fake__echo", "mcp__fake__fail"]  # the same names
    new, = state._mcp_servers
    assert new is not old and old.proc is None or old.proc.poll() is not None
    assert state.agent.tools["mcp__fake__echo"].server is new
