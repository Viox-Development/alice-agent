"""Tools missing from Claude Code: notify, enter_plan_mode, mcp_resources, code_intel."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from alice.tools import ToolContext, builtin_tools
from alice.tools.agentkit import CodeIntel, EnterPlanMode, McpResources, Notify
from alice.tools.base import ToolError
from tests.conftest import make_config


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


def test_new_tools_are_registered_and_grouped():
    from alice.tools.groups import GROUPS

    names = {t.name for t in builtin_tools()}
    assert {"notify", "enter_plan_mode", "mcp_resources", "code_intel"} <= names
    grouped = set().union(*(g[0] for g in GROUPS.values()))
    assert {"notify", "enter_plan_mode", "mcp_resources", "code_intel"} <= grouped


def test_notify_goes_through_the_core_notifier_and_respects_muting(ctx, monkeypatch):
    from alice.core import notify as nt

    sent = []

    class Hub:
        allow = True

        def send(self, n):
            sent.append(n)
            return self.allow

    hub = Hub()
    monkeypatch.setattr(nt, "ACTIVE", hub)
    assert Notify().run(ctx, "Testler bitti", "142 test geçti").text == "notification sent"
    assert sent[0].title == "Testler bitti" and sent[0].kind == "task"
    hub.allow = False
    assert "muted" in Notify().run(ctx, "x").text


def test_enter_plan_mode_switches_and_exit_can_return(ctx):
    perms = SimpleNamespace(mode="auto")
    ctx.state["agent"] = SimpleNamespace(permissions=perms, is_child=False)
    assert "Switched to plan mode" in EnterPlanMode().run(ctx, "üç modül değişecek").text
    assert perms.mode == "plan"
    assert "already in plan mode" in EnterPlanMode().run(ctx).text
    ctx.state["agent"] = SimpleNamespace(permissions=perms, is_child=True)
    with pytest.raises(ToolError):
        EnterPlanMode().run(ctx)


def test_mcp_resources_list_and_read(ctx):
    class Srv:
        name = "docs"

        def list_resources(self):
            return [{"uri": "file:///a.md", "name": "A", "mimeType": "text/markdown", "description": "ilk belge"}]

        def read_resource(self, uri):
            return {"contents": [{"uri": uri, "text": "# A\nmerhaba"}]}

    tool = McpResources()
    with pytest.raises(ToolError, match="no MCP servers"):
        tool.run(ctx, "list")
    ctx.state["mcp_servers"] = [Srv()]
    assert "file:///a.md — A [text/markdown]: ilk belge" in tool.run(ctx, "list").text
    assert tool.run(ctx, "read", uri="file:///a.md").text == "# A\nmerhaba"
    assert tool.untrusted


def test_code_intel_symbols_definition_references(ctx, workdir):
    (workdir / "pkg").mkdir()
    (workdir / "pkg" / "core.py").write_text(
        "LIMIT = 3\n\n\nclass Loader:\n    def load(self, path):\n        return read_config(path)\n\n\n"
        "def read_config(path):\n    return path\n", encoding="utf-8")
    (workdir / "app.ts").write_text("export function readConfig(p: string) { return p }\n"
                                    "export interface Settings { a: number }\n", encoding="utf-8")
    tool = CodeIntel()
    syms = tool.run(ctx, "symbols", paths=["pkg/core.py", "app.ts"]).text
    assert "4: class Loader" in syms and "5: def Loader.load(self, path)" in syms and "9: def read_config(path)" in syms
    assert "1: function readConfig" in syms and "2: interface Settings" in syms
    d = tool.run(ctx, "definition", symbol="read_config").text
    assert "core.py:9:" in d and "core.py:6:" not in d  # a definition, not a usage
    r = tool.run(ctx, "references", symbol="read_config").text
    assert "core.py:6:" in r and "core.py:9:" in r
    with pytest.raises(ToolError):
        tool.run(ctx, "definition", symbol="a b")
    assert tool.risk_for({"action": "diagnostics"}) == "exec" and tool.risk_for({"action": "symbols"}) == "read"


def test_code_intel_diagnostics_reports_syntax_and_data_errors(ctx, workdir):
    (workdir / "bad.py").write_text("def f(:\n    pass\n", encoding="utf-8")
    (workdir / "ok.json").write_text('{"a": 1}', encoding="utf-8")
    (workdir / "bad.json").write_text('{"a": 1,}', encoding="utf-8")
    out = CodeIntel().run(ctx, "diagnostics", paths=["bad.py", "ok.json", "bad.json", "yok.py"]).text
    assert "bad.py:1" in out and "syntax" in out
    assert "## ok.json (json)\nno problems" in out and "## bad.json (json)\nbad.json:" in out
    assert "file not found" in out


def test_advisor_sees_conversation_and_uses_configured_model(tmp_path):
    from types import SimpleNamespace

    from alice.tools.agentkit import Advisor
    from alice.tools.base import ToolContext, ToolError

    calls = []

    class R:
        def chat(self, role, messages, **kw):
            calls.append((role, messages))
            return SimpleNamespace(text="B seçeneği daha güvenli.")

    agent = SimpleNamespace(messages=[{"role": "system", "content": "s"}, {"role": "user", "content": "A mı B mi?"},
                                      {"role": "assistant", "content": "", "tool_calls": [{"id": "1"}]}])
    cfg = make_config({"brain": ["a:m"]})
    ctx = ToolContext(cwd=tmp_path, config=cfg, router=R())
    ctx.state["agent"] = agent
    with pytest.raises(ToolError, match="no advisor model is set"):
        Advisor().run(ctx, "hangisi?")
    cfg.data["agent"]["advisor"] = "a:big"
    out = Advisor().run(ctx, "hangisi?").text
    assert "B seçeneği" in out and calls[-1][0] == "a:big"
    sent = calls[-1][1]
    assert sent[1]["content"] == "A mı B mi?" and not sent[-2].get("tool_calls")  # half-finished call step is not sent
    assert "Question: hangisi?" in sent[-1]["content"]


# ---------------------------------------------------------------------------------------------------- code_intel internals
# The checkers (ruff, pyright, tsc, node, go, cargo, rg) are faked: tests never run real programs.
import subprocess  # noqa: E402

from alice.tools import agentkit as ak  # noqa: E402


def _which(*present):
    return lambda name: f"/fake/bin/{name}" if name in present else None


@pytest.fixture
def runs(monkeypatch):
    """Fakes `_run`: answers by argv[0]'s name and records every call."""
    calls, replies = [], {}

    def fake(argv, cwd, timeout=120):
        calls.append((list(argv), cwd, timeout))
        key = "ruff" if "ruff" in argv else ak.Path(argv[0]).name
        return replies.get(key, (127, f"{argv[0]} not found"))

    monkeypatch.setattr(ak, "_run", fake)
    fake.calls, fake.replies = calls, replies
    return fake


def test_run_maps_missing_program_and_timeout(monkeypatch, tmp_path):
    def missing(*a, **k):
        raise FileNotFoundError

    def slow(argv, **k):
        raise subprocess.TimeoutExpired(argv, k["timeout"])

    monkeypatch.setattr(ak.subprocess, "run", missing)
    assert ak._run(["nothere"], tmp_path) == (127, "nothere not found")
    monkeypatch.setattr(ak.subprocess, "run", slow)
    assert ak._run(["sleepy"], tmp_path, timeout=3) == (124, "sleepy did not finish within 3 s")


def test_run_joins_stdout_and_stderr(monkeypatch, tmp_path):
    monkeypatch.setattr(ak.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="out\n",
                                                                              stderr="err\n"))
    assert ak._run(["x"], tmp_path) == (1, "out\n\nerr")
    monkeypatch.setattr(ak.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout="only\n",
                                                                              stderr="  \n"))
    assert ak._run(["x"], tmp_path) == (0, "only")


def test_search_python_fallback_skips_vendor_dirs_and_respects_limit(monkeypatch, tmp_path):
    monkeypatch.setattr(ak.shutil, "which", _which())
    (tmp_path / "a.py").write_text("x = target\ntargets = 1\ny = target\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("target\n", encoding="utf-8")  # not a code file
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "dep.js").write_text("target()\n", encoding="utf-8")
    hits = ak._search(tmp_path, "", word="target")
    assert [(p.name, ln) for p, ln, _ in hits] == [("a.py", 1), ("a.py", 3)]  # whole words only
    assert [h[1] for h in ak._search(tmp_path, r"^targets\b")] == [2]
    assert len(ak._search(tmp_path, "target", limit=1)) == 1


def test_search_python_fallback_skips_unreadable_files(monkeypatch, tmp_path):
    monkeypatch.setattr(ak.shutil, "which", _which())
    (tmp_path / "a.py").write_text("hit\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("hit\n", encoding="utf-8")
    real = ak.Path.read_text

    def read_text(self, *a, **k):
        if self.name == "a.py":
            raise OSError("locked")
        return real(self, *a, **k)

    monkeypatch.setattr(ak.Path, "read_text", read_text)
    assert [p.name for p, _, _ in ak._search(tmp_path, "hit")] == ["b.py"]


def test_code_files_stops_at_limit(tmp_path):
    for i in range(5):
        (tmp_path / f"m{i}.py").write_text("", encoding="utf-8")
    assert len(ak._code_files(tmp_path, limit=3)) == 3


def test_search_with_ripgrep_parses_output_and_filters_non_code(monkeypatch, runs, tmp_path):
    monkeypatch.setattr(ak.shutil, "which", _which("rg"))
    runs.replies["rg"] = (0, "src/a.py:3:  def f():\nREADME.md:1:f here\nnot a match line\nsrc/b.ts:10:f()")
    hits = ak._search(tmp_path, r"def\s+f", limit=120)
    assert hits == [(tmp_path / "src/a.py", 3, "def f():"), (tmp_path / "src/b.ts", 10, "f()")]
    argv, cwd, timeout = runs.calls[-1]
    assert argv[0] == "/fake/bin/rg" and argv[-3:] == ["-e", r"def\s+f", "."] and cwd == tmp_path and timeout == 60
    ak._search(tmp_path, "", word="f")
    assert runs.calls[-1][0][-4:] == ["-w", "-F", "f", "."]  # a word is searched literally
    assert len(ak._search(tmp_path, "x", limit=1)) == 1


def test_regex_symbols_typescript_and_go(tmp_path):
    ts = tmp_path / "app.ts"
    ts.write_text("export default class App {}\nexport const LIMIT = 3\nfunction* gen() {}\n"
                  "export enum Color { Red }\ntype Id = string\nfunction f() {\n  const inner = 1\n}\n",
                  encoding="utf-8")
    assert ak._regex_symbols(ts) == ["1: class App", "2: const LIMIT", "3: function* gen", "4: enum Color",
                                     "5: type Id", "6: function f"]  # indented consts are locals, not symbols
    go = tmp_path / "main.go"
    go.write_text("package main\n\ntype Server struct{}\n\nfunc (s *Server) Start() error {\n\treturn nil\n}\n\n"
                  "func main() {}\n", encoding="utf-8")
    assert ak._regex_symbols(go) == ["3: type Server", "5: func Start", "9: func main"]


def test_diagnose_python_clean_uses_ruff_and_pyright(monkeypatch, runs, tmp_path):
    f = tmp_path / "m.py"
    f.write_text("import os\n", encoding="utf-8")
    monkeypatch.setattr(ak.shutil, "which", _which("pyright"))
    runs.replies["ruff"] = (1, f"{f}:1:8: F401 `os` imported but unused\nFound 1 error.")
    runs.replies["pyright"] = (1, "No configuration file found.\n" + json.dumps({"generalDiagnostics": [
        {"severity": "error", "message": "bad type", "range": {"start": {"line": 0}}},
        {"severity": "information", "message": "ignored"},
        {"severity": "warning", "message": "careful", "range": {"start": {"line": 4}}}]}))
    used, found = ak._diagnose(f, tmp_path)
    assert used == "python, ruff, pyright"
    assert found == [f"{f}:1:8: F401 `os` imported but unused", "m.py:1: error: bad type", "m.py:5: warning: careful"]
    pyright_call = runs.calls[-1]
    assert pyright_call[0] == ["/fake/bin/pyright", "--outputjson", str(f)] and pyright_call[2] == 180


def test_diagnose_python_without_ruff_or_pyright(monkeypatch, runs, tmp_path):
    f = tmp_path / "m.py"
    f.write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(ak.shutil, "which", _which())
    assert ak._diagnose(f, tmp_path) == ("python", [])  # ruff missing: 127
    runs.replies["ruff"] = (1, "python: No module named ruff")
    assert ak._diagnose(f, tmp_path) == ("python", [])


def test_diagnose_tolerates_malformed_pyright_output(monkeypatch, runs, tmp_path):
    f = tmp_path / "m.pyi"
    f.write_text("x: int\n", encoding="utf-8")
    monkeypatch.setattr(ak.shutil, "which", _which("basedpyright"))
    runs.replies["ruff"] = (0, "All checks passed!")
    runs.replies["basedpyright"] = (1, "crashed {not json")
    assert ak._diagnose(f, tmp_path) == ("python, ruff, basedpyright", [])
    runs.replies["basedpyright"] = (1, json.dumps({"generalDiagnostics": [{"severity": "error"}]}))
    assert ak._diagnose(f, tmp_path) == ("python, ruff, basedpyright", ["m.pyi:1: error: "])  # no range: line 1


def test_diagnose_typescript_with_project_tsc(monkeypatch, runs, tmp_path):
    (tmp_path / "tsconfig.json").write_text("{}", encoding="utf-8")
    (tmp_path / "node_modules" / ".bin").mkdir(parents=True)
    (tmp_path / "node_modules" / ".bin" / "tsc").write_text("", encoding="utf-8")
    (tmp_path / "src").mkdir()
    f = tmp_path / "src" / "app.ts"
    f.write_text("let x: number = 'a'\n", encoding="utf-8")
    monkeypatch.setattr(ak.shutil, "which", _which("npx"))
    runs.replies["npx"] = (2, "src/app.ts(1,5): error TS2322: Type 'string' is not assignable\n"
                              "src/other.ts(3,1): error TS1: elsewhere\nsrc/app.ts: note only")
    used, found = ak._diagnose(f, tmp_path)
    assert used == "tsc" and found == ["src/app.ts(1,5): error TS2322: Type 'string' is not assignable"]
    argv, cwd, timeout = runs.calls[-1]
    assert argv[-2:] == ["-p", str(tmp_path / "tsconfig.json")] and cwd == tmp_path and timeout == 240


def test_diagnose_javascript_falls_back_to_node_check(monkeypatch, runs, tmp_path):
    f = tmp_path / "app.js"
    f.write_text("function (\n", encoding="utf-8")
    monkeypatch.setattr(ak.shutil, "which", _which("node", "npx"))  # no tsconfig: no tsc
    runs.replies["node"] = (1, "SyntaxError: Unexpected token")
    assert ak._diagnose(f, tmp_path) == ("node --check", ["SyntaxError: Unexpected token"])
    runs.replies["node"] = (0, "")
    assert ak._diagnose(f, tmp_path) == ("node --check", [])
    monkeypatch.setattr(ak.shutil, "which", _which())
    assert ak._diagnose(f, tmp_path) == ("", [])  # no node: no checker
    assert ak._diagnose(tmp_path / "app.tsx", tmp_path) == ("", [])  # TS without tsc isn't checked by node


def test_diagnose_go_and_rust_keep_only_lines_for_the_file(monkeypatch, runs, tmp_path):
    monkeypatch.setattr(ak.shutil, "which", _which("go", "cargo"))
    (tmp_path / "pkg").mkdir()
    go = tmp_path / "pkg" / "main.go"
    runs.replies["go"] = (1, "# pkg\n./main.go:4:2: unreachable code\n./other.go:1:1: elsewhere")
    assert ak._diagnose(go, tmp_path) == ("go vet", ["./main.go:4:2: unreachable code"])
    assert runs.calls[-1][1] == tmp_path / "pkg"
    rs = tmp_path / "pkg" / "lib.rs"
    runs.replies["cargo"] = (101, "src/lib.rs:2:5: warning: unused variable\nsrc/lib.rs:9: note: help\n"
                                  "src/main.rs:1:1: error: elsewhere")
    assert ak._diagnose(rs, tmp_path) == ("cargo check", ["src/lib.rs:2:5: warning: unused variable"])
    assert runs.calls[-1][2] == 600
    monkeypatch.setattr(ak.shutil, "which", _which())
    assert ak._diagnose(go, tmp_path) == ("", []) and ak._diagnose(rs, tmp_path) == ("", [])


def test_diagnose_toml_and_unknown_extension(tmp_path):
    good, bad, other = tmp_path / "ok.toml", tmp_path / "bad.toml", tmp_path / "notes.md"
    good.write_text('a = 1\n', encoding="utf-8")
    bad.write_text('a = \n', encoding="utf-8")
    other.write_text("# hi\n", encoding="utf-8")
    assert ak._diagnose(good, tmp_path) == ("toml", [])
    used, found = ak._diagnose(bad, tmp_path)
    assert used == "toml" and len(found) == 1 and found[0].startswith("bad.toml: ")
    assert ak._diagnose(other, tmp_path) == ("", [])


def test_code_intel_run_errors_and_messages(ctx, workdir, monkeypatch):
    tool = CodeIntel()
    with pytest.raises(ToolError, match="symbols needs paths"):
        tool.run(ctx, "symbols")
    with pytest.raises(ToolError, match="diagnostics needs paths"):
        tool.run(ctx, "diagnostics", paths=[])
    with pytest.raises(ToolError, match="unknown action"):
        tool.run(ctx, "rename")
    with pytest.raises(ToolError, match="valid symbol"):
        tool.run(ctx, "references", symbol="")
    (workdir / "broken.py").write_text("def ok():\n    pass\ndef bad(:\n", encoding="utf-8")
    (workdir / "empty.ts").write_text("// nothing\n", encoding="utf-8")
    (workdir / "notes.md").write_text("# hi\n", encoding="utf-8")
    out = tool.run(ctx, "symbols", paths=["broken.py", "empty.ts"]).text
    assert "(could not parse:" in out and "line 3" in out and "## empty.ts (0)\n(no symbols)" in out
    out = tool.run(ctx, "diagnostics", paths=["notes.md"]).text
    assert out == "## notes.md\nno checker for this file type, or it isn't installed"
    monkeypatch.setattr(ak.shutil, "which", _which())
    assert tool.run(ctx, "definition", symbol="missing_fn").text.startswith("no definition found for 'missing_fn'")
    assert tool.run(ctx, "references", symbol="missing_fn").text.startswith("no usages found for 'missing_fn'")
    assert tool.summary({"action": "definition", "symbol": "f"}) == "definition f"
    assert tool.summary({"action": "symbols", "paths": ["a.py", "b.py", "c.py"]}) == "symbols a.py, b.py"


def test_code_intel_search_in_root_and_hits_outside_base(ctx, workdir, monkeypatch, runs):
    (workdir / "sub").mkdir()
    (workdir / "sub" / "m.py").write_text("def helper():\n    pass\n", encoding="utf-8")
    monkeypatch.setattr(ak.shutil, "which", _which())
    out = CodeIntel().run(ctx, "definition", symbol="helper", root="sub").text
    assert out == "1 results:\nm.py:1: def helper():"
    outside = workdir.parent / "elsewhere.py"
    monkeypatch.setattr(ak, "_search", lambda base, rx, word="", limit=120: [(outside, 2, "helper()")] * 150)
    out = CodeIntel().run(ctx, "references", symbol="helper").text
    assert out.startswith("150 results (first 150):\n") and f"{outside}:2: helper()" in out
