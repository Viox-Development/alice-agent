"""The paths of the permissions and share tools that test_permshare.py does not reach."""

from __future__ import annotations

import pytest

from alice import permissions as perm
from alice.tools.base import DANGER, READ, ToolContext, ToolError
from alice.tools.permshare import MAX_FILES, TOOLS, PermissionsTool, Share, _looks_secret
from tests.conftest import make_config


def ctx_for(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


class API:
    def __init__(self, reply=None):
        self.calls = []
        self.reply = reply if reply is not None else {"html_url": "https://gist.github.com/x/1", "files": {}}

    def post(self, path, body):
        self.calls.append((path, body))
        return self.reply


def share_ctx(workdir, reply=None):
    ctx = ctx_for(workdir)
    api = API(reply)
    ctx.state["github_api"] = api
    return ctx, api


# permissions


def test_only_apply_is_dangerous():
    tool = PermissionsTool()
    assert tool.risk_for({"action": "apply", "rules": ["x"]}) == DANGER
    assert tool.risk_for({"action": "suggest"}) == READ
    assert tool.risk_for({"action": "list"}) == READ
    assert tool.risk_for({}) == READ


def test_list_shows_a_dash_for_every_empty_kind(workdir):
    out = PermissionsTool().run(ctx_for(workdir), "list")
    assert str(workdir) in out.text
    assert out.text.splitlines()[1:] == ["allow: -", "ask: -", "deny: -"]


def test_list_shows_rules_after_apply(workdir):
    ctx = ctx_for(workdir)
    PermissionsTool().run(ctx, "apply", rules=["run_command(npm test*)", "read_file(src/*)"])
    out = PermissionsTool().run(ctx, "list")
    assert "allow: run_command(npm test*), read_file(src/*)" in out.text
    assert "ask: -" in out.text and "deny: -" in out.text


def test_suggest_with_no_history_says_so(workdir):
    out = PermissionsTool().run(ctx_for(workdir), "suggest")
    assert out.text.startswith("no suggestions")


def test_suggest_everywhere_looks_beyond_this_project(workdir, monkeypatch):
    seen = []

    def suggestions(cwd):
        seen.append(cwd)
        return [{"rule": "run_command(ls*)", "yes": 4}]

    monkeypatch.setattr(perm, "suggestions", suggestions)
    out = PermissionsTool().run(ctx_for(workdir), "suggest", everywhere=True)
    assert seen == [None]
    assert "run_command(ls*) · 4" in out.text and "apply" in out.text
    PermissionsTool().run(ctx_for(workdir), "suggest")
    assert seen[-1] == workdir


def test_suggest_lists_at_most_twenty(workdir, monkeypatch):
    rows = [{"rule": f"run_command(job{i}*)", "yes": 3} for i in range(25)]
    monkeypatch.setattr(perm, "suggestions", lambda cwd: rows)
    out = PermissionsTool().run(ctx_for(workdir), "suggest")
    assert "job19*" in out.text and "job20*" not in out.text


@pytest.mark.parametrize("rules", [None, [], ["", "   "]])
def test_apply_without_rules_is_refused(workdir, rules):
    with pytest.raises(ToolError, match="apply needs rules"):
        PermissionsTool().run(ctx_for(workdir), "apply", rules=rules)
    assert perm.project_rules(workdir) == {}


@pytest.mark.parametrize("rule", ["*", "*(*)", "*(npm test)", "(npm test)", " (x) "])
def test_apply_refuses_rules_with_no_tool_or_every_tool(workdir, rule):
    with pytest.raises(ToolError, match="rule too broad"):
        PermissionsTool().run(ctx_for(workdir), "apply", rules=[rule])


def test_apply_writes_nothing_when_one_rule_is_too_broad(workdir):
    with pytest.raises(ToolError, match="too broad"):
        PermissionsTool().run(ctx_for(workdir), "apply", rules=["run_command(npm test*)", "*"])
    assert perm.project_rules(workdir) == {}
    assert not (workdir / ".alice" / "permissions.toml").exists()


def test_apply_strips_spaces_and_reports_where(workdir):
    out = PermissionsTool().run(ctx_for(workdir), "apply", rules=["  run_command(npm test*)  ", ""])
    assert out.text.startswith("1 kural eklendi")
    assert str(workdir / ".alice" / "permissions.toml") in out.text
    assert perm.project_rules(workdir)["allow"] == ["run_command(npm test*)"]


def test_apply_the_same_rule_twice_keeps_one(workdir):
    ctx = ctx_for(workdir)
    PermissionsTool().run(ctx, "apply", rules=["run_command(npm test*)"])
    PermissionsTool().run(ctx, "apply", rules=["run_command(npm test*)"])
    assert perm.project_rules(workdir)["allow"] == ["run_command(npm test*)"]


def test_unknown_action_is_refused(workdir):
    with pytest.raises(ToolError, match="unknown action: grant"):
        PermissionsTool().run(ctx_for(workdir), "grant")


# share


def test_summary_names_the_paths():
    assert Share().summary({"paths": ["a.md", "b.md"]}) == "a.md, b.md"
    assert Share().summary({}) == ""


def test_summary_names_every_file_the_user_approves():
    paths = [f"f{i}.md" for i in range(10)]
    assert Share().summary({"paths": paths}) == ", ".join(paths)


def test_summary_says_when_the_gist_would_be_public():
    assert Share().summary({"paths": ["a.md"], "public": True}) == "a.md (public)"
    assert Share().summary({"paths": ["a.md"], "public": False}) == "a.md"


def test_more_than_ten_files_are_refused_not_cut(workdir):
    for i in range(11):
        (workdir / f"f{i}.md").write_text("x", encoding="utf-8")
    ctx, api = share_ctx(workdir)
    with pytest.raises(ToolError, match=r"at most 10 files at a time \(11 given\)"):
        Share().run(ctx, [f"f{i}.md" for i in range(11)])
    assert api.calls == []
    Share().run(ctx, [f"f{i}.md" for i in range(10)])
    assert len(api.calls[0][1]["files"]) == 10


def test_two_files_with_the_same_name_are_refused(workdir):
    for d in ("a", "b"):
        (workdir / d).mkdir()
        (workdir / d / "report.md").write_text(f"from {d}", encoding="utf-8")
    ctx, api = share_ctx(workdir)
    with pytest.raises(ToolError, match="two files are named report.md"):
        Share().run(ctx, ["a/report.md", "b/report.md"])
    assert api.calls == []


def test_the_same_file_twice_is_refused_too(workdir):
    (workdir / "a.md").write_text("x", encoding="utf-8")
    ctx, api = share_ctx(workdir)
    with pytest.raises(ToolError, match="two files are named a.md"):
        Share().run(ctx, ["a.md", "./a.md"])
    assert api.calls == []


def test_share_refuses_a_missing_file(workdir):
    ctx, api = share_ctx(workdir)
    with pytest.raises(ToolError, match="dosya yok"):
        Share().run(ctx, ["yok.md"])
    assert api.calls == []


def test_share_refuses_a_folder(workdir):
    (workdir / "dir").mkdir()
    ctx, api = share_ctx(workdir)
    with pytest.raises(ToolError, match="dosya yok"):
        Share().run(ctx, ["dir"])
    assert api.calls == []


def test_share_refuses_a_file_over_one_megabyte(workdir):
    (workdir / "big.txt").write_bytes(b"a" * 1_000_001)
    (workdir / "ok.txt").write_bytes(b"a" * 1_000_000)
    ctx, api = share_ctx(workdir)
    with pytest.raises(ToolError, match="too large.*big.txt"):
        Share().run(ctx, ["ok.txt", "big.txt"])
    assert api.calls == []


def test_share_with_no_paths_is_refused(workdir):
    ctx, api = share_ctx(workdir)
    with pytest.raises(ToolError, match="no files to share"):
        Share().run(ctx, [])
    with pytest.raises(ToolError, match="no files to share"):
        Share().run(ctx, None)
    assert api.calls == []


def test_one_secret_file_stops_the_whole_share(workdir):
    (workdir / "notes.md").write_text("hello", encoding="utf-8")
    (workdir / "config.txt").write_text("token = ghp_" + "a" * 36, encoding="utf-8")
    ctx, api = share_ctx(workdir)
    with pytest.raises(ToolError, match="config.txt contains what looks like a key"):
        Share().run(ctx, ["notes.md", "config.txt"])
    assert api.calls == []


@pytest.mark.parametrize("name", ["id_rsa", "id_ed25519", "server.pem", "tls.KEY", ".env.local"])
def test_secret_file_names_are_refused_whatever_they_hold(workdir, name):
    (workdir / name).write_text("nothing secret here", encoding="utf-8")
    ctx, api = share_ctx(workdir)
    with pytest.raises(ToolError, match="not shared"):
        Share().run(ctx, [name])
    assert api.calls == []


def test_looks_secret_passes_plain_text(tmp_path):
    p = tmp_path / "report.md"
    assert _looks_secret(p, "# Report\nall good") is False
    assert _looks_secret(p, "-----BEGIN OPENSSH PRIVATE KEY-----") is True


def test_public_gist_with_the_file_names_as_title(workdir):
    (workdir / "a.md").write_text("# A", encoding="utf-8")
    (workdir / "b.py").write_text("print(1)", encoding="utf-8")
    ctx, api = share_ctx(workdir, {"html_url": "https://gist.github.com/x/2",
                                   "files": {"a.md": {"raw_url": "https://gist.githubusercontent.com/x/2/raw/a.md"}}})
    out = Share().run(ctx, ["a.md", "b.py"], public=True)
    path, body = api.calls[0]
    assert path == "/gists"
    assert body == {"description": "a.md, b.py", "public": True,
                    "files": {"a.md": {"content": "# A"}, "b.py": {"content": "print(1)"}}}
    assert "Shared (public): https://gist.github.com/x/2" in out.text
    assert "sayfa olarak" not in out.text  # only HTML gets a preview address
    assert out.text.endswith("To delete it: Delete on the Gist page on GitHub.")


def test_html_without_a_raw_address_gets_no_preview(workdir):
    (workdir / "page.HTM").write_text("<p>x</p>", encoding="utf-8")
    ctx, _ = share_ctx(workdir, {"html_url": "https://gist.github.com/x/3", "files": {"page.HTM": {}}})
    out = Share().run(ctx, ["page.HTM"], title="Page")
    assert "sayfa olarak" not in out.text


def test_html_preview_for_an_uppercase_extension(workdir):
    (workdir / "page.HTML").write_text("<p>x</p>", encoding="utf-8")
    raw = "https://gist.githubusercontent.com/x/4/raw/page.HTML"
    ctx, _ = share_ctx(workdir, {"html_url": "https://gist.github.com/x/4", "files": {"page.HTML": {"raw_url": raw}}})
    out = Share().run(ctx, ["page.HTML"])
    assert "page.HTML sayfa olarak: https://gistcdn.githack.com/x/4/raw/page.HTML" in out.text


def test_a_reply_without_an_address_still_reports(workdir):
    (workdir / "a.md").write_text("# A", encoding="utf-8")
    ctx, _ = share_ctx(workdir, {})
    out = Share().run(ctx, ["a.md"])
    assert out.text.splitlines()[0] == "Shared (secret, anyone with the link can see it): "


def test_binary_bytes_are_replaced_not_fatal(workdir):
    (workdir / "data.bin").write_bytes(b"ok \xff\xfe end")
    ctx, api = share_ctx(workdir)
    Share().run(ctx, ["data.bin"])
    assert api.calls[0][1]["files"]["data.bin"]["content"] == "ok �� end"


def test_absolute_paths_are_shared_by_name(workdir, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "x.txt").write_text("x", encoding="utf-8")
    ctx, api = share_ctx(workdir)
    Share().run(ctx, [str(other / "x.txt")])
    assert list(api.calls[0][1]["files"]) == ["x.txt"]


def test_file_limit_matches_the_description():
    assert MAX_FILES == 10 and "at most 10" in Share.parameters["properties"]["paths"]["description"]


def test_tools_list():
    assert [t.name for t in TOOLS] == ["permissions", "share"]
    assert Share().risk == "send" and PermissionsTool().risk == READ
