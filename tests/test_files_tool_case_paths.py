"""alice/tools/files.py: the last paths: the decoding fallback, history records that are not reads, a whitespace-only
old_string's hint, a samefile check that fails, and a letter-case-only rename on a case-insensitive disk (simulated:
Linux disks tell the two names apart). Everything runs in a temporary folder."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from alice.tools import ToolContext, files
from alice.tools.files import FileOps
from tests.conftest import make_config


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


def test_bytes_that_are_not_utf8_or_cp1254_are_read_as_latin1(tmp_path):
    odd = tmp_path / "odd.txt"
    odd.write_bytes(b"\x81\x8d\x8f\xff")  # undefined in cp1254
    assert files._read_text(odd) == "\x81\x8d\x8f\xff"


def test_restore_reads_ignores_calls_that_do_not_read_and_failed_reads(ctx, workdir):
    (workdir / "a.txt").write_text("x", encoding="utf-8")
    args = json.dumps({"path": "a.txt"})
    calls = [{"id": "1", "function": {"name": "run_command", "arguments": json.dumps({"command": "cat a.txt"})}},
             {"id": "2", "function": {"name": "read_file", "arguments": args}},
             {"id": "3", "function": {"name": "read_file", "arguments": args}}]
    messages = [{"role": "assistant", "tool_calls": calls},
                {"role": "tool", "tool_call_id": "1", "content": "x"},
                {"role": "tool", "tool_call_id": "2", "content": "ERROR: denied"}]  # 3 never got an answer
    assert files.restore_reads(ctx, messages, saved_at=4e9) == 0
    assert not ctx.state.get("read_files")


def test_similar_hint_for_a_blank_old_string_is_empty():
    assert files._similar_hint("a = 1\nb = 2\n", "  \n\t\n") == ""


def test_same_file_is_false_when_the_check_fails(tmp_path, monkeypatch):
    a = tmp_path / "a.txt"
    a.write_text("x", encoding="utf-8")

    def denied(x, y):
        raise PermissionError("no access")

    monkeypatch.setattr(files.os.path, "samefile", denied)
    assert files._same_file(a, a) is False


@pytest.fixture
def case_insensitive(ctx, monkeypatch):
    """Act like a Windows/macOS disk: resolve() returns the letter case on disk, and two names that differ only in
    letter case are the same file."""
    real = ctx.resolve

    def resolve(path: str) -> Path:
        p = real(path)
        for entry in p.parent.iterdir() if p.parent.is_dir() else []:
            if entry.name.lower() == p.name.lower():
                return entry
        return p

    monkeypatch.setattr(ctx, "resolve", resolve)
    monkeypatch.setattr(files, "_same_file",
                        lambda a, b: a.parent == b.parent and a.name.lower() == b.name.lower() and a.exists())
    return ctx


@pytest.mark.parametrize("overwrite", [False, True])
def test_case_only_rename_keeps_the_typed_name_and_the_file(case_insensitive, workdir, overwrite):
    ctx = case_insensitive
    (workdir / "rapor.txt").write_text("report", encoding="utf-8")
    ctx.state["checkpoint"] = {}
    out = FileOps().run(ctx, action="move", path="rapor.txt", destination="Rapor.txt", overwrite=overwrite).text
    assert "rapor.txt -> " in out and out.rstrip().endswith("Rapor.txt")
    assert [p.name for p in workdir.iterdir()] == ["Rapor.txt"]
    assert (workdir / "Rapor.txt").read_text(encoding="utf-8") == "report"  # not trashed with overwrite=true
    assert ctx.state["checkpoint"] == {str(workdir / "rapor.txt"): b"report"}  # undo can bring the old name back


def test_case_only_rename_of_a_folder_renames_it_rather_than_moving_it_inside(case_insensitive, workdir):
    ctx = case_insensitive
    (workdir / "docs").mkdir()
    (workdir / "docs" / "a.md").write_text("a", encoding="utf-8")
    FileOps().run(ctx, action="move", path="docs", destination="Docs")
    assert [p.name for p in workdir.iterdir()] == ["Docs"] and (workdir / "Docs" / "a.md").is_file()
    assert not os.path.exists(workdir / "Docs" / "docs")
