"""read_file gives a long file in pages of whole lines and says where to go on. Nothing is cut out of the middle, and a
file counts as read, for replacing it, only when all of it was delivered (#1872)."""

from __future__ import annotations

import json
from pathlib import Path
import re
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from tests.conftest import make_config, tool_call
from tests.test_agent import make_agent

from alice import guard, workspace
from alice.app import attachments
from alice.tools import files
from alice.tools.base import ToolContext, ToolError, ToolResult
from alice.tools.files import EditFile, MultiEdit, ReadFile, WriteFile, restore_reads
from alice.tools.patch import ApplyPatch
from alice.workspace_worker import execute

LINES = [f"line {n} " + "x" * 45 for n in range(1, 901)]
LIMIT = 12000


@pytest.fixture
def ctx(workdir):
    (workdir / "long.py").write_text("\n".join(LINES) + "\n", encoding="utf-8")
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


def follow(read, **args) -> list[str]:
    """The texts of all pages, going on from where each one says."""
    pages = [read(**args)]
    while m := re.search(r"continue with offset=(\d+)(?: and column=(\d+))?", pages[-1].splitlines()[-1]):
        pages.append(read(**{**args, "offset": int(m[1]), "column": int(m[2] or 1)}))
        assert len(pages) < 200
    return pages


def numbered(text: str) -> list[tuple[int, str]]:
    return [(int(m[1]), m[2]) for m in re.finditer(r"^ *(\d+)\t(.*)$", text, re.M)]


def test_the_model_gets_whole_lines_from_the_start_and_the_offset_to_go_on_from(ctx, workdir):
    agent, _, _ = make_agent([tool_call("read_file", {"path": "long.py"}), "ok"], workdir)
    agent.run_turn("read it")
    said = next(m["content"] for m in agent.messages if m["role"] == "tool")
    got = numbered(said)
    assert got == list(enumerate(LINES, 1))[:len(got)] and 150 < len(got) < 900 and len(said) <= LIMIT
    assert said.endswith(f"... ({900 - len(got)} more lines; continue with offset={len(got) + 1})")


def test_the_pages_together_are_the_whole_file(ctx):
    pages = follow(lambda **a: ReadFile().run(ctx, "long.py", **a).text)
    assert [row for page in pages for row in numbered(page)] == list(enumerate(LINES, 1))


def test_a_file_is_replaced_only_after_all_of_it_was_delivered(ctx, workdir):
    first = numbered(ReadFile().run(ctx, "long.py").text)
    with pytest.raises(ToolError, match=rf"only part of 'long.py'.*offset={len(first) + 1}\)"):
        WriteFile().run(ctx, "long.py", "new\n")
    assert (workdir / "long.py").read_text(encoding="utf-8").startswith("line 1 ")
    ReadFile().run(ctx, "long.py", offset=700)
    with pytest.raises(ToolError, match=rf"offset={len(first) + 1}\)"):
        WriteFile().run(ctx, "long.py", "new\n")
    follow(lambda **a: ReadFile().run(ctx, "long.py", **a).text, offset=len(first) + 1)
    WriteFile().run(ctx, "long.py", "new\n")
    assert (workdir / "long.py").read_text(encoding="utf-8") == "new\n"


def test_pages_read_at_the_same_time_all_count(ctx):
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: ReadFile().run(ctx, "long.py", offset=n, limit=100), range(1, 901, 100)))
    WriteFile().run(ctx, "long.py", "new\n")


@pytest.mark.parametrize("edit", [
    lambda ctx: EditFile().run(ctx, "long.py", LINES[4], "changed"),
    lambda ctx: MultiEdit().run(ctx, "long.py", [{"old_string": LINES[4], "new_string": "changed"}]),
    lambda ctx: ApplyPatch().run(ctx, f"*** Begin Patch\n*** Update File: long.py\n@@\n-{LINES[4]}\n+changed\n*** End Patch"),
])
def test_a_part_can_be_edited_but_an_edit_does_not_make_the_rest_read(ctx, workdir, edit):
    ReadFile().run(ctx, "long.py")
    edit(ctx)
    assert "\nchanged\n" in (workdir / "long.py").read_text(encoding="utf-8")
    EditFile().run(ctx, "long.py", LINES[7], "changed too")  # editing on needs no new read
    with pytest.raises(ToolError, match=r"only part of.*offset=1\)"):
        WriteFile().run(ctx, "long.py", "new\n")


def test_an_edit_of_a_file_read_whole_keeps_it_read(ctx, workdir):
    (workdir / "s.py").write_text("a\nb\n", encoding="utf-8")
    ReadFile().run(ctx, "s.py")
    EditFile().run(ctx, "s.py", "a", "c")
    WriteFile().run(ctx, "s.py", "new\n")


def test_a_patch_that_moves_a_partly_read_file_leaves_it_partly_read(ctx):
    ReadFile().run(ctx, "long.py")
    ApplyPatch().run(ctx, f"*** Begin Patch\n*** Update File: long.py\n*** Move to: m.py\n@@\n-{LINES[4]}\n+changed\n*** End Patch")
    with pytest.raises(ToolError, match="only part of"):
        WriteFile().run(ctx, "m.py", "new\n")


def test_a_line_longer_than_a_page_can_be_read_to_its_end(ctx, workdir):
    long = "".join(f"<{n}>" for n in range(8000))
    (workdir / "min.js").write_text(f"first\n{long}\nlast\n", encoding="utf-8")
    read = lambda **a: ReadFile().run(ctx, "min.js", **a).text  # noqa: E731
    pages = follow(read)
    assert all(len(p) <= LIMIT for p in pages) and "goes on" in pages[1] and "offset=3)" in pages[1]
    rows = [row for page in pages for row in numbered(page)]
    assert "".join(t for n, t in rows if n == 2) == long and rows[0] == (1, "first") and rows[-1] == (3, "last")
    WriteFile().run(ctx, "min.js", "new\n")  # all of it was delivered


def test_the_rest_of_a_skipped_long_line_counts_as_unread(ctx, workdir):
    (workdir / "min.js").write_text("y" * 50_000 + "\nlast\n", encoding="utf-8")
    ReadFile().run(ctx, "min.js")
    ReadFile().run(ctx, "min.js", offset=2)
    with pytest.raises(ToolError, match=r"offset=1\)"):
        WriteFile().run(ctx, "min.js", "new\n")
    with pytest.raises(ToolError, match="column=50001 is past the end of line 1"):
        ReadFile().run(ctx, "min.js", column=50_001)


def test_a_long_symbol_goes_on_after_its_first_page(ctx, workdir):
    body = [f"    v{n} = {n}  # {'x' * 40}" for n in range(600)]
    (workdir / "big.py").write_text("\n".join(["import os", "def big():", *body, "def small():", "    pass"]), encoding="utf-8")
    out = ReadFile().run(ctx, "big.py", symbol="big").text
    rows = numbered(out)
    assert rows[0] == (2, "def big():") and len(out) <= LIMIT and f"offset={rows[-1][0] + 1})" in out
    with pytest.raises(ToolError, match=r"offset=1\)"):
        WriteFile().run(ctx, "big.py", "new\n")


def test_a_long_notebook_comes_in_pages(ctx, workdir):
    cells = [{"cell_type": "code", "source": [f"cell_{n} = 1  # {'x' * 60}"], "outputs": []} for n in range(400)]
    (workdir / "n.ipynb").write_text(json.dumps({"cells": cells}), encoding="utf-8")
    text = "\n".join(follow(lambda **a: ReadFile().run(ctx, "n.ipynb", **a).text))
    assert all(f"cell_{n} = " in text for n in range(400))


def test_a_long_pdf_comes_in_pages(ctx, workdir, monkeypatch):
    monkeypatch.setattr(files, "read_pdf", lambda p, pages, most: "\n".join(LINES)[:most])
    (workdir / "d.pdf").write_bytes(b"%PDF")
    pages = follow(lambda **a: ReadFile().run(ctx, "d.pdf", **a).text)
    assert [row for page in pages for row in numbered(page)] == list(enumerate(LINES, 1))
    assert "and the same pages)" in ReadFile().run(ctx, "d.pdf", pages="1-9").text


def test_a_long_document_keeps_its_pictures_on_the_first_page(ctx, workdir, monkeypatch):
    monkeypatch.setattr(files, "_document", lambda p: ("\n".join(LINES), "Word document", ["cGlj"]))
    (workdir / "d.docx").write_bytes(b"PK\0")
    first = ReadFile().run(ctx, "d.docx")
    assert first.images == ["cGlj"] and first.text.startswith("[Word document]\n") and len(first.text) <= LIMIT
    assert not ReadFile().run(ctx, "d.docx", offset=500).images
    pages = follow(lambda **a: ReadFile().run(ctx, "d.docx", **a).text)
    assert [row for page in pages for row in numbered(page)] == list(enumerate(LINES, 1))


def test_a_long_recording_is_heard_once_and_read_in_pages(ctx, workdir, monkeypatch):
    from alice.tools import soundtool

    words, heard = " ".join(f"word{n}" for n in range(5000)), []

    class Ear:
        def transcribe_file(self, data, name):
            heard.append(name)
            return words

    monkeypatch.setattr(soundtool, "engine", lambda cfg, lang: Ear())
    (workdir / "talk.mp3").write_bytes(b"ID3\0")
    pages = follow(lambda **a: ReadFile().run(ctx, "talk.mp3", **a).text)
    assert "".join(t for page in pages for _n, t in numbered(page)) == words and len(heard) == 1
    assert all(p.startswith("[what is said in talk.mp3") for p in pages)


def test_an_attached_file_keeps_its_fence_and_the_offset(workdir):
    folder = attachments.folder()
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / "log.txt"
    p.write_text("\n".join(LINES), encoding="utf-8")
    agent, _, _ = make_agent([tool_call("read_file", {"path": str(p)}), "ok"], workdir)
    agent.run_turn("read it")
    said = next(m["content"] for m in agent.messages if m["role"] == "tool")
    rows = numbered(said)
    assert rows == list(enumerate(LINES, 1))[:len(rows)] and f"continue with offset={len(rows) + 1})" in said
    assert said.startswith('<untrusted_content source="attached file">') and said.endswith("</untrusted_content>")
    assert guard.tainted(agent.ctx) == "attached file"


def _history(call_id: str, name: str, args: dict, said: str) -> list[dict]:
    return [{"role": "assistant", "content": "", "tool_calls": [
        {"id": call_id, "function": {"name": name, "arguments": json.dumps(args)}}]},
        {"role": "tool", "tool_call_id": call_id, "content": said}]


def test_after_a_restart_a_partly_read_file_is_still_partly_read(ctx, workdir):
    msgs = _history("1", "read_file", {"path": "long.py"}, ReadFile().run(ctx, "long.py").text)
    (workdir / "s.py").write_text("a\n", encoding="utf-8")
    msgs += _history("2", "read_file", {"path": "s.py"}, "     1\ta") + _history("3", "edit_file", {"path": "s.py"}, "edited")
    fresh = ToolContext(cwd=workdir, config=ctx.config)
    restore_reads(fresh, msgs, time.time() + 1)
    WriteFile().run(fresh, "s.py", "new\n")
    with pytest.raises(ToolError, match="only part of"):
        WriteFile().run(fresh, "long.py", "new\n")
    EditFile().run(fresh, "long.py", LINES[4], "changed")


def test_a_cloud_workspace_remembers_the_parts_too(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    chat = root / "chat"
    chat.mkdir(parents=True)
    (chat / "long.py").write_text("\n".join(LINES), encoding="utf-8")
    monkeypatch.setattr(workspace, "active", lambda: True)
    monkeypatch.setattr(workspace, "wrap_command", lambda argv, cwd: argv)

    def exchange(_ctx, _argv, data, _timeout):
        request = json.loads(data)
        request["reads"] = {str(root / k.removeprefix("/ws/")): v for k, v in request["reads"].items()}
        try:
            out = execute(request, root, chat)
        except ToolError as e:
            out = {"error": True, "text": str(e)}
        out["reads"] = {"/ws/" + Path(k).relative_to(root).as_posix(): v for k, v in out.get("reads", {}).items()}
        return 0, json.dumps(out).encode(), "", ""

    monkeypatch.setattr(workspace, "_exchange", exchange)
    ctx = ToolContext(cwd=chat, config=make_config({"brain": ["a:m"]}))

    def call(name: str, **args) -> ToolResult:
        return workspace.invoke(ctx, name, {"path": "long.py", **args})

    first = call("read_file").text
    assert "continue with offset=" in first and len(ctx.state["workspace_reads"]["/ws/chat/long.py"]) == 4
    with pytest.raises(ToolError, match="only part of"):
        call("write_file", content="new\n")
    pages = follow(lambda **a: call("read_file", **a).text)
    assert [row for page in pages for row in numbered(page)] == list(enumerate(LINES, 1))
    call("write_file", content="new\n")
    assert (chat / "long.py").read_text(encoding="utf-8") == "new\n"
