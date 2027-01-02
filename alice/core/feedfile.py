"""Edit feeds.toml without touching its comments: add, remove, enable/disable feeds.

The user also edits the file manually; rewriting from scratch would wipe out comments and ordering. Hence the file
is split into blocks by `[[feed]]` lines (the part before the first block is the preamble), and operations are only
done on the relevant block. Subtables like `[feed.when]` belong to that block until the next `[[feed]]` per TOML rules.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from alice import state_file
from alice.core.feeds import feeds_path, parse_feed
from alice.i18n import _

# TOML allows spaces inside the brackets, indentation and a comment after the header: "[[feed]]  # morning" is a feed
# too. Missed, it was glued to the feed before it, and removing that one removed both.
HEAD_RX = re.compile(r"(?m)^[ \t]*\[\[[ \t]*feed[ \t]*\]\][ \t]*(?:#.*)?$")
SUB_RX = re.compile(r"\n(?=[ \t]*\[[ \t]*feed[ \t]*\.)")  # the first subtable of a block
ENABLED_RX = re.compile(r"(?m)^[ \t]*enabled[ \t]*=.*$")
NAME_RX = re.compile(r'(?m)^name\s*=\s*"([^"]*)"')
BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
SUBTABLES = ("when", "escalate")


def _key(k: str) -> str:
    return k if BARE_KEY.match(k) else json.dumps(k, ensure_ascii=False)


def toml_value(v: Any) -> str:
    """Small TOML writer for feed values (string, number, bool, list, inline table)."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v) if isinstance(v, float) and not v.is_integer() else str(int(v) if isinstance(v, float) else v)
    if isinstance(v, str):
        if "\\" in v and "'" not in v and "\n" not in v:
            return f"'{v}'"  # backslashed text like regex: TOML literal, no escaping
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{_key(str(k))} = {toml_value(x)}" for k, x in v.items()) + " }"
    raise ValueError(_("a value that can't be written as TOML: {value}", value=repr(v)))


def render_block(feed: dict[str, Any]) -> str:
    lines = ["[[feed]]"]
    for k, v in feed.items():
        if k in SUBTABLES or v in (None, "", [], {}):
            continue
        lines.append(f"{_key(k)} = {toml_value(v)}")
    for sub in SUBTABLES:
        tab = feed.get(sub)
        if isinstance(tab, dict) and tab:
            lines.append(f"[feed.{sub}]")
            lines += [f"{_key(str(k))} = {toml_value(v)}" for k, v in tab.items() if v not in (None, "", [], {})]
    return "\n".join(lines) + "\n"


def _split(text: str) -> tuple[str, list[str]]:
    starts = [m.start() for m in HEAD_RX.finditer(text)]
    if not starts:
        return text, []
    pre = text[:starts[0]]
    blocks = [text[a:b] for a, b in zip(starts, starts[1:] + [len(text)])]
    return pre, blocks


def _name(block: str) -> str:
    """The feed's name as TOML reads it. The regex alone missed a name in single quotes (which render_block writes for
    one with a backslash) and stopped at an escaped quote: such a feed could not be removed or switched off."""
    from alice.config import tomllib

    try:
        feeds = tomllib.loads(block).get("feed")
        name = feeds[0].get("name") if isinstance(feeds, list) and feeds and isinstance(feeds[0], dict) else None
        if isinstance(name, str):
            return name
    except (tomllib.TOMLDecodeError, ValueError):
        pass  # a block the user broke by hand: the name line may still be readable
    m = NAME_RX.search(block)
    return m.group(1) if m else ""


def names(path: Path | None = None) -> list[str]:
    p = path or feeds_path()
    try:
        return [_name(b) for b in _split(p.read_text(encoding="utf-8-sig"))[1]]
    except OSError:
        return []


def _change(p: Path, to: Callable[[str | None], str | None]) -> None:
    """to() gets the text (None: there is no file yet) and gives the new one, or None to leave it. A file that can't be opened
    now raises state_file.Closed: taken for a missing one, every feed in it was lost. What TOML doesn't understand is the
    user's own text and stays; zeros in it are what a power cut left, so the file is set aside first."""
    def write() -> None:
        try:
            raw: bytes | None = state_file.read(p)
        except FileNotFoundError:
            raw = None
        except OSError as e:
            raise state_file.Closed(p) from e
        text = None if raw is None else raw.replace(b"\0", b"").decode("utf-8-sig").replace("\r\n", "\n")
        new = to(text or None)
        if new is None:
            return
        data = new.replace("\n", os.linesep).encode()
        try:
            put(raw, data, text or "")
        except OSError as e:
            raise state_file.Closed(p) from e

    def put(raw: bytes | None, data: bytes, text: str) -> None:
        if raw and b"\0" in raw:
            state_file.replace_damaged(p, raw, lambda _copy: state_file.put_bytes(p, data, over=raw), len(_split(text)[1]), p.parent)
        else:
            state_file.put_bytes(p, data)

    state_file.when_calm(p, write)


def add_feed(feed: dict[str, Any], path: Path | None = None) -> str:
    """Validate and append to the end of the file. Invalid feed raises ValueError (clear text returned to model)."""
    parse_feed(json.loads(json.dumps(feed)))  # validate on a copy: parse_feed may mutate subtables
    p = path or feeds_path()
    name = str(feed["name"])

    def to(text: str | None) -> str:
        if name in [_name(b) for b in _split(text or "")[1]]:
            raise ValueError(_("a feed named '{name}' already exists; pick another name or delete it first", name=name))
        text = text or "# ALICE akışları (alice feeds). Sohbetten eklenenler de buraya yazılır.\n"
        return text + ("" if text.endswith("\n\n") else "\n" if text.endswith("\n") else "\n\n") + render_block(feed)

    _change(p, to)
    return name


def remove_feed(name: str, path: Path | None = None) -> bool:
    gone: list[str] = []

    def to(text: str | None) -> str | None:
        pre, blocks = _split(text or "")
        gone.extend(b for b in blocks if _name(b) == name)
        return pre + "".join(b for b in blocks if b not in gone) if gone else None

    p = path or feeds_path()
    _change(p, to)
    if gone:
        state_file.forget(p, lambda text: _without(text, name))
    return bool(gone)


def _without(text: str, name: str) -> str:
    """A damaged copy without that feed, also when it stood otherwise then. Zeros can stand anywhere in it."""
    starts = [m.start() for m in HEAD_RX.finditer(text.replace("\0", " ").replace("\r", " "))]
    for a, b in reversed(list(zip(starts, [*starts[1:], len(text)]))):
        if _name(text[a:b].replace("\0", "").replace("\r\n", "\n").strip()) == name:
            text = text[:a] + text[b:]
    return text


def without_zeros(path: Path) -> None:
    """Set a file with zeros in it aside and go on with the rest. Raises state_file.Closed."""
    _change(path, lambda text: text or "")


def set_enabled(name: str, on: bool, path: Path | None = None) -> bool:
    done = False

    def to(text: str | None) -> str | None:
        nonlocal done
        pre, blocks = _split(text or "")
        i = next((i for i, b in enumerate(blocks) if _name(b) == name), -1)
        if i < 0:
            return None
        b = blocks[i]
        head = SUB_RX.split(b, maxsplit=1)  # enabled line must be in the main table, not in subtables
        main = head[0]
        line = f"enabled = {'true' if on else 'false'}"
        if ENABLED_RX.search(main):  # an indented one too: a second enabled key would break the whole file
            main = ENABLED_RX.sub(line, main, count=1)
        else:
            main = main.rstrip("\n") + f"\n{line}\n"
        blocks[i] = main + ("\n" + head[1] if len(head) > 1 else "")
        done = True
        return pre + "".join(blocks)

    _change(path or feeds_path(), to)
    return done
