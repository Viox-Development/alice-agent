"""What a `memory` call meant, when beyin's command line would refuse the way it was written.

The model knows file tools and other receipt tools, so it writes "path" for a note's "source", "old_string" for an
edit's "old", "--source" for "--ref", or leaves out the receipt's event id. Each of these cost a failed call and often a
--help call after it. Only spellings are changed here: what may be read or written is still decided by beyin, and a
file named after --file or --summary-file is left as it is (that one asks the user).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

_PAIRS = (("old_string", "new_string"), ("old_text", "new_text"), ("find", "replace"))
_RECEIPT_FIELDS = ("--session", "--event-id", "--summary", "--summary-file", "--ref", "--link", "--evidence",
                   "--reason")


def repair(argv: list[str], text: str) -> tuple[list[str], str]:
    """(arguments, stdin) as beyin takes them; unchanged where the meaning is not certain."""
    if not argv:
        return argv, text
    if argv[0] in ("note-edit", "note-create"):
        return _note(argv, text)
    if argv[0] == "receipt":
        return _receipt(argv, text)
    return argv, text


def _object(text: str) -> dict[str, Any] | None:
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _rename(data: dict[str, Any], old: str, new: str) -> None:
    if old in data and new not in data:
        data[new] = data.pop(old)


def _note(argv: list[str], text: str) -> tuple[list[str], str]:
    data = _object(text)
    if data is None:
        return argv, text
    before = json.dumps(data)
    rest = argv[1:]
    if rest and not rest[0].startswith("-") and rest[0].endswith(".md"):  # the path as note-read takes it
        if data.get("source", data.get("path", rest[0])) != rest[0]:
            return argv, text  # two different notes named: beyin says so
        data.setdefault("source", rest[0])
        data.pop("path", None)
        rest = rest[1:]
    _rename(data, "path", "source")
    if "expected_source_hash" not in data:
        _rename(data, "sha256", "expected_sha256")
    if argv[0] == "note-create":
        if "content" not in data:
            _rename(data, "body", "text")
    else:
        if "edits" not in data:
            found = [p for p in (("old", "new"), *_PAIRS) if p[0] in data and p[1] in data]
            if len(found) == 1:
                data["edits"] = [{"old": data.pop(found[0][0]), "new": data.pop(found[0][1])}]
        for edit in data["edits"] if isinstance(data.get("edits"), list) else []:
            if isinstance(edit, dict):
                for old, new in _PAIRS:
                    _rename(edit, old, "old")
                    _rename(edit, new, "new")
    if rest == argv[1:] and json.dumps(data) == before:
        return argv, text
    return [argv[0], *rest], json.dumps(data, ensure_ascii=False)


def _flags(rest: list[str]) -> list[tuple[str, str]] | None:
    """receipt's options as (name, value) pairs; None when there is anything else (--help, a stray word)."""
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(rest):
        name, eq, value = rest[i].partition("=")
        name = "--ref" if name in ("--refs", "--source", "--sources") else name
        if name not in (*_RECEIPT_FIELDS, "--harness", "--file"):
            return None
        if not eq:
            if i + 1 >= len(rest):
                return None
            i += 1
            value = rest[i]
        out.append((name, value))
        i += 1
    return out


def _join(flags: list[tuple[str, str]]) -> list[str]:
    out = ["receipt"]
    for name, value in flags:
        out += [f"{name}={value}"] if value.startswith("-") and value != "-" else [name, value]
    return out


def _event_id(*parts: Any) -> str:
    """The same receipt sent again keeps its id, so beyin takes it once."""
    return "alice-" + hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:20]


def _receipt(argv: list[str], text: str) -> tuple[list[str], str]:
    flags = _flags(argv[1:])
    if flags is None or any(n in ("--file", "--summary-file") and v != "-" for n, v in flags):
        return argv, text
    names = {n for n, _ in flags}
    fields = names & set(_RECEIPT_FIELDS)
    data = _object(text)
    if data is None and text.lstrip().startswith("{"):
        return argv, text  # broken JSON must not become a summary

    if data is not None and (not fields or ("summary" in data and "--summary" not in names)):
        # JSON mode. beyin refuses receipt options beside --file, so they move into the JSON.
        _rename(data, "sources", "refs")
        for name, value in flags:
            if name in ("--ref", "--link"):
                key = name[2:] + "s"
                if isinstance(data.setdefault(key, []), list) and value not in data[key]:
                    data[key].append(value)
            elif name in ("--session", "--event-id", "--evidence", "--reason"):
                data.setdefault(name[2:].replace("-", "_"), value)
        data.setdefault("event_id", _event_id(data))
        keep = [(n, v) for n, v in flags if n == "--harness"]
        return _join([*keep, ("--file", "-")]), json.dumps(data, ensure_ascii=False)

    if not fields:
        return argv, text
    # Flag mode. A summary given on stdin is --summary: beyin opens "-" after --summary-file as a file of that name.
    on_stdin = "--summary" not in names and bool(text.strip())
    flags = [(n, v) for n, v in flags if not (n in ("--file", "--summary-file") and (on_stdin or not text.strip()))]
    if on_stdin:
        flags.append(("--summary", text))
    if "--event-id" not in names:
        flags.append(("--event-id", _event_id(flags)))
    return _join(flags), "" if on_stdin else text
