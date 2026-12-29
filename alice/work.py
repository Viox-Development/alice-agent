"""Focus and Prism: the work ALICE has on, and the files she made.

- Tasks: a job the user gives ALICE that takes more than one answer runs in its own chat (the session tool); that chat
  is a task. Its session meta carries {"task": {"parent": <chat that started it>, "started": ts, "archived": ts}}:
  "Mark done" archives it, the list hides archived ones.
- Suggested: ALICE's proposals ("shall I do this?"). Nothing runs until the user accepts one; accepting starts it as a
  task from the main chat. Kept in ~/.alice/suggested.json.
- Create: the files ALICE made and sent to the user (send_file), newest first. Kept in ~/.alice/created.json;
  "Archive" hides one from the page, the file stays on disk.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from alice import todos
from alice.config import alice_home
from alice.session import _atomic_write, _read_text

_lock = threading.Lock()
MAX_CREATED = 300
MAX_SUGGESTED = 30


def _load(name: str, to_change: bool = False) -> list[dict[str, Any]]:
    """to_change: the rows are about to be saved again, so a file that is there but can't be read raises OSError. Taken
    for an empty one, saving would drop everything in it."""
    try:
        data = json.loads(_read_text(alice_home() / name))
    except (FileNotFoundError, ValueError):
        return []
    except OSError:
        if to_change:
            raise
        return []
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


def _save(name: str, rows: list[dict[str, Any]]) -> None:
    path = alice_home() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, json.dumps(rows, ensure_ascii=False, indent=1))


# ----------------------------------------------------------------------- Create: files ALICE made
def record_created(files: list[dict[str, Any]], sid: str = "") -> None:
    """send_file showed these files to the user: they go to the top of Prism (a file sent again moves up)."""
    if not files:
        return
    now = time.time()
    list_created()  # the first file: gather the earlier ones before this one goes on top
    with _lock:
        rows = _load("created.json", to_change=True)
        paths = {str(f.get("path")) for f in files}
        rows = [r for r in rows if str(r.get("path")) not in paths]
        for f in files:
            rows.insert(0, {"path": str(f.get("path")), "name": str(f.get("name") or Path(str(f.get("path"))).name),
                            "size": int(f.get("size") or 0), "ts": now, "sid": sid})
        _save("created.json", rows[:MAX_CREATED])


def _backfill() -> None:
    """The first time: the files ALICE already sent in earlier chats (send_file kept them on the tool message)."""
    from alice.session import sessions_dir

    found: dict[str, dict[str, Any]] = {}
    for f in sessions_dir().glob("*.json"):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            ts = f.stat().st_mtime
        except (OSError, ValueError):
            continue
        msgs = data.get("messages") if isinstance(data, dict) else data
        for m in msgs or []:
            for x in (m.get("_files") or []) if isinstance(m, dict) else []:
                p = str(x.get("path") or "")
                if p and (p not in found or found[p]["ts"] < ts):
                    found[p] = {"path": p, "name": str(x.get("name") or Path(p).name), "size": int(x.get("size") or 0),
                                "ts": ts, "sid": f.stem}
    _save("created.json", sorted(found.values(), key=lambda r: r["ts"], reverse=True)[:MAX_CREATED])


def list_created(include_archived: bool = False) -> list[dict[str, Any]]:
    if not (alice_home() / "created.json").exists():
        with _lock:
            if not (alice_home() / "created.json").exists():
                try:
                    _backfill()
                except OSError:
                    pass  # the list starts empty
    out = []
    for r in _load("created.json"):
        if r.get("archived") and not include_archived:
            continue
        p = Path(str(r.get("path") or ""))
        if not p.is_file():
            continue  # moved or deleted since: nothing to open
        out.append({**r, "size": p.stat().st_size})
    return out


def archive_created(path: str) -> bool:
    with _lock:
        rows = _load("created.json", to_change=True)
        hit = False
        for r in rows:
            if str(r.get("path")) == path:
                r["archived"] = time.time()
                hit = True
        if hit:
            _save("created.json", rows)
        return hit


# ----------------------------------------------------------------------- Suggested
DISMISSED_DAYS = 14


def was_dismissed(title: str, source_id: str = "", now: float | None = None) -> bool:
    """Did the user set this proposal aside in the last two weeks? By what it comes from, else by its title."""
    since = (now or time.time()) - DISMISSED_DAYS * 86400
    title, source_id = " ".join(title.split()).lower(), source_id.strip()
    return any(float(r.get("ts") or 0) >= since and (r.get("title") == title or (source_id and r.get("source_id") == source_id))
               for r in _load("dismissed.json"))


def dismiss_suggestion(sid: str) -> dict[str, Any] | None:
    """Take a proposal away and remember it, so the same one isn't back tomorrow."""
    now = time.time()
    with _lock:
        _load("dismissed.json", to_change=True)  # before it is taken away: a list that can't be read isn't written over
    row = take_suggestion(sid)
    if row is not None:
        with _lock:
            old = [r for r in _load("dismissed.json", to_change=True) if float(r.get("ts") or 0) >= now - DISMISSED_DAYS * 86400]
            _save("dismissed.json", [{"title": str(row.get("title") or "").lower(),
                                      "source_id": str(row.get("source_id") or ""), "ts": now}, *old][:200])
    return row


def add_suggestion(title: str, prompt: str, why: str = "", source: str = "", source_id: str = "") -> dict[str, Any]:
    title = " ".join(title.split())[:120]
    prompt = prompt.strip()[:4000]
    if not title or not prompt:
        raise ValueError("a suggestion needs a title and a prompt")
    with _lock:
        rows = _load("suggested.json", to_change=True)
        source_id = source_id.strip()[:300]
        same = next((r for r in rows if r.get("title", "").lower() == title.lower()
                     or (source_id and r.get("source_id") == source_id)), None)
        if same:  # the same proposal again: refresh it, don't list it twice
            same.update({"prompt": prompt, "why": why.strip()[:600], "ts": time.time()})
            _save("suggested.json", rows)
            return same
        row = {"id": secrets.token_hex(4), "title": title, "prompt": prompt, "why": why.strip()[:600],
               "source": source[:60], "ts": time.time()}
        if source_id:
            row["source_id"] = source_id
        rows.insert(0, row)
        _save("suggested.json", rows[:MAX_SUGGESTED])
        return row


def list_suggestions() -> list[dict[str, Any]]:
    return _load("suggested.json")


def put_back(row: dict[str, Any]) -> None:
    """A taken suggestion that could not be started stands again, with the id its card has."""
    with _lock:
        rows = [r for r in _load("suggested.json", to_change=True) if r.get("id") != row.get("id")]
        _save("suggested.json", [row, *rows][:MAX_SUGGESTED])


def take_suggestion(sid: str) -> dict[str, Any] | None:
    """Remove the suggestion and return it (accepted or dismissed)."""
    with _lock:
        rows = _load("suggested.json", to_change=True)
        row = next((r for r in rows if r.get("id") == sid), None)
        if row is not None:
            _save("suggested.json", [r for r in rows if r is not row])
        return row


# ----------------------------------------------------------------------- Tasks: ALICE's work chats
def task_meta(parent: str) -> dict[str, Any]:
    return {"parent": parent, "started": time.time()}


# What a task says about itself, next to what the app sees of it: the goal, when it is due, who or what it waits for and
# the proof that it is finished. Kept in the task's meta.
TASK_FIELDS = {"goal": 400, "due": 40, "waiting_on": 200, "done_note": 400, "source": 300}


def update_task(sid: str, **fields: Any) -> dict[str, Any] | None:
    """Set the task's own fields ("" removes one). None: no such task."""
    from alice import session

    for k in fields:
        if k not in TASK_FIELDS:
            raise ValueError(f"unknown field: {k}")

    def change(task: dict[str, Any]) -> dict[str, Any]:
        for k, v in fields.items():
            text = " ".join(str(v or "").split())[:TASK_FIELDS[k]]
            if text:
                task[k] = text
            else:
                task.pop(k, None)
        return task

    return session.change_task(sid, change)


def _words(text: str) -> set[str]:
    return {w[:6] for w in re.findall(r"\w{4,}", text.casefold())}  # the stem is enough: Turkish endings differ


def similar_tasks(text: str, title: str, rows: list[dict[str, Any]], most: int = 3) -> list[dict[str, Any]]:
    """Open tasks whose title shares most of its words with the new one's."""
    new, new_title = _words(text), _words(title)
    out = []
    for r in rows:
        old = _words(str(r.get("title") or ""))
        if r.get("state") == "done" or len(old) < 2 or not new_title:
            continue
        shared = len(old & new) / len(old)
        if len(old & new) >= 2 and shared >= 0.6 and old & new_title:
            out.append((shared, r))
    return [r for _s, r in sorted(out, key=lambda x: -x[0])[:most]]


def list_tasks(meta: dict[str, dict[str, Any]], running: set[str], sessions_dir: Path,
               include_archived: bool = False) -> list[dict[str, Any]]:
    """The task chats with their state: running (working now), ready (finished, waiting for review) or done."""
    rows = []
    for sid, m in meta.items():
        t = m.get("task") if isinstance(m, dict) else None
        if not isinstance(t, dict):
            continue
        # Marked done while still running (#966): it stays listed as running, not hidden as finished.
        if t.get("archived") and not include_archived and sid not in running:
            continue
        f = sessions_dir / f"{sid}.json"
        try:
            updated = f.stat().st_mtime
        except OSError:
            updated = float(t.get("started") or 0)
        state = "running" if sid in running else "done" if t.get("archived") else "ready"
        last, steps = "", 0
        plan: list[int] = []
        act: dict[str, Any] | None = None
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            msgs = data.get("messages") if isinstance(data, dict) else data
            for msg in msgs or []:
                if msg.get("role") == "assistant":
                    steps += len(msg.get("tool_calls") or [])
                    if isinstance(msg.get("content"), str) and msg["content"].strip():
                        last = msg["content"].strip()
                        act = {"kind": "answer", "text": " ".join(last.split())[:160]}
                    for c in msg.get("tool_calls") or []:
                        if _call_text(c):
                            act = {"kind": "tool", "text": _call_text(c)}
                        plan = _plan_of(c) or plan  # a chat from before tasks had numbers
            kept = todos.clean((data.get("extra") or {}).get("todos")) if isinstance(data, dict) else []
            if kept:
                plan = [len(kept) - len(todos.left(kept)), len(kept)]
        except (OSError, ValueError, AttributeError):
            pass  # being written or damaged: listed without its steps
        if act is not None:  # the file is saved after every step: its time is the step's (#1396)
            act["at"] = updated
        rows.append({"id": sid, "title": str(m.get("title") or m.get("auto_title") or ""), "parent": t.get("parent", ""),
                     "started": t.get("started") or 0, "updated": updated, "state": state, "steps": steps,
                     "summary": " ".join(last.split())[:400], "archived": t.get("archived") or 0,
                     "outcome": str(t.get("outcome") or ""), "activity": act, "plan": plan,
                     **{k: str(t[k]) for k in TASK_FIELDS if t.get(k)}})
    rows.sort(key=lambda r: r["updated"], reverse=True)
    return rows


def _call_of(call: Any) -> tuple[str, dict[str, Any]]:
    """A saved tool call as its tool's name and arguments ("" and {} when it can't be read)."""
    fn = call.get("function") if isinstance(call, dict) else None
    if not isinstance(fn, dict):
        return "", {}
    args: Any = fn.get("arguments")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {}
    return str(fn.get("name") or ""), args if isinstance(args, dict) else {}


def _call_text(call: Any) -> str:
    """A saved tool call as one short line: the tool and its first text argument ("run_command pytest -q")."""
    name, args = _call_of(call)
    first = next((v for v in args.values() if isinstance(v, str) and v.strip()), "")
    return " ".join(f"{name} {first}".split())[:160]


def _plan_of(call: Any) -> list[int]:
    """The steps a todo_write call lists, as [done, all]: the bar on the task's row in Focus. [] for any other call."""
    name, args = _call_of(call)
    rows = args.get("todos")
    if name != "todo_write" or not isinstance(rows, list) or not rows:
        return []
    return [sum(1 for t in rows if isinstance(t, dict) and t.get("status") == "done"), len(rows)]


QUIET_AFTER = 15 * 60  # s: a running task with no step for this long may be stuck (the same limit as the session tool)


def task_status(row: dict[str, Any], live: dict[str, Any] | None = None, resume_at: float = 0.0,
                now: float | None = None) -> dict[str, Any]:
    """What a task is doing, for its row and its page (#1396): `phase`, why it waits or stopped (`reason`) and its
    latest real `activity` ({kind, text, at, live}). Only what was observed: a quiet running task stays running (with
    how long it has been quiet), and a task whose end was never recorded is "unknown", not finished.

    live: the open chat's {"busy", "last_step", "pending": [permission or ask_choice cards], "activity"} while it
    runs; resume_at: when a usage-limit resume is planned (0: none)."""
    from alice.i18n import _

    now = now or time.time()
    out = dict(row)
    act = row.get("activity")
    if live and live.get("busy"):
        own = live.get("activity")
        if isinstance(own, dict) and own.get("at"):
            act = {**own, "live": True}
        asks = [p for p in live.get("pending") or [] if isinstance(p, dict)]
        perm = next((p for p in asks if p.get("type") == "permission"), None)
        choice = next((p for p in asks if p.get("type") == "ask_choice"), None)
        quiet = now - float(live.get("last_step") or now)
        if perm is not None:
            phase, reason = "needs_approval", _("Waiting for your approval: {what}",
                                                 what=" ".join(f"{perm.get('name', '')} {perm.get('summary', '')}".split()))
        elif choice is not None:
            phase, reason = "needs_answer", _("Waiting for your answer: {question}", question=choice.get("question", ""))
        elif quiet >= QUIET_AFTER:
            phase, reason = "quiet", _("No step for {minutes} min: it may be stuck or waiting for something",
                                       minutes=int(quiet // 60))
        else:
            phase, reason = "working", ""
    elif row.get("state") == "running":  # listed as running, but its chat is not open here: nothing more is known
        phase, reason = "working", ""
    elif row.get("state") == "done":
        phase, reason = "done", ""
    elif resume_at:
        phase, reason = "limit_wait", _("Waiting for its usage limit; it continues by itself at {time}",
                                        time=time.strftime("%H:%M", time.localtime(resume_at)))
    else:
        outcome = str(row.get("outcome") or "")
        stopped = {
            "step_limit": _("Stopped at the step limit; the work is not done"),
            "budget": _("Stopped at the turn's token budget; the work is not done"),
            "denied": _("Stopped after refused actions; the work is not done"),
            "error": _("Stopped on an error: no model could answer"),
            "unfinished": _("Stopped with steps left; the work is not done"),
            "stopped": _("Stopped by hand"),
            "limit": _("Stopped at a usage limit; its automatic resume was cancelled"),
        }
        if outcome in ("done", "unfinished", "") and row.get("waiting_on"):
            phase, reason = "waiting", _("Waiting for {who}", who=row["waiting_on"])
        elif outcome == "done":
            phase, reason = "finished", (_("Ready to mark as done: {proof}", proof=row["done_note"])
                                         if row.get("done_note") else "")
        elif outcome == "needs_user":
            phase, reason = "needs_answer", _("Waiting for your reply")
        elif outcome in stopped:
            phase, reason = "stopped", stopped[outcome]
        else:
            phase, reason = "unknown", _("How its last turn ended was not recorded")
    out.update(phase=phase, reason=reason, activity=act)
    return out


# ----------------------------------------------------------------------- ALICE's own chat: the day's cards
# The main chat gets two cards a day: in the morning a brief (greeting, what is waiting today), in the
# afternoon "Tool of the day" (one thing ALICE can do, with a card to try it). A card belongs to the chat that was in
# front when it was made and sits after the messages that chat had then ("after"), so it keeps its place on reload.
# Kept in ~/.alice/feed.json for the app; the next turn tells the model about them as its own earlier turns
# (server.card_notes, #984).
MAX_FEED = 200
BRIEF_HOUR, TOOL_HOUR = 5, 13

# One a day, in this order. "go" opens a page of the app; "send" sends the sentence to ALICE in the main chat.
TOOLS_OF_DAY: list[dict[str, str]] = [
    {"key": "task", "icon": "tasks",
     "line": "Hand ALICE a long job and let her finish it in the background",
     "title": "Give ALICE your first task",
     "body": "Write a job that takes several steps in Prism. ALICE starts it in Focus and tells you when it is ready.",
     "go": "create"},
    {"key": "create", "icon": "create",
     "line": "Have ALICE make documents and files for you",
     "title": "Get a ready-to-use file",
     "body": "Ask for a note, a table or a document: ALICE makes the file and keeps it in Prism for you.",
     "send": "Make me a one-page Markdown study plan for this week and send me the file"},
    {"key": "schedule", "icon": "clock",
     "line": "Let the jobs that repeat run on their own",
     "title": "Get a summary every morning",
     "body": "ALICE can do a job at the time you choose, every day or once, without you asking again.",
     "send": "Every weekday at 08:00, prepare my morning summary"},
    {"key": "channel", "icon": "channel",
     "line": "Keep each topic in its own room",
     "title": "Open a scene for a topic",
     "body": "A scene is a chat for one topic with its own purpose; your main chat stays as it is.",
     "go": "channels"},
    {"key": "research", "icon": "globe",
     "line": "Have ALICE research the web and sum it up",
     "title": "Get today's news in three lines",
     "body": "ALICE reads the pages herself and brings you only what matters, with the sources.",
     "send": "Summarize the three most important technology news of today, with their sources"},
    {"key": "memory", "icon": "memory",
     "line": "ALICE remembers what matters to you",
     "title": "See what ALICE knows about you",
     "body": "ALICE keeps the people, projects and preferences you tell her. Ask what she remembers and fix what is wrong.",
     "send": "What do you remember about me? Show it as a short list"},
    {"key": "phone", "icon": "phone",
     "line": "Talk to ALICE from your phone too",
     "title": "Open ALICE on your phone",
     "body": "The same chats, tasks and files are on your phone; connecting takes one QR code.",
     "go": "phone"},
    {"key": "voice", "icon": "mic",
     "line": "Talk to ALICE by voice when your hands are busy",
     "title": "Say it instead of typing",
     "body": "Hold the microphone in the message box and speak; ALICE writes it and answers.",
     "go": "voice"},
]


def _day(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts or time.time()))


def feed_for(sid: str) -> list[dict[str, Any]]:
    return [r for r in _load("feed.json") if r.get("sid") == sid]


def add_card(sid: str, after: int, kind: str, data: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        rows = _load("feed.json", to_change=True)
        row = {"id": secrets.token_hex(4), "sid": sid, "after": int(after), "ts": time.time(), "day": _day(),
               "kind": kind, **data}
        rows.append(row)
        _save("feed.json", rows[-MAX_FEED:])
        return row


def card(cid: str) -> dict[str, Any] | None:
    return next((r for r in _load("feed.json") if r.get("id") == cid), None)


def update_card(cid: str, data: dict[str, Any]) -> dict[str, Any] | None:
    """Change an open card's data in place (the same id, so the chat redraws it instead of adding another)."""
    with _lock:
        rows = _load("feed.json", to_change=True)
        row = next((r for r in rows if r.get("id") == cid), None)
        if row is None:
            return None
        row.update(data)
        _save("feed.json", rows)
        return row


def answer_card(cid: str, choice: str) -> dict[str, Any] | None:
    with _lock:
        rows = _load("feed.json", to_change=True)
        row = next((r for r in rows if r.get("id") == cid), None)
        if row is None:
            return None
        row["answer"] = " ".join(choice.split())[:80]
        row["answered"] = time.time()
        _save("feed.json", rows)
        return row


def due_cards(now: float | None = None) -> list[str]:
    """The day cards that should be made now: the brief from early morning, the tool of the day from the afternoon."""
    now = now or time.time()
    hour = time.localtime(now).tm_hour
    today = {r.get("kind") for r in _load("feed.json") if r.get("day") == _day(now)}
    out = []
    if hour >= BRIEF_HOUR and "brief" not in today:
        out.append("brief")
    if hour >= TOOL_HOUR and "tool" not in today:
        out.append("tool")
    return out


def day_tools() -> list[dict[str, str]]:
    """On the web without the phone's card, whose QR code links a phone to a computer, and without what isn't there for
    this person (places.missing: the memory, for an account that may run no programs)."""
    from alice import hosts, places

    if hosts.place() != hosts.WEB:
        return list(TOOLS_OF_DAY)
    gone = {"phone", *places.missing()}
    return [t for t in TOOLS_OF_DAY if t["key"] not in gone]


def tool_from_work(rows: list[dict[str, Any]], now: float | None = None) -> dict[str, Any] | None:
    """Today's tool shown on the user's own work, when something open calls for it: a new ability is easier to see on a
    real task than in an example. Each kind at most once a month, then the fixed list goes on."""
    from alice.i18n import _

    now = now or time.time()
    seen = {str(r.get("key")) for r in _load("feed.json") if r.get("kind") == "tool" and now - float(r.get("ts") or 0) < 30 * 86400}
    for t in rows:
        title = str(t.get("title") or "").strip()
        if not title:
            continue
        if t.get("phase") == "stopped" and "own_continue" not in seen:
            return {"key": "own_continue", "icon": "tasks", "go": "",
                    "line": _("A task that stopped goes on from where it was"),
                    "title": _("Finish \"{title}\"", title=title), "body": str(t.get("reason") or ""),
                    "send": _("Look at the task \"{title}\" and carry it on from where it stopped", title=title)}
        if t.get("phase") == "waiting" and "own_watch" not in seen:
            return {"key": "own_watch", "icon": "clock", "go": "",
                    "line": _("ALICE can keep an eye on what you are waiting for"),
                    "title": _("Watch \"{title}\"", title=title), "body": str(t.get("reason") or ""),
                    "send": _("Check every morning whether what the task \"{title}\" waits for has arrived, and tell me when it has",
                              title=title)}
    return None


def next_tool() -> tuple[int, dict[str, str]]:
    """Today's tool: the next one in the list after the ones already shown (it starts again after the last)."""
    tools = day_tools()
    keys = [t["key"] for t in tools]
    # by the last one, not by how many: the list keeps its newest entries only, and from then on the count stood still
    last = next((str(r.get("key")) for r in reversed(_load("feed.json")) if r.get("kind") == "tool" and str(r.get("key")) in keys), "")
    i = (keys.index(last) + 1) % len(tools) if last else 0
    return i, tools[i]


def greeting(name: str, now: float | None = None) -> str:
    from alice.i18n import _

    hour = time.localtime(now or time.time()).tm_hour
    if 5 <= hour < 12:
        g = _("Hey, good morning")
    elif 12 <= hour < 18:
        g = _("Hey, good afternoon")
    elif 18 <= hour < 23:
        g = _("Hey, good evening")
    else:
        g = _("Hey, good night")
    return f"{g} {name}".strip()


# ----------------------------------------------------------------------- Everything: the one main chat
# ALICE's own chat is a single one that never ends: ALICE opens it at every start (not a new chat), it is not listed
# under Sessions, and the day cards go there. Its id is kept in ~/.alice/main.json.
def main_sid() -> str:
    try:
        data = json.loads((alice_home() / "main.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(data.get("sid") or "") if isinstance(data, dict) else ""


def set_main(sid: str) -> None:
    path = alice_home() / "main.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"sid": sid, "ts": time.time()}), encoding="utf-8")


def pick_main(sessions: list[str], meta: dict[str, dict[str, Any]]) -> str:
    """The first time: the newest chat that is neither a scene nor a task (the one the user was writing in)."""
    for sid in sessions:
        m = meta.get(sid) or {}
        if not m.get("channel") and not m.get("task"):
            return sid
    return ""
