"""session: start a task in a separate chat, or hand an unfinished task off to one (equivalent of
start_session and hand_off in Claude Code).

A separate chat runs on its own (shown in the sidebar, the user can steer it). When its turn ends and
none of its own subagents works any more, it reports the result here as one "[Session finished]" message. fork=true
also gives the new chat this conversation's history, so work based on what was learned here is not researched again.
Runs only inside the app (ctx.state["sessions"]).
"""

from __future__ import annotations

import re
from typing import Any

from alice.tools.base import READ, WRITE, Tool, ToolContext, ToolError, ToolResult, obj


START_HEAD = "Separate session started: "
_START = re.compile(r"^" + re.escape(START_HEAD) + r"(\S+) \('(.*?)'\)\. It shows in the sidebar\.")


def started(result: str) -> tuple[str, str] | None:
    """(id, title) of the task a start/handoff result says it started, else None. The chat draws the task's label
    (title · Working/Finished) over ALICE's line about it from this, live and when the chat is opened again."""
    m = _START.match(result or "")
    return (m.group(1), m.group(2)) if m else None


def _waiting_note(api: Any, new_sid: str) -> str:
    """A task of this chat still waits for its usage limit and will wake up by itself: if the new task took its work
    over, two would work on the same thing (#1225). The model is told which, so it can stop the old one."""
    try:
        rows = api.linked()
    except Exception:  # noqa: BLE001 - a fake or an old API: no note
        return ""
    waiting = [r for r in rows if r.get("id") != new_sid and "usage limit" in str(r.get("state") or "")
               and "continues by itself" in str(r.get("state") or "")]
    if not waiting:
        return ""
    names = ", ".join(f"{r['id']} ('{r.get('title') or ''}')" for r in waiting)
    return (f" Note: {names} still waits for its usage limit and resumes by itself. If this new task does its work, "
            "stop it (action=stop) so they don't both work on it.")


_OWN_TAG = re.compile(r"</?user_message\b", re.I)


def own_words(ctx: Any, n: int, asked: bool = False) -> str:
    """The user's latest n messages, put there by code: a brief is written by a model, and "the user agreed" in it proves
    nothing. A turn that a result or a watch began has no message of its own; the last one is sent then only if asked for."""
    from alice.agent import user_words

    agent = ctx.state.get("agent")
    msgs = [m for m in getattr(agent, "messages", None) or [] if isinstance(m, dict)]
    n = max(0, min(8, int(n or 0)))
    if not n or not msgs:
        return ""
    if not asked:
        last = next((m for m in reversed(msgs) if m.get("role") == "user" and not m.get("_nudge") and not m.get("_image")), {})
        if last.get("_kind"):
            return ""
    words = [_OWN_TAG.sub("<quoted_message", w)[:4000] for w in user_words(msgs, n)]
    if not words:
        return ""
    return ("[Put here by the app, word for word: what the user wrote in the chat that started this task. It was written about "
            "everything they asked there, so only what bears on this task counts.]\n"
            + "\n".join(f"<user_message>\n{w}\n</user_message>" for w in words))


def _similar_note(api: Any, title: str, prompt: str) -> str:
    """Open tasks that look like the new one: named, not blocked (two tasks can share words)."""
    rows = getattr(api, "all_tasks", None)
    if not callable(rows):
        return ""
    from alice import work

    try:
        near = work.similar_tasks(f"{title} {prompt[:300]}", title, rows())
    except Exception:  # noqa: BLE001 - only a hint
        return ""
    if not near:
        return ""
    return (" Note: open tasks that look like it: " + ", ".join(f"{r['id']} ('{r['title']}')" for r in near)
            + ". If it is the same goal, stop this one (action=stop) and send the user's words to that one (action=message).")


class Session(Tool):
    name = "session"
    description = (
        "Starts a job as a TASK: it runs in its own conversation, the user follows it in Focus (Odak), and its result comes "
        "back here as a '[Session finished] ...' message.\n"
        "- For jobs of several steps or that take a while (research, a document or site, code changes, many files or "
        "mails) and when the user says 'hallet', 'arkada yap', 'do it in the background'.\n"
        "- One goal, one task: a change to work a task already holds goes to that task (message).\n"
        "- Not for quick things you answer now, nor a small job whose result you need this turn (task). A big job split "
        "among parallel agents with review: team.\n"
        "action=start: prompt, title; fork=true also gives it this conversation. handoff: unfinished work with the "
        "remaining plan. list: your sessions and their status. message: more to session id (a finished or stopped one "
        "resumes; after a limit or a model switch, resume it with model=, no new task). stop: a stuck one or one waiting "
        "for a limit.")
    parameters = obj({
        "action": {"type": "string", "enum": ["start", "handoff", "list", "message", "stop"], "description": "What to do."},
        "prompt": {"type": "string", "description": "start/handoff/message: the task or instruction text. A new task knows "
                                                    "only this: the goal, what you already found and where, what to bring back, "
                                                    "how far to go, what is true when done. No limit the user didn't set."},
        "title": {"type": "string", "description": "start/handoff: short title (shown in the sidebar)."},
        "user_words": {"type": "integer", "description": "start/handoff/message: how many of the user's latest messages go "
                                                          "along word for word, up to 8. Default 1 (0 for message). Only their own "
                                                          "words give the task a permission; yours in prompt never do."},
        "fork": {"type": "boolean", "description": "start: give this conversation's history to the new conversation. "
                                                   "Default false."},
        "id": {"type": "string", "description": "message/stop: session id (from the list output)."},
        "model": {"type": "string", "description": "start/handoff: the task's model. message: resume the task with "
                                                   "this model instead of its own, keeping its id and conversation; "
                                                   "if it is running, the model takes over when its current turn "
                                                   "ends "
                                                   "('mine': the model this chat uses now, e.g. after the user switched "
                                                   "it and said continue). Prefer small, medium or large: a "
                                                   "model of your own family, small for mechanical work, medium for "
                                                   "ordinary code and writing, large for hard design, debugging or "
                                                   "review. auto (the main order, any family) or provider:model "
                                                   "only when another family is clearly better or the user asked. "
                                                   "Empty: your model."},
        "permission_mode": {"type": "string", "enum": ["plan", "ask", "auto", "yolo"],
                            "description": "start/handoff: the task's permission mode, at most as permissive as yours "
                                           "(plan: read only, e.g. research). Its permission questions come to you "
                                           "first. Empty: yours."},
        "thinking": {"type": "string", "enum": ["off", "low", "medium", "high", "xhigh", "max", "default"],
                     "description": "start/handoff: the task's thinking level. Empty: yours."},
        "cwd": {"type": "string", "description": "start/handoff: the task's working folder, inside yours (relative or "
                                                 "absolute). Empty: yours."},
        "worktree": {"type": "boolean", "description": "start/handoff: run the task in a new git worktree on its own "
                                                       "branch; the result says the branch."},
    }, ["action"])
    risk = WRITE

    def risk_for(self, args: dict[str, Any]) -> str:
        return READ if args.get("action") == "list" else WRITE

    def summary(self, args: dict[str, Any]) -> str:
        return f"{args.get('action')} {args.get('title') or args.get('id') or ''}".strip()

    def run(self, ctx: ToolContext, action: str, prompt: str = "", title: str = "", fork: bool = False,
            id: str = "", model: str = "", permission_mode: str = "", thinking: str = "", cwd: str = "",  # noqa: A002
            worktree: bool = False, user_words: int | None = None) -> ToolResult:
        api = ctx.state.get("sessions")
        if api is None:
            raise ToolError("a separate session can only be started in the ALICE app")
        if action == "list":
            rows = api.linked()
            if not rows:
                return ToolResult("no sessions were started from this chat")
            return ToolResult("\n".join(f"{r['id']}  {r['title']}  [{r['state']}]" for r in rows))
        prompt = _OWN_TAG.sub("<quoted_message", prompt)
        if action == "message":
            if not id or not prompt:
                raise ToolError("message needs id and prompt")
            api.words = own_words(ctx, user_words or 0)
            # an API from before #1225 (tests' fakes) takes no model
            err = api.message(id, prompt, model=model.strip()) if model.strip() else api.message(id, prompt)
            if err:
                raise ToolError(err)
            how = str(getattr(api, "last_send", "") or "")
            return ToolResult(f"Sent to session {id}" + (f": {how}." if how else "."))
        if action == "stop":
            if not id:
                raise ToolError("stop needs id")
            stop = getattr(api, "stop", None)
            if stop is None:
                raise ToolError("sessions cannot be stopped here")
            err = stop(id)
            if err:
                raise ToolError(err)
            note = str(getattr(api, "last_stop", "") or "")
            if note:
                return ToolResult(f"Session {id}: {note}.")
            return ToolResult(f"Session {id} is stopping (its own Stop button). Nothing from it is reported here.")
        if action not in ("start", "handoff"):
            raise ToolError(f"unknown action: {action}")
        if not prompt.strip():
            raise ToolError("prompt is required: the new session's complete task")
        if ctx.state.get("report_to"):  # a task starts no task, not even by handing its own work off (#1393)
            raise ToolError("you are already running as a task: do this work here, step by step (task subagents are "
                            "for parallel parts of it)")
        handoff = action == "handoff"
        prompt = prompt.strip()
        title = (title.strip() or prompt.splitlines()[0].strip())[:80]  # a blank title would leave the sidebar empty
        from alice import subagents

        api.words = own_words(ctx, 1 if user_words is None else user_words, asked=user_words is not None)
        similar = _similar_note(api, title, prompt)
        opts = subagents.Options(model=str(model or "").strip(), permission_mode=str(permission_mode or "").strip(),
                                 thinking=str(thinking or "").strip(), cwd=str(cwd or "").strip(), worktree=bool(worktree))
        if opts == subagents.Options():
            sid, err = api.start(prompt, title, fork or handoff)  # an API from before #1059 (tests' fakes) takes no opts
        else:
            sid, err = api.start(prompt, title, fork or handoff, opts)
        if err:
            raise ToolError(err)
        setup = [str(x) for x in getattr(api, "last_setup", None) or []]
        tail = (" Leave this job here; go back to the user's new request." if handoff else
                " When it's done, its result comes to this chat as a '[Session finished]' message; you can continue without waiting.")
        # The user sees this task's row (title and live state) over your next line: that line only says, naturally,
        # what you are doing now and that you'll tell them when it's ready, like a person who hands work to a colleague.
        tail += (" Now tell the user in one short, natural line what you started and that you'll let them know when "
                 "it's ready (not the task's id); then end your turn, or answer anything else they asked.")
        how = f" Set up: {'; '.join(setup)}." if setup else ""
        return ToolResult(f"{START_HEAD}{sid} ('{title}'). It shows in the sidebar.{how}{tail}{similar}{_waiting_note(api, sid)}")


TOOLS: list[Tool] = [Session()]
