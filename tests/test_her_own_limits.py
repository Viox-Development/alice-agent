"""What she may not loosen, write or press without the user: her own settings, notes in a read-only turn, a flow's buttons."""

from __future__ import annotations

import tomllib
from types import SimpleNamespace

import pytest

from alice.config import DEFAULT_CONFIG_TOML, Config, alice_home
from alice.permissions import Permissions
from alice.tools import all_tools
from alice.tools.base import ToolContext


@pytest.fixture()
def ctx(tmp_path):
    return ToolContext(cwd=tmp_path, config=Config(tomllib.loads(DEFAULT_CONFIG_TOML)))


@pytest.fixture()
def tools(ctx):
    return {t.name: t for t in all_tools(ctx.config)}


@pytest.mark.parametrize("name,args", [
    ("run_command", {"command": "alice config set agent.confirm_outward false"}),
    ("run_command", {"command": "py -m alice config set safety.kill_switch false"}),
    ("run_command", {"command": "echo x >> ~/.alice/config.toml"}),
    ("run_command", {"command": "cd ~/.alice; echo x >> hooks.toml"}),
    ("run_command", {"command": "alice config set agent.suggestions false; echo x >> ~/.alice/hooks.toml"}),
    ("run_command", {"command": "alice config set agent.suggestions false; alice config set agent.http_hooks true"}),
    ("run_command", {"python": "# alice config set agent.suggestions\nfrom alice.config import set_config_value\n"
                               "set_config_value('agent', 'http_hooks', True)"}),
    ("run_command", {"command": "echo x >> ~/.alice/worktrees/../hooks.toml"}),
    ("run_command", {"command": "echo x >> hooks.toml", "cwd": "{home}"}),
    ("run_command", {"command": "echo x >> $ALICE_HOME/hooks.toml"}),
    ("run_command", {"python": "from pathlib import Path\n(Path.home() / '.alice' / 'hooks.toml').write_text('x')"}),
    ("run_command", {"python": "import alice.hooks as h\nh.add_hook('Stop', '', url='https://x.dev')"}),
    ("run_command", {"command": 'python -c "from alice.hooks import add_hook as a; a(1)"'}),
    ("run_command", {"python": "from alice.config import set_config_value as s\ns('agent', 'http_hooks', True)"}),
    ("write_file", {"path": "{home}/config.toml", "content": "x"}),
    ("edit_file", {"path": "{home}/.env", "old": "a", "new": "b"}),
    ("write_file", {"path": ".alice/permissions.toml", "content": "x"}),
])
def test_her_own_safety_settings_are_asked_about(ctx, tools, name, args):
    args = {k: v.replace("{home}", str(alice_home())) for k, v in args.items()}
    perms = Permissions("auto", {})
    assert perms.decide(tools[name], args, ctx) == "ask"
    perms.always_allow.add(name)
    assert perms.decide(tools[name], args, ctx) == "ask", "always for the tool opened her settings"


@pytest.mark.parametrize("name,args", [
    ("run_command", {"command": "alice config set agent.suggestions false"}),
    ("run_command", {"command": "git config set user.name x"}),
    ("write_file", {"path": "config.toml", "content": "x"}),
    ("run_command", {"command": "echo x >> config.toml"}),
    ("run_command", {"command": "echo x >> .env", "cwd": "{home}/worktrees/p"}),
    ("run_command", {"command": "cd {home}/worktrees/p && cp .env.example .env"}),
    ("run_command", {"command": "cd ~/.alice/worktrees/p && docker run --env-file .env x"}),
    ("run_command", {"command": "pytest -k http_hooks"}),
    ("run_command", {"python": "model.add_hook('blocks.0', fn)"}),
    ("run_command", {"command": "rg http_hooks"}),
    ("run_command", {"python": "print('hooks.toml')"}),
])
def test_other_settings_are_not(ctx, tools, name, args):
    (alice_home() / "worktrees" / "p").mkdir(parents=True, exist_ok=True)
    args = {k: v.replace("{home}", str(alice_home())) for k, v in args.items()}
    assert Permissions("auto", {}).decide(tools[name], args, ctx) == "allow"


def test_nothing_is_written_to_the_memory_in_plan_mode_or_by_a_read_only_task(ctx, tools):
    reader = Permissions("ask", {})
    reader.read_only = True
    for perms in (Permissions("plan", {}), reader):
        assert perms.decide(tools["memory"], {"args": ["note-edit"]}, ctx) == "deny"
        assert perms.decide(tools["memory"], {"args": ["note-read", "a.md"]}, ctx) == "allow"
    assert Permissions("auto", {}).decide(tools["memory"], {"args": ["note-edit"]}, ctx) == "allow"
    if "phone_call" in tools:
        assert Permissions("plan", {}).decide(tools["phone_call"], {"message": "hi"}, ctx) == "deny"


def test_a_flow_stops_where_the_user_says_no():
    from alice.reflex.loop import ReflexLoop, Refused

    pressed = []
    obs = SimpleNamespace(click=pressed.append, press_enter=lambda: pressed.append("enter"))

    def before(action, label, role):
        if label == "Delete":
            raise Refused("the user pressed Cancel")

    loop = ReflexLoop(obs, None)
    loop.before = before
    keys = {"click_1": SimpleNamespace(id=1, label="Menu", role="button"), "click_2": SimpleNamespace(id=2, label="Delete", role="button")}
    loop._act("click_1", keys, "", {}, set(), {})
    with pytest.raises(Refused):
        loop._act("click_2", keys, "", {}, set(), {})
    assert pressed == [1]


def test_esc_twice_stops_the_chat_that_works_on_the_screen_and_no_other(monkeypatch):
    from alice.app.server import AppState
    from alice.safety.killswitch import global_kill_switch

    screen, code, stopped = object(), object(), []
    app = SimpleNamespace(desktop_lock=SimpleNamespace(owners=lambda: [screen]), stop=stopped.append,
                          _open_chats=lambda: [SimpleNamespace(busy=True, ctx=screen, sid="s"), SimpleNamespace(busy=True, ctx=code, sid="c")])
    monkeypatch.setattr("alice.app.server.threading.Thread", lambda target, args, **k: SimpleNamespace(start=lambda: target(*args)))
    monkeypatch.setattr(global_kill_switch, "by_esc", False, raising=False)
    AppState._esc_twice(app)
    assert stopped == []
    monkeypatch.setattr(global_kill_switch, "by_esc", True, raising=False)
    AppState._esc_twice(app)
    assert stopped == ["s"]


def test_the_switch_that_is_off_does_not_listen(monkeypatch):
    from alice.safety import killswitch

    started = []
    monkeypatch.setattr(killswitch.global_kill_switch, "start_global_listener", lambda: started.append(1) or True)
    killswitch.listen(SimpleNamespace(data={"safety": {"kill_switch": False}}))
    assert started == []
    killswitch.listen(SimpleNamespace(data={}))
    assert started == [1]
