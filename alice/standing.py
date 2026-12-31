"""The user's standing rules: what ALICE never does, always asks about first, or may do without asking.

A rule outlives the chat it was said in, so a model can't make one: the tool puts it on a card and only the user's own
press keeps it. Rules are words for the model. They never open a safety check: a "don't ask" rule spares the question in
the chat, and the gate, the permissions and the modes ask as before.

The bar's lasting rules ("from now on, whenever ...") are in the same file: they came from the user's own voice, which the
bar checks itself (alice/voice/one_model_bar.py)."""

from __future__ import annotations

import json
import secrets
import threading
import time
from typing import Any

KINDS = {"never": "Never do this", "ask_first": "Always ask before this, also in a task or when they asked for the whole job",
         "go_ahead": "Do this without asking in the chat (the app's own safety questions still come)"}
MOST = 30
_lock = threading.Lock()


def _path():
    from alice.config import alice_home

    return alice_home() / "standing_rules.json"


_good: dict[str, dict[str, Any]] = {}  # by path: what was read last, for as long as the file can't be


class Unreadable(OSError):
    """The file is there, but its rules can't be read. Taken for "no rules", a "never do this" would be gone without a
    word, and the next save would write over all of them."""


def _load() -> dict[str, Any]:
    from alice.session import _read_text

    path = _path()
    try:
        data = json.loads(_read_text(path))
    except FileNotFoundError:
        data = {}
    except (OSError, ValueError) as e:
        raise Unreadable(f"{path} can't be read ({e})") from e
    if not isinstance(data, dict):
        raise Unreadable(f"{path} holds no rules but something else")
    _good[str(path)] = data
    return data


def _known() -> dict[str, Any] | None:
    """The rules to act by: from the file, or as they were read last. None: they can't be read and never were."""
    try:
        return _load()
    except Unreadable:
        return _good.get(str(_path()))


def _save(data: dict[str, Any]) -> None:
    from alice.core.schedule import write_json_atomic

    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(path, data)
    _good[str(path)] = data


def rules() -> list[dict[str, Any]]:
    """Raises Unreadable."""
    return _rules(_load())


def _rules(data: dict[str, Any]) -> list[dict[str, Any]]:
    rows = data.get("rules")
    return [r for r in rows if isinstance(r, dict) and r.get("kind") in KINDS and r.get("rule")] if isinstance(rows, list) else []


def add(kind: str, rule: str) -> dict[str, Any]:
    rule = " ".join(str(rule or "").split())[:400]
    if kind not in KINDS or not rule:
        raise ValueError("a rule needs a kind (never, ask_first, go_ahead) and its words")
    with _lock:
        rows = [r for r in rules() if r["rule"].casefold() != rule.casefold()]
        if len(rows) >= MOST:
            raise ValueError(f"there are {MOST} rules already; remove one first")
        row = {"id": secrets.token_hex(3), "kind": kind, "rule": rule, "added": time.strftime("%Y-%m-%d")}
        _save({**_load(), "rules": [*rows, row]})
    return row


def remove(rid: str) -> bool:
    with _lock:
        rows = rules()
        left = [r for r in rows if r.get("id") != rid]
        if len(left) == len(rows):
            return False
        _save({**_load(), "rules": left})
    return True


def limits(about: Any) -> bool:
    """Does a "never" or "always ask first" rule name what this pattern finds? Also yes when the rules can't be read."""
    data = _known()
    return data is None or any(r["kind"] in ("never", "ask_first") and about.search(str(r["rule"])) for r in _rules(data))


def for_prompt() -> str:
    """The section of the system prompt; "" without rules."""
    data = _known()
    if data is None:
        return ("# The user's standing rules\nThey are in standing_rules.json, which can't be read now, so you don't know what "
                "the user told you never to do or always to ask about first. Tell them that before you act. Until the file can "
                "be read again, ask before anything that changes, sends, buys or deletes something.")
    rows = _rules(data)
    if not rows:
        return ""
    out = ["# The user's standing rules (they accepted each one; they hold in every chat until they take them back)"]
    for kind, head in KINDS.items():
        mine = [r for r in rows if r["kind"] == kind]
        if mine:
            out += [f"{head}:", *(f"- {r['rule']}" for r in mine)]
    return "\n".join(out)


_unseen = False  # the bar began without its rules, because the file couldn't be read


def live_rows() -> list[tuple[str, str]]:
    global _unseen
    data = _known()
    _unseen = data is None
    return _live(data or {})


def _live(data: dict[str, Any]) -> list[tuple[str, str]]:
    rows = data.get("live")
    return [(str(r[0]), str(r[1])) for r in rows if isinstance(r, list) and len(r) == 2] if isinstance(rows, list) else []


def save_live(rows: list[tuple[str, str]]) -> None:
    with _lock:
        data = _load()
        if _unseen and rows:  # what stands there was never shown to the bar, so it didn't mean to drop it
            new = {when.lower() for when, _do in rows}
            rows = [*(r for r in _live(data) if r[0].lower() not in new), *rows]
        _save({**data, "live": [list(r) for r in rows]})
