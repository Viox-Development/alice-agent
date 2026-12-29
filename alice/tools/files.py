from __future__ import annotations

import fnmatch
import json
import os
import re
import difflib
import shutil
import subprocess
import sys
import threading
from collections import Counter
from pathlib import Path
from typing import Any

from alice.tools import elsewhere
from alice.tools.shell import NO_WINDOW
from alice.tools.base import WRITE, Tool, ToolContext, ToolError, ToolResult, make_diff, obj

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache",
             "dist", "build", ".idea", ".vs", "bin", "obj", "Library", "Temp", ".gradle", "AppData",
             "site-packages"}
# File search limits: keep the agent from hanging for minutes when searching a large place like the home folder.
SEARCH_SECONDS = 20.0
SEARCH_MAX_FILES = 20000
SEARCH_MAX_BYTES = 2_000_000
# Paginated grep collects at most this many matching lines in memory (a cap independent of the page size).
MAX_SCAN_LINES = 5000
RG_PER_FILE = 100  # matching lines rg gives of one file when a folder is searched


def _skip_dir(name: str) -> bool:
    return name in SKIP_DIRS or name.startswith(".")


def _not_looked_in(skipped: set[str]) -> str:
    """Said under "no matches": ".github/*.yml" was answered with a plain no while the file was there."""
    return (f"\n[not looked in: {', '.join(sorted(skipped)[:8])}. To search one of them, name it in the pattern or give it as path.]"
            if skipped else "")


def glob_regex(pattern: str) -> "re.Pattern[str]":
    """Convert a glob pattern (e.g. '**/*.py', 'src/**/*.cs', '*.txt') into a regex matching relative paths.
    '**/' matches zero or more folders, '*' and '?' match within a single folder name. Case-insensitive on Windows."""
    pat = pattern.replace("\\", "/")
    while pat.startswith("./"):
        pat = pat[2:]
    out, i = "", 0
    while i < len(pat):
        if pat.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pat.startswith("**", i):
            out += ".*"
            i += 2
        elif pat[i] == "*":
            out += "[^/]*"
            i += 1
        elif pat[i] == "?":
            out += "[^/]"
            i += 1
        elif pat[i] == "[":
            j = pat.find("]", i + 1)
            if j == -1:
                out += re.escape(pat[i])
                i += 1
            else:
                body = pat[i + 1:j]
                out += "[" + ("^" + body[1:] if body.startswith("!") else body) + "]"
                i = j + 1
        else:
            out += re.escape(pat[i])
            i += 1
    return re.compile(out + r"\Z", re.IGNORECASE if os.name == "nt" else 0)


def _limit_note(reason: str) -> str:
    return (f"[SEARCH CUT SHORT: {reason}. The result is incomplete; 'no matches' does NOT mean what you searched for isn't there. "
            "Search again with a narrower folder (path) or a file filter (glob).]\n")


def _with_note(body: str, note: str) -> ToolResult:
    # Put the note first in a cut search, so weak models don't take "no matches" for a definitive result.
    return ToolResult(note + body, is_error=bool(note))


_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")
_UTF8_BOM = b"\xef\xbb\xbf"
_PS_SUFFIXES = (".ps1", ".psm1", ".psd1")


def _is_binary(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError:
        return True
    # Files written by PowerShell's `>` are UTF-16: full of zero bytes but still text. They used to count as binary and
    # could not be read (a 740-byte .txt in the 2026-11-13 chat).
    if head.startswith(_UTF16_BOMS):
        return False
    return b"\0" in head


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith(_UTF16_BOMS):
        return raw.decode("utf-16", errors="replace")
    if raw.startswith(_UTF8_BOM):  # says it is UTF-8: one bad byte must not turn all of it into cp1254
        return raw.decode("utf-8-sig", errors="replace")
    for enc in ("utf-8-sig", "cp1254"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")  # maps every byte, so it never fails


def file_encoding(path: Path) -> str:
    """The encoding _read_text uses to decode the file (writes reuse the same one). Falls back to utf-8 if unreadable."""
    try:
        raw = path.read_bytes()
    except OSError:
        return "utf-8"
    if raw.startswith(_UTF16_BOMS):
        return "utf-16"
    if raw.startswith(_UTF8_BOM):
        try:
            raw.decode("utf-8")
        except UnicodeDecodeError as e:  # every caller is about to write the file back
            raise ToolError(f"'{path.name}' starts with a UTF-8 mark but has a byte that isn't UTF-8 (at byte {e.start}), so "
                            "writing it back would garble it: nothing was changed. Repair that byte with run_command first.") from e
        return "utf-8-sig"
    for enc in ("utf-8", "cp1254"):
        try:
            raw.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue
    return "latin-1"


def write_encoded(path: Path, text: str, encoding: str) -> None:
    """Write text in the given encoding; use UTF-8 if it has characters the old single-byte encoding can't hold."""
    # Windows PowerShell reads a script without the mark as ANSI, and its Turkish letters come out broken. A new script,
    # or one that was plain ASCII until now, gets the mark.
    if (encoding == "utf-8" and path.suffix.lower() in _PS_SUFFIXES and not text.isascii()
            and (not path.is_file() or path.read_bytes().isascii())):
        encoding = "utf-8-sig"
    try:
        data = text.encode(encoding)
    except UnicodeEncodeError:
        data = text.encode("utf-8")
    path.write_bytes(data)


_HIT = re.compile(r"((?:[A-Za-z]:)?[^:]+?)(?::\d+:|-\d+-)")  # "path:12:text" of a match, "path-12-text" of a line around it


_MATCH = re.compile(r"((?:[A-Za-z]:)?[^:]+?):\d+:")  # a matching line only, not the lines around it


def _write_like(path: Path, text: str) -> None:
    """Write an edited file back in the same encoding, so a UTF-16 .ps1/.reg does not silently become UTF-8 and
    a UTF-8 BOM'd .ps1 keeps its BOM (Windows PowerShell 5.1 reads a BOM-less file as ANSI, so Turkish characters
    get garbled). A cp1254 .bat must not be converted to UTF-8."""
    write_encoded(path, text, file_encoding(path))


def snapshot(ctx: ToolContext, p: Path) -> None:
    """For undo: save the file's state from before it was first touched in this turn."""
    cp = ctx.state.get("checkpoint")
    if cp is None:
        return
    key = str(p)
    if key not in cp:
        try:
            cp[key] = p.read_bytes() if p.exists() else None
        except OSError:
            pass  # unreadable: no checkpoint for this file


def _page_range(pages: str | None, total: int) -> list[int]:
    if not pages:
        return list(range(total))
    out: list[int] = []
    for part in str(pages).replace(" ", "").split(","):
        a, _, b = part.partition("-")
        try:
            lo, hi = int(a), int(b or a)
        except ValueError as e:
            raise ToolError(f"could not understand pages: {pages!r} (e.g. '3' or '1-5')") from e
        out += [i - 1 for i in range(max(lo, 1), min(hi, total) + 1)]
    if not out:
        raise ToolError(f"pages={pages!r} is out of range; the PDF has {total} pages")
    return out


def read_pdf(p: Path, pages: str | None, max_chars: int, more: str = "ask for a smaller range with pages") -> str:
    """Extract text from a PDF: with pypdf if available, otherwise with pdftotext (poppler)."""
    try:
        from pypdf import PdfReader
    except ImportError:
        PdfReader = None
    if PdfReader is not None:
        try:
            reader = PdfReader(str(p))
            total = len(reader.pages)
            parts = [f"--- page {i + 1}/{total} ---\n{(reader.pages[i].extract_text() or '').strip()}"
                     for i in _page_range(pages, total)]
        except ToolError:
            raise
        except Exception as e:  # noqa: BLE001 - corrupt/encrypted PDF
            raise ToolError(f"could not read the PDF: {type(e).__name__}: {e}") from e
        text = "\n\n".join(parts)
    elif shutil.which("pdftotext"):
        cmd = ["pdftotext", "-layout"]
        if pages:
            a, _, b = str(pages).partition("-")
            cmd += ["-f", a.strip(), "-l", (b or a).strip()]
        r = subprocess.run(cmd + [str(p), "-"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=60, creationflags=NO_WINDOW)
        if r.returncode != 0:
            raise ToolError(f"pdftotext error: {r.stderr.strip()[:300]}")
        text = r.stdout
    else:
        raise ToolError("reading PDFs needs pypdf: run 'pip install pypdf' with run_command, then try again")
    if not text.strip() or not re.sub(r"--- page \d+/\d+ ---", "", text).strip():
        return f"{p}: the PDF has no text (it may be a scanned image; use the screen/vision tools to see the pages)"
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n... [cut; {more}]"
    return text


def render_notebook(p: Path) -> str:
    """Convert a Jupyter notebook into readable text cell by cell (source + text outputs)."""
    from alice.docread import Unreadable, notebook_text

    try:
        return notebook_text(_read_text(p))
    except Unreadable as e:
        raise ToolError(f"could not read the ipynb: {e}") from e


def _mtime(p: Path) -> int:
    try:
        return p.stat().st_mtime_ns
    except OSError:
        return 0


def _stamp(p: Path) -> tuple[int, int]:
    """The file's state: (modification time, size). Time alone is not enough on Windows: two writes in a row can
    get the same timestamp, and a file changed in between was counted as "unchanged". Size is compared too."""
    try:
        st = p.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return 0, -1


READ_PARTS = 64  # separate parts of one file remembered as read
_reads_lock = threading.Lock()  # read_file runs in parallel: two pages of one file must both be remembered


def mark_read(ctx: ToolContext, p: Path, span: tuple[int, int] | None = None, size: int = 0) -> None:
    """Mark as read in this session: so editing tools know which state of the file they are writing against.

    The record is the file's stamp. When only part of the text was delivered (span: its start and end among `size`
    characters), the parts seen so far follow the stamp, until together they cover the whole text: write_file must not
    replace lines the model never saw."""
    with _reads_lock:
        seen, stamp = ctx.state.setdefault("read_files", {}), _stamp(p)
        old = tuple(seen.get(str(p), ()))
        if span is None or old == stamp:
            seen[str(p)] = stamp
            return
        parts = [span, *zip(old[2::2], old[3::2], strict=True)] if old[:2] == stamp else [span]
        merged: list[tuple[int, int]] = []
        for a, b in sorted(parts):
            if merged and a <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
            else:
                merged.append((a, b))
        whole = merged[0][0] <= 0 and merged[0][1] >= size
        seen[str(p)] = stamp if whole else (*stamp, *(n for part in merged[:READ_PARTS] for n in part))


def mark_edited(ctx: ToolContext, p: Path, whole: bool | None = None) -> None:
    """Mark a file as read after changing a part of it. If the model had not seen all of it, it still hasn't, and the
    positions of what it saw have moved: the file can be edited on, but replacing it needs a new read. whole: whether
    all of it was seen; by default what the record says."""
    if whole is None:
        whole = seen_whole(ctx, p)
    mark_read(ctx, p, None if whole else (0, 0), 1)


def seen_whole(ctx: ToolContext, p: Path) -> bool:
    return len(ctx.state.get("read_files", {}).get(str(p), ())) == 2


def _text_lines(p: Path) -> list[str]:
    return (render_notebook(p) if p.suffix.lower() == ".ipynb" else _read_text(p)).splitlines()


def _first_unread(p: Path, parts: tuple[int, ...]) -> int:
    """The line at which the first part that was not delivered begins."""
    gap = parts[1] if parts[0] <= 0 else 0
    for n, line in enumerate(_text_lines(p), 1):
        if gap <= len(line):
            return n
        gap -= len(line) + 1
    return 1


_READS = ("read_file", "write_file", "edit_file", "multi_edit", "notebook_edit")


_CUT = re.compile(r"more lines; continue with offset=|goes on: \d+ more characters|characters cut\]")


def restore_reads(ctx: ToolContext, messages: list[dict[str, Any]], saved_at: float) -> int:
    """Rebuild the "read" record of a chat loaded from disk, from its history. The record was only kept in memory, so
    after ALICE restarted (update, crash) a model that wanted to edit a file it had just read got a "not read in this
    session" error and had to read it again. Only files unchanged on disk since the chat's last save (saved_at) count
    as read; if one changed, editing against the old content is still rejected."""
    from alice import workspace

    if os.environ.get("ALICE_HOST") or workspace.active():
        return 0  # never stat user-supplied paths in the server process
    ok = {m.get("tool_call_id"): str(m.get("content") or "") for m in messages
          if m.get("role") == "tool" and not str(m.get("content") or "").startswith(("ERROR:", "HATA:"))}
    n = 0
    for m in messages:
        for tc in m.get("tool_calls") or []:
            fn = tc.get("function") or {}
            if (fn.get("name") not in _READS and fn.get("name") != "apply_patch") or tc.get("id") not in ok:
                continue
            try:
                args = json.loads(fn.get("arguments") or "{}")
                if fn.get("name") == "apply_patch":  # files the patch wrote (added, edited, moved)
                    from alice.tools.patch import parse_patch

                    paths = {o.move_to or o.path: o.kind == "add" for o in parse_patch(str(args.get("patch") or ""))
                             if o.kind != "delete"}
                elif fn.get("name") == "read_file":
                    # Which part an earlier page held can't be told for sure any more: only a read that gave all counts.
                    paths = {args.get("path"): not any(args.get(k) for k in ("offset", "limit", "symbol", "pages"))
                             and not _CUT.search(ok[tc.get("id")])}
                else:
                    paths = {args.get("path"): fn.get("name") == "write_file"}
                targets = [(ctx.resolve(str(x)), whole) for x, whole in paths.items() if x]
            except Exception:  # noqa: BLE001 - corrupt history record: skip
                continue
            for p, whole in targets:
                if not p.is_file():
                    continue
                if _mtime(p) / 1e9 <= saved_at:  # changed after the save (even in the same second): not read
                    mark_edited(ctx, p, whole or seen_whole(ctx, p))
                    n += 1
    return n


def require_read(ctx: ToolContext, p: Path, whole: bool = False) -> None:
    """No editing without reading first (the Edit/Write rule from Claude Code). The model must not guess the file's
    content or overwrite it from memory of an old version; if the file changed on disk after it was read (by the user
    or another tool), it must be read again. whole: the file is replaced, so all of its text must have been delivered,
    not just a page. Disabled with [agent] require_read_before_edit = false."""
    if not ctx.config.agent.get("require_read_before_edit", True):
        return
    seen = ctx.state.get("read_files", {})
    key = str(p)
    if key not in seen:
        raise ToolError(f"'{p.name}' ({p}) has not been read in this session. Read it with read_file first, then edit "
                        f"(don't guess the content).") 
    if tuple(seen[key][:2]) != _stamp(p):
        raise ToolError(f"'{p.name}' ({p}) changed on disk after it was read: it was written to since read_file, so it can't be "
                        f"edited against the old content. Read its current state with read_file, then edit.")
    if whole and len(seen[key]) > 2:
        raise ToolError(f"only part of '{p.name}' ({p}) has been read, and this would replace all of it. Read the rest "
                        f"with read_file first (offset={_first_unread(p, tuple(seen[key][2:]))}), or change just a part "
                        f"of it with edit_file.")


def _find_symbol_range(lines: list[str], symbol: str) -> tuple[int, int]:
    """Finds the start and end line indices (0-based) of a symbol/function/class definition in the text.
    Supports Python, JS/TS, Rust and C-style languages."""
    symbol_pat = re.escape(symbol)
    patterns = [
        re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+" + symbol_pat + r"\b"),  # Python/Ruby
        re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function|class|const|let|var|type|interface|enum)\s+" + symbol_pat + r"\b"),  # JS/TS
        re.compile(r"^\s*(?:pub\s+)?(?:fn|struct|enum|trait|impl|type)\s+" + symbol_pat + r"\b"),  # Rust
        re.compile(r"^\s*(?:public|private|protected|static|final|abstract|class|struct|interface|enum|void|int|string|bool)\s+.*\b" + symbol_pat + r"\s*(?:\(|{)"), # C++/Java/C#/Go
    ]

    matches: list[int] = []
    for idx, line in enumerate(lines):
        for pat in patterns:
            if pat.search(line):
                matches.append(idx)
                break

    if not matches:
        # Fallback: any line that matches as a whole word
        fallback_pat = re.compile(r"\b" + symbol_pat + r"\b")
        for idx, line in enumerate(lines):
            if fallback_pat.search(line):
                matches.append(idx)
                break

    if not matches:
        raise ToolError(f"symbol '{symbol}' was not found in the file.")

    start_idx = matches[0]
    start_line = lines[start_idx]
    start_indent = len(start_line) - len(start_line.lstrip())

    brace_count = 0
    has_braces = False
    end_idx = start_idx

    for i in range(start_idx, len(lines)):
        l = lines[i]
        brace_count += l.count("{") - l.count("}")
        if "{" in l:
            has_braces = True
        end_idx = i
        if has_braces:
            if brace_count <= 0 and i > start_idx:
                break
        else:
            if i > start_idx:
                stripped = l.strip()
                if stripped and not stripped.startswith(("#", "//", "/*", "*")):
                    current_indent = len(l) - len(l.lstrip())
                    if current_indent <= start_indent:
                        end_idx = i - 1
                        break
    return start_idx, max(start_idx, end_idx)


SPEECH_MAX = 24_000_000  # bytes: what the speech services take in one request
DOCUMENT_CHARS = 2_000_000


def _speech(ctx: ToolContext, p: Path) -> str | None:
    """What is said in a sound or video file, through the app's own speech recognition; None for any other file."""
    from alice import docread

    if p.suffix.lower() not in docread.AUDIO_EXT | docread.VIDEO_EXT:
        return None
    kind, size = docread.kind_of(p), p.stat().st_size
    if size > SPEECH_MAX:
        raise ToolError(f"{p} is a binary file ({kind}, {size} bytes), too large to listen to at once (at most "
                        f"{SPEECH_MAX // 1_000_000} MB): take its sound out in shorter pieces with ffmpeg first")
    heard = ctx.state.get("heard")
    if heard and heard[:2] == (str(p), _stamp(p)):  # the next page of a long one: not sent to be transcribed again
        return heard[2]
    from alice.tools.soundtool import engine
    from alice.voice.stt import STTError, nothing_said

    try:
        text = engine(ctx.config, "").transcribe_file(p.read_bytes(), "sound" + p.suffix.lower())
    except STTError as e:
        raise ToolError(f"{p} is a binary file ({kind}, {size} bytes) and could not be turned into words: {e}") from e
    if nothing_said(text):
        return ""
    ctx.state["heard"] = (str(p), _stamp(p), text)
    return text


def _document(p: Path) -> tuple[str, str, list[str]]:
    """(text, note, pictures) of a file that isn't plain text, or a ToolError that says what the file is."""
    from alice import docread

    doc = docread.read(p, DOCUMENT_CHARS)
    if not doc.text and not doc.images:
        raise ToolError(f"{p} is a binary file ({doc.kind}, {p.stat().st_size} bytes)" + (f": {doc.note}" if doc.note else ""))
    more = "; there is more in the file than is here" if doc.cut else ""
    return doc.text, f"{doc.kind}{': ' + doc.note if doc.note else ''}{more}", doc.images


PAGE_NOTE = 200  # characters kept free in a page for the note that says where to go on


def _page(lines: list[str], start: int, limit: int, column: int, room: int) -> tuple[str, int, int]:
    """The numbered lines from `start` that fit in `room` characters, and the line and column the next page starts at.
    A line that doesn't fit begins the next page; one longer than a whole page is given in pieces."""
    out: list[str] = []
    n = start
    while n <= min(len(lines), start - 1 + limit):
        head, line = f"{n:>6}\t", lines[n - 1][column - 1:]
        left = room - len(head) - 1
        if len(line) > left:
            if not out:
                out.append(head + line[:left])
                column += left
            break
        out.append(head + line)
        room = left - len(line)
        n, column = n + 1, 1
    return "\n".join(out), n, column


def _attached(p: Path) -> bool:
    from alice.config import alice_home

    return p.is_relative_to((alice_home() / "attachments").resolve())


def _fence_attached(ctx: ToolContext, p: Path, result: ToolResult) -> ToolResult:
    """A file attached to a chat is outside content each time it is read, also in a later turn (alice/app/attachments.py)."""
    from alice import guard

    if not guard.enabled(ctx) or not _attached(p):
        return result
    from dataclasses import replace

    guard.mark(ctx, "attached file")
    return replace(result, text=guard.wrap("attached file", result.text))


class ReadFile(Tool):
    name = "read_file"
    parallel_safe = True
    description = (
        "Reads a file with line numbers. Images are shown to you; PDF, Office, EPUB and mail come as "
        "text, .ipynb as cells, an archive as its file list, sound and video as what is said.\n"
        "- A long file comes in pages of whole lines; the end says which offset to go on from.\n"
        "- When you already know which part you need, only read that part: offset/limit, or symbol "
        "for one function or class. In a big file grep finds the place.\n"
        "- Read a file before you edit it.\n"
        "- Do NOT re-read a file you just edited to verify: the edit would have failed if it had not "
        "been applied."
    )
    parameters = obj({
        "path": {"type": "string", "description": "File path, absolute or relative to the working folder."},
        "offset": {"type": "integer", "description": "First line to read. Default 1."},
        "limit": {"type": "integer", "description": "Maximum lines to read. Default 2000."},
        "column": {"type": "integer", "description": "Character to start at in a line too long for one page."},
        "symbol": {"type": "string", "description": "Name of a function or class: only its block is read."},
        "pages": {"type": "string", "description": "PDF only: '3' or '1-5'. Default: all."},
    }, ["path"])

    def summary(self, args: dict[str, Any]) -> str:
        s = args.get("symbol")
        extra = f" [{s}]" if s else (f" (line {args['offset']}+)" if args.get("offset") else "")
        return f"{args.get('path', '')}{extra}"[:120]

    def run(self, ctx: ToolContext, path: str, offset: int = 1, limit: int = 2000, pages: str | None = None,
            symbol: str | None = None, column: int = 1) -> ToolResult:
        p = ctx.resolve(path)
        if not p.exists():
            raise ToolError(f"file not found: {p}{elsewhere.hint(ctx, path)}")
        if p.is_dir():
            raise ToolError(f"{p} is a folder; use list_dir")
        return _fence_attached(ctx, p, self._read(ctx, p, offset, limit, pages, symbol, column))

    def _read(self, ctx: ToolContext, p: Path, offset: int, limit: int, pages: str | None, symbol: str | None,
              column: int) -> ToolResult:
        if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"):
            from alice.tools.imaging import file_to_png_b64
            mark_read(ctx, p)
            return ToolResult(f"image: {p}", images=[file_to_png_b64(p, ctx.config.agent.get("screenshot_max_width", 1366))])
        header, images = "", []
        pdf = p.suffix.lower() == ".pdf"
        document = not pdf and (p.suffix.lower() in (".rtf", ".eml") or _is_binary(p))
        if pdf:
            if _attached(p):  # from outside: a PDF made to hang its reader must not hang ALICE
                from alice import docread

                doc = docread.read(p, DOCUMENT_CHARS, pages=pages or "")
                if not doc.text and not doc.images:
                    raise ToolError(doc.note or "could not read the PDF")
                lines, images = doc.text.splitlines(), doc.images  # a scan has pictures of its pages and no text
                if doc.note or doc.cut:
                    header = f"[{doc.note or 'there is more in the file than is here'}]\n"
            else:
                lines = read_pdf(p, pages, DOCUMENT_CHARS).splitlines()
        elif document:
            said = _speech(ctx, p)
            if said == "":
                from alice import docread

                return ToolResult(f"{p}: {docread.kind_of(p)} with no words in it (music or noise)")
            if said is not None:
                header, text = f"[what is said in {p.name}, a recording, not the user]\n", said
            else:
                text, note, images = _document(p)
                header = f"[{note}]\n" if note else ""
            lines = text.splitlines()
        else:
            lines = _text_lines(p)
        if symbol:
            s_start, s_end = _find_symbol_range(lines, symbol)
            offset, limit, column = s_start + 1, (s_end - s_start) + 1, 1
            header += f"[Read symbol '{symbol}' (lines {offset}-{s_end + 1})]\n"

        start, limit, column = max(int(offset or 1), 1), max(int(limit or 2000), 1), max(int(column or 1), 1)
        if start > len(lines) and lines:
            # It used to say "(boş dosya)" (empty file): the model took a full file for an empty one.
            raise ToolError(f"offset={start} is past the end of the file: {p.name} has {len(lines)} lines")
        if column > 1 and column > len(lines[start - 1] if lines else ""):
            raise ToolError(f"column={column} is past the end of line {start}")
        # The page ends where the output does: what came after the limit used to be cut out of the middle later on,
        # and the file still counted as read.
        most = int(ctx.config.agent.get("tool_output_chars", 12000))
        body, end, end_column = _page(lines, start, limit, column, max(most - len(header) - PAGE_NOTE, PAGE_NOTE))
        more = len(lines) - end + 1
        again = " and the same pages" if pdf and pages else ""
        if end_column > 1:
            rest = len(lines[end - 1]) - end_column + 1
            body += (f"\n... (line {end} goes on: {rest} more characters; continue with offset={end} and column={end_column}{again}"
                     + (f", or skip to the next line with offset={end + 1})" if more > 1 else ")"))
        elif more > 0:
            body += f"\n... ({more} more lines; continue with offset={end}{again})"
        # Count the file as "read" only once its content is actually delivered: if the symbol is not found, it must not be
        # counted (otherwise edit_file would let an agent edit content it never saw). A document's text is not the
        # file itself, so it opens no way to edit or overwrite it.
        if pdf and pages:
            mark_edited(ctx, p, False)  # lines are counted within the chosen pages, so they say nothing about the file
        elif not document:
            at = [0]
            for line in lines:
                at.append(at[-1] + len(line) + 1)
            mark_read(ctx, p, (at[start - 1] + column - 1, at[end - 1] + end_column - 1), at[-1])
        return ToolResult(header + (body or ("" if images else "(empty file)")),
                          images=images if start == 1 and column == 1 else [])


class WriteFile(Tool):
    name = "write_file"
    description = (
        "Writes a file, overwriting it if one exists; missing folders are created.\n"
        "- When to use: creating a new file, or fully replacing one you have already read. "
        "Overwriting a file you haven't read, or that changed since, fails.\n"
        "- For partial changes use edit_file or multi_edit instead.\n"
        "- Don't create docs or READMEs the user didn't ask for."
    )
    parameters = obj({
        "path": {"type": "string", "description": "Path of the file to write, absolute or relative to the working "
                                                  "folder."},
        "content": {"type": "string", "description": "The whole new content of the file."},
    }, ["path", "content"])
    risk = WRITE

    def summary(self, args: dict[str, Any]) -> str:
        return f"{args.get('path')} ({len(args.get('content', ''))} karakter)"

    def run(self, ctx: ToolContext, path: str, content: str) -> ToolResult:
        p = ctx.resolve(path)
        if p.is_file():
            require_read(ctx, p, whole=True)
        snapshot(ctx, p)
        p.parent.mkdir(parents=True, exist_ok=True)
        existed = p.exists()
        before = _read_text(p) if existed and not _is_binary(p) else ""
        if existed and p.stat().st_size:
            old = _read_text(p)  # read_file shows no line ends: a CRLF .bat came back with bare LFs
            if "\r\n" in old and old.count("\r\n") == old.count("\n") and "\r\n" not in content:
                content = content.replace("\n", "\r\n")
            _write_like(p, content)
        else:
            write_encoded(p, content, "utf-8")
        mark_read(ctx, p)  # it knows the state it just wrote, so it can edit right after
        return ToolResult(f"{'updated' if existed else 'created'}: {p} ({len(content.splitlines())} lines)",
                          diff=make_diff(path, before.replace("\r\n", "\n"), content.replace("\r\n", "\n")))


def _apply_edit(text: str, old: str, new: str, replace_all: bool, where: str = "") -> tuple[str, int]:
    """Apply one change to the text in memory. Raises ToolError if it is not found or ambiguous."""
    if old == new:
        raise ToolError(f"{where}old_string and new_string are the same")
    if not old:
        raise ToolError(f"{where}old_string can't be empty")
    count = text.count(old)
    if count == 0 and "\r\n" in text:
        # Models often send LF for CRLF files.
        old_crlf = old.replace("\r\n", "\n").replace("\n", "\r\n")
        if old_crlf in text:
            old, new = old_crlf, new.replace("\r\n", "\n").replace("\n", "\r\n")
            count = text.count(old)
    if count == 0:
        # Diagnose the error: what kind of mismatch is it? Is the content nearly the same, or really absent?
        norm_old = "".join(old.split())
        norm_text = "".join(text.split())
        if norm_old in norm_text:
            hint = "\n[HINT: The text itself is in the file, but with different spaces/indentation/tabs. " \
                   "Copy the lines from the read_file output exactly (without the line numbers).]"
        else:
            hint = _similar_hint(text, old)
        raise ToolError(f"{where}old_string was not found in the file. Read the file again with read_file and copy it exactly.{hint}")
    if "\r\n" in text and text.count("\r\n") == text.count("\n") and "\n" in new and "\r\n" not in old:
        # In a CRLF file, when the old text has no line ending, the new text's LFs were not converted and the file
        # kept mixed line endings.
        new = new.replace("\r\n", "\n").replace("\n", "\r\n")
    if count > 1 and not replace_all:
        lines = text.splitlines()
        old_lines = [l.strip() for l in old.splitlines() if l.strip()]
        probe = old_lines[0] if old_lines else old.strip()
        where_at = [i + 1 for i, l in enumerate(lines)
                    if probe in l or (probe and difflib.SequenceMatcher(None, probe, l.strip()).ratio() > 0.8)]
        loc = ""
        if where_at:
            shown = ", ".join(map(str, where_at[:5]))
            loc = f" (lines {shown}{'...' if len(where_at) > 5 else ''})"
        raise ToolError(f"{where}old_string occurs {count} times{loc}; add context or use replace_all=true")
    if replace_all:
        return text.replace(old, new), count
    return text.replace(old, new, 1), 1


def _similar_hint(text: str, old: str) -> str:
    """For an old_string that was not found, find the most similar lines and produce a guiding hint."""
    lines = text.splitlines()
    old_lines = [l.strip() for l in old.splitlines() if l.strip()]
    if not old_lines:
        return ""
    probe = old_lines[0]
    probe_words = set(re.findall(r"\w\w+", probe))
    scored: list[tuple[float, int, str]] = []
    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped:
            continue
        ratio = difflib.SequenceMatcher(None, probe, stripped).ratio()
        overlap = len(probe_words & set(re.findall(r"\w\w+", stripped))) / max(len(probe_words), 1)
        score = max(ratio, overlap)
        if score >= 0.55:
            scored.append((score, i, stripped))
    scored.sort(reverse=True)
    top = scored[:3]
    if not top:
        return "\n[HINT: No similar line was found either; the file changed a lot. Read the whole file with read_file.]"
    shown = "\n  ".join(f"line {i}: {line[:100]}" for _, i, line in top)
    return f"\n[HINT: Similar lines found:\n  {shown}\n Look at the current lines with read_file and copy them exactly.]"


class EditFile(Tool):
    name = "edit_file"
    description = (
        "Performs exact string replacement in a file and shows the diff.\n"
        "- You must read the file with read_file in this conversation before editing, or the call "
        "fails; also when it changed on disk since.\n"
        "- old_string must match the file exactly, including indentation, and be unique, or the edit "
        "fails: add surrounding lines. Strip the line number and tab that read_file puts in front.\n"
        "- replace_all=true replaces every occurrence instead.\n"
        "- Several changes in one file: multi_edit. A new file: write_file."
    )
    parameters = obj({
        "path": {"type": "string", "description": "Path of the file to edit."},
        "old_string": {"type": "string", "description": "Text to replace, exactly as in the read_file output, without "
                                                        "line numbers. Add the lines before/after if needed to make "
                                                        "it unique."},
        "new_string": {"type": "string", "description": "Text to put in its place; must differ from old_string."},
        "replace_all": {"type": "boolean", "description": "true: replace every occurrence of old_string (e.g. a "
                                                          "rename). Default false."},
    }, ["path", "old_string", "new_string"])
    risk = WRITE

    def summary(self, args: dict[str, Any]) -> str:
        return str(args.get("path"))

    def run(self, ctx: ToolContext, path: str, old_string: str, new_string: str, replace_all: bool = False) -> ToolResult:
        p = ctx.resolve(path)
        if not p.is_file():
            raise ToolError(f"file not found: {p}")
        require_read(ctx, p)
        before = _read_text(p)
        text, n = _apply_edit(before, old_string, new_string, replace_all)
        snapshot(ctx, p)
        _write_like(p, text)
        mark_edited(ctx, p)
        return ToolResult(f"edited: {p} ({n} changes)",
                          diff=make_diff(path, before.replace("\r\n", "\n"), text.replace("\r\n", "\n")))


class MultiEdit(Tool):
    name = "multi_edit"
    description = ("Makes several changes in one file at once and shows the combined diff.\n"
                   "- edits are applied in order (each on the result of the previous one); if even one fails, NOTHING "
                   "is written to the file.\n"
                   "- Each edit follows the edit_file rules: old_string must be exact and unique, or "
                   "replace_all=true. Don't search a later edit for text an earlier edit changed.\n"
                   "- Read it with read_file first (an unread or since-changed file is refused). For a new file use "
                   "write_file.")
    parameters = obj({
        "path": {"type": "string", "description": "Path of the file to edit."},
        "edits": {"type": "array", "minItems": 1, "description": "Changes to apply in order.", "items": obj({
            "old_string": {"type": "string", "description": "Text to replace (exact)."},
            "new_string": {"type": "string", "description": "Text to put in its place."},
            "replace_all": {"type": "boolean", "description": "Replace every occurrence. Default false."},
        }, ["old_string", "new_string"])},
    }, ["path", "edits"])
    risk = WRITE

    def summary(self, args: dict[str, Any]) -> str:
        return f"{args.get('path')} ({len(args.get('edits') or [])} changes)"

    def run(self, ctx: ToolContext, path: str, edits: list[dict[str, Any]]) -> ToolResult:
        p = ctx.resolve(path)
        if not p.is_file():
            raise ToolError(f"file not found: {p}")
        if not edits:
            raise ToolError("edits is empty")
        require_read(ctx, p)
        before = _read_text(p)
        text = before
        total = 0
        for i, e in enumerate(edits, 1):
            if not isinstance(e, dict) or "old_string" not in e or "new_string" not in e:
                raise ToolError(f"edit {i}: old_string and new_string are required")
            text, n = _apply_edit(text, str(e["old_string"]), str(e["new_string"]), bool(e.get("replace_all")),
                                  where=f"edit {i}/{len(edits)}: ")
            total += n
        snapshot(ctx, p)
        _write_like(p, text)
        mark_edited(ctx, p)
        return ToolResult(f"edited: {p} ({len(edits)} edits, {total} changes)",
                          diff=make_diff(path, before.replace("\r\n", "\n"), text.replace("\r\n", "\n")))


# Folders the user calls "İndirilenler" (Downloads), "Masaüstü" (Desktop). The model used to try dozens of PowerShell
# commands to find them (voice.log: 40+ run_command calls in a minute); the name now maps straight to the folder.
KNOWN_FOLDERS = {
    "downloads": ["Downloads"], "indirilenler": ["Downloads"], "i̇ndirilenler": ["Downloads"],
    "desktop": ["OneDrive/Desktop", "OneDrive/Masaüstü", "Desktop"], "masaüstü": ["OneDrive/Desktop",
                                                                                "OneDrive/Masaüstü", "Desktop"],
    "documents": ["OneDrive/Documents", "OneDrive/Belgeler", "Documents"],
    "belgeler": ["OneDrive/Documents", "OneDrive/Belgeler", "Documents"],
    "pictures": ["OneDrive/Pictures", "Pictures"], "resimler": ["OneDrive/Pictures", "Pictures"],
    "videos": ["Videos"], "videolar": ["Videos"], "music": ["Music"], "müzik": ["Music"],
}


def known_folder(path: str) -> Path | None:
    """'İndirilenler', 'downloads', 'Masaüstü' -> the user's folder for that (the OneDrive one if it was moved there)."""
    key = path.strip().strip("/\\").lower()
    for cand in KNOWN_FOLDERS.get(key, []):
        p = Path.home() / cand
        if p.is_dir():
            return p
    if KNOWN_FOLDERS.get(key) == ["Downloads"]:
        # A moved Downloads folder (other drive, Properties > Location) is not in ~/Downloads: use Windows' location.
        # It used to return None and report "klasör yok: <çalışma klasörü>/İndirilenler" (folder not found).
        from alice.tools.fetch_file import downloads_dir

        p = downloads_dir()
        if p.is_dir():
            return p
    return None


def _when(ts: float) -> str:
    from datetime import datetime

    return datetime.fromtimestamp(ts).strftime("%d.%m.%Y %H:%M")


class ListDir(Tool):
    name = "list_dir"
    parallel_safe = True
    description = ("Lists the files and subfolders of one folder with their sizes and types; it does not go into "
                   "subfolders.\n"
                   "- Pass 'Downloads', 'Desktop', 'Documents' (or 'İndirilenler', 'Masaüstü', 'Belgeler') directly "
                   "as path.\n"
                   "- 'The file I downloaded last': sort=newest (newest first, with dates).\n"
                   "- Files by name pattern in a whole tree: glob. Text inside files: grep. A file whose name the "
                   "user only half remembers: find_files.\n"
                   "- Don't use run_command (dir/ls) for folder contents.")
    parameters = obj({
        "path": {"type": "string", "description": "Folder path, or 'Downloads', 'Desktop', 'Documents'. Default: the "
                                                  "working folder."},
        "sort": {"type": "string", "enum": ["name", "newest"], "description": "name (default) or newest: most "
                                                                              "recently changed first, with dates."},
        "limit": {"type": "integer", "description": "Maximum items (default 500; 30 for newest)."},
    })

    def summary(self, args: dict[str, Any]) -> str:
        return str(args.get("path") or ".")

    def run(self, ctx: ToolContext, path: str = ".", sort: str = "name", limit: int | None = None) -> ToolResult:
        p = (None if "workspace_root" in ctx.state else known_folder(path)) or ctx.resolve(path)
        if not p.is_dir():
            raise ToolError(f"folder not found: {p}")
        newest = sort == "newest"
        limit = max(1, min(int(limit or (30 if newest else 500)), 500))

        def mtime(x: Path) -> float:
            try:
                return x.stat().st_mtime
            except OSError:
                return 0.0

        entries = list(p.iterdir())
        entries.sort(key=(lambda x: -mtime(x)) if newest else (lambda x: (not x.is_dir(), x.name.lower())))
        rows = []
        for e in entries[:limit]:
            try:
                when = f", {_when(e.stat().st_mtime)}" if newest else ""
                rows.append(f"{e.name}/{'  (' + when[2:] + ')' if when else ''}" if e.is_dir()
                            else f"{e.name}  ({e.stat().st_size} B{when})")
            except OSError:
                rows.append(f"{e.name}  (not accessible)")
        more = f"\n... and {len(entries) - limit} more items" if len(entries) > limit else ""
        return ToolResult(f"{p}\n" + "\n".join(rows) + more if rows else f"{p} is empty")


class Glob(Tool):
    name = "glob"
    parallel_safe = True
    description = (
        "Fast file name matching. Supports patterns like '**/*.py' or 'src/**/*.ts'. Returns matching"
        " paths, most recently changed first, at most 300. For text inside files use grep, for "
        "installed programs windows action=find. Dot folders, build output and installed packages (.github, "
        "dist, node_modules...) are searched only when the pattern or path names them. '**' in the user folder or a drive root is slow: "
        "give a narrow path."
    )
    parameters = obj({
        "pattern": {"type": "string", "description": "Glob pattern, relative to path: '**/*.py' (any depth), '*.txt' "
                                                     "(that folder only), 'src/**/test_*.py'."},
        "path": {"type": "string", "description": "Folder to start the search in. Default: the working folder."},
    }, ["pattern"])

    def summary(self, args: dict[str, Any]) -> str:
        return str(args.get("pattern", ""))

    def run(self, ctx: ToolContext, pattern: str, path: str = ".") -> ToolResult:
        import time

        base = ctx.resolve(path)
        rx = glob_regex(pattern)
        # Without "**" the pattern's depth is bounded: no need to go any deeper.
        max_depth = None if "**" in pattern else pattern.replace("\\", "/").strip("/").count("/")
        hits: list[Path] = []
        note = ""
        named = {part for part in pattern.replace("\\", "/").split("/")[:-1] if part not in ("", ".", "**", "*")}  # asked for by name
        skipped: set[str] = set()
        deadline = time.monotonic() + SEARCH_SECONDS
        # Path.glob only yields matches: with few matches, the time/stop checks never ran and it still descended
        # into folders to skip (AppData, node_modules). We walk ourselves and check per folder.
        for root, dirs, files in os.walk(base):
            if ctx.cancelled():
                note = _limit_note("stopped by the user")
                break
            if time.monotonic() > deadline:
                note = _limit_note(f"{SEARCH_SECONDS:.0f} s limit reached")
                break
            rel_root = os.path.relpath(root, base).replace("\\", "/")
            rel_root = "" if rel_root == "." else rel_root + "/"
            depth = rel_root.count("/")
            if max_depth is not None and depth >= max_depth:
                dirs[:] = []
            left_out = {d for d in dirs if _skip_dir(d) and d not in named}
            skipped |= left_out
            dirs[:] = [d for d in dirs if d not in left_out]
            for name in [*files, *dirs]:
                if rx.match(rel_root + name):
                    hits.append(Path(root) / name)
            if len(hits) >= 2000:
                break
        hits.sort(key=lambda x: x.stat().st_mtime if x.exists() else 0, reverse=True)
        out = [str(h.relative_to(base)) for h in hits[:300]]
        if len(hits) > len(out):
            least = "at least " if len(hits) >= 2000 else ""  # the walk stopped there
            out.append(f"... ({least}{len(hits) - len(out)} more not shown; narrow the pattern or path)")
        return _with_note("\n".join(out) if out else "no matches" + _not_looked_in(skipped), note)


class Grep(Tool):
    name = "grep"
    parallel_safe = True
    description = (
        "Content search built on ripgrep. Prefer this over grep, rg or findstr in run_command. For "
        "file names use glob.\n"
        "- Regex syntax (e.g. 'log.*Error', 'def \\w+'); escape literal braces and brackets.\n"
        "- Filter files with glob (e.g. '*.py', '*.{ts,tsx}') or path: much faster.\n"
        "- output_mode: content (matching lines, default), files_with_matches (paths only, the "
        "cheapest first look), count.\n"
        "- context shows the lines around a match; multiline is for patterns that span lines.\n"
        "- max_results is the page size, offset the next page. Large result sets waste context: "
        "narrow the search instead."
    )
    parameters = obj({
        "pattern": {"type": "string", "description": "Regex, e.g. 'def \\w+_test' or 'TODO'. Escape special "
                                                     "characters (. ( [ {) to search for them literally."},
        "path": {"type": "string", "description": "Folder or file to search. Default: the working folder."},
        "glob": {"type": "string", "description": "Only files matching this pattern, e.g. '*.py' or '*.{ts,tsx}'."},
        "output_mode": {"type": "string", "enum": ["content", "files_with_matches", "count"],
                        "description": "content (lines, default), files_with_matches (file names), count."},
        "context": {"type": "integer", "description": "In content mode, lines to show before and after each match. "
                                                      "Default 0."},
        "ignore_case": {"type": "boolean", "description": "Case-insensitive search. Default false."},
        "multiline": {"type": "boolean", "description": "true: the pattern can span line ends ('.' matches line ends "
                                                        "too). Default false."},
        "max_results": {"type": "integer", "description": "Maximum result lines (page size). Default 200; lower it "
                                                          "for few results, page through many results with offset."},
        "offset": {"type": "integer", "description": "Skip this many result lines first (paging). Default 0."},
    }, ["pattern"])

    def summary(self, args: dict[str, Any]) -> str:
        where = f" ({args['glob']})" if args.get("glob") else ""
        mode = f" [{args['output_mode']}]" if args.get("output_mode") not in (None, "content") else ""
        return f"{args.get('pattern', '')}{where}{mode}"

    def run(self, ctx: ToolContext, pattern: str, path: str = ".", glob: str | None = None,
            output_mode: str = "content", context: int = 0, ignore_case: bool = False, multiline: bool = False,
            max_results: int = 200, offset: int = 0) -> ToolResult:
        base = ctx.resolve(path)
        if not base.exists():
            raise ToolError(f"path not found: {base}{elsewhere.hint(ctx, path)}")
        context = max(0, min(int(context or 0), 20))
        max_results = max(1, int(max_results or 200))
        offset = max(0, int(offset or 0))
        multiline = multiline or "\\n" in pattern  # a pattern that looks for a line end never matches a single line
        rg = shutil.which("rg")
        exact_total = True  # rg content mode stops at 100 matches per file: then the total is an "at least" count
        if rg:
            lines, note = self._rg(rg, ctx, base, pattern, glob, output_mode, context, ignore_case, multiline)
            if output_mode == "content" and len(lines) > offset + max_results:
                exact_total = False
        else:
            # Python path: collect all matches (cap MAX_SCAN_LINES); if cut early, the count is an "at least" number.
            lines, note, cut = self._py(ctx, base, pattern, glob, output_mode, context, ignore_case, multiline,
                                        MAX_SCAN_LINES)
            if cut:
                exact_total = False
                note = note or _limit_note(f"{MAX_SCAN_LINES} matching lines scanned")
        total = len(lines)
        page = lines[offset:offset + max_results]
        scanned = str(base) if base.is_dir() else str(base.parent)
        shown_total = f"{total}" if exact_total else f"at least {total}"
        if not page:
            if offset and total:
                # offset is past the last page: "no matches" would mislead; there are matches, just not on this page.
                body = f"no results on this page ({shown_total} matching lines, offset={offset} is past the last page)"
            else:
                body = f"no matches (pattern={pattern!r}"
                if glob:
                    body += f", glob={glob!r}"
                body += (f", searched in: {scanned}; hidden folders, build output, installed packages and what git ignores "
                         "are searched only when path points into them)")
                if glob:
                    body += ("\n[HINT: the glob filter may be too narrow; first see the files with files_with_matches, "
                             "then look at a single file with path.]")
        else:
            body = "\n".join(page)
            if total > offset + max_results:
                body += (f"\n... (showing {offset + max_results} of {shown_total} matching lines in total; "
                         f"continue with offset={offset + max_results}"
                         + (", or narrow the search with path/glob" if base.is_dir() else "")
                         + ")")
        # Grep: reading matches and their surrounding context lines counts as reading the file,
        # so the model can edit the matched lines without an extra read_file step if the file is unchanged.
        # Only in content mode: a count line ("file:3") shows none of the file, and counting it as read let edit_file
        # change lines the model had never seen.
        # Only those lines were seen, so write_file, which replaces the whole file, still asks for the rest of it.
        if output_mode == "content" and page:
            if base.is_file():
                shown = {base}
            else:
                root = base if rg else ctx.cwd  # rg names files from the searched folder, the other way from the working one
                shown = {f for ln in page if (m := _HIT.match(ln)) for f in (root / m[1], base / m[1]) if f.is_file()}
            for f in shown:
                mark_read(ctx, ctx.resolve(str(f)), (0, 0), sys.maxsize)
        return _with_note(body, note)

    @staticmethod
    def _rg(rg: str, ctx: ToolContext, base: Path, pattern: str, glob: str | None, mode: str, context: int,
            ignore_case: bool, multiline: bool) -> tuple[list[str], str]:
        cmd = [rg, "--no-heading", "--color", "never", "--max-columns", "300"]
        if mode == "files_with_matches":
            cmd.append("-l")
        elif mode == "count":
            cmd.append("-c")
        else:
            cmd.append("-n")
            if base.is_dir():
                cmd += ["-m", str(RG_PER_FILE)]
            if context:
                cmd += ["-C", str(context)]
        if ignore_case:
            cmd.append("-i")
        if multiline:
            cmd += ["-U", "--multiline-dotall"]
            # rg reads files raw: so a '\n' pattern doesn't fail on '\r' in CRLF files, turn it into '\r?\n'.
            pattern = re.sub(r"(?<!\\)\\n", r"\\r?\\n", pattern)
        if glob:
            cmd += ["-g", glob]
        # Relative paths: more readable and fewer tokens for the model.
        cmd += ["-e", pattern, "." if base.is_dir() else str(base)]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                               cwd=base if base.is_dir() else None, creationflags=NO_WINDOW)
        except subprocess.TimeoutExpired:
            return [], _limit_note("60 s limit reached")
        if r.returncode == 2 and not r.stdout.strip():
            # rg error (bad regex, missing path): swallowing it as "no matches" misleads the model.
            raise ToolError(f"rg error: {(r.stderr or '').strip()[:300]}")
        lines = [ln[2:] if ln.startswith("./") or ln.startswith(".\\") else ln for ln in r.stdout.splitlines()]
        if mode == "content" and base.is_dir():
            per_file = Counter(m[1] for ln in lines if (m := _MATCH.match(ln)))
            full = [name for name, n in per_file.items() if n >= RG_PER_FILE]
            if full:  # said after the matches: the search itself was not cut short
                lines.append(f"[only the first {RG_PER_FILE} matches per file are shown ({', '.join(full[:5])}); "
                             "search that file by path for the rest]")
        return lines, ""

    def _py(self, ctx: ToolContext, base: Path, pattern: str, glob: str | None, mode: str, context: int,
            ignore_case: bool, multiline: bool, enough: int) -> tuple[list[str], str, bool]:
        import time

        flags = (re.I if ignore_case else 0) | ((re.S | re.M) if multiline else 0)
        try:
            rx = re.compile(pattern, flags)
        except re.error as e:
            raise ToolError(f"invalid regex: {e}") from e
        out: list[str] = []
        note = ""
        truncated = False  # if the scan ended early, the match count is an "at least" number
        deadline = time.monotonic() + SEARCH_SECONDS
        files = [base] if base.is_file() else self._walk(base)
        for n, f in enumerate(files):
            if n % 200 == 0:
                if ctx.cancelled():
                    note = _limit_note("stopped by the user")
                    truncated = True
                    break
                if time.monotonic() > deadline:
                    note = _limit_note(f"{SEARCH_SECONDS:.0f} s limit reached")
                    truncated = True
                    break
            if n >= SEARCH_MAX_FILES:
                note = _limit_note(f"looked at {SEARCH_MAX_FILES} files")
                truncated = True
                break
            if glob and not _glob_match(f.name, glob, f.relative_to(base).as_posix() if base.is_dir() else f.name):
                continue
            try:
                if "workspace_root" in ctx.state and not f.resolve().is_relative_to(ctx.state["workspace_root"]):
                    continue
                # A file named by path is searched whole: skipping it answered "no matches" for a big log.
                if (f != base and f.stat().st_size > SEARCH_MAX_BYTES) or _is_binary(f):
                    continue
                text = _read_text(f).replace("\r\n", "\n")  # CRLF: multiline "\\n" patterns match Windows files too
            except OSError:
                continue
            try:
                shown = str(f.relative_to(ctx.cwd))
            except ValueError:
                shown = str(f.relative_to(base) if base.is_dir() else f)
            lines = text.splitlines()
            if multiline:
                # Like rg: show every line a match spans (a line end that closes the match stays on its own line).
                spans = [(text.count("\n", 0, m.start()), text.count("\n", 0, max(m.start(), m.end() - 1)))
                         for m in rx.finditer(text)]
                starts = sorted({first for first, _last in spans})
                hits = sorted({j for s, e in spans for j in range(s, min(e, len(lines) - 1) + 1)})
            else:
                starts = hits = [i for i, line in enumerate(lines) if rx.search(line)]
            if not starts:
                continue
            if mode == "files_with_matches":
                out.append(shown)
            elif mode == "count":
                out.append(f"{shown}:{len(starts)}")
            else:
                shown_lines: set[int] = set()
                hit = set(hits)
                prev = -2
                for i in hits:
                    for j in range(max(0, i - context), min(len(lines), i + context + 1)):
                        if j in shown_lines:
                            continue
                        if context and prev >= 0 and j > prev + 1:
                            out.append("--")
                        sep = ":" if j in hit else "-"
                        out.append(f"{shown}{sep}{j + 1}{sep}{lines[j][:300]}")
                        shown_lines.add(j)
                        prev = j
            if len(out) >= enough:
                truncated = True  # more matches may exist: the exact count is unknown
                break
        return out, note, truncated

    @staticmethod
    def _walk(base: Path):
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if not _skip_dir(d)]
            for name in files:
                yield Path(root) / name


def _glob_match(name: str, pattern: str, rel: str | None = None) -> bool:
    """fnmatch, plus brace alternatives such as '*.{ts,tsx}' (same behavior as rg -g).
    Like rg: a '/' in the pattern (e.g. 'src/**/*.py') matches the path relative to the root (rel), else the file name."""
    m = re.search(r"\{([^{}]*)\}", pattern)
    if m:
        return any(_glob_match(name, pattern[:m.start()] + alt + pattern[m.end():], rel)
                   for alt in m.group(1).split(","))
    pat = pattern.replace("\\", "/")
    if "/" in pat.rstrip("/"):
        target = (rel if rel is not None else name).replace("\\", "/")
        return bool(glob_regex(pat.lstrip("/")).match(target))
    return fnmatch.fnmatch(name, pat.rstrip("/"))


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.exists() and b.exists() and os.path.samefile(a, b)
    except OSError:
        return False


class FileOps(Tool):
    name = "file_ops"
    description = ("Moves or renames (move), copies, deletes files and folders and makes folders (mkdir). Use it instead "
                   "of move/copy/del/rm in run_command: deleted items go to ALICE's trash folder and can be brought back.\n"
                   "- Several files: a paths list, with a folder as destination.\n"
                   "- An existing target is replaced only with overwrite=true.")
    parameters = obj({
        "action": {"type": "string", "enum": ["move", "copy", "delete", "mkdir"], "description": "The operation to "
                                                                                                 "perform."},
        "path": {"type": "string", "description": "Source (mkdir: the folder to create)."},
        "paths": {"type": "array", "items": {"type": "string", "description": "Source path."},
                  "description": "Several sources, instead of path."},
        "destination": {"type": "string", "description": "move/copy target: a new path, or a folder to put it in."},
        "overwrite": {"type": "boolean", "description": "Replace an existing target."},
    }, ["action"])
    risk = WRITE

    def risk_for(self, args: dict[str, Any]) -> str:
        from alice.permissions import is_system_path
        from alice.tools.base import DANGER

        n = len(args.get("paths") or []) + (1 if args.get("path") else 0)
        if args.get("action") == "delete" and n > 20:
            return DANGER
        # Sources count as much as the destination: deleting or moving away a system file given as path asked no more
        # than an ordinary write, while the same file given in paths was dangerous.
        for key in ("path", "destination", *(["paths"] if args.get("paths") else [])):
            vals = args.get(key) or []
            for v in vals if isinstance(vals, list) else [vals]:
                try:
                    if is_system_path(Path(str(v)).expanduser().resolve()):
                        return DANGER
                except (OSError, ValueError):
                    return DANGER
        return WRITE

    def summary(self, args: dict[str, Any]) -> str:
        src = args.get("path") or ", ".join(map(str, args.get("paths") or []))
        dest = f" -> {args['destination']}" if args.get("destination") else ""
        return f"{args.get('action')} {src}{dest}"[:160]

    def run(self, ctx: ToolContext, action: str, path: str | None = None, paths: list[str] | None = None,
            destination: str | None = None, overwrite: bool = False) -> ToolResult:
        sources = [ctx.resolve(x) for x in ([path] if path else []) + list(paths or [])]
        if not sources:
            raise ToolError("path or paths is required")
        if action == "mkdir":
            for s in sources:
                s.mkdir(parents=True, exist_ok=True)
            return ToolResult("folder ready: " + ", ".join(map(str, sources)))
        missing = [str(s) for s in sources if not s.exists()]
        if missing:
            raise ToolError(f"not found: {', '.join(missing)}")
        if action == "delete":
            return ToolResult("moved to ALICE's own trash folder, not the system's recycle bin (move it back from there to undo):\n" +
                              "\n".join(f"{s} -> {self._trash(ctx, s)}" for s in sources))
        if not destination:
            raise ToolError(f"{action} needs a destination")
        dest = ctx.resolve(destination)
        given = Path(destination.rstrip("/\\")).name
        if given and given != dest.name and given.lower() == dest.name.lower():
            # On Windows, resolve() returns the on-disk letter case of an existing file: a "Rapor.txt" target became
            # "rapor.txt". The name the user typed is kept.
            dest = dest.with_name(given)
        into_dir = dest.is_dir() or len(sources) > 1 or destination.endswith(("/", "\\"))
        if into_dir and _same_file(sources[0], dest) and len(sources) == 1:
            into_dir = False  # renaming a folder to its own name (case only), not moving it inside itself
        if len(sources) > 1 and dest.exists() and not dest.is_dir():
            raise ToolError(f"with more than one source, the destination must be a folder: {dest}")
        plan = [(s, dest / s.name if into_dir else dest) for s in sources]
        for s, d in plan:
            case_rename = action == "move" and d.name != s.name and d.parent == s.parent and _same_file(s, d)
            if not case_rename and (d == s or s in d.parents):
                raise ToolError(f"{s} can't be {'moved' if action == 'move' else 'copied'} into itself")
            if d.exists() and not overwrite and not case_rename:
                raise ToolError(f"the destination already exists: {d} (overwrite=true to replace it)")
        done = []
        for s, d in plan:
            d.parent.mkdir(parents=True, exist_ok=True)
            if action == "move" and d.name != s.name and d.parent == s.parent and _same_file(s, d):
                # On Windows, a name that changes only in letter case ("rapor.txt" -> "Rapor.txt"): the target looks
                # "existing" but is the source itself. Before, overwrite=true trashed the source and the move failed.
                snapshot(ctx, s)
                os.rename(s, d)
                done.append(f"{s} -> {d}")
                continue
            if d.exists():
                self._trash(ctx, d)
            if action == "move":
                if s.is_file():
                    snapshot(ctx, s)
                    if str(s) in ctx.state.get("checkpoint", {}):  # undo must not remove the only copy
                        snapshot(ctx, d)
                shutil.move(str(s), str(d))
            elif action == "copy":
                if s.is_file():  # undo restores files; it can't delete a copied folder
                    snapshot(ctx, d)
                if s.is_dir():
                    shutil.copytree(s, d)
                else:
                    shutil.copy2(s, d)
            done.append(f"{s} -> {d}")
        return ToolResult(f"{'moved' if action == 'move' else 'copied'}:\n" + "\n".join(done))

    @staticmethod
    def _trash(ctx: ToolContext, p: Path) -> Path:
        import time

        from alice.config import alice_home

        if p.is_file():
            snapshot(ctx, p)
        box = alice_home() / "trash" / time.strftime("%Y%m%d-%H%M%S")
        box.mkdir(parents=True, exist_ok=True)
        target = box / p.name
        k = 1
        while target.exists():
            target = box / f"{p.stem}-{k}{p.suffix}"
            k += 1
        shutil.move(str(p), str(target))
        return target


class NotebookEdit(Tool):
    name = "notebook_edit"
    description = (
        "Replaces, inserts or deletes a single cell of a Jupyter notebook (.ipynb); the others and "
        "their outputs stay.\n"
        "- You must read the notebook with read_file first: the cell numbers (from 0) are there.\n"
        "- mode defaults to replace; insert adds a cell at that number, delete removes it.\n"
        "- A changed code cell loses its old output and is not run.\n"
        "- Don't edit an .ipynb with edit_file or write_file: that breaks its JSON."
    )
    parameters = obj({
        "path": {"type": "string", "description": "Path of the .ipynb file."},
        "cell": {"type": "integer", "description": "Cell number (starts at 0). For insert the new cell goes at this "
                                                   "number (cell count = append at the end)."},
        "mode": {"type": "string", "enum": ["replace", "insert", "delete"], "description": "replace: change the "
                                                                                           "cell's content | insert: "
                                                                                           "add a new cell | delete: "
                                                                                           "delete the cell. Default "
                                                                                           "replace."},
        "source": {"type": "string", "description": "The cell's new content (replace/insert)."},
        "cell_type": {"type": "string", "enum": ["code", "markdown"], "description": "Cell type for insert; if given "
                                                                                     "with replace, the type changes "
                                                                                     "too. Default code."},
    }, ["path", "cell"])
    risk = WRITE

    def summary(self, args: dict[str, Any]) -> str:
        return f"{args.get('path')} cell {args.get('cell')} ({args.get('mode') or 'replace'})"

    def run(self, ctx: ToolContext, path: str, cell: int, mode: str = "replace", source: str = "",
            cell_type: str = "") -> ToolResult:
        import json as _json

        p = ctx.resolve(path)
        if p.suffix.lower() != ".ipynb" or not p.is_file():
            raise ToolError(f"Jupyter notebook not found: {p}")
        require_read(ctx, p)
        before = _read_text(p)
        try:
            nb = _json.loads(before)
        except ValueError as e:
            raise ToolError(f"could not read the notebook (broken JSON): {e}") from e
        cells = nb.get("cells")
        if not isinstance(cells, list):
            raise ToolError("the notebook has no cell list")
        n = len(cells)
        lines = source.splitlines(keepends=True)
        if mode == "insert":
            if not 0 <= cell <= n:
                raise ToolError(f"for insert, the cell must be between 0..{n}")
            kind = cell_type or "code"
            new_cell: dict[str, Any] = {"cell_type": kind, "metadata": {}, "source": lines}
            if kind == "code":
                new_cell.update(execution_count=None, outputs=[])
            cells.insert(cell, new_cell)
            done = f"cell {cell} added ({kind})"
        elif not 0 <= cell < n:
            raise ToolError(f"there is no cell {cell} (the notebook has {n} cells, 0..{n - 1})")
        elif mode == "delete":
            cells.pop(cell)
            done = f"cell {cell} deleted"
        elif mode == "replace":
            c = cells[cell]
            c["source"] = lines
            if cell_type and cell_type != c.get("cell_type"):
                c["cell_type"] = cell_type
                if cell_type == "markdown":
                    c.pop("outputs", None)
                    c.pop("execution_count", None)
            if c.get("cell_type") == "code":
                c["outputs"], c["execution_count"] = [], None
            done = f"cell {cell} replaced"
        else:
            raise ToolError(f"bilinmeyen mode: {mode}")
        snapshot(ctx, p)
        after = _json.dumps(nb, ensure_ascii=False, indent=1) + "\n"
        write_encoded(p, after.replace("\n", "\r\n") if "\r\n" in before else after, file_encoding(p))
        mark_edited(ctx, p)
        return ToolResult(f"{done}: {p} ({len(cells)} cells in total)", diff=make_diff(path, before, after))


TOOLS = [ReadFile(), WriteFile(), EditFile(), MultiEdit(), ListDir(), Glob(), Grep(), FileOps(), NotebookEdit()]
