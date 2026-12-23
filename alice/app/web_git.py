"""git for ALICE in the browser, set up by itself: in a new home git knows no name, so the first commit would fail and
ask for one.

The name and address are in a file of ALICE's own that git reads as the system's settings: whatever the person or a
repository says comes first. With a GitHub key they are the account's: its name, and the address GitHub gives everyone
for this, so the commits count as theirs and no mail address of theirs goes into them."""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Any

from alice.config import alice_home

NOBODY = "alice@localhost"


def path() -> Path:
    return alice_home() / "gitconfig"


def write(name: str, email: str) -> None:
    def quoted(text: str) -> str:
        plain = "".join(c for c in text if c.isprintable())
        return '"' + plain.replace("\\", "\\\\").replace('"', '\\"') + '"'

    part = path().with_suffix(".tmp")
    part.write_text(f"[user]\n\tname = {quoted(name)}\n\temail = {quoted(email)}\n", encoding="utf-8")
    os.replace(part, path())


def begin(name: str) -> None:
    """At the start, before a command can run."""
    if not path().exists():
        write(name or "ALICE", NOBODY)
    os.environ["GIT_CONFIG_SYSTEM"] = str(path())
    learn()


def learn(client: Any = None) -> threading.Thread | None:
    """Ask GitHub, in the background, whose key this is. Called again when the key changes."""
    from alice.tools.github import TOKEN_ENVS

    token = next((os.environ[k] for k in TOKEN_ENVS if os.environ.get(k)), "")
    if not token:
        return None
    thread = threading.Thread(target=_learn, args=(token, client), daemon=True, name="alice-git-name")
    thread.start()
    return thread


def _learn(token: str, client: Any) -> None:
    from alice.tools.base import ToolError
    from alice.tools.github import GitHubAPI

    try:
        who = GitHubAPI(token, client).get("/user")
    except (ToolError, OSError, ValueError):
        return  # as it was; asked again at the next start
    login, number = str(who.get("login") or ""), who.get("id")
    if isinstance(number, int) and re.fullmatch(r"[A-Za-z0-9-]{1,39}", login):
        write(str(who.get("name") or login), f"{number}+{login}@users.noreply.github.com")
