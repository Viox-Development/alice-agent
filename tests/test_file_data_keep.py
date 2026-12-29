"""Moves can be undone whole, line endings and marks survive a rewrite, and a cut search says so."""
import json
import subprocess

import pytest

from alice.tools import ToolContext

from alice.tools import files
from alice.tools.files import FileOps, Glob, Grep, NotebookEdit, ReadFile, WriteFile
from tests.conftest import make_config


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


def test_a_move_records_the_target_too(ctx, workdir):
    (workdir / "a.txt").write_bytes(b"x")
    ctx.state["checkpoint"] = cp = {}
    FileOps().run(ctx, "move", path="a.txt", destination="b.txt")
    assert cp[str(ctx.resolve("a.txt"))] == b"x"
    assert cp[str(ctx.resolve("b.txt"))] is None  # undo removes it, so the file isn't there twice


def test_a_folder_copy_leaves_no_file_record_behind(ctx, workdir):
    (workdir / "d").mkdir()
    ctx.state["checkpoint"] = cp = {}
    FileOps().run(ctx, "copy", path="d", destination="e")
    assert cp == {}  # undo can't delete a folder as if it were a file


def test_write_file_keeps_crlf(ctx, workdir):
    (workdir / "a.bat").write_bytes(b"@echo off\r\necho 1\r\n")
    ReadFile().run(ctx, "a.bat")
    WriteFile().run(ctx, "a.bat", "@echo off\necho 2\n")
    assert (workdir / "a.bat").read_bytes() == b"@echo off\r\necho 2\r\n"


def test_notebook_edit_keeps_mark_and_crlf(ctx, workdir):
    nb = {"cells": [{"cell_type": "markdown", "metadata": {}, "source": ["ışık"]}], "metadata": {}}
    raw = b"\xef\xbb\xbf" + json.dumps(nb, indent=1, ensure_ascii=False).replace("\n", "\r\n").encode()
    (workdir / "n.ipynb").write_bytes(raw)
    ReadFile().run(ctx, "n.ipynb")
    NotebookEdit().run(ctx, "n.ipynb", 0, source="ağaç")
    out = (workdir / "n.ipynb").read_bytes()
    assert out.startswith(b"\xef\xbb\xbf") and out.count(b"\r\n") == out.count(b"\n")
    assert json.loads(out.decode("utf-8-sig"))["cells"][0]["source"] == ["ağaç"]


def test_glob_says_how_many_it_left_out(ctx, workdir):
    for i in range(305):
        (workdir / f"{i}.log").write_bytes(b"")
    text = Glob().run(ctx, "*.log").text
    assert "5 more" in text


def test_grep_searches_a_large_file_named_by_path(ctx, workdir, monkeypatch):
    monkeypatch.setattr(files.shutil, "which", lambda name: None)
    monkeypatch.setattr(files, "SEARCH_MAX_BYTES", 100)
    (workdir / "big.log").write_text("x\n" * 200 + "needle\n", encoding="utf-8")
    assert ":201:needle" in Grep().run(ctx, "needle", path="big.log").text


def test_grep_says_when_rg_stops_at_its_per_file_limit(ctx, workdir, monkeypatch):
    (workdir / "a.log").write_bytes(b"")

    def fake(cmd, **kw):
        top = int(cmd[cmd.index("-m") + 1]) if "-m" in cmd else 150
        return subprocess.CompletedProcess(cmd, 0, "".join(f"./a.log:{i}:hit\n" for i in range(1, top + 1)), "")

    monkeypatch.setattr(files.shutil, "which", lambda name: "rg")
    monkeypatch.setattr(files.subprocess, "run", fake)
    assert "first 100" in Grep().run(ctx, "hit").text
    assert ":150:hit" in Grep().run(ctx, "hit", path="a.log").text


def test_a_cut_document_is_not_shown_as_whole(ctx, workdir, monkeypatch):
    from alice import docread

    (workdir / "r.rtf").write_bytes(b"{\\rtf1 one}")
    monkeypatch.setattr(docread, "read", lambda p, limit, **kw: docread.Doc("RTF document", "one", cut=True))
    assert "more in the file" in ReadFile().run(ctx, "r.rtf").text
