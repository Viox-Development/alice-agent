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


def _load() -> dict[str, Any]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(data: dict[str, Any]) -> None:
    from alice.core.schedule import write_json_atomic

    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(path, data)


def rules() -> list[dict[str, Any]]:
    rows = _load().get("rules")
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


def for_prompt() -> str:
    """The section of the system prompt; "" without rules."""
    rows = rules()
    if not rows:
        return ""
    out = ["# The user's standing rules (they accepted each one; they hold in every chat until they take them back)"]
    for kind, head in KINDS.items():
        mine = [r for r in rows if r["kind"] == kind]
        if mine:
            out += [f"{head}:", *(f"- {r['rule']}" for r in mine)]
    return "\n".join(out)


def live_rows() -> list[tuple[str, str]]:
    rows = _load().get("live")
    return [(str(r[0]), str(r[1])) for r in rows if isinstance(r, list) and len(r) == 2] if isinstance(rows, list) else []


def save_live(rows: list[tuple[str, str]]) -> None:
    with _lock:
        _save({**_load(), "live": [list(r) for r in rows]})
