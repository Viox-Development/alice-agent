"""session: start a task in a separate chat, or hand an unfinished task off to one (equivalent of
start_session and hand_off in Claude Code).

A separate chat runs on its own (shown in the sidebar, the user can steer it). When its turn ends, it reports
the result here as a "[Session finished]" message. fork=true also gives the new chat this conversation's history,
so work based on what was learned here is not researched again. Runs only inside the app (ctx.state["sessions"]).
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


class Session(Tool):
    name = "session"
    description = (
        "Starts a job as a TASK: it runs in its own conversation, the user follows it in Tasks, and its result comes "
        "back here when done.\n"
        "- Use it for jobs of several steps or that take a while (research, a document or site, code changes, going "
        "through files or mails) and whenever the user says 'hallet', 'arkada yap', 'do it in the background'. Start "
        "it, say in one line that it runs as a task, stay free for the user.\n"
        "- Not for questions and quick things you answer now, nor a small job whose result you need this turn (task).\n"
        "action=start: prompt (the complete task: what, where, what is true when done), title; fork=true also gives "
        "it this conversation's history. action=handoff: hand off unfinished work with the remaining plan when the "
        "talk moves to another topic. action=list: your sessions and their status (running, or how it ended). "
        "action=message: send extra instructions to the session with id (a finished one resumes). action=stop: "
        "stop a stuck session before you take its work over.")
    parameters = obj({
        "action": {"type": "string", "enum": ["start", "handoff", "list", "message", "stop"], "description": "What to do."},
        "prompt": {"type": "string", "description": "start/handoff/message: the task or instruction text."},
        "title": {"type": "string", "description": "start/handoff: short title (shown in the sidebar)."},
        "fork": {"type": "boolean", "description": "start: give this conversation's history to the new conversation. "
                                                   "Default false."},
        "id": {"type": "string", "description": "message/stop: session id (from the list output)."},
        "model": {"type": "string", "description": "start/handoff: the task's model. Prefer small, medium or large: a "
                                                   "model of your own family, small for mechanical work, medium for "
                                                   "ordinary code and writing, large for hard design, debugging or "
                                                   "review. auto (best for the job in any family) or provider:model "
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
            worktree: bool = False) -> ToolResult:
        api = ctx.state.get("sessions")
        if api is None:
            raise ToolError("a separate session can only be started in the ALICE app")
        if action == "list":
            rows = api.linked()
            if not rows:
                return ToolResult("no sessions were started from this chat")
            return ToolResult("\n".join(f"{r['id']}  {r['title']}  [{r['state']}]" for r in rows))
        if action == "message":
            if not id or not prompt:
                raise ToolError("message needs id and prompt")
            err = api.message(id, prompt)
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
            return ToolResult(f"Session {id} is stopping (its own Stop button). Nothing from it is reported here.")
        if action not in ("start", "handoff"):
            raise ToolError(f"unknown action: {action}")
        if not prompt.strip():
            raise ToolError("prompt is required: the new session's complete task")
        if ctx.state.get("report_to") and action == "start":
            raise ToolError("you are already running as a task: do this work here, step by step")
        handoff = action == "handoff"
        prompt = prompt.strip()
        title = (title.strip() or prompt.splitlines()[0].strip())[:80]  # a blank title would leave the sidebar empty
        from alice import subagents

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
        return ToolResult(f"{START_HEAD}{sid} ('{title}'). It shows in the sidebar.{how}{tail}")


TOOLS: list[Tool] = [Session()]
