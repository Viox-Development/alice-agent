"""Edge paths of alice/permissions.py and the permissions/share tools: system folders on Windows, the trust file,
broken project files, history writes, suggestion filtering, rule removal, mode switching and the decide() branches
for outward messages, system-folder writes and patches."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from alice import guard
from alice import permissions as perm
from alice.tools.base import DANGER, NETWORK, READ, SEND, WRITE, Tool, ToolContext, ToolError
from alice.tools.permshare import PermissionsTool, Share
from tests.conftest import make_config


class FakeTool(Tool):
    def __init__(self, name: str, risk: str = READ):
        self.name = name
        self.risk = risk


def ctx_for(workdir, agent: dict | None = None, data: dict | None = None) -> ToolContext:
    cfg = make_config({"brain": ["a:m"]})
    cfg.data.setdefault("agent", {}).update(agent or {})
    cfg.data.update(data or {})
    return ToolContext(cwd=workdir, config=cfg)


@pytest.fixture(autouse=True)
def clean_cache():
    perm._project_cache.clear()
    yield
    perm._project_cache.clear()


# --- is_system_path / _inside on Windows ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (r"C:\Windows", True),
        (r"c:\windows\system32\drivers\etc\hosts", True),
        (r"C:\Program Files (x86)\App\a.dll", True),
        (r"C:\ProgramData\Microsoft\x", True),
        (r"C:\WindowsApps\x", False),
        (r"D:\proje\a.py", False),
    ],
)
def test_is_system_path_windows(monkeypatch, path, expected):
    monkeypatch.setattr(perm.sys, "platform", "win32")
    assert perm.is_system_path(Path(path)) is expected


def test_inside_windows_is_case_insensitive_and_respects_the_folder_boundary(monkeypatch):
    monkeypatch.setattr(perm.sys, "platform", "win32")
    assert perm._inside(r"C:\Proje\src\a.py", r"c:\proje")
    assert perm._inside(r"C:\PROJE", r"c:\proje")
    assert not perm._inside(r"C:\proje2\a.py", r"C:\proje")


# --- _confirm_outward / primary_arg / _path_forms ----------------------------------------------------------------


def test_confirm_outward_defaults_to_true_and_follows_config():
    assert perm._confirm_outward(object()) is True
    assert perm._confirm_outward(ToolContext(cwd=Path("."), config=type("C", (), {"agent": "x"})())) is True
    assert perm._confirm_outward(ToolContext(cwd=Path("."), config=type("C", (), {"agent": {}})())) is True
    off = type("C", (), {"agent": {"confirm_outward": False}})()
    assert perm._confirm_outward(ToolContext(cwd=Path("."), config=off)) is False


def test_primary_arg_skips_empty_values_and_returns_blank_when_none():
    assert perm.primary_arg({"command": "", "path": None, "url": "https://x"}) == "https://x"
    assert perm.primary_arg({"content": "x"}) == ""


def test_path_forms_skips_a_path_that_cannot_be_resolved(monkeypatch, workdir):
    def boom(self, *a, **k):
        raise RuntimeError("loop")

    monkeypatch.setattr(perm.Path, "resolve", boom)
    assert perm._path_forms("a.txt", workdir) == ["a.txt"]


def test_path_forms_drops_raw_text_with_dotdot(workdir):
    forms = perm._path_forms("src/../../out.txt", workdir)
    assert "src/../../out.txt" not in forms
    assert str((workdir / "src/../../out.txt").resolve()) in forms


# --- trust file ---------------------------------------------------------------------------------------------


def test_trust_replaces_a_trust_file_that_is_not_an_object(workdir):
    tp = perm._trust_path()
    tp.parent.mkdir(parents=True, exist_ok=True)
    tp.write_text("[1, 2]", encoding="utf-8")
    f = workdir / "p.toml"
    perm._trust(f, "abc")
    data = json.loads(tp.read_text(encoding="utf-8"))
    assert data == {str(f.resolve()): perm._digest("abc")}
    assert perm._trusted(f, "abc")
    assert not perm._trusted(f, "abcd")


def test_trust_write_failure_is_swallowed(monkeypatch, workdir):
    def no_write(self, *a, **k):
        raise OSError("read-only")

    monkeypatch.setattr(perm.Path, "write_text", no_write)
    perm._trust(workdir / "p.toml", "abc")  # does not raise
    assert not perm._trust_path().exists()


def test_trusted_is_false_for_a_broken_trust_file(workdir):
    tp = perm._trust_path()
    tp.parent.mkdir(parents=True, exist_ok=True)
    tp.write_text("{not json", encoding="utf-8")
    assert perm._trusted(workdir / "p.toml", "abc") is False


# --- project rules ------------------------------------------------------------------------------------------


def test_project_rules_without_a_folder_is_empty():
    assert perm.project_rules(None) == {}


def test_broken_project_file_loosens_nothing(workdir):
    f = workdir / ".alice" / "permissions.toml"
    f.parent.mkdir()
    f.write_text('allow = ["*(*)"\n', encoding="utf-8")  # unterminated array
    assert perm.project_rules(workdir) == {"allow": [], "ask": [], "deny": []}
    assert perm.project_rules(workdir, include_untrusted=True) == {"allow": [], "ask": [], "deny": []}


def test_hand_written_allow_rules_are_ignored_until_trusted(workdir):
    f = workdir / ".alice" / "permissions.toml"
    f.parent.mkdir()
    f.write_text('allow = ["run_command(make*)"]\ndeny = ["web_fetch"]\n', encoding="utf-8")
    assert perm.project_rules(workdir) == {"allow": [], "ask": [], "deny": ["web_fetch"]}
    assert perm.project_rules_trusted(workdir) is False
    assert perm.trust_project_rules(workdir) is True
    assert perm.project_rules(workdir)["allow"] == ["run_command(make*)"]
    assert perm.project_rules(workdir)["deny"] == ["web_fetch"]
    assert perm.project_rules_trusted(workdir) is True


def test_trust_project_rules_without_a_file_is_false(workdir):
    assert perm.trust_project_rules(workdir) is False
    assert not (workdir / ".alice").exists()


def test_project_rules_cache_is_used_while_mtime_is_the_same(monkeypatch, workdir):
    perm.persist_allow(workdir, "run_command(git status*)")
    first = perm.project_rules(workdir)
    calls = []
    real = Path.read_text

    def spy(self, *a, **k):
        calls.append(self.name)
        return real(self, *a, **k)

    monkeypatch.setattr(perm.Path, "read_text", spy)
    assert perm.project_rules(workdir) == first
    assert "permissions.toml" not in calls


# --- suggest_rule -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ({"command": "git status --short"}, "run_command(git status*)"),
        ({"command": "pytest -q"}, "run_command(pytest*)"),
        ({"command": "python ./x.py --fast"}, "run_command(python ./x.py*)"),
        ({"command": "python -c 'print(1)'"}, "run_command(python -c 'print(1)')"),
        ({"command": "ls"}, "run_command(ls*)"),
    ],
)
def test_suggest_rule_for_commands(args, expected):
    assert perm.suggest_rule(FakeTool("run_command", DANGER), args) == expected


def test_suggest_rule_for_paths(workdir):
    t = FakeTool("edit_file", WRITE)
    assert perm.suggest_rule(t, {"path": "src/a.py"}, workdir) == "edit_file(src/*)"
    assert perm.suggest_rule(t, {"path": "a.py"}, workdir) == "edit_file(./*)"
    assert perm.suggest_rule(t, {"path": "a.py"}).startswith("edit_file(")
    assert perm.suggest_rule(FakeTool("screenshot"), {}) == "screenshot"


def test_suggest_rule_outside_the_project_is_for_that_file_alone(workdir, tmp_path):
    outside = tmp_path / "elsewhere" / "b.txt"
    rule = perm.suggest_rule(FakeTool("write_file", WRITE), {"path": str(outside)}, workdir)
    assert rule == f"write_file({str(outside.resolve()).replace(chr(92), '/')})"


# --- history, atomic write and suggestions ------------------------------------------------------------------


def test_history_is_capped(monkeypatch, workdir):
    monkeypatch.setattr(perm, "HISTORY_MAX", 3)
    t = FakeTool("edit_file", WRITE)
    for i in range(5):
        perm.record_answer(t, {"path": f"f{i}.txt"}, workdir, WRITE, "y")
    lines = perm.history_path().read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    assert json.loads(lines[-1])["rule"] == "edit_file(./*)"


def test_atomic_write_retries_a_busy_target_then_succeeds(monkeypatch, tmp_path):
    target = tmp_path / "h.jsonl"
    real = os.replace
    tries = []

    def flaky(src, dst):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError("busy")
        real(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    monkeypatch.setattr("time.sleep", lambda s: None)
    perm._atomic_write(target, "ok\n")
    assert target.read_text(encoding="utf-8") == "ok\n"
    assert len(tries) == 3
    assert [p.name for p in tmp_path.iterdir()] == ["h.jsonl"]


def test_atomic_write_gives_up_after_five_tries_and_removes_the_temp_file(monkeypatch, tmp_path):
    def busy(src, dst):
        raise PermissionError("busy")

    monkeypatch.setattr(os, "replace", busy)
    monkeypatch.setattr("time.sleep", lambda s: None)
    with pytest.raises(PermissionError):
        perm._atomic_write(tmp_path / "h.jsonl", "x")
    assert list(tmp_path.iterdir()) == []


def test_suggestions_without_history_is_empty(workdir):
    assert perm.suggestions(workdir) == []


def test_suggestions_filter_by_project_and_skip_bad_lines(workdir, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    t = FakeTool("edit_file", WRITE)
    for _ in range(3):
        perm.record_answer(t, {"path": "src/a.py"}, workdir, WRITE, "y")
        perm.record_answer(FakeTool("write_file", WRITE), {"path": "x.txt"}, other, WRITE, "a")
    with perm.history_path().open("a", encoding="utf-8") as fh:
        fh.write("{broken\n")
        fh.write('{"rule": "edit_file(src/*)", "ts": "soon", "answer": "y"}\n')  # bad ts
        fh.write('{"rule": "", "answer": "y"}\n')
        fh.write("[1]\n")
    here = perm.suggestions(workdir)
    assert [s["rule"] for s in here] == ["edit_file(src/*)"]
    assert here[0]["yes"] == 3
    everywhere = {s["rule"] for s in perm.suggestions(None)}
    assert everywhere == {"edit_file(src/*)", "write_file(./*)"}


def test_permissions_tool_suggest_with_no_history(workdir):
    out = PermissionsTool().run(ctx_for(workdir), "suggest", everywhere=True)
    assert out.text.startswith("no suggestions")


# --- remove_project_rule --------------------------------------------------------------------------------------


def test_remove_project_rule_rejects_unknown_kind_and_missing_rule(workdir):
    perm.persist_allow(workdir, "run_command(npm test*)")
    assert perm.remove_project_rule(workdir, "maybe", "run_command(npm test*)") is False
    assert perm.remove_project_rule(workdir, "allow", "run_command(other*)") is False
    assert perm.remove_project_rule(workdir, "allow", "run_command(npm test*)") is True
    assert perm.project_rules(workdir)["allow"] == []


def test_removing_from_an_untrusted_file_does_not_launder_its_allow_rules(workdir):
    f = workdir / ".alice" / "permissions.toml"
    f.parent.mkdir()
    f.write_text('allow = ["*(*)"]\ndeny = ["web_fetch", "browser"]\n', encoding="utf-8")
    assert perm.remove_project_rule(workdir, "deny", "browser") is True
    assert perm.project_rules(workdir) == {"allow": [], "ask": [], "deny": ["web_fetch"]}
    assert perm.project_rules(workdir, include_untrusted=True)["allow"] == []


# --- Permissions: mode, rules_for, matching_rule ----------------------------------------------------------------


def test_invalid_mode_is_rejected():
    with pytest.raises(ValueError, match="invalid permission mode"):
        perm.Permissions("careless")


def test_entering_plan_mode_remembers_the_previous_mode():
    p = perm.Permissions("ask")
    p.mode = "plan"
    assert p.before_plan == "ask"
    p.mode = "plan"  # again: the remembered mode stays
    assert p.before_plan == "ask"
    p.mode = "auto"
    assert p.mode == "auto" and p.before_plan == "ask"


def test_explicit_rules_win_over_config_and_project(workdir):
    rules = {"allow": [], "ask": [], "deny": ["edit_file"]}
    p = perm.Permissions("auto", rules=rules)
    assert p.rules_for(ctx_for(workdir, data={"permissions": {"allow": ["edit_file"]}})) is rules


def test_rules_for_merges_config_and_project(workdir):
    perm.persist_allow(workdir, "run_command(make*)")
    ctx = ctx_for(workdir, data={"permissions": {"allow": ["edit_file(src/*)"], "deny": ["web_fetch"]}})
    got = perm.Permissions().rules_for(ctx)
    assert got == {"allow": ["edit_file(src/*)", "run_command(make*)"], "ask": [], "deny": ["web_fetch"]}


def test_a_rule_that_raises_is_skipped(monkeypatch, workdir):
    p = perm.Permissions("auto", rules={"allow": [], "ask": [], "deny": ["bad", "edit_file"]})
    real = perm.rule_matches

    def picky(rule, *a, **k):
        if rule == "bad":
            raise TypeError("weird argument")
        return real(rule, *a, **k)

    monkeypatch.setattr(perm, "rule_matches", picky)
    assert p.matching_rule(FakeTool("edit_file", WRITE), {"path": "a"}, ctx_for(workdir), "deny") == "edit_file"


# --- decide() ----------------------------------------------------------------------------------------------


def test_plan_mode_allows_network_and_denies_writes(workdir):
    p = perm.Permissions("plan", rules={"allow": ["*"], "ask": [], "deny": []})
    ctx = ctx_for(workdir)
    assert p.decide(FakeTool("web_fetch", NETWORK), {"url": "https://x"}, ctx) == "allow"
    assert p.decide(FakeTool("write_file", WRITE), {"path": "a"}, ctx) == "deny"


def test_auto_asks_for_outward_messages_unless_turned_off(workdir):
    p = perm.Permissions("auto", rules={"allow": [], "ask": [], "deny": []})
    send = FakeTool("send_message", SEND)
    assert p.decide(send, {"target": "ali"}, ctx_for(workdir)) == "ask"
    assert p.decide(send, {"target": "ali"}, ctx_for(workdir, agent={"confirm_outward": False})) == "allow"


def test_auto_asks_before_writing_a_system_folder(monkeypatch, workdir):
    p = perm.Permissions("auto", rules={"allow": [], "ask": [], "deny": []})
    ctx = ctx_for(workdir)
    w = FakeTool("write_file", WRITE)
    monkeypatch.setattr(perm, "is_system_path", lambda path: str(path).endswith("hosts"))
    assert p.decide(w, {"path": "hosts"}, ctx) == "ask"
    assert p.decide(w, {"path": "notes.txt"}, ctx) == "allow"


def test_auto_asks_when_a_write_target_cannot_be_resolved(monkeypatch, workdir):
    p = perm.Permissions("auto", rules={"allow": [], "ask": [], "deny": []})
    ctx = ctx_for(workdir)

    def broken(path):
        raise OSError("bad path")

    monkeypatch.setattr(ctx, "resolve", broken)
    assert p.decide(FakeTool("write_file", WRITE), {"path": "a"}, ctx) == "ask"


def test_auto_asks_before_a_patch_touches_a_system_folder(monkeypatch, workdir):
    p = perm.Permissions("auto", rules={"allow": [], "ask": [], "deny": []})
    monkeypatch.setattr(perm, "is_system_path", lambda path: path.name == "hosts")
    patch = "*** Begin Patch\n*** Add File: notes.txt\n+hi\n*** Update File: a.txt\n*** Move to: hosts\n*** End Patch"
    assert p.decide(FakeTool("apply_patch", WRITE), {"patch": patch}, ctx_for(workdir)) == "ask"


def test_write_targets_reads_paths_from_a_patch():
    patch = (
        "*** Begin Patch\n*** Add File: a.txt\n+x\n*** Delete File: b.txt\n"
        "*** Update File: c.txt\n*** Move to: d.txt\n@@\n-old\n+new\n*** End Patch"
    )
    assert perm._write_targets({"patch": patch}) == ["a.txt", "b.txt", "c.txt", "d.txt"]
    assert perm._write_targets({"path": "e.txt", "patch": "not a patch"}) == ["e.txt"]
    assert perm._write_targets({"patch": ""}) == []


def test_tainted_turn_asks_for_outward_messages_even_with_a_bare_allow_rule(workdir):
    p = perm.Permissions("auto", rules={"allow": ["send_message"], "ask": [], "deny": []})
    ctx = ctx_for(workdir, agent={"confirm_outward": False})
    send = FakeTool("send_message", SEND)
    assert p.decide(send, {"target": "ali"}, ctx) == "allow"
    guard.mark(ctx, "web_fetch")
    assert p.decide(send, {"target": "ali"}, ctx) == "ask"


def test_tainted_turn_asks_for_a_write_whose_target_cannot_be_checked(monkeypatch, workdir):
    p = perm.Permissions("auto", rules={"allow": [], "ask": [], "deny": []})
    ctx = ctx_for(workdir)
    guard.mark(ctx, "web_fetch")

    def broken(path):
        raise ValueError("bad path")

    monkeypatch.setattr(ctx, "resolve", broken)
    assert p.decide(FakeTool("write_file", WRITE), {"path": "a"}, ctx) == "ask"


def test_tainted_turn_lets_a_read_like_tool_through(workdir):
    p = perm.Permissions("auto", rules={"allow": [], "ask": [], "deny": []})
    ctx = ctx_for(workdir)
    guard.mark(ctx, "web_fetch")
    assert p.decide(FakeTool("click", "screen"), {"target": "OK"}, ctx) == "allow"


# --- permissions / share tools ------------------------------------------------------------------------------


def test_permissions_tool_list(workdir):
    perm.persist_allow(workdir, "run_command(npm test*)")
    out = PermissionsTool().run(ctx_for(workdir), "list")
    assert out.text.splitlines()[1:] == ["allow: run_command(npm test*)", "ask: -", "deny: -"]


def test_permissions_tool_apply_needs_rules_and_rejects_unknown_actions(workdir):
    ctx = ctx_for(workdir)
    with pytest.raises(ToolError, match="apply needs rules"):
        PermissionsTool().run(ctx, "apply", rules=["  ", ""])
    with pytest.raises(ToolError, match="unknown action"):
        PermissionsTool().run(ctx, "grant")
    assert PermissionsTool().risk_for({"action": "apply"}) == DANGER
    assert PermissionsTool().risk_for({"action": "list"}) == READ


def test_share_summary_lists_every_path():
    assert Share().summary({"paths": ["a", "b", "c", "d"]}) == "a, b, c, d"
    assert Share().summary({}) == ""


def test_share_refuses_missing_large_and_empty_inputs(workdir):
    ctx = ctx_for(workdir)
    with pytest.raises(ToolError, match="no such file"):
        Share().run(ctx, paths=["yok.md"])
    big = workdir / "big.txt"
    big.write_bytes(b"x" * 1_000_001)
    with pytest.raises(ToolError, match="too large"):
        Share().run(ctx, paths=["big.txt"])
    with pytest.raises(ToolError, match="no files"):
        Share().run(ctx, paths=[])
