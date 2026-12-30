"""Action log: everything ALICE sends to someone else on your behalf (message, DM, e-mail).

The answer to "Bugün kime ne yazdın?" (who did you write to today, and what?) lives here. Sent, rejected and
failed actions are all recorded: for trust you need to see not only what was done, but also what was attempted
and stopped.

The log is `~/.alice/actions.jsonl` (one JSON per line); once it exceeds 1 MB the old file becomes `.1`. It never
leaves your computer.
"""

from __future__ import annotations

import json
import re
import shlex
import threading
import time
from pathlib import Path
from typing import Any

from alice.config import alice_home

MAX_BYTES = 1_000_000
OUTCOMES = {"sent": "gönderildi", "failed": "başarısız", "rejected": "reddedildi", "blocked": "engellendi"}  # (sent, failed, rejected, blocked)
_lock = threading.Lock()


def path() -> Path:
    return alice_home() / "actions.jsonl"


def _short(v: Any, n: int) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


GITHUB_OUT = {"pr_comment", "issue_create", "review_reply", "pr_create"}
# A "Reply" button only opens the box to write in
_OPENS_REPLY = re.compile(r"^(reply|yanıtla)$|\b(click|press|tap)( on)?( the)? ['\"]?reply\b['\"]?( button)?|\breply button\b|"
                          r"\byanıtla (butonu|düğmesi|tuşu)\w*", re.I)
_SEND_WORDS = re.compile(r"\b(?:send|post|publish|submit|reply|tweet|gönder|paylaş|yayınla|yanıtla)\b", re.I)


_GH_SENDS = {"pr": ("comment", "create", "review"), "issue": ("comment", "create"), "release": ("create",), "gist": ("create",)}
_GH_NO_SEND = {"-h", "--help", "-w", "--web", "--dry-run"}


def command_sends(command: str) -> str:
    """What a shell command puts in front of other people with the GitHub CLI: the kind and where ("gh pr comment 12
    owner/repo"), never the text. "" for any other command."""
    command = re.sub(r"\\(?=[\w.])", "/", command)  # a Windows path keeps its separators through the lexer
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n")
        lex.whitespace, lex.whitespace_split, lex.commenters = " \t\r", True, ""
        words = list(lex)
    except ValueError:  # quotes that don't pair: not known what it runs
        return ""
    found, part = [], []
    for word in [*words, ";"]:
        if word and not word.strip(";&|()\n"):
            if part and part[0].rsplit("/", 1)[-1].lower() in ("gh", "gh.exe", "gh.cmd"):
                part = ["gh", *part[1:]]
                if len(part) > 2 and part[1] in ("-R", "--repo"):
                    part = ["gh", *part[3:], *part[1:3]]
            if len(part) > 2 and part[0] == "gh" and part[2] in _GH_SENDS.get(part[1], ()) \
                    and not _GH_NO_SEND.intersection(part):
                what = " ".join(part[:3])
                if len(part) > 3 and re.fullmatch(r"\d+|https://github\.com/\S+", part[3]):
                    what += " " + part[3]
                for flag, value in zip(part, part[1:]):
                    if flag in ("-R", "--repo"):
                        what += " " + value
                found.append(what)
            part = []
        else:
            part.append(word)
    return ", ".join(found)


def log_screen(tool: str, sends_made: list[str], unsure: bool = False) -> None:
    """Sends made with the mouse or the keyboard. unsure: the step that made them ended with an error, so the click may
    have gone out all the same: the record says so instead of saying nothing."""
    for said in sends_made:
        if unsure:
            log(tool, f"{tool} · {said}", "failed", detail="the step ended with an error; it may have been sent all the same")
        else:
            log(tool, f"{tool} · {said}", "sent")


def sends(tool: str, args: dict[str, Any], risk: str) -> bool:
    """Does this call put something in front of other people? A message sent by clicking (WhatsApp Web, webmail) and a comment on
    GitHub count too: "nothing was sent to anyone" was said of them."""
    if risk == "send":
        return True
    if tool == "run_command":  # a background one is recorded when it ends (alice/tools/shell.py)
        return not args.get("background") and bool(command_sends(str(args.get("command", ""))))
    if tool == "github":
        return str(args.get("action")) in GITHUB_OUT
    if tool in ("browser", "ui_act", "reflex", "computer_task"):
        said = " ".join(_OPENS_REPLY.sub(" ", str(args.get(k) or "").strip())
                        for k in ("goal", "task", "name", "label", "target", "text_of", "element"))
        return bool(_SEND_WORDS.search(said))
    return False


_NOT_MADE = re.compile(r"^(?:reflex: |instant command \(.*?\): )?(needs_\w+|stopped|aborted|refused|interrupted|preview|max_steps|failed|fail|error)\b")


def unfinished(tool: str, result: str) -> bool:
    """A job on the screen whose goal says "send", and that ended before that: it waits for a yes, was stopped, gave up."""
    return tool in ("reflex", "computer_task") and bool(_NOT_MADE.match(result.lstrip()))


def log(tool: str, summary: str, outcome: str, args: dict[str, Any] | None = None, detail: str = "") -> None:
    row = {"ts": time.time(), "tool": tool, "summary": _short(summary, 200), "outcome": outcome,
           "args": _short(args or {}, 600), "detail": _short(detail, 300)}
    p = path()
    try:
        with _lock:
            p.parent.mkdir(parents=True, exist_ok=True)
            if p.exists() and p.stat().st_size > MAX_BYTES:
                p.replace(p.with_suffix(".jsonl.1"))
            with open(p, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass  # the action must not stop just because the log could not be written


def _read_lines(p: Path) -> list[str]:
    try:
        # A corrupt byte in a half-written line (crash/power cut) used to make the whole log unreadable with
        # UnicodeDecodeError (the "bugün kime ne yazdın" question returned an error).
        return p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def recent(limit: int = 50, since: float = 0.0) -> list[dict[str, Any]]:
    """Newest to oldest. If the file has rotated, the requested window is completed from `.1`: right after a
    rotation, earlier entries from today looked like they had vanished. Both files are read under the lock so
    that no rotation happens in between."""
    p = path()
    out: list[dict[str, Any]] = []
    with _lock:
        for f in (p, p.with_suffix(".jsonl.1")):
            for line in reversed(_read_lines(f)):
                try:
                    row = json.loads(line)
                    ts = float(row.get("ts") or 0)
                except (ValueError, TypeError, AttributeError):
                    continue
                if ts < since or len(out) >= limit:
                    return out
                out.append(row)
    return out


def format_row(row: dict[str, Any]) -> str:
    t = time.strftime("%d.%m %H:%M", time.localtime(float(row.get("ts") or 0)))
    status = OUTCOMES.get(str(row.get("outcome")), str(row.get("outcome")))
    detail = f" — {row['detail']}" if row.get("detail") and row.get("outcome") != "sent" else ""
    return f"{t}  [{status}] {row.get('summary', '')}{detail}"
