"""Text files attached to a chat message (.txt, .md, .json, .csv, .log, source code).

The page reads each file as text and sends ``files: [{"name", "text"}]`` with the message. Their content reaches the
model as named blocks after what the user wrote, while the chat shows only the user's words and the file names: the
same split slash commands use (``_display``)."""

from __future__ import annotations

import os
from typing import Any

from alice.i18n import _

# The page checks the same limits before it reads a file (attach.js); these hold for any client.
MAX_FILES = 5
MAX_CHARS = 200_000  # one file
MAX_TOTAL = 400_000  # all files of one message
MAX_NAME = 120


def _clean_name(raw: Any) -> str:
    # Only the last part of a path, and no characters that could close the block's name="..." or break its line.
    name = os.path.basename(str(raw or "").replace("\\", "/")).strip()
    name = "".join(c for c in name if c.isprintable() and c not in '"<>')
    return name[:MAX_NAME] or "file.txt"


def clean_files(raw: Any) -> tuple[list[dict[str, str]], str | None]:
    """The ``files`` field of /api/send as a list of {name, text}, or an error for the user."""
    if not raw:
        return [], None
    if not isinstance(raw, list) or not all(isinstance(f, dict) for f in raw):
        return [], _("the attached files could not be read")
    if len(raw) > MAX_FILES:
        return [], _("at most {n} files can be attached to one message", n=MAX_FILES)
    out: list[dict[str, str]] = []
    total = 0
    for f in raw:
        name = _clean_name(f.get("name"))
        text = f.get("text")
        if not isinstance(text, str):
            return [], _("{name} could not be read as text", name=name)
        if "\x00" in text:
            return [], _("{name} is not a text file", name=name)
        if len(text) > MAX_CHARS:
            return [], _("{name} is too large to attach (at most {kb} KB)", name=name, kb=MAX_CHARS // 1000)
        total += len(text)
        if total > MAX_TOTAL:
            return [], _("the attached files are too large together (at most {kb} KB)", kb=MAX_TOTAL // 1000)
        out.append({"name": name, "text": text})
    return out, None


def prompt_with_files(text: str, files: list[dict[str, str]]) -> str:
    """What the model gets: the user's words, then each file as a named block."""
    blocks = [f'<file name="{f["name"]}">\n{f["text"]}\n</file>' for f in files]
    head = text or ("Look at the attached file." if len(files) == 1 else "Look at the attached files.")
    return head + "\n\n" + "\n\n".join(blocks)


def display_with_files(text: str, files: list[dict[str, str]]) -> str:
    """What the chat shows: the user's words and the names of the files, not their content."""
    line = _("Attached: {names}", names=", ".join(f["name"] for f in files))
    return f"{text}\n\n{line}" if text else line
