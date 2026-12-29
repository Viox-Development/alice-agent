"""Memory in a cloud chat: the account's own notes, read and written from the first message on.

They are the server's copy of the account's memory (accounts/<id>/kasa), the same notes as on the account's computers
and in her ALICE in the browser: alice/sync/server.py keeps them alike. On those, a chat runs beyin's own programs
(alice/kasa.py). The core of a cloud chat runs no program for a model's words, so here the notes are only files, and
one tool does a few fixed things with them: every name it is given is checked, stays inside the notes and never follows
a link. No account needs leave to run commands for it.

What a note replaces or loses goes where the sync puts such versions (sync/memory-trash, 30 days, emptied when the
person deletes the notes in the cloud). Rules, identity and skills are left as they are: a computer takes changes to
them only from another of the person's computers (memory.instructions).
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
import time
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Any

from alice.config import alice_home
from alice.keyshapes import SECRET_RX
from alice.sync import memory as mem
from alice.tools.base import READ, Tool, ToolContext, ToolError, ToolResult, obj

NAME = "memory_notes"
KINDS = (".md", ".txt", ".csv")
MAX_NOTE = 256 * 1024  # bytes of a note written here
MAX_READ = 1024 * 1024  # bytes of one looked at
MAX_SEARCH = 64 * 1024 * 1024  # bytes one search reads
PAGE = 16_000  # characters of a note in one answer
NEWEST = 25  # notes named at the start of a chat
# What a chat starts with, and how much of each: the notes beyin puts in front of a chat on the person's computer.
OPENING = (("core.md", 2500), ("kurallar.md", 4000), ("last-session.md", 1800), ("threads.md", 2500), ("journal.md", 1000))
# A note is kept on the server: the shorter shapes count here too. Not behind a letter or digit: a note's own name, such
# as "risk-assessment-of-...", holds no "sk-" key.
_KEY = re.compile(r"(?<![A-Za-z0-9])(?:" + SECRET_RX.pattern + r"|(?:c?sk|rk|pk)-[A-Za-z0-9_-]{20,}|github_pat_\w{30,}|"
                  r"AIza[0-9A-Za-z_-]{30,}|xox[abprs]-[A-Za-z0-9-]{10,})")
_FOLD = str.maketrans({"İ": "i", "I": "i", "ı": "i"})  # one letter to whoever searches, in Turkish and in English

_lock = threading.Lock()


def folder() -> Path:
    return alice_home() / "kasa"


def enabled(config: Any) -> bool:
    """The account's own [memory] enabled; on when it says nothing."""
    from alice import workspace

    own = (getattr(config, "data", None) or {}).get("memory")
    return workspace.active() and (not isinstance(own, dict) or own.get("enabled", True) is not False)


def _fold(text: str) -> str:
    return text.translate(_FOLD).lower()


def _walk() -> Iterator[tuple[str, Path, os.stat_result]]:
    """The notes that sync, never through a link."""
    root = folder()
    for dirpath, dirs, files in os.walk(root):
        base = Path(dirpath)
        rel = base.relative_to(root).as_posix()
        rel = "" if rel == "." else rel + "/"
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not (base / d).is_symlink() and not mem.skipped_dir(rel + d))
        for name in sorted(files):
            path = base / name
            if not name.lower().endswith(KINDS) or mem.skipped(rel + name) or mem.safe_rel(rel + name) is None:
                continue
            try:
                st = path.lstat()
            except OSError:
                continue
            if path.is_symlink() or not path.is_file():
                continue
            yield rel + name, path, st


def _text(path: Path) -> str:
    return _lines(mem._read_local(path)[:MAX_READ].decode("utf-8", errors="replace"))


def _lines(text: str, like: bytes | None = None) -> str:
    """text with plain line ends, or with those of the note it goes into: one written on Windows has \\r\\n."""
    text = text.replace("\r\n", "\n")
    return text.replace("\n", "\r\n") if like and b"\r\n" in like else text


def _find(name: Any) -> tuple[str, Path]:
    """The note called name: (its path in the memory, the file). It needs not be there yet. The name is a model's."""
    rel = name.replace("\\", "/").strip().removeprefix("./") if isinstance(name, str) else ""
    if rel and not rel.lower().endswith(KINDS):
        rel += ".md"
    if mem.safe_rel(rel) is None or mem.skipped(rel) or any(p.startswith(".") for p in rel.split("/")) \
            or len(rel) < 4:
        raise ToolError("path is the name of a note in the memory, such as \"notes/Ada.md\"")
    there = [n for n, _p, _s in _walk()]
    same = [n for n in there if _fold(n) == _fold(rel)] or [n for n in there if "/" not in rel and _fold(n).endswith("/" + _fold(rel))]
    if len(same) > 1 and rel not in same:
        raise ToolError("more than one note has that name: " + ", ".join(same[:8]))
    rel = rel if rel in same else (same or [rel])[0]
    root, path = folder().resolve(), folder() / rel
    if not path.resolve().is_relative_to(root) or path.resolve() == root:
        raise ToolError("that note leads out of the memory")
    return rel, path


def _old(path: Path) -> bytes | None:
    if not os.path.lexists(path):
        return None
    try:
        return mem._read_local(path)
    except OSError as e:
        raise ToolError("that note can't be opened") from e


def _writable(rel: str) -> None:
    if mem.instructions(rel):
        raise ToolError("Rules, identity and skills change only on the user's own computer. Keep what the user told you in "
                        "another note, for example \"🧠 500-Knowledge/Preferences.md\"; ALICE finds it there everywhere.")


def _put_away(rel: str, old: bytes) -> None:
    day = alice_home() / "sync" / "memory-trash" / time.strftime("%Y%m%d")
    name, n = PurePosixPath(rel), 1
    while os.path.lexists(dest := day / name):
        n += 1
        name = PurePosixPath(rel).with_name(f"{PurePosixPath(rel).stem}.{n}{PurePosixPath(rel).suffix}")
    mem._write_atomic(dest, old, private=True)
    mem.MemorySync(folder(), alice_home() / "sync", "cloud", private=True).prune_trash()


def _write(rel: str, path: Path, old: bytes | None, text: str) -> None:
    _writable(rel)
    data = text.encode("utf-8", "replace")
    if len(data) > MAX_NOTE:
        raise ToolError(f"a note holds at most {MAX_NOTE // 1024} KB; start another one")
    if _KEY.search(text) and not (old and _KEY.search(old.decode("utf-8", "replace"))):
        raise ToolError("that holds a password or a key. The memory doesn't keep those: leave it out.")
    if old is None:
        have = [(n, s.st_size) for n, _p, s in _walk()]
        if len(have) >= mem.MAX_FILES or sum(s for _n, s in have) + len(data) > mem.MAX_TOTAL:
            raise ToolError("the memory is full")
    if _old(path) != old:  # another device's version arrived meanwhile
        raise ToolError("the note changed just now; read it again")
    if old is not None and data != old:
        _put_away(rel, old)
    mem._write_atomic(path, data, private=True)


def search(query: str, limit: int = 12) -> list[tuple[str, list[str]]]:
    """[(note, its lines that hold a word of the query)], the best first."""
    words = {w for w in re.findall(r"\w+", _fold(query)) if len(w) > 1}
    if not words:
        raise ToolError("search needs a word or two in query")
    hits, left = [], MAX_SEARCH
    for rel, path, st in sorted(_walk(), key=lambda n: -n[2].st_mtime):
        left -= min(st.st_size, MAX_READ)
        if left < 0:
            break
        try:
            text = _text(path)
        except OSError:
            continue
        name, low = _fold(rel), _fold(text)
        found = {w for w in words if w in name or w in low}
        if found:
            lines = [ln.strip()[:240] for ln in text.splitlines() if any(w in _fold(ln) for w in found)]
            lines.sort(key=lambda ln: -sum(w in _fold(ln) for w in found))
            hits.append((len(found), sum(w in name for w in found), rel, lines[:4]))
    hits.sort(key=lambda h: (-h[0], -h[1]))
    return [(rel, lines) for _n, _m, rel, lines in hits[:limit]]


def opening() -> str:
    """What the model gets with the first message of a chat: the notes that say who the person is and what is going on,
    and the names of the newest others."""
    parts, seen, there = [], set(), list(_walk())
    for name, most in OPENING:
        for rel, path, _st in there:
            if rel.lower().rsplit("/", 1)[-1] != name or "companion" not in rel.lower().rsplit("/", 1)[0]:
                continue
            seen.add(rel)
            try:
                raw = mem._read_local(path)
            except OSError:
                break
            if hashlib.sha256(raw).hexdigest() not in mem.STARTING:  # nobody has written in it yet
                text = raw.decode("utf-8", errors="replace").strip()
                parts.append(f"## {rel}\n{text[:most]}" + ("\n(more: read it)" if len(text) > most else ""))
            break
    rest = sorted((n for n in there if n[0] not in seen and "templates/" not in n[0].lower()), key=lambda n: -n[2].st_mtime)
    if rest:
        more = f"\n({len(rest) - NEWEST} more: search or list)" if len(rest) > NEWEST else ""
        parts.append("## The newest other notes\n" + "\n".join(f"- {n[0]}" for n in rest[:NEWEST]) + more)
    if not parts:
        return f"Your memory of the user is empty so far. Keep what they tell you with {NAME}."
    return "What you remember of the user, from your notes:\n\n" + "\n\n".join(parts) + "\n"


class CloudMemory(Tool):
    name = NAME
    description = ("Your long-term memory of the user: notes that every ALICE of theirs shares (their computer, the browser, "
                   "the phone). Files and folders of this chat are something else; the memory is only here.\n"
                   "- search: before you ask something they may have told you, or when they ask what you know.\n"
                   "- add: a lasting fact, preference, correction, person or project they tell you; at once, in their "
                   "language, with the date. It goes to the end of the note, which is made if it isn't there. Use one note for a "
                   "subject: \"🧠 500-Knowledge/Preferences.md\", \"notes/kisiler/<name>.md\" for a person, "
                   "\"🏰 300-Projects/<name>/Notes.md\".\n"
                   "- edit: put new in place of old (exact text that is in the note once; empty new takes it out). To "
                   "correct or forget a fact.\n"
                   "- read, list, and delete for a whole note.")
    parameters = obj({
        "action": {"type": "string", "enum": ["search", "read", "list", "add", "edit", "delete"]},
        "query": {"type": "string", "description": "search: words to look for."},
        "path": {"type": "string", "description": "The note, e.g. \"🧠 500-Knowledge/Preferences.md\"; for list, a folder."},
        "text": {"type": "string", "description": "add: what to write, as Markdown."},
        "old": {"type": "string", "description": "edit: the text to replace, exactly as it is in the note."},
        "new": {"type": "string", "description": "edit: what comes in its place."},
        "offset": {"type": "integer", "description": "read: the character to go on from."},
    }, ["action"])
    risk = READ  # her own memory, as on the person's computer (tools/meta.py Memory)

    def summary(self, args: dict[str, Any]) -> str:
        return " ".join(str(args[k])[:120] for k in ("action", "query", "path") if args.get(k))

    def run(self, ctx: ToolContext, action: str, query: str = "", path: str = "", text: str = "", old: str = "", new: str = "",
            offset: int = 0) -> ToolResult:
        if not enabled(ctx.config):
            raise ToolError("the memory is off")
        try:
            return ToolResult(self._do(ctx, action, query, path, text, old, new, offset))
        except OSError as e:
            raise ToolError(f"the memory can't be used right now ({type(e).__name__})") from e

    def _do(self, ctx: ToolContext, action: str, query: str, path: str, text: str, old: str, new: str, offset: int) -> str:
        if action == "search":
            hits = search(str(query))
            return "\n\n".join(f"{rel}\n" + "\n".join("  " + ln for ln in lines) for rel, lines in hits) or "nothing about that yet"
        if action == "list":
            top = _fold(str(path or "").strip("/ "))
            names = [n for n, _p, _s in _walk() if not top or _fold(n).startswith(top + "/")]
            return "\n".join(names[:300]) + (f"\n({len(names) - 300} more: give a folder)" if len(names) > 300 else "") or "no notes yet"
        if action not in ("read", "add", "edit", "delete"):
            raise ToolError("action is search, read, list, add, edit or delete")
        rel, file = _find(path)
        if action == "read":
            if not os.path.lexists(file):
                raise ToolError("there is no such note; search or list shows the ones there are")
            whole, start = _text(file), max(0, int(offset))
            page = whole[start:start + PAGE]
            left = len(whole) - start - len(page)
            return f"{rel}\n\n{page}" + (f"\n[{left} more characters: offset {start + len(page)}]" if left > 0 else "")
        with _lock:
            before = _old(file)
            if action == "add":
                if not str(text).strip():
                    raise ToolError("add needs text")
                had = "" if before is None else before.decode("utf-8", errors="replace").rstrip() + "\n"
                _write(rel, file, before, _lines(had + str(text).strip() + "\n", before))
                return f"kept in {rel}"
            if before is None:
                raise ToolError("there is no such note")
            if action == "edit":
                whole, old = _lines(before.decode("utf-8", errors="replace")), _lines(str(old or ""))
                if not old or whole.count(old) != 1:
                    raise ToolError("old must be in the note exactly once; read the note and copy it")
                _write(rel, file, before, _lines(whole.replace(old, str(new or ""), 1), before))
                return f"changed {rel}"
            from alice import guard

            _writable(rel)
            if where := guard.tainted(ctx):  # nobody can be asked here: a page's words never empty the memory
                raise ToolError(f"not in a turn that read outside content ({where}). Ask the user to say it in a message of its own.")
            _put_away(rel, before)
            file.unlink()
            return f"deleted {rel}"
