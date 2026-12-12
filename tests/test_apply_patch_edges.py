"""apply_patch edges: parser errors, End of File, whitespace-tolerant matching, moves, and a file that is deleted
and written again in the same patch."""

from __future__ import annotations

import pytest

from alice.config import alice_home
from alice.tools import ToolContext
from alice.tools.base import ToolError
from alice.tools.files import mark_read
from alice.tools.patch import ApplyPatch, Chunk, _find, apply_chunks, parse_patch
from tests.conftest import make_config


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}), state={"checkpoint": {}})


def _patch(*body: str) -> str:
    return "\n".join(["*** Begin Patch", *body, "*** End Patch"])


def _write(ctx, workdir, name, text):
    p = workdir / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    mark_read(ctx, p)
    return p


# ------------------------------------------------------------------------------------------------ parser
def test_patch_without_markers_is_rejected():
    with pytest.raises(ToolError, match="must start with"):
        parse_patch("just some text")


def test_patch_with_no_operations_is_rejected():
    with pytest.raises(ToolError, match="no file operations"):
        parse_patch(_patch("", "   "))


def test_unexpected_line_names_its_number():
    with pytest.raises(ToolError, match=r"line 2: unexpected line 'hello'"):
        parse_patch(_patch("hello"))


def test_add_lines_must_start_with_plus():
    with pytest.raises(ToolError, match="every line in Add File must start with"):
        parse_patch(_patch("*** Add File: a.txt", "+ok", "oops"))


def test_update_lines_must_have_a_known_prefix():
    with pytest.raises(ToolError, match="must start with ' ', '-' or '\\+'"):
        parse_patch(_patch("*** Update File: a.txt", "@@", "*bad"))


def test_empty_update_is_rejected_but_a_pure_move_is_not():
    with pytest.raises(ToolError, match="a.txt: Update File is empty"):
        parse_patch(_patch("*** Update File: a.txt"))
    [op] = parse_patch(_patch("*** Update File: a.txt", "*** Move to: b.txt"))
    assert op.move_to == "b.txt" and op.chunks == []


def test_end_of_file_marks_the_open_chunk_and_an_empty_line_is_context():
    [op] = parse_patch(_patch("*** Update File: a.txt", "*** End of File", "-x", "", "+y", "*** End of File"))
    [ch] = op.chunks
    assert ch.at_eof and ch.old == ["x", ""] and ch.new == ["", "y"]


# ------------------------------------------------------------------------------------------------ matching
def test_find_empty_sequence_goes_to_cursor_or_end():
    assert _find(["a", "b"], [], 1, False) == 1
    assert _find(["a", "b"], [], 0, True) == 2


def test_find_tolerates_trailing_then_surrounding_whitespace():
    assert _find(["x  ", "y"], ["x"], 0, False) == 0
    assert _find(["  x", "y"], ["x"], 0, False) == 0
    assert _find(["x"], ["x", "y"], 0, True) == -1


def test_missing_anchor_is_reported():
    with pytest.raises(ToolError, match="chunk 1: line '@@ def nope\\(\\):' not found"):
        apply_chunks("a\nb\n", [Chunk(anchor="def nope():", old=["a"], new=["b"])], "f.py")


def test_extra_trailing_blank_context_line_is_forgiven():
    out = apply_chunks("a\nb\n", [Chunk(old=["a", ""], new=["A", ""])], "f.py")
    assert out == "A\nb\n"


def test_unmatched_lines_show_a_preview():
    with pytest.raises(ToolError, match="(?s)were not found.*Looked for:\nzzz"):
        apply_chunks("a\n", [Chunk(old=["zzz"], new=["y"])], "f.py")


def test_crlf_and_missing_trailing_newline_are_kept():
    assert apply_chunks("a\r\nb", [Chunk(old=["b"], new=["c"])], "f") == "a\r\nc"


def test_appending_at_end_of_file():
    assert apply_chunks("a\n", [Chunk(old=[], new=["b"], at_eof=True)], "f") == "a\nb\n"


# ------------------------------------------------------------------------------------------------ the tool
def test_summary_lists_operations_or_says_invalid():
    t = ApplyPatch()
    assert t.summary({"patch": "nope"}) == "(invalid patch)"
    s = t.summary({"patch": _patch("*** Update File: a.txt", "*** Move to: b.txt", "*** Delete File: c.txt")})
    assert s == "update a.txt -> b.txt, delete c.txt"


def test_deleting_a_missing_file_is_an_english_error(ctx):
    with pytest.raises(ToolError, match="^no file to delete: nope.txt$"):
        ApplyPatch().run(ctx, patch=_patch("*** Delete File: nope.txt"))


def test_editing_a_missing_file_is_an_error(ctx):
    with pytest.raises(ToolError, match="no file to edit: nope.txt"):
        ApplyPatch().run(ctx, patch=_patch("*** Update File: nope.txt", "-a", "+b"))


def test_move_onto_an_existing_file_writes_nothing(ctx, workdir):
    a = _write(ctx, workdir, "a.txt", "one\n")
    b = _write(ctx, workdir, "b.txt", "two\n")
    with pytest.raises(ToolError, match="the move target already exists: b.txt"):
        ApplyPatch().run(ctx, patch=_patch("*** Update File: a.txt", "*** Move to: b.txt", "-one", "+ONE"))
    assert a.read_text(encoding="utf-8") == "one\n" and b.read_text(encoding="utf-8") == "two\n"


def test_pure_move_keeps_the_content(ctx, workdir):
    _write(ctx, workdir, "a.txt", "one\n")
    r = ApplyPatch().run(ctx, patch=_patch("*** Update File: a.txt", "*** Move to: sub/b.txt"))
    assert "R a.txt -> sub/b.txt" in r.text
    assert not (workdir / "a.txt").exists() and (workdir / "sub" / "b.txt").read_text(encoding="utf-8") == "one\n"


def test_add_then_delete_in_one_patch_leaves_nothing(ctx, workdir):
    r = ApplyPatch().run(ctx, patch=_patch("*** Add File: tmp.txt", "+x", "*** Delete File: tmp.txt"))
    assert "A tmp.txt" in r.text and "D tmp.txt" in r.text and not (workdir / "tmp.txt").exists()


def test_delete_then_add_same_path_still_trashes_the_old_file(ctx, workdir):
    # The patch reported "D old.txt", but the old content was overwritten instead of going to the trash.
    _write(ctx, workdir, "old.txt", "keep me\n")
    r = ApplyPatch().run(ctx, patch=_patch("*** Delete File: old.txt", "*** Add File: old.txt", "+fresh"))
    assert (workdir / "old.txt").read_text(encoding="utf-8") == "fresh\n"
    trashed = list((alice_home() / "trash").rglob("old.txt"))
    assert [t.read_text(encoding="utf-8") for t in trashed] == ["keep me\n"]
    assert "trash" in r.text


def test_move_onto_a_file_deleted_in_the_same_patch_trashes_it(ctx, workdir):
    _write(ctx, workdir, "a.txt", "new content\n")
    _write(ctx, workdir, "b.txt", "old b\n")
    ApplyPatch().run(ctx, patch=_patch("*** Delete File: b.txt", "*** Update File: a.txt", "*** Move to: b.txt"))
    assert not (workdir / "a.txt").exists() and (workdir / "b.txt").read_text(encoding="utf-8") == "new content\n"
    trashed = list((alice_home() / "trash").rglob("b.txt"))
    assert [t.read_text(encoding="utf-8") for t in trashed] == ["old b\n"]
