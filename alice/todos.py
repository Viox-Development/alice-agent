"""The task list of a chat (the todo_write tool): numbered tasks with a state, a description and the times they were
added, started and finished.

The list lives in the chat's state and is saved with it (AppState), so closing the app or summarizing the conversation
doesn't lose it. Changes are made one task at a time: a list that had to be sent whole every time was the reason it was
rarely brought up to date.

The tool's result is read by the model and by the pages (app.js parseTodo and todoEvents): first a line for each change,
then the list, one task a line with its mark."""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any

STATES = ("pending", "in_progress", "done")
MARKS = {"pending": "[ ]", "in_progress": "[~]", "done": "[x]"}
_SAID = {"completed": "done", "complete": "done", "finished": "done", "started": "in_progress", "open": "pending"}
MAX_TASKS = 100
STALE_STEPS = 8  # tool steps in a row without touching an unfinished list, before the model is reminded of it


class TodoError(ValueError):
    pass


def state_of(value: Any) -> str:
    said = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    said = _SAID.get(said, said)
    if said not in STATES:
        raise TodoError(f"status must be pending, in_progress, done or deleted, not '{value}'")
    return said


def line(value: Any) -> str:
    """One line: a line break would end the task's row in the list, and could look like another task."""
    return " ".join(str(value or "").split())


def clean(rows: Any) -> list[dict[str, Any]]:
    """A saved list, or one from before tasks had numbers, as this module keeps it."""
    out: list[dict[str, Any]] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not line(row.get("content")):
            continue
        try:
            status = state_of(row.get("status") or "pending")
        except TodoError:
            status = "pending"
        num = row.get("id")
        task: dict[str, Any] = {"id": num if isinstance(num, int) and num > 0 else 0, "content": line(row["content"]), "status": status}
        if row.get("description"):
            task["description"] = str(row["description"])
        for key in ("added", "started", "finished"):
            if isinstance(row.get(key), (int, float)) and not isinstance(row[key], bool):
                task[key] = float(row[key])
        after = [n for n in row.get("after") or [] if isinstance(n, int)] if isinstance(row.get("after"), list) else []
        if after:
            task["after"] = after
        out.append(task)
    seen: set[int] = set()
    for task in out:
        if not task["id"] or task["id"] in seen:
            task["id"] = max([t["id"] for t in out], default=0) + 1
        seen.add(task["id"])
    return out[:MAX_TASKS]


def left(rows: Any) -> list[dict[str, Any]]:
    return [t for t in rows if isinstance(t, dict) and t.get("status") != "done"] if isinstance(rows, list) else []


def _find(tasks: list[dict[str, Any]], num: Any) -> dict[str, Any]:
    try:
        n = int(str(num).lstrip("#"))
    except ValueError:
        n = 0
    for t in tasks:
        if t["id"] == n:
            return t
    raise TodoError(f"there is no task #{num}; the list has " + (", ".join(f"#{t['id']}" for t in tasks) or "no tasks"))


def _event(what: str, task: dict[str, Any]) -> str:
    """'Started #2 · Fix the login test', then its times and its description, whose rows are quoted so that a "[x]" in it
    isn't read as a task of the list."""
    times = " · ".join(f"{word} {datetime.fromtimestamp(task[key]):%H:%M}" for key, word in
                       (("added", "added"), ("started", "started"), ("finished", "completed")) if key in task)
    rows = [f"{what} #{task['id']} · {task['content']}", f"  {times}"]
    return "\n".join(rows + [f"  > {row}" for row in str(task.get("description") or "").splitlines() if row.strip()])


def change(old: Any, add: Any = None, update: Any = None, now: float | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    """(the new list, what changed). Raises TodoError and changes nothing when any part of it doesn't add up."""
    now = time.time() if now is None else now
    tasks = [dict(t) for t in clean(old)]
    add, update = add or [], update or []
    if not isinstance(add, list) or not isinstance(update, list) or not all(isinstance(r, dict) for r in [*add, *update]):
        raise TodoError("add and update are lists of objects")
    if add and tasks and not left(tasks) and not update:
        tasks = []  # everything on it is done: a new piece of work starts a new list
    top = max([t["id"] for t in clean(old)], default=0)
    events: list[str] = []
    for row in add:
        if not line(row.get("content")):
            raise TodoError("a new task needs content")
        top += 1
        task: dict[str, Any] = {"id": top, "content": line(row["content"]), "status": "pending", "added": now}
        tasks.append(task)
        _apply(tasks, task, {k: v for k, v in row.items() if k not in ("content", "id")}, now)
        events.append(_event("Started" if task["status"] == "in_progress" else "Added", task))
    for row in update:
        task = _find(tasks, row.get("id"))
        if str(row.get("status") or "") == "deleted":
            tasks.remove(task)
            for t in tasks:
                if task["id"] in t.get("after", []):
                    t["after"] = [n for n in t["after"] if n != task["id"]]
            events.append(_event("Removed", task))
            continue
        before = task["status"]
        _apply(tasks, task, row, now)
        after = task["status"]
        what = "Changed" if before == after else {"done": "Completed", "in_progress": "Started", "pending": "Reopened"}[after]
        events.append(_event(what, task))
    if len(tasks) > MAX_TASKS:
        raise TodoError(f"at most {MAX_TASKS} tasks")
    return tasks, events


def _apply(tasks: list[dict[str, Any]], task: dict[str, Any], row: dict[str, Any], now: float) -> None:
    if line(row.get("content")):
        task["content"] = line(row["content"])
    if row.get("description") is not None:
        task["description"] = str(row["description"]).strip()
    if row.get("after") is not None:
        nums = row["after"] if isinstance(row["after"], list) else [row["after"]]
        task["after"] = [_find(tasks, n)["id"] for n in nums]
        if _circle(tasks, task):
            raise TodoError(f"#{task['id']} would wait for itself")
    if row.get("status"):
        status = state_of(row["status"])
        waits = [n for n in task.get("after", []) if any(t["id"] == n and t["status"] != "done" for t in tasks)]
        if status == "in_progress" and waits:
            raise TodoError(f"#{task['id']} waits for " + ", ".join(f"#{n}" for n in waits) + ": finish that first, or take it out of after")
        if status != task["status"]:
            if status == "in_progress":
                task["started"] = now
            if status == "done":
                task["finished"] = now
            else:
                task.pop("finished", None)
        task["status"] = status


def _circle(tasks: list[dict[str, Any]], task: dict[str, Any]) -> bool:
    by = {t["id"]: t for t in tasks}
    seen: set[int] = set()
    todo = list(task.get("after", []))
    while todo:
        n = todo.pop()
        if n == task["id"]:
            return True
        if n not in seen and n in by:
            seen.add(n)
            todo += by[n].get("after", [])
    return False


def text(tasks: list[dict[str, Any]]) -> str:
    """The list as the model and the pages read it."""
    open_ids = {t["id"] for t in tasks if t["status"] != "done"}
    rows = []
    for t in tasks:
        waits = [f"#{n}" for n in t.get("after", []) if n in open_ids] if t["status"] != "done" else []
        rows.append(f"{MARKS[t['status']]} #{t['id']} {t['content']}" + (f" (after {', '.join(waits)})" if waits else ""))
    return "\n".join(rows) or "the list is empty"


def reminder(tasks: Any) -> str:
    """What the model is told when it works on without touching an unfinished list ("" when nothing is left on it)."""
    rows = clean(tasks)
    if not left(rows):
        return ""
    return ("The task list hasn't been updated for a while. If a task on it was started or finished, say so now with todo_write "
            "(in the same step as your next tool call); add what came up, take out what no longer applies. If it is right as it "
            "is, go on. Don't mention this reminder to the user. The list now:\n" + text(rows))
