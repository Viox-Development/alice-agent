"""File tool ergonomics: read_file symbol-focused reading, edit error hints, grep context/limit notes.

Symbol-focused reading lets the agent locate a function in a large file without reading it line by line;
error messages also explain what went wrong and show candidate lines, instead of saying "read the file again"."""

from __future__ import annotations

import pytest

from alice.tools import ToolContext
from alice.tools.base import ToolError
from alice.tools.files import EditFile, Grep, ReadFile
from tests.conftest import make_config

PY_SRC = '''import os


def alpha(x):
    """bir şey yapar"""
    y = x + 1
    return y


class Beta:
    def __init__(self):
        self.n = 0

    def run(self):
        return self.n + 1


def gamma():
    return "son"
'''

JS_SRC = """
function alpha(x) {
  return x + 1;
}

function beta(y) {
  const z = y * 2;
  return z;
}

function gamma() { return 3; }
"""


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}), state={"checkpoint": {}})


def test_read_symbol_python_function(ctx, workdir):
    (workdir / "m.py").write_text(PY_SRC, encoding="utf-8")
    out = ReadFile().run(ctx, path="m.py", symbol="alpha").text
    assert "symbol 'alpha'" in out
    assert "def alpha(x):" in out
    assert "return y" in out
    assert "class Beta" not in out and "def gamma" not in out


def test_read_symbol_python_class(ctx, workdir):
    (workdir / "m.py").write_text(PY_SRC, encoding="utf-8")
    out = ReadFile().run(ctx, path="m.py", symbol="Beta").text
    assert "class Beta:" in out and "return self.n + 1" in out and "def alpha" not in out


def test_read_symbol_js_braces(ctx, workdir):
    (workdir / "m.js").write_text(JS_SRC, encoding="utf-8")
    out = ReadFile().run(ctx, path="m.js", symbol="beta").text
    assert "function beta(y)" in out and "return z" in out and "alpha" not in out and "gamma" not in out


def test_read_symbol_unknown_raises(ctx, workdir):
    (workdir / "m.py").write_text(PY_SRC, encoding="utf-8")
    with pytest.raises(ToolError, match="not found"):
        ReadFile().run(ctx, path="m.py", symbol="yok_boyle_bir_sey")


def test_symbol_read_covers_exact_block_for_edit(ctx, workdir):
    """A block read by symbol gives content that can be copied verbatim into edit_file."""
    (workdir / "m.py").write_text(PY_SRC, encoding="utf-8")
    out = ReadFile().run(ctx, path="m.py", symbol="gamma").text
    body = "\n".join(line.split("\t", 1)[1] for line in out.splitlines()[1:] if "\t" in line)
    assert "return \"son\"" in body
    EditFile().run(ctx, path="m.py", old_string='return "son"', new_string='return "yeni"')
    assert 'return "yeni"' in (workdir / "m.py").read_text(encoding="utf-8")


def test_edit_missing_old_string_gives_hint(ctx, workdir):
    (workdir / "m.py").write_text(PY_SRC, encoding="utf-8")
    ReadFile().run(ctx, path="m.py")
    with pytest.raises(ToolError) as e:
        EditFile().run(ctx, path="m.py", old_string="def alpha(x):\n    y = x + 2", new_string="def alpha(x):")
    msg = str(e.value)
    assert "not found" in msg and "HINT" in msg
    assert "alpha" in msg  # a candidate line is shown


def test_edit_indentation_mismatch_gets_hint(ctx, workdir):
    (workdir / "m.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    ReadFile().run(ctx, path="m.py")
    with pytest.raises(ToolError) as e:
        EditFile().run(ctx, path="m.py", old_string="return  1", new_string="return 2")  # two spaces
    assert "indentation" in str(e.value) or "spaces" in str(e.value)


def test_edit_ambiguous_old_string_shows_locations(ctx, workdir):
    (workdir / "m.py").write_text(PY_SRC, encoding="utf-8")
    ReadFile().run(ctx, path="m.py")
    with pytest.raises(ToolError) as e:
        EditFile().run(ctx, path="m.py", old_string="return", new_string="return None")
    assert "line" in str(e.value)


def test_edit_stale_file_names_file(ctx, workdir):
    (workdir / "m.py").write_text(PY_SRC, encoding="utf-8")
    ReadFile().run(ctx, path="m.py")
    (workdir / "m.py").write_text(PY_SRC.replace("return y", "return y + 100"), encoding="utf-8")
    with pytest.raises(ToolError) as e:
        EditFile().run(ctx, path="m.py", old_string="return y", new_string="return z")
    msg = str(e.value)
    assert "m.py" in msg and "changed on disk" in msg


def test_edit_unread_file_names_file(ctx, workdir):
    (workdir / "m.py").write_text(PY_SRC, encoding="utf-8")
    with pytest.raises(ToolError, match="has not been read"):
        EditFile().run(ctx, path="m.py", old_string="x", new_string="y")


def test_multi_edit_nonexisting_edit_suggests_line(ctx, workdir):
    (workdir / "m.py").write_text(PY_SRC, encoding="utf-8")
    ReadFile().run(ctx, path="m.py")
    with pytest.raises(ToolError) as e:
        from alice.tools.files import MultiEdit

        MultiEdit().run(ctx, path="m.py", edits=[
            {"old_string": "y = x + 1", "new_string": "y = x + 2"},
            {"old_string": "return su_yok", "new_string": "return su_var"},
        ])
    msg = str(e.value)
    assert "edit 2/2" in msg and "HINT" in msg
    # no change was written
    assert "y = x + 1" in (workdir / "m.py").read_text(encoding="utf-8")


def test_grep_no_match_reports_scope_and_filters(ctx, workdir):
    (workdir / "a.py").write_text("def foo():\n    return 1\n", encoding="utf-8")
    out = Grep().run(ctx, pattern=r"def \w+", glob="*.md").text
    assert "no matches" in out
    assert "pattern=" in out and "glob='*.md'" in out and "taranan alan" in out


def test_grep_truncation_note_counts_total(ctx, workdir):
    for i in range(10):
        (workdir / f"f{i}.py").write_text("def foo():\n    return 1\n", encoding="utf-8")
    out = Grep().run(ctx, pattern=r"def foo", max_results=3).text
    assert ("of 10 matching lines" in out or "of at least 10 matching lines" in out)
    assert "offset=3" in out
    assert "narrow" in out  # suggestion to narrow with path/glob


def test_grep_truncation_note_is_english_when_total_is_not_exact(monkeypatch, ctx, workdir):
    # Force the Python scan path (no rg) and make it cut early, so the reported total is an "at least" count.
    # Without this, Grep uses ripgrep when it is installed, MAX_SCAN_LINES has no effect and the
    # assertion on "at least 5" only passes on machines without rg.
    monkeypatch.setattr("alice.tools.files.shutil.which", lambda name: None)
    monkeypatch.setattr("alice.tools.files.MAX_SCAN_LINES", 5)
    for i in range(10):
        (workdir / f"f{i}.py").write_text("def foo():\n    return 1\n", encoding="utf-8")
    out = Grep().run(ctx, pattern=r"def foo", max_results=3).text
    assert "of at least 5 matching lines" in out
    assert "en az" not in out


def test_grep_pagination_consistent(ctx, workdir):
    (workdir / "a.py").write_text("hit\n" * 12, encoding="utf-8")
    first = Grep().run(ctx, pattern="hit", max_results=5).text
    assert len([l for l in first.splitlines() if "\t" in l or "a.py:" in l]) == 5
    rest = Grep().run(ctx, pattern="hit", max_results=5, offset=5).text
    assert "sonuç yok" not in rest


def test_grep_description_documents_pagination():
    d = Grep().description
    assert "files_with_matches" in d and "offset" in d and "glob" in d


def test_read_file_description_documents_symbol():
    assert "symbol" in ReadFile().description


def test_symbol_param_documented_in_schema():
    props = ReadFile().parameters["properties"]
    assert "symbol" in props and len(props["symbol"]["description"]) >= 8


def test_utf16_text_file_reads_and_edit_keeps_encoding(ctx, workdir):
    # PowerShell `>` writes UTF-16: it must not be mistaken for binary, and editing must keep the encoding.
    f = workdir / "out.txt"
    f.write_bytes("ışık açık\r\nikinci satır\r\n".encode("utf-16"))
    out = ReadFile().run(ctx, path="out.txt").text
    assert "ışık açık" in out and "ikinci satır" in out
    EditFile().run(ctx, path="out.txt", old_string="ikinci", new_string="2.")
    raw = f.read_bytes()
    assert raw[:2] in (b"\xff\xfe", b"\xfe\xff")
    assert raw.decode("utf-16") == "ışık açık\r\n2. satır\r\n"


# ------------------------------------------------------------------ PDF reading fallbacks (no real PDF tools)
class _FakePage:
    def __init__(self, text):
        self.text = text

    def extract_text(self):
        return self.text


def _fake_pypdf(monkeypatch, pages=None, error: Exception | None = None):
    """Install a stand-in pypdf module whose PdfReader returns the given page texts, or raises error."""
    import sys
    import types

    seen: list[str] = []

    class PdfReader:
        def __init__(self, path):
            seen.append(path)
            if error is not None:
                raise error
            self.pages = [_FakePage(t) for t in pages or []]

    monkeypatch.setitem(sys.modules, "pypdf", types.SimpleNamespace(PdfReader=PdfReader))
    return seen


def _no_pypdf(monkeypatch, pdftotext=None):
    """pypdf missing; pdftotext on PATH (a fake subprocess.run) when pdftotext is a callable, else not on PATH."""
    import sys

    from alice.tools import files

    monkeypatch.setitem(sys.modules, "pypdf", None)  # `from pypdf import PdfReader` raises ImportError
    monkeypatch.setattr(files.shutil, "which", lambda name: "/usr/bin/pdftotext" if pdftotext and name == "pdftotext"
                        else None)
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if pdftotext is None:
            raise AssertionError("pdftotext must not run when it isn't on PATH")
        return pdftotext(cmd)

    monkeypatch.setattr(files.subprocess, "run", fake_run)
    return calls


def test_read_pdf_with_pypdf(monkeypatch, tmp_path):
    from alice.tools.files import read_pdf

    p = tmp_path / "doc.pdf"
    seen = _fake_pypdf(monkeypatch, ["  first page  ", "second page", None])
    out = read_pdf(p, None, 10_000)
    assert seen == [str(p)]
    assert out == "--- sayfa 1/3 ---\nfirst page\n\n--- sayfa 2/3 ---\nsecond page\n\n--- sayfa 3/3 ---\n"
    assert read_pdf(p, "2-3", 10_000).startswith("--- sayfa 2/3 ---\nsecond page")


def test_read_pdf_with_pypdf_cuts_long_text_and_reports_bad_ranges(monkeypatch, tmp_path):
    from alice.tools.files import read_pdf

    _fake_pypdf(monkeypatch, ["x" * 500])
    out = read_pdf(tmp_path / "doc.pdf", None, 100)
    assert out.startswith("--- sayfa 1/1 ---\nxxx") and out.endswith("[cut; ask for a smaller range with pages]")
    assert len(out.split("\n...")[0]) == 100
    with pytest.raises(ToolError, match="out of range"):
        read_pdf(tmp_path / "doc.pdf", "5", 100)


def test_read_pdf_with_pypdf_scanned_and_broken(monkeypatch, tmp_path):
    from alice.tools.files import read_pdf

    _fake_pypdf(monkeypatch, ["", "   "])
    assert "the PDF has no text" in read_pdf(tmp_path / "scan.pdf", None, 1000)
    _fake_pypdf(monkeypatch, error=ValueError("file has not been decrypted"))
    with pytest.raises(ToolError, match="could not read the PDF: ValueError: file has not been decrypted"):
        read_pdf(tmp_path / "locked.pdf", None, 1000)


def test_read_pdf_falls_back_to_pdftotext(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from alice.tools.files import read_pdf

    calls = _no_pypdf(monkeypatch, lambda cmd: SimpleNamespace(returncode=0, stdout="layout text\n", stderr=""))
    p = tmp_path / "doc.pdf"
    assert read_pdf(p, None, 1000) == "layout text\n"
    assert read_pdf(p, "2-4", 1000) == "layout text\n"
    assert read_pdf(p, "3", 1000) == "layout text\n"
    assert calls == [["pdftotext", "-layout", str(p), "-"],
                     ["pdftotext", "-layout", "-f", "2", "-l", "4", str(p), "-"],
                     ["pdftotext", "-layout", "-f", "3", "-l", "3", str(p), "-"]]


def test_read_pdf_pdftotext_error_and_empty_output(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from alice.tools.files import read_pdf

    _no_pypdf(monkeypatch, lambda cmd: SimpleNamespace(returncode=1, stdout="", stderr="Syntax Error: broken xref\n"))
    with pytest.raises(ToolError, match="pdftotext error: Syntax Error: broken xref"):
        read_pdf(tmp_path / "doc.pdf", None, 1000)
    _no_pypdf(monkeypatch, lambda cmd: SimpleNamespace(returncode=0, stdout="\n\f\n", stderr=""))
    assert "the PDF has no text" in read_pdf(tmp_path / "doc.pdf", None, 1000)


def test_read_pdf_without_pypdf_or_pdftotext(monkeypatch, tmp_path):
    from alice.tools.files import read_pdf

    calls = _no_pypdf(monkeypatch)
    with pytest.raises(ToolError, match="reading PDFs needs pypdf"):
        read_pdf(tmp_path / "doc.pdf", None, 1000)
    assert calls == []


# ------------------------------------------------------------------ grep: ripgrep and the pure Python path agree
def _grep_tree(workdir):
    a = "def foo():\n    return 1\n\n\ndef bar():\n    return foo()\n"
    (workdir / "a.py").write_text(a, encoding="utf-8", newline="\n")
    (workdir / "sub").mkdir()
    (workdir / "sub" / "b.py").write_text("x = 1\nFOO = 2\nprint(foo)\n", encoding="utf-8", newline="\n")
    (workdir / "notes.md").write_text("foo in markdown\n", encoding="utf-8", newline="\n")
    (workdir / "data.bin").write_bytes(b"\0\1foo\2")


GREP_CASES = [
    {"pattern": "foo"},
    {"pattern": "foo", "ignore_case": True},
    {"pattern": "foo", "glob": "*.py"},
    {"pattern": "foo", "output_mode": "files_with_matches"},
    {"pattern": "foo", "output_mode": "count"},
    {"pattern": "return", "context": 1, "glob": "*.py"},
    {"pattern": "no such text anywhere"},
]


@pytest.mark.parametrize("case", GREP_CASES, ids=lambda c: ",".join(f"{k}={v}" for k, v in c.items()))
def test_grep_ripgrep_and_python_paths_give_the_same_matches(monkeypatch, ctx, workdir, case):
    import shutil

    rg = shutil.which("rg")
    if rg is None:
        pytest.skip("ripgrep is not installed")
    _grep_tree(workdir)

    def run(which):
        monkeypatch.setattr("alice.tools.files.shutil.which", which)
        out = Grep().run(ctx, **case).text
        # rg searches files in parallel, so the order of files differs; the lines of one file keep their order.
        return sorted(out.splitlines())

    via_rg = run(lambda name: rg if name == "rg" else None)
    via_py = run(lambda name: None)
    assert via_rg == via_py
    if case["pattern"] != "no such text anywhere":
        assert via_py and "data.bin" not in "\n".join(via_py)


def test_grep_python_path_matches_without_ripgrep(monkeypatch, ctx, workdir):
    # Runs on every machine, rg installed or not: the expected lines of the pure Python path.
    import os

    _grep_tree(workdir)
    monkeypatch.setattr("alice.tools.files.shutil.which", lambda name: None)
    b = os.path.join("sub", "b.py")
    assert sorted(Grep().run(ctx, pattern="foo", glob="*.py").text.splitlines()) == \
        ["a.py:1:def foo():", "a.py:6:    return foo()", f"{b}:3:print(foo)"]
    assert sorted(Grep().run(ctx, pattern="foo", output_mode="count").text.splitlines()) == \
        ["a.py:2", "notes.md:1", f"{b}:1"]
    assert Grep().run(ctx, pattern="return", path="a.py", context=1).text.splitlines() == \
        ["a.py-1-def foo():", "a.py:2:    return 1", "a.py-3-", "--", "a.py-5-def bar():", "a.py:6:    return foo()"]


MULTILINE_CASES = [
    {"pattern": r"foo\(\):\n    return", "glob": "*.py"},
    {"pattern": r"def.*?return", "multiline": True, "glob": "*.py"},
    {"pattern": r"return 1\n", "glob": "*.py"},
    {"pattern": r"def foo.*?return", "multiline": True, "context": 1, "glob": "*.py"},
    {"pattern": r"def.*?return", "multiline": True, "output_mode": "count", "glob": "*.py"},
]


@pytest.mark.parametrize("case", MULTILINE_CASES, ids=lambda c: ",".join(f"{k}={v}" for k, v in c.items()))
def test_grep_multiline_matches_show_the_same_lines_on_both_paths(monkeypatch, ctx, workdir, case):
    import shutil

    rg = shutil.which("rg")
    if rg is None:
        pytest.skip("ripgrep is not installed")
    _grep_tree(workdir)
    monkeypatch.setattr("alice.tools.files.shutil.which", lambda name: None)
    via_py = Grep().run(ctx, **case).text.splitlines()
    monkeypatch.setattr("alice.tools.files.shutil.which", lambda name: rg if name == "rg" else None)
    assert sorted(Grep().run(ctx, **case).text.splitlines()) == sorted(via_py)


def test_grep_python_path_shows_every_line_a_multiline_match_spans(monkeypatch, ctx, workdir):
    # Runs without rg too: a match over two lines shows both; a line end that closes a match adds no line.
    _grep_tree(workdir)
    monkeypatch.setattr("alice.tools.files.shutil.which", lambda name: None)
    assert Grep().run(ctx, pattern=r"foo\(\):\n    return", path="a.py").text.splitlines() == \
        ["a.py:1:def foo():", "a.py:2:    return 1"]
    assert Grep().run(ctx, pattern=r"return 1\n", path="a.py").text.splitlines() == ["a.py:2:    return 1"]
    assert Grep().run(ctx, pattern=r"def foo.*?return", multiline=True, path="a.py", context=1).text.splitlines() \
        == ["a.py:1:def foo():", "a.py:2:    return 1", "a.py-3-"]
    assert Grep().run(ctx, pattern=r"def.*?return", multiline=True, path="a.py",
                      output_mode="count").text.splitlines() == ["a.py:2"]


def test_grep_bad_regex_is_an_error_on_both_paths(monkeypatch, ctx, workdir):
    import shutil

    rg = shutil.which("rg")
    _grep_tree(workdir)
    monkeypatch.setattr("alice.tools.files.shutil.which", lambda name: None)
    with pytest.raises(ToolError, match="invalid regex"):
        Grep().run(ctx, pattern="foo(")
    if rg is None:
        return
    monkeypatch.setattr("alice.tools.files.shutil.which", lambda name: rg if name == "rg" else None)
    with pytest.raises(ToolError, match="rg error"):
        Grep().run(ctx, pattern="foo(")


def test_grep_ripgrep_timeout_returns_a_note(monkeypatch, ctx, workdir):
    import subprocess

    from alice.tools import files

    _grep_tree(workdir)
    monkeypatch.setattr(files.shutil, "which", lambda name: "/fake/rg" if name == "rg" else None)

    def slow(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 60)

    monkeypatch.setattr(files.subprocess, "run", slow)
    out = Grep().run(ctx, pattern="foo").text
    assert "no matches" in out and "60 sn" in out
