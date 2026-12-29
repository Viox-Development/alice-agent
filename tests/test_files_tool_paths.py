"""Tests for the remaining paths of alice/tools/files.py: the read-before-edit rule after a grep, file_ops' risk for
system files given as path, the Python grep fallback's limits, notebook edits, and the error branches of the file
tools. Everything runs in a temporary folder."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from alice.tools import ToolContext, files
from alice.tools.base import DANGER, WRITE, ToolError
from alice.tools.files import (EditFile, FileOps, Glob, Grep, ListDir, MultiEdit, NotebookEdit, ReadFile, WriteFile,
                               mark_read)
from tests.conftest import make_config

SYSTEM_FILE = r"C:\Windows\System32\drivers\etc\hosts" if sys.platform == "win32" else "/etc/hosts"


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


@pytest.fixture
def no_rg(monkeypatch):
    """Use grep's Python fallback, as on a machine without ripgrep."""
    real = files.shutil.which
    monkeypatch.setattr(files.shutil, "which", lambda name, *a, **k: None if name == "rg" else real(name, *a, **k))


# ---------------------------------------------------------------------------------- read before edit, via grep
@pytest.mark.parametrize("mode", ["count", "files_with_matches"])
def test_grep_without_content_does_not_count_as_reading(ctx, workdir, mode):
    (workdir / "app.py").write_text("token = 1\nother = 2\n", encoding="utf-8")
    out = Grep().run(ctx, pattern="token", output_mode=mode).text
    assert "app.py" in out
    # The model saw no line of the file: editing a line it never saw must still be refused.
    with pytest.raises(ToolError, match="has not been read"):
        EditFile().run(ctx, path="app.py", old_string="other = 2", new_string="other = 3")


def test_grep_content_still_counts_as_reading(ctx, workdir):
    (workdir / "app.py").write_text("token = 1\nother = 2\n", encoding="utf-8")
    assert "app.py:1:token = 1" in Grep().run(ctx, pattern="token").text
    EditFile().run(ctx, path="app.py", old_string="token = 1", new_string="token = 2")
    assert (workdir / "app.py").read_text(encoding="utf-8").startswith("token = 2")


# --------------------------------------------------------------------------------------------- file_ops risk
def test_system_file_given_as_path_is_dangerous_like_in_paths():
    ops = FileOps()
    assert ops.risk_for({"action": "delete", "paths": [SYSTEM_FILE]}) == DANGER
    assert ops.risk_for({"action": "delete", "path": SYSTEM_FILE}) == DANGER  # was only WRITE
    assert ops.risk_for({"action": "move", "path": SYSTEM_FILE, "destination": "backup"}) == DANGER
    assert ops.risk_for({"action": "mkdir", "path": "notes"}) == WRITE
    assert ops.risk_for({"action": "delete", "paths": [f"f{i}" for i in range(21)]}) == DANGER


def test_unresolvable_path_is_dangerous():
    assert FileOps().risk_for({"action": "delete", "path": "bad\0name"}) == DANGER


def test_always_allowed_file_ops_still_asks_before_deleting_a_system_file(ctx):
    from alice.permissions import Permissions

    perms = Permissions("auto")
    perms.always_allow.add("file_ops")
    assert perms.decide(FileOps(), {"action": "delete", "path": SYSTEM_FILE}, ctx) == "ask"
    assert perms.decide(FileOps(), {"action": "delete", "path": "notes.txt"}, ctx) == "allow"


# ------------------------------------------------------------------------------------------------ text helpers
def test_glob_regex_double_star_and_brackets():
    assert files.glob_regex("src**").match("src/a/b.py")
    assert files.glob_regex("a[bc].txt").match("ab.txt") and not files.glob_regex("a[!bc].txt").match("ab.txt")
    assert files.glob_regex("a[.txt").match("a[.txt")  # an unclosed "[" is a literal


def test_unreadable_files_and_encodings(tmp_path):
    missing = tmp_path / "missing.bin"
    assert files._is_binary(missing) is True
    assert files.file_encoding(missing) == "utf-8"
    odd = tmp_path / "odd.txt"
    odd.write_bytes(b"caf\x81 \x8d")  # not UTF-8, and 0x81/0x8D are undefined in cp1254
    assert files.file_encoding(odd) == "latin-1"
    assert files._read_text(odd) == "caf\x81 \x8d"


def test_snapshot_skips_an_unreadable_file(ctx, workdir, monkeypatch):
    p = workdir / "a.txt"
    p.write_text("x", encoding="utf-8")
    ctx.state["checkpoint"] = {}

    def broken(self):
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "read_bytes", broken)
    files.snapshot(ctx, p)
    assert ctx.state["checkpoint"] == {}


def test_page_range_errors():
    with pytest.raises(ToolError, match="could not understand pages"):
        files._page_range("one-two", 5)
    with pytest.raises(ToolError, match="out of range"):
        files._page_range("9", 5)


def test_broken_notebook_cannot_be_rendered(tmp_path):
    p = tmp_path / "nb.ipynb"
    p.write_text("{not json", encoding="utf-8")
    with pytest.raises(ToolError, match="could not read the ipynb"):
        files.render_notebook(p)


def test_stamp_and_mtime_of_a_missing_file(tmp_path):
    assert files._mtime(tmp_path / "nope") == 0
    assert files._stamp(tmp_path / "nope") == (0, -1)


def test_restore_reads_skips_broken_records_and_missing_files(ctx, workdir):
    (workdir / "kept.txt").write_text("x", encoding="utf-8")
    calls = [{"id": "1", "function": {"name": "read_file", "arguments": "{broken"}},
             {"id": "2", "function": {"name": "read_file", "arguments": json.dumps({"path": "gone.txt"})}},
             {"id": "3", "function": {"name": "read_file", "arguments": json.dumps({"path": "kept.txt"})}}]
    messages = [{"role": "assistant", "tool_calls": calls}] + [
        {"role": "tool", "tool_call_id": str(i), "content": "ok"} for i in (1, 2, 3)]
    assert files.restore_reads(ctx, messages, saved_at=4e9) == 1


def test_find_symbol_falls_back_to_a_whole_word():
    lines = ["x = 1", "handler = make()", "y = 2"]
    assert files._find_symbol_range(lines, "handler") == (1, 1)


# ------------------------------------------------------------------------------------------------- read/write
def test_read_file_errors_and_images(ctx, workdir, monkeypatch):
    with pytest.raises(ToolError, match="file not found"):
        ReadFile().run(ctx, path="nope.txt")
    (workdir / "sub").mkdir()
    with pytest.raises(ToolError, match="is a folder"):
        ReadFile().run(ctx, path="sub")
    (workdir / "blob.dat").write_bytes(b"\0\1\2")
    with pytest.raises(ToolError, match="binary file"):
        ReadFile().run(ctx, path="blob.dat")
    from alice.tools import imaging

    monkeypatch.setattr(imaging, "file_to_png_b64", lambda p, w: "PNGDATA")
    (workdir / "pic.png").write_bytes(b"\x89PNG")
    res = ReadFile().run(ctx, path="pic.png")
    assert res.images == ["PNGDATA"] and str(workdir / "pic.png") in ctx.state["read_files"]


def test_edit_errors(ctx, workdir):
    with pytest.raises(ToolError, match="file not found"):
        EditFile().run(ctx, path="nope.txt", old_string="a", new_string="b")
    p = workdir / "a.txt"
    p.write_text("alpha\n", encoding="utf-8")
    mark_read(ctx, p)
    with pytest.raises(ToolError, match="are the same"):
        EditFile().run(ctx, path="a.txt", old_string="alpha", new_string="alpha")
    with pytest.raises(ToolError, match="can't be empty"):
        EditFile().run(ctx, path="a.txt", old_string="", new_string="x")
    with pytest.raises(ToolError, match="was not found"):
        EditFile().run(ctx, path="a.txt", old_string="\n\n", new_string="x")  # nothing but blank lines: no hint


def test_multi_edit_errors(ctx, workdir):
    assert MultiEdit().summary({"path": "a.txt", "edits": [{}, {}]}) == "a.txt (2 changes)"
    with pytest.raises(ToolError, match="file not found"):
        MultiEdit().run(ctx, path="nope.txt", edits=[{"old_string": "a", "new_string": "b"}])
    p = workdir / "a.txt"
    p.write_text("alpha\n", encoding="utf-8")
    mark_read(ctx, p)
    with pytest.raises(ToolError, match="edits is empty"):
        MultiEdit().run(ctx, path="a.txt", edits=[])
    with pytest.raises(ToolError, match="edit 1: old_string and new_string are required"):
        MultiEdit().run(ctx, path="a.txt", edits=[{"old_string": "alpha"}])
    assert p.read_text(encoding="utf-8") == "alpha\n"


# ----------------------------------------------------------------------------------------------- list / glob
def test_list_dir_missing_and_inaccessible_entries(ctx, workdir, monkeypatch):
    with pytest.raises(ToolError, match="folder not found"):
        ListDir().run(ctx, path="nope")
    (workdir / "a.txt").write_text("x", encoding="utf-8")
    (workdir / "b.txt").write_text("y", encoding="utf-8")
    real = Path.stat

    def flaky(self, *a, **k):
        if self.name == "b.txt":
            raise PermissionError("denied")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "stat", flaky)
    out = ListDir().run(ctx, sort="newest").text
    assert "b.txt  (not accessible)" in out and "a.txt  (1 B, " in out


def test_glob_summary_cancel_and_hit_cap(ctx, workdir, monkeypatch):
    assert Glob().summary({"pattern": "*.py"}) == "*.py"
    (workdir / "a.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(ctx, "cancelled", lambda: True)
    res = Glob().run(ctx, pattern="**/*.py")
    assert res.is_error and "stopped by the user" in res.text
    monkeypatch.setattr(ctx, "cancelled", lambda: False)
    for i in range(3):
        d = workdir / f"d{i}"
        d.mkdir()
        for j in range(1000):
            (d / f"f{j}.py").touch()
    out = Glob().run(ctx, pattern="**/*.py").text.splitlines()
    assert len(out) == 301 and "at least" in out[-1]  # the walk stops after 2000 hits; 300 are shown


# --------------------------------------------------------------------------------------------- grep fallback
def test_grep_summary_and_page_past_the_end(ctx, workdir):
    assert Grep().summary({"pattern": "x", "glob": "*.py", "output_mode": "count"}) == "x (*.py) [count]"
    (workdir / "a.txt").write_text("hit\nhit\n", encoding="utf-8")
    out = Grep().run(ctx, pattern="hit", offset=10).text
    assert out.startswith("no results on this page (2 matching lines, offset=10")


def test_python_grep_stops_when_cancelled_or_out_of_time(ctx, workdir, monkeypatch, no_rg):
    (workdir / "a.txt").write_text("hit\n", encoding="utf-8")
    monkeypatch.setattr(ctx, "cancelled", lambda: True)
    res = Grep().run(ctx, pattern="hit")
    assert res.is_error and "stopped by the user" in res.text
    monkeypatch.setattr(ctx, "cancelled", lambda: False)
    monkeypatch.setattr(files, "SEARCH_SECONDS", -1.0)
    assert "s limit reached" in Grep().run(ctx, pattern="hit").text


def test_python_grep_file_limit_unreadable_files_and_outside_paths(ctx, workdir, tmp_path, monkeypatch, no_rg):
    for name in ("a.txt", "b.txt"):
        (workdir / name).write_text("hit\n", encoding="utf-8")
    monkeypatch.setattr(files, "SEARCH_MAX_FILES", 1)
    assert "looked at 1 files" in Grep().run(ctx, pattern="hit").text
    monkeypatch.setattr(files, "SEARCH_MAX_FILES", 20000)

    real = Path.stat

    def locked(self, *a, **k):
        if self.name == "b.txt":
            raise PermissionError("locked")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "stat", locked)
    out = Grep().run(ctx, pattern="hit", output_mode="files_with_matches").text
    assert out == "a.txt"
    monkeypatch.setattr(Path, "stat", real)

    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "c.txt").write_text("hit\n", encoding="utf-8")
    assert Grep().run(ctx, pattern="hit", path=str(outside)).text == "c.txt:1:hit"


# ------------------------------------------------------------------------------------------------- file_ops
def test_file_ops_argument_errors(ctx, workdir):
    ops = FileOps()
    assert ops.summary({"action": "delete", "paths": ["a", "b"]}) == "delete a, b"
    with pytest.raises(ToolError, match="path or paths is required"):
        ops.run(ctx, action="move")
    (workdir / "a.txt").write_text("x", encoding="utf-8")
    (workdir / "b.txt").write_text("y", encoding="utf-8")
    with pytest.raises(ToolError, match="move needs a destination"):
        ops.run(ctx, action="move", path="a.txt")
    (workdir / "target.txt").write_text("z", encoding="utf-8")
    with pytest.raises(ToolError, match="the destination must be a folder"):
        ops.run(ctx, action="copy", paths=["a.txt", "b.txt"], destination="target.txt")


def test_moving_a_folder_onto_itself_is_refused(ctx, workdir):
    (workdir / "box").mkdir()
    with pytest.raises(ToolError, match="into itself"):
        FileOps().run(ctx, action="move", path="box", destination="box")


def test_trash_names_do_not_collide(ctx, workdir, monkeypatch):
    import time

    monkeypatch.setattr(time, "strftime", lambda fmt, *a: "20261212-000000")
    for sub in ("one", "two"):
        (workdir / sub).mkdir()
        (workdir / sub / "notes.txt").write_text(sub, encoding="utf-8")
    out = FileOps().run(ctx, action="delete", paths=["one/notes.txt", "two/notes.txt"]).text
    assert "notes.txt ->" in out and out.count("notes-1.txt") == 1
    from alice.config import alice_home

    box = alice_home() / "trash" / "20261212-000000"
    assert sorted(p.read_text(encoding="utf-8") for p in box.iterdir()) == ["one", "two"]


# ------------------------------------------------------------------------------------------------- notebooks
def notebook(workdir: Path, ctx, cells) -> Path:
    p = workdir / "nb.ipynb"
    p.write_text(json.dumps({"cells": cells, "metadata": {}, "nbformat": 4, "nbformat_minor": 5}), encoding="utf-8")
    mark_read(ctx, p)
    return p


def test_notebook_edit_errors(ctx, workdir):
    tool = NotebookEdit()
    assert tool.summary({"path": "nb.ipynb", "cell": 2}) == "nb.ipynb cell 2 (replace)"
    with pytest.raises(ToolError, match="Jupyter notebook not found"):
        tool.run(ctx, path="nb.txt", cell=0)
    p = workdir / "nb.ipynb"
    p.write_text("{broken", encoding="utf-8")
    mark_read(ctx, p)
    with pytest.raises(ToolError, match="broken JSON"):
        tool.run(ctx, path="nb.ipynb", cell=0)
    p.write_text(json.dumps({"cells": "nope"}), encoding="utf-8")
    mark_read(ctx, p)
    with pytest.raises(ToolError, match="no cell list"):
        tool.run(ctx, path="nb.ipynb", cell=0)
    notebook(workdir, ctx, [])
    with pytest.raises(ToolError, match=r"between 0\.\.0"):
        tool.run(ctx, path="nb.ipynb", cell=3, mode="insert", source="x")
    notebook(workdir, ctx, [{"cell_type": "code", "source": [], "outputs": [], "metadata": {}}])
    with pytest.raises(ToolError, match="bilinmeyen mode"):
        tool.run(ctx, path="nb.ipynb", cell=0, mode="swap")


def test_notebook_cell_type_change(ctx, workdir):
    notebook(workdir, ctx, [{"cell_type": "code", "source": ["x = 1"], "execution_count": 3, "metadata": {},
                             "outputs": [{"output_type": "stream", "text": ["1"]}]},
                            {"cell_type": "markdown", "source": ["# t"], "metadata": {}}])
    NotebookEdit().run(ctx, path="nb.ipynb", cell=0, source="# Title", cell_type="markdown")
    NotebookEdit().run(ctx, path="nb.ipynb", cell=1, source="print(2)", cell_type="code")
    cells = json.loads((workdir / "nb.ipynb").read_text(encoding="utf-8"))["cells"]
    assert cells[0] == {"cell_type": "markdown", "source": ["# Title"], "metadata": {}}
    assert cells[1]["cell_type"] == "code" and cells[1]["outputs"] == [] and cells[1]["execution_count"] is None


def test_write_file_keeps_working_after_an_unreadable_previous_file(ctx, workdir):
    p = workdir / "data.bin"
    p.write_bytes(b"\0\0")
    mark_read(ctx, p)
    out = WriteFile().run(ctx, path="data.bin", content="text now\n")
    assert out.text.startswith("updated:") and p.read_text(encoding="utf-8") == "text now\n"
    assert os.path.getsize(p) == 9
