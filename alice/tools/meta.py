"""Tools for the agent to manage itself: todo list, persistent memory, sub-agent, reflex."""

from __future__ import annotations

import time
from typing import Any

from alice.i18n import _
from alice.telemetry import request
from alice.tools.base import COMPUTER, READ, WRITE, Tool, ToolContext, ToolError, ToolResult, obj


_TODO_FIELDS: dict[str, Any] = {
    "description": {"type": "string", "description": "What needs to be done."},
    "after": {"type": "array", "items": {"type": "integer"},
              "description": "Tasks that must be done first."},
}
# On an update they are explained in two words: every request carries this schema
_TODO_BARE = {k: {**f, "description": "As in add."} for k, f in _TODO_FIELDS.items()}


class TodoWrite(Tool):
    name = "todo_write"
    description = (
        "Keeps a task list for the work at hand; the user sees it live.\n"
        "- Use it proactively for work with 3 or more steps, several things to do and new instructions. "
        "Not for a single task or conversation.\n"
        "- add: new tasks. update: changes by task number; the rest stays. Neither: returns the list.\n"
        "- Mark a task in_progress BEFORE beginning it and done as soon as it is finished, in the same step as your next "
        "tool call.\n"
        "- ONLY mark it done when it is FULLY finished: never with failing tests or an unresolved error. When blocked, "
        "keep it in_progress and add a task for what has to be resolved."
    )
    parameters = obj({
        "add": {"type": "array", "description": "New tasks.", "items": obj({
            "content": {"type": "string", "description": "A brief title."},
            **_TODO_FIELDS,
            "status": {"type": "string", "enum": ["pending", "in_progress"], "description": "pending when left out."}},
            ["content"])},
        "update": {"type": "array", "description": "Only what is given changes.", "items": obj({
            "id": {"type": "integer", "description": "The task's number."},
            "status": {"type": "string", "enum": ["pending", "in_progress", "done", "deleted"],
                       "description": "deleted: no longer needed."},
            "content": {"type": "string", "description": "As in add."}, **_TODO_BARE}, ["id"])},
    }, [])

    def summary(self, args: dict[str, Any]) -> str:
        add, update = args.get("add") or [], args.get("update") or []
        said = [str(t.get("content") or "") for t in add if isinstance(t, dict)]
        said += [f"#{t.get('id')} {t.get('status') or ''}".strip() for t in update if isinstance(t, dict)]
        if isinstance(args.get("todos"), list):  # a call from before tasks had numbers
            done = sum(1 for t in args["todos"] if isinstance(t, dict) and t.get("status") == "done")
            return f"{len(args['todos'])} tasks, {done} done"
        return ", ".join(said)[:150]

    def run(self, ctx: ToolContext, add: Any = None, update: Any = None, todos: Any = None) -> ToolResult:
        from alice import todos as lists

        if todos is not None and not add and not update:
            # The whole list at once, as this tool took it before: a chat that goes on still has such calls in front of it
            ctx.state["todos"] = lists.clean(todos)
            return ToolResult(lists.text(ctx.state["todos"]))
        try:
            tasks, events = lists.change(ctx.state.get("todos"), add, update)
        except lists.TodoError as e:
            raise ToolError(f"{e}. Nothing was changed.") from e
        ctx.state["todos"] = tasks
        return ToolResult("\n".join([*events, "", lists.text(tasks)]) if events else lists.text(tasks))


class Memory(Tool):
    """The memory vault's command line (beyin, alice/kasa.py): notes, tasks, search and receipts."""

    name = "memory"
    description = ("Your long-term memory across chats: runs a command of the beyin vault (`beyin.py`, Markdown notes). "
                   "The rules are in 'Your memory' in the system prompt; full recipes in the `beyin` skill.\n"
                   "- Look up what you know about the user, their people and projects before you ask; save lasting "
                   "facts, preferences and corrections. Dictated short notes go to notes, timed reminders to "
                   "schedule.\n"
                   "- [\"context\", \"words\"] searches, [\"note-read\", \"path.md\"] gives a note and its sha256. "
                   "[\"note-edit\"] with input {\"source\", \"expected_sha256\", \"edits\": [{\"old\", \"new\"}]}, "
                   "[\"note-create\"] with {\"source\", \"text\"}, [\"task-create\"].\n"
                   "- After changing the vault: [\"receipt\", \"--harness\", \"claude\", \"--session\", "
                   "\"<Receipt session>\", \"--summary\", \"...\", \"--ref\", \"path.md\"]. Also: recap, triage, "
                   "audit, lint, doctor, history.\n"
                   "- Paths are relative to the vault. Changing beyin's settings or forgetting records asks the user.")
    parameters = obj({
        "args": {"type": "array", "items": {"type": "string"},
                 "description": "beyin.py arguments, one per item, e.g. [\"note-read\", \"🔮 850-Companion/Threads.md\"]."},
        "input": {"type": "string", "description": "Text given on stdin (the JSON for note-create, note-edit, "
                                                   "task-create, task-update, receipt --file -)."},
    }, ["args"])
    risk = READ  # the vault is ALICE's own memory: writing it is its normal job (beyin checks every edit itself)
    parallel_safe = False

    def risk_for(self, args: dict[str, Any]) -> str:
        """Notes, tasks, receipts and searches are ALICE's own job (READ). Changing beyin's settings (its secret
        filter, the model it sends context to), forgetting or undoing records, and reading a file from outside the
        vault are not: they always ask, so a web page read in the same turn can't make them happen."""
        from alice.tools.base import DANGER

        argv = args.get("args") or []
        if isinstance(argv, str):
            import shlex

            try:
                argv = shlex.split(argv)
            except ValueError:
                return DANGER
        argv = [str(a) for a in argv if str(a) != ""]
        if argv and argv[0] in ("beyin.py", "beyin"):
            argv = argv[1:]
        if not argv:
            return READ
        cmd, rest = argv[0], argv[1:]
        if cmd == "preferences":
            return DANGER if rest else READ
        if cmd == "jev":
            return READ if not rest or rest in (["status"], ["--check"], ["status", "--check"]) else DANGER
        if cmd in ("receipt-forget", "session-undo"):
            return DANGER if "--apply" in rest or any(a.startswith("--apply=") for a in rest) else READ
        if cmd == "project-scope":
            return READ if not rest or rest[0] == "list" else DANGER
        if cmd in ("ingest", "homepage-create", "note-create", "note-edit", "task-create", "task-update", "receipt"):
            for k, a in enumerate(rest):  # a file path in the arguments: only stdin ("-")
                if a in ("--file", "--summary-file") and k + 1 < len(rest) and rest[k + 1] != "-":
                    return DANGER
                if a.startswith(("--file=", "--summary-file=")) and a.split("=", 1)[1] != "-":
                    return DANGER
        return READ

    # What only looks. Everything else writes a note, a task or a record.
    READS = frozenset({"note-read", "context", "doctor", "recap", "journey", "triage", "audit", "lint", "history", "session-writes",
                       "receipt-forget-preview", "scheduled-check", "jev-review", "jev-audit", "--help", "-h", "--version"})

    def changes(self, args: dict[str, Any]) -> bool:
        argv = args.get("args") or []
        words = argv.split() if isinstance(argv, str) else [str(a) for a in argv if str(a) != ""]
        if words and words[0] in ("beyin.py", "beyin"):
            words = words[1:]
        return bool(words) and words[0] not in self.READS

    def summary(self, args: dict[str, Any]) -> str:
        argv = args.get("args") or []
        return " ".join(str(a) for a in argv[:3]) if isinstance(argv, list) else str(argv)

    def run(self, ctx: ToolContext, args: list[str] | str, input: str = "") -> ToolResult:  # noqa: A002
        import shlex

        from alice import kasa
        from alice.tools import memory_args

        if kasa.switched_off(ctx.config):
            raise ToolError("the user turned the memory off ([memory] enabled = false): nothing is read from it or kept in it")
        if isinstance(args, str):
            args = shlex.split(args)
        argv = [str(a) for a in args if str(a) != ""]
        if argv and argv[0] in ("beyin.py", "beyin"):
            argv = argv[1:]
        argv, stdin = memory_args.repair(argv, input or "")
        try:
            code, out = kasa.cli(argv, stdin=stdin, session_id=kasa.session_of(ctx.state))
        except (ValueError, RuntimeError) as e:
            raise ToolError(str(e)) from None
        if argv and argv[0] in ("note-create", "note-edit", "task-create", "task-update", "receipt", "feedback",
                                "learn", "companion-compact"):
            publish = ctx.state.get("publish")
            if callable(publish):
                publish({"type": "kasa"})
        text = out or "(no output)"
        if text[:1] in "{[":
            import json

            try:  # beyin prints JSON with \\u escapes: Turkish text costs several times the tokens that way
                text = json.dumps(json.loads(text), ensure_ascii=False, indent=1)
            except ValueError:
                pass  # not JSON after all: shown as it came
        return ToolResult(text if code == 0 else f"beyin {argv[0] if argv else ''} exit {code}:\n{text}",
                          is_error=code != 0)


class Task(Tool):
    name = "task"
    description = (
        "Launches a subagent with a clean context for independent work: something to run in parallel,"
        " a side quest, an answer that means reading across many files.\n"
        "- It costs more than it looks: it knows only what is in prompt, you see only its summary, "
        "and its mistakes sound as sure as its findings. A handful of tool calls or a lookup you do "
        "yourself. When in doubt, don't.\n"
        "- Brief it like a peer: the goal, what is already ruled out, where to look, how far to go. "
        "For a review give it the code, not your conclusion.\n"
        "- Once delegated, don't also do it yourself. Never make up a pending result. Its report is "
        "not shown to the user: relay what matters.\n"
        "- Several at once: several calls in one reply. background=true: the result comes as a "
        "'[Subagent aN ...]' message. id continues one with its context intact; subagents lists and "
        "stops them.\n"
        "- To follow in Focus: session. Many agents with review: team."
    )
    parameters = obj({
        "prompt": {"type": "string", "description": "The complete task for the subagent: what to do, where, what to "
                                                    "return. With id: the new message to send it."},
        "agent": {"type": "string", "description": "Name of a custom subagent the user defined (the 'Custom "
                                                   "subagents' list in the system prompt). Empty: a general subagent."},
        "name": {"type": "string", "description": "Short name shown on screen, e.g. 'test sweep'."},
        "background": {"type": "boolean", "description": "Run in the background; the result arrives as a message when "
                                                         "done."},
        "id": {"type": "string", "description": "Subagent to continue (aN). Empty: a new subagent."},
        "max_steps": {"type": "integer", "description": "Maximum steps. Default 40 (a custom agent has its own "
                                                        "limit)."},
        "model": {"type": "string", "description": "New subagent's model. Prefer small, medium or large: a model of "
                                                   "your own family, small for mechanical work (search, rename, "
                                                   "format), medium for ordinary code and writing, large for hard "
                                                   "design, debugging or review. auto (the main order, any "
                                                   "family) or provider:model only when another family is clearly "
                                                   "better (e.g. vision) or the user asked. Also a role (brain, fast). "
                                                   "Empty: your model."},
        "permission_mode": {"type": "string", "enum": ["plan", "ask", "auto", "yolo"],
                            "description": "New subagent's permission mode, at most as permissive as yours (plan: "
                                           "read only, e.g. research). Empty: yours."},
        "thinking": {"type": "string", "enum": ["off", "low", "medium", "high", "xhigh", "max", "default"],
                     "description": "New subagent's thinking level. Empty: yours."},
        "cwd": {"type": "string", "description": "New subagent's working folder, inside yours (relative or absolute). "
                                                 "Empty: yours."},
        "worktree": {"type": "boolean", "description": "Run the new subagent in a new git worktree on its own branch; "
                                                       "the result says the branch to merge."},
    }, ["prompt"])
    risk = READ  # each of the sub-agent's own tool calls goes through its own permission check

    def parallel_for(self, ctx: ToolContext, args: dict[str, Any]) -> bool:
        return True  # each sub-agent has its own context; task calls in the same reply run at the same time

    def summary(self, args: dict[str, Any]) -> str:
        who = args.get("id") or args.get("name") or args.get("agent") or ""
        bg = " · arka planda" if args.get("background") else ""
        return (f"{who}: " if who else "") + str(args.get("prompt", ""))[:110].replace("\n", " ") + bg

    def run(self, ctx: ToolContext, prompt: str, max_steps: int | None = None, agent: str = "", name: str = "",
            background: bool = False, id: str = "", model: str = "", permission_mode: str = "", thinking: str = "",
            cwd: str = "", worktree: bool = False) -> ToolResult:  # noqa: A002 - the name the model sees
        from alice import guard, subagents

        parent = ctx.state.get("agent")
        if parent is None:
            raise ToolError("subagents can't be used in this context")
        opts = subagents.Options(model=str(model or "").strip(), permission_mode=str(permission_mode or "").strip(),
                                 thinking=str(thinking or "").strip(), cwd=str(cwd or "").strip(),
                                 worktree=bool(worktree))
        if id:
            if opts.model or opts.permission_mode or opts.thinking or opts.cwd or opts.worktree:
                raise ToolError("model, permission_mode, thinking, cwd and worktree are set when a subagent starts; a "
                                "continued one keeps its own")
            sub = subagents.resume(ctx, id, prompt, background=bool(background))
        else:
            sub = subagents.start(parent, ctx, prompt, kind=agent, label=name, background=bool(background),
                                  max_steps=max_steps, options=opts)
        setup = f" ({'; '.join(sub.setup)})" if getattr(sub, "setup", None) else ""
        if sub.background:
            return ToolResult(f"subagent {sub.id} ({sub.label}) is running in the background{setup}. Its result will come to this "
                              "chat as a message when it finishes; don't guess what it will find until then. The user "
                              "sees the progress in the Agents tab of the side panel.")
        subagents.wait(sub, ctx.cancelled)
        if sub.outside:
            guard.mark(ctx, sub.outside)
        head = (f"[subagent {sub.id} · {sub.label}, {sub.steps} steps{'' if sub.status == 'done' else ', ' + sub.status}]"
                + setup)
        return ToolResult(f"{head}\n{guard.result(sub.outside, sub.result)}\n\n(A follow-up question to the same subagent: task id={sub.id})",
                          is_error=sub.status == "failed")


class AgentDefs(Tool):
    name = "agent_defs"
    description = ("Manages custom subagent definitions (called with agent=<name> in the task tool; like "
                   ".claude/agents in Claude Code). For 'define a test-writer agent for me', 'change the reviewer "
                   "agent's instructions', 'which agents do I have'.\n"
                   "- save: name, description (when to use it, one sentence), prompt (the agent's system "
                   "instructions: its role, how it works, what it returns), tools (empty: all; for a read-only agent "
                   "e.g. read_file, grep, glob, list_dir, git), model (brain, fast or provider:model), max_steps, "
                   "where (user: in every project, project: only in this project).\n"
                   "- list | delete (name).")
    parameters = obj({
        "action": {"type": "string", "enum": ["list", "save", "delete"], "description": "What to do."},
        "name": {"type": "string", "description": "Agent name: lowercase letters, digits, - and _, e.g. "
                                                  "'test-writer'."},
        "description": {"type": "string", "description": "save: what it does and when to call it (one sentence)."},
        "prompt": {"type": "string", "description": "save: the agent's system instructions."},
        "tools": {"type": "array", "items": {"type": "string"}, "description": "save: allowed tools; empty: all."},
        "model": {"type": "string", "description": "save: brain, fast or provider:model; empty: the main agent's."},
        "max_steps": {"type": "integer", "description": "save: maximum steps (default 40)."},
        "where": {"type": "string", "enum": ["user", "project"], "description": "save: user (default) or project."},
    }, ["action"])
    risk = READ

    def risk_for(self, args: dict[str, Any]) -> str:
        return WRITE if args.get("action") in ("save", "delete") else READ

    def summary(self, args: dict[str, Any]) -> str:
        return f"{args.get('action')} {args.get('name') or ''}".strip()

    def run(self, ctx: ToolContext, action: str, name: str = "", description: str = "", prompt: str = "",
            tools: list[str] | None = None, model: str = "", max_steps: int = 40, where: str = "user") -> ToolResult:
        from alice import skills

        if isinstance(tools, str):  # "read_file, grep" as one text: one tool per name, not one per letter
            tools = [t for t in tools.replace(",", " ").split() if t]
        try:
            if action == "save":
                a = skills.save_agent(name, description, prompt, tools, model, max_steps, where, ctx.cwd)
                return ToolResult(f"saved: {a.path}. It can now be called with task agent={a.name}.")
            if action == "delete":
                return ToolResult(f"deleted: {skills.delete_agent(name, ctx.cwd)}")
        except ValueError as e:
            raise ToolError(str(e)) from e
        defs = skills.load_agents(ctx.cwd)
        return ToolResult("\n".join(
            f"{a.name}: {a.description} [tools: {', '.join(a.tools) or 'all'}; model: {a.model or 'main agent'}; "
            f"{a.max_steps} steps] ({a.path})" for a in defs.values()) or "no custom subagents defined")


class SubagentsTool(Tool):
    name = "subagents"
    description = (
        "Manages this conversation's subagents, the ones started with task. Do not poll it for a "
        "result: that arrives by itself.\n"
        "- list: each one with status, model and folder.\n"
        "- show id: a finished one in full (how it ended and why, files it wrote, last turns).\n"
        "- message id + prompt: continues a finished or stopped one with its context intact, in the "
        "background; a new task would start fresh.\n"
        "- stop id: ends a running one.\n"
        "- remove id: takes a finished, stopped or empty one off the list; its folder and files stay."
    )
    parameters = obj({
        "action": {"type": "string", "enum": ["list", "show", "stop", "remove", "message"],
                   "description": "list | show | stop | remove | message (see above)."},
        "id": {"type": "string", "description": "show/stop/remove/message: the subagent id, e.g. 'a2' (from list)."},
        "prompt": {"type": "string", "description": "message: the follow-up instruction."},
    }, ["action"])
    risk = READ

    def summary(self, args: dict[str, Any]) -> str:
        return f"{args.get('action')} {args.get('id') or ''}".strip()

    def run(self, ctx: ToolContext, action: str, id: str = "", prompt: str = "") -> ToolResult:  # noqa: A002
        from alice import guard, subagents

        subs = subagents.registry(ctx)
        sid = str(id or "").strip()
        if action in ("show", "stop", "remove", "message") and not sid:
            raise ToolError(f"{action} needs id (from action=list)")
        if action == "remove":
            sub = subagents.remove(ctx, sid)
            publish = ctx.state.get("publish")
            if callable(publish):
                publish({"type": "subagent", "id": sub.id, "removed": True})  # the Agents tab draws its list again
            return ToolResult(f"{sub.id} removed from the list"
                              + (f"; its folder {sub.workdir} is kept" if sub.workdir else ""))
        if action == "message":
            if not (prompt or "").strip():
                raise ToolError("message needs prompt")
            sub = subagents.resume(ctx, sid, prompt.strip(), background=True)
            return ToolResult(f"{sub.id} is continuing in the background with its own context; its result comes to "
                              "this chat as a message when it finishes.")
        if action in ("show", "stop"):
            sub = subs.get(sid)
            if sub is None:
                raise ToolError(f"no such subagent: {sid}. The ones in this chat: {', '.join(subs) or '(none)'}")
            if action == "show":
                if sub.outside:
                    guard.mark(ctx, sub.outside)
                return ToolResult(guard.result(sub.outside, subagents.details(sub)))
            return ToolResult(f"{sub.id} is stopping" if subagents.stop(sub) else f"{sub.id} is not running")
        if action != "list":
            raise ToolError(f"unknown action: {action}")
        rows = [f"{s.id} [{s.status}] {s.label} · {s.steps} steps"
                + f" · model {s.model or 'the chat model'} · folder {s.workdir or 'the chat folder'}"
                + (f" · last: {s.last}" if s.status == "running" and s.last else "")
                + (f"\n   result: {s.result[:200]}" if s.result else "") for s in subs.values()]
        source = next((s.outside for s in subs.values() if s.outside and s.result), "")
        if source:
            guard.mark(ctx, source)
        return ToolResult(guard.result(source, "\n".join(rows)) or "no subagents in this chat")


class Reflex(Tool):
    name = "reflex"
    description = (
        "Carries out one on-screen goal in a desktop window or browser tab with a fast loop (~1 s per step): reads "
        "the screen, then clicks, types, presses keys, drags or scrolls. Returns done, needs_help or "
        "needs_confirmation with the text that changed on screen.\n"
        "- First choice for on-screen work in desktop apps: 'click the song Impossible', 'open Settings > Privacy'. "
        "One goal per call, not single clicks; put rules/strategy in notes.\n"
        "- Keyboard work is one step: pass text='1234*5678=' (press_first=['escape']) instead of clicking keys; "
        "combos go in keys.\n"
        "- It doesn't open apps: use windows/app first, then pass title.\n"
        "- needs_help: change the goal or notes, or go on with ui_elements/ui_act; computer_task is the slow last "
        "resort.\n"
        "- done is the loop's judgment: check a saved/moved file with list_dir before saying so.\n"
        "- It stops at send/pay/delete/buy/confirm buttons unless allow_irreversible=true.\n"
        "- With a TypeSafe (Jev) key it also finds unlabelled things (icons, game pieces) from a screenshot."
    )
    parameters = obj({
        "goal": {"type": "string", "description": "Short, concrete goal using the names as they appear on screen, "
                                                  "e.g. 'click the song Impossible on screen'. Steps you are "
                                                  "sure of, on things you see now, go in one goal and run in one go: "
                                                  "'click the search box, type \"lofi\", press Enter'."},
        "target": {"type": "string", "enum": ["browser", "desktop"],
                   "description": "browser: the front tab of the browser the browser tool drives (the built-in "
                                  "one in the app) | desktop: a desktop window."},
        "url": {"type": "string", "description": "For browser: go to this address first. Empty: stay on the front "
                                                 "tab."},
        "title": {"type": "string", "description": "For desktop: part of the window title. Empty: the foreground "
                                                   "window."},
        "inputs": {"type": "object", "additionalProperties": {"type": "string"},
                   "description": "Fields to fill: part of the field name -> text to type, e.g. {\"search\": "
                                  "\"lofi\"}."},
        "notes": {"type": "string", "description": "Context for the decision engine: rules, strategy, what is what on "
                                                   "screen, things to avoid (short, preferably in English)."},
        "text": {"type": "string", "description": "Text to type into the window with the keyboard (without picking a "
                                                  "field), e.g. '1234*5678='."},
        "keys": {"type": "array", "items": {"type": "string", "description": "Key or combination, e.g. 'shift+w'."},
                 "description": "Keys/combinations to add to the options (pressed together)."},
        "press_first": {"type": "array", "items": {"type": "string", "description": "Key, e.g. 'escape'."},
                        "description": "Keys to press before typing text: to clear previous input ('escape' in a "
                                       "calculator, 'ctrl+a' in a field)."},
        "hold_seconds": {"type": "number", "description": "How many seconds to hold a key down. Default 1."},
        "allow_irreversible": {"type": "boolean", "description": "true only if the user explicitly asked: then "
                                                                 "irreversible buttons such as send, pay, delete, "
                                                                 "buy, confirm/accept may be pressed. Default false: "
                                                                 "reflex stops at such a button (needs_confirmation)."},
        "max_steps": {"type": "integer", "description": "Maximum steps. Default 20."},
        "dry_run": {"type": "boolean", "description": "true when the user wants to see the plan first: the steps are "
                                                      "planned and shown on the HUD and in a card with Run live / "
                                                      "Cancel, nothing is clicked or typed. Default false."},
    }, ["goal", "target"])
    risk = COMPUTER

    def run(self, ctx: ToolContext, goal: str = "", target: str = "desktop", url: str | None = None, title: str | None = None,
            inputs: dict[str, str] | None = None, notes: str = "", max_steps: int = 20, text: str = "",
            keys: list[str] | None = None, hold_seconds: float | None = None,
            press_first: list[str] | None = None, allow_irreversible: bool = False,
            dry_run: bool = False, at: Any = None, expect: str = "", picture: str = "screen") -> ToolResult:
        """`at`: where a live model, which sees the screen, points (alice/tools/pointed.py); `expect` and `picture` belong to it.
        Only such a model is told of them."""
        from alice.modes import dry_run as preview
        from alice.modes.policy import guard
        from alice.tools.computer import as_bool
        from alice.reflex.agent import for_context, multi_part_goal
        from alice.guard import tainted as guard_tainted
        from alice.reflex.instant import match_instant_command, resolvable
        from alice.reflex.places import web
        from alice.reflex.observers import BrowserObserver, DesktopObserver, foreground_title, look_elsewhere
        from alice.reflex.target import parse
        from alice.tools import pointed

        keys = [keys] if isinstance(keys, str) else keys
        press_first = [press_first] if isinstance(press_first, str) else press_first
        keys, press_first = (pointed.combined(k) if isinstance(k, list) else k for k in (keys, press_first))
        sees = isinstance((getattr(ctx, "state", None) or {}).get("close_looks"), list)  # a live model that is shown the screen
        if sees and not url:
            target = "desktop"  # the screen the user and the model look at
        if not (goal or at or text or keys or press_first):
            raise ToolError("goal is missing: what is to be clicked, typed or pressed")
        if target == "desktop":
            # Readiness (#1380): a missing OS permission or an excluded app fails here with its fix, not mid-task.
            from alice.safety.readiness import preflight

            blocked = preflight(getattr(ctx, "config", None), getattr(ctx, "router", None), title=title or "", goal=goal)
            if blocked:
                raise ToolError(blocked)
        # Instant-command fast path (#1357): "scroll down", "next tab", "open Notepad" need no decision engine. Only
        # for a bare desktop goal: fields to fill, keys, text or a URL mean the loop has work to choose.
        from alice.feature_flags import enabled

        # [computer_use] instant_commands = false (#1383): every goal goes through the decision loop, as before #1357.
        plan = (match_instant_command(goal) if target == "desktop" and not (inputs or text or keys or press_first or at)
                and enabled("instant_commands", getattr(ctx, "config", None)) else None)
        if plan is not None and plan.place and web(plan.place) and guard_tainted(ctx):
            plan = None  # an address or a search can carry off what was read: not without a look after a page or a message was read
        if plan is not None and resolvable(plan):
            state = getattr(ctx, "state", None)
            mode = (state.get("execution_mode") if isinstance(state, dict) else None) or "drive"
            if as_bool(dry_run, "dry_run"):
                mode = "dry_run"
            # A live model tells the user "kaydırdım" on this answer alone: with the pointer over a panel that doesn't
            # scroll, nothing had moved.
            look = pointed.watch_for_it() if sees and mode == "drive" and plan.kind in ("scroll", "key") and "volume" not in plan.arg else None
            res_i = _run_plain(ctx, plan, title or "", goal, str(mode), allow_irreversible)
            if isinstance(res_i, ToolResult):
                return res_i
            if look is not None and res_i.status in ("done", "acted") and look() is False:
                return ToolResult(res_i.report() + "\n" + pointed.NOTHING_MOVED)
            verdict = reflex_verdict({"done": "done", "acted": "acted"}.get(res_i.status, res_i.status))
            if res_i.status == "refused":
                verdict = "RESULT: REFUSED by the execution mode; nothing was done on screen."
            elif res_i.status == "preview":
                verdict = "RESULT: dry run; nothing was done on screen."
                plan_i = preview.start_plan(ctx, goal)
                preview.DryRunExecutor(plan_i).record("reflex", plan_i_kind(res_i.plan), target=res_i.plan.describe())
                return ToolResult(res_i.report() + "\n" + verdict, card=plan_i.card())
            return ToolResult(res_i.report() + ("\n" + verdict if verdict else ""), is_error=res_i.status == "error")
        # Anything past the fast path acts on the screen through the loop: never in Guide mode (#1366).
        if target == "desktop" and not inputs and not as_bool(dry_run, "dry_run") \
                and pointed.direct(goal, at, text, keys, press_first, sees):
            return pointed.run(ctx, goal, at, text, keys, press_first, hold_seconds, title or "", expect=str(expect or ""), place=str(picture or "screen"))
        guard(ctx, "reflex", "run")
        if ctx.decider is None or ctx.router is None:
            raise ToolError("the decision engine is not configured")
        if as_bool(dry_run, "dry_run") or preview.active(ctx):
            return self._preview(ctx, goal, target, url, title, inputs, notes, text, keys, press_first)
        spec = parse(goal) if not (inputs or text or keys or press_first) else None
        if target == "browser" and not url and spec is not None and hidden_browser(ctx):
            # "Click the video on the screen" about a page in the user's own browser: the browser tool drives ALICE's
            # own browser, which they don't see, so the click landed in another page altogether.
            target = "desktop"
        if target == "browser":
            observer = BrowserObserver(ctx, url)
        else:
            observer = _prepared(ctx, title) or DesktopObserver(ctx, title, goal, echoes=_last_user_text(ctx))
        loop = for_context(ctx, observer, allow_irreversible=allow_irreversible)
        loop.rules_only = sees
        if sees:  # it points itself, and has an eye of its own (alice/tools/pointed.py)
            loop.eye = None
        if target == "desktop" and not (title or "").strip():
            loop.elsewhere = lambda s, g: look_elsewhere(ctx, s, g, skip=foreground_title())
        if hold_seconds:
            observer.hold_seconds = max(0.05, min(float(hold_seconds), 10.0))
        extra = {k: v for k, v in (("text", text), ("keys", keys), ("press_first", press_first)) if v}
        # A task paused on this same goal (confirmation, sign-in, takeover) continues where it stopped (#1382).
        from alice.modes import state_machine as lifecycle

        cp = lifecycle.resumable(getattr(ctx, "state", None), goal) if not extra else None
        if cp is not None and len(cp.parts) >= 2:
            extra = {"plan": cp.parts, "start": cp.pending_step}
        res = loop.run(goal, max_steps=max_steps, inputs=inputs, notes=notes or "", **extra)
        if isinstance(getattr(ctx, "state", None), dict):
            timing = ctx.state["screen_timing"] = dict(getattr(loop, "timing", None) or {})  # read by the live voice sessions
            if (clock := request.of(ctx)) is not None and timing.get("read_ms") is not None:
                clock.took("read", timing["read_ms"] / 1000)
        status = getattr(res, "status", "")
        verdict = reflex_verdict(status)
        if sees and status in ("needs_help", "needs_choice"):
            verdict = pointed.POINT_AT_IT if status == "needs_help" else pointed.WHICH
        kept = _keep_checkpoint(ctx, goal, res, cp)
        if kept:
            verdict += "\n" + kept
        if status in ("max_steps", "needs_help") and multi_part_goal(goal) and not any(w in getattr(res, "reason", "") for w in ("planın", "of the plan")):
            # A long goal was tried as one piece and did not finish: the main model must not resend the same long goal.
            verdict += ("\nThis goal had several jobs in it. Don't send the same one again: look at the steps above, find where "
                        "it stopped and call the rest one by one with short single-job goals (one menu, one field, one "
                        "key per call).")
        return ToolResult(res.report() + ("\n" + verdict if verdict else ""), is_error=status == "error")

    @staticmethod
    def _preview(ctx: ToolContext, *args: Any) -> ToolResult:
        return _preview_reflex(ctx, *args)


def _run_plain(ctx: ToolContext, plan: Any, title: str, goal: str, mode: str, allowed: bool) -> Any:
    """One plain command (alice/reflex/instant.py) with what every step on the screen goes through: Background mode's
    refusal, "ask before each step", the confirmation before something that can't be undone, and Drive's watch over
    the user's own mouse and keyboard. An InstantResult, or the ToolResult to answer with when it was not allowed."""
    from contextlib import nullcontext

    from alice.modes import step_confirm
    from alice.modes.drive import driving
    from alice.modes.policy import guard
    from alice.reflex import instant
    from alice.safety.gate import CONFIRM, GateAction, GateVerdict, confirm, context_asker, stopped_text

    if plan.kind == "show":  # it draws, in Guide's own colours, and touches nothing
        return instant.run_instant(plan, goal=goal, mode=mode, actions={"show": lambda name, thing: instant._show(ctx, name, thing)})
    if mode not in ("drive", "background") or not plan.mutating:
        return instant.run_instant(plan, title=title, allow_irreversible=allowed, goal=goal, mode=mode)
    if mode == "background":
        from alice.modes.background import quiet

        times = instant.VOLUME_PRESSES[plan.amount] if plan.arg in ("volumeup", "volumedown") else 1
        if plan.kind == "key" and (sent := quiet.media_keys(ctx, "reflex", quiet.only_media(plan.arg) * times)) is not None:
            return sent
        if plan.kind not in ("media", "volume"):  # that goes to the player itself
            guard(ctx, "reflex", plan.kind)  # these keys go to the window the user works in
    front = instant.front_window() if not title and not plan.name and plan.kind in ("scroll", "key", "type", "window", "again") else None
    behind = front is not None and not front.foreground  # the bar is in front of the window that is meant
    declined = f"instant command ({plan.describe()}): declined: {{}} [0 model calls]"
    skipped = step_confirm.gate(ctx, "reflex", plan.label or plan.kind, target=title or getattr(front, "title", "") or "")
    if skipped:
        return ToolResult(declined.format(skipped))
    asked = step_confirm.active(ctx)
    ask = context_asker(ctx)
    if plan.irreversible and not allowed and ask is not None:
        verdict = GateVerdict(CONFIRM, "this can't be undone", 1, "quit",
                              action=GateAction(plan.label, label=title or getattr(front, "title", "") or ""))
        answer = confirm(verdict, ask)
        if not answer.confirmed:
            return ToolResult(declined.format(stopped_text(verdict, answer)))
        allowed = asked = True
    if front is not None and (behind or asked or plan.kind == "window"):
        title = front.title  # a press on the bar's button put the bar in front: back to the window that was meant
    began = time.monotonic()
    with driving(ctx) if plan.kind in ("scroll", "key", "type", "again") else nullcontext():
        res = instant.run_instant(plan, title=title or None, allow_irreversible=allowed, goal=goal, mode=mode,
                                  stopped=getattr(ctx, "cancelled", None))
    if getattr(res, "first_action_ms", None) is not None:
        request.acted(ctx, began + res.first_action_ms / 1000)
    if res.status in ("done", "acted") and isinstance(getattr(ctx, "state", None), dict):
        ctx.state["instant_at"] = time.monotonic()  # read at the end of a turn that was only this (agent._first_step)
    return res


PREPARED = "prepared_screen"  # ctx.state key: a DesktopObserver that has already read the window (prepare_screen)


def prepare_screen(ctx: ToolContext) -> None:
    """Read the window the user is in now, on the thread the tools run on, for a reflex call that is about to come: a
    live voice session or the Live bar knows what the user asked for before a model has written the call. Reads only, on
    this computer: no window is moved, nothing is sent. An app in [safety] never_capture_apps is not read."""
    from alice.reflex.observers import DesktopObserver, front_title

    old = ctx.state.pop(PREPARED, None)
    try:
        if _excluded(getattr(ctx, "config", None)):
            return
        if old is not None and old.title in (None, "", front_title()):
            observer = old  # its last read of this window makes the next one quick where nothing changed
        else:
            observer = DesktopObserver(ctx, None, "", echoes=())
        observer.prepare()
    except Exception:  # noqa: BLE001 - the call reads the screen itself
        return
    ctx.state[PREPARED] = observer


def _excluded(cfg: Any) -> bool:
    """Is the window the user is in one that ALICE may never look at, or may it be one?"""
    from alice.reflex.observers import _bar_in_front, user_windows
    from alice.safety import privacy

    policy = privacy.policy_from(cfg)
    if not policy.active:
        return False
    win = next(iter(user_windows()), None) if _bar_in_front() else privacy.foreground_window()
    return policy.listed if win is None else bool(privacy.excluded_app(win, policy))


def _prepared(ctx: ToolContext, title: str | None) -> Any:
    state = getattr(ctx, "state", None)
    observer = state.pop(PREPARED, None) if isinstance(state, dict) else None
    if observer is None or not observer.ready or (title or "").strip():
        return None
    clock = request.of(ctx)
    if clock is not None:
        clock.count("read_ahead")
    return observer


def hidden_browser(ctx: ToolContext) -> bool:
    """Does the browser tool drive ALICE's built-in browser (in the app's side panel), not the user's own?"""
    state = getattr(ctx, "state", None) or {}
    agent = getattr(getattr(ctx, "config", None), "agent", None) or {}
    return callable(state.get("builtin_browser")) and str(agent.get("browser", "builtin") or "builtin").lower() == "builtin"


def plan_i_kind(plan: Any) -> str:
    """An instant plan's kind as a preview verb (key -> press_key, the rest as they are)."""
    return {"key": "press_key"}.get(str(getattr(plan, "kind", "")), str(getattr(plan, "kind", "") or "step"))


def _preview_reflex(ctx: ToolContext, goal: str, target: str, url: str | None, title: str | None,
                    inputs: dict[str, str] | None, notes: str, text: str, keys: list[str] | None,
                    press_first: list[str] | None) -> ToolResult:
    """Dry run of the reflex loop (#1374): the same planning, each step recorded and shown, nothing sent."""
    from alice.modes import dry_run as preview
    from alice.modes.policy import STATE_KEY
    from alice.reflex.agent import for_context
    from alice.reflex.observers import BrowserObserver, DesktopObserver

    state = ctx.state
    before = state.get(STATE_KEY)
    state[STATE_KEY] = preview.DRY_RUN  # the observers read the screen without focusing or navigating
    try:
        plan = preview.start_plan(ctx, goal)
        if target == "browser":
            if url:
                preview.DryRunExecutor(plan).record("reflex", "goto", target=url,
                                                    note="not opened in the preview: the next steps are planned "
                                                         "on the current tab")
            observer: Any = BrowserObserver(ctx, None)
        else:
            observer = DesktopObserver(ctx, title, goal, echoes=_last_user_text(ctx))
        loop = for_context(ctx, observer)
        parts = loop._plan_parts(goal) if not (text or press_first) else []
        extra = {k: v for k, v in (("text", text), ("keys", keys), ("press_first", press_first)) if v}
        preview.preview_reflex(loop, preview.RecordingObserver(observer, plan), plan, goal, parts, inputs=inputs,
                               notes=notes or "", **extra)
    finally:
        if before is None:
            state.pop(STATE_KEY, None)
        else:
            state[STATE_KEY] = before
    return ToolResult(f"{plan.describe()}\nRESULT: DRY RUN (preview): {len(plan.steps)} planned step(s), nothing was "
                      "done on screen. The user sees the steps with Run live / Cancel; run the same goal without "
                      "dry_run only when they choose Run live.", card=plan.card())


def _keep_checkpoint(ctx: ToolContext, goal: str, res: Any, before: Any) -> str:
    """Where the reflex run left its task (#1382): a pause keeps a checkpoint (goal, plan, done steps, pending step,
    target window) so the next call with the same goal resumes at the pending step; any end clears it."""
    from alice.modes import state_machine as lifecycle

    state = getattr(ctx, "state", None)
    if not isinstance(state, dict):
        return ""
    status = str(getattr(res, "status", "") or "")
    where = lifecycle.reflex_state(status)
    if where not in lifecycle.PAUSED:
        lifecycle.clear_checkpoint(state)
        return ""
    plan = list(getattr(res, "plan", None) or [])
    at = int(getattr(res, "plan_at", -1))
    if len(plan) < 2 or not 0 <= at < len(plan):
        # One-piece goal: nothing done to skip, but the task still waits on the user, not finished.
        plan, at = [goal], 0
    cp = lifecycle.Checkpoint(goal=goal, mode=str(state.get("execution_mode") or "drive"), parts=plan,
                              completed_steps=plan[:at], pending_step=at, state=where.value,
                              target_epoch={"title": str(getattr(res, "title", "") or ""),
                                            "location": str(getattr(res, "location", "") or "")},
                              reason=str(getattr(res, "reason", "") or ""))
    lifecycle.save_checkpoint(state, cp)
    return cp.describe()


def reflex_verdict(status: str) -> str:
    """State the status plainly: models confused "Jev cevap verdi" (Jev replied) with "hedef yapıldı" (goal done)
    and told the user "çalışıyor, başardı" (it's working, it succeeded), even on a needs_help result."""
    return {"done": "RESULT: goal done.",
            "clicked": "RESULT: clicked where the goal seemed to be, but the result was not verified. Check with a screenshot "
                       "that the right thing opened; if so it's done, if not fix it yourself.",
            "likely_done": "RESULT: the last action changed the screen and the decision engine thinks the goal was most likely "
                           "done, but it isn't sure. Verify with a screenshot (or by looking at the file), then tell "
                           "the user.",
            "steps_done": "RESULT: the goal was split into steps and they were done in order; the goal as a whole was not "
                          "verified separately. Check the result yourself (was the file created, what does the window "
                          "show), then tell the user; don't say 'done' without verifying.",
            "needs_help": "RESULT: the goal was NOT done (the decision engine answered but found no way). Don't tell the user "
                          "it worked; do the rest yourself or say why.",
            "acted": "RESULT: an action was taken and the screen changed; whether what was asked happened must be verified separately.",
            "needs_confirmation": "RESULT: STOPPED at a button that may be irreversible (send/pay/delete/confirm). If the user "
                                  "didn't ask for this explicitly, ask them; if they did, call again with allow_irreversible=true.",
            "needs_choice": "RESULT: nothing was clicked: several things on the screen fit. Ask the user in one short "
                            "question which one they mean (use the names above, at most three), then call reflex again "
                            "with that name in the goal.",
            "needs_login": "RESULT: STOPPED, a sign-in/session screen appeared (the goal was NOT done). Don't sign in for the user "
                           "or type numbers/passwords. If the app's desktop version is installed try it (app open/flow "
                           "picks it when installed); otherwise tell the user they need to sign in.",
            "max_steps": "RESULT: the step limit ran out; the goal was NOT done.",
            "aborted": "RESULT: STOPPED by the user's kill switch (double Esc); the goal was NOT done. Don't retry the "
                       "same goal on your own; ask the user what to do next.",
            "refused": "RESULT: REFUSED by the execution mode (for example Guide mode only shows, it never acts); the "
                       "goal was NOT done and retrying will not help. Tell the user, or ask them to switch modes.",
            "interrupted": "RESULT: ENDED EARLY by the user, who stopped you or said something else. The steps above were done: "
                           "don't repeat them. Read what the user said and do that.",
            "error": "RESULT: error; the goal was NOT done."}.get(status, "")


def _last_user_text(ctx: ToolContext) -> tuple[str, ...]:
    """The user's last message: it is visible in the chat window; reflex must not mistake it for a target on screen."""
    for m in reversed(getattr((getattr(ctx, "state", None) or {}).get("agent"), "messages", None) or []):
        if m.get("role") != "user" or m.get("_nudge"):
            continue
        # Memory recalls are added to the content (project names included). When those were also counted as an
        # "echo" (yankı), projects dropped off the sidebar list. The user's own text is in _display.
        text = m.get("_display") or m.get("content")
        if isinstance(text, list):
            text = " ".join(p.get("text", "") for p in text if isinstance(p, dict))
        return (text,) if isinstance(text, str) and text else ()
    return ()


class AskUser(Tool):
    name = "ask_user"
    description = (
        "Asks the user a question with clickable options. Use it only when you are blocked on a "
        "decision that is genuinely theirs: one you cannot resolve from the request, the files or "
        "sensible defaults. Otherwise pick the obvious option, say so and proceed.\n"
        "- The user may see only the question: make it stand on its own and name what it is about.\n"
        "- The option you recommend comes first. The user can always type another answer.\n"
        "- Not for 'Is my plan ready?' (exit_plan_mode) or what to do after the work is done "
        "(next_step).\n"
        "- wait=false: the question stands while you go on with everything that doesn't depend on it;"
        " the answer arrives as a message."
    )
    parameters = obj({
        "question": {"type": "string", "description": "One clear question that names what is being decided, e.g. 'Which folder should the report go in?'."},
        "options": {"type": "array", "items": {"type": "string", "description": "Option: short label, optionally ' — "
                                                                                "' and a description."}, "description": "2-5 options."},
        "multi": {"type": "boolean", "description": "Can several be chosen? Default false."},
        "wait": {"type": "boolean", "description": "Default true. false: don't stop for the answer, there is other work to do meanwhile."},
    }, ["question", "options"])
    risk = READ

    def run(self, ctx: ToolContext, question: str, options: list[str], multi: bool = False,
            wait: bool = True) -> ToolResult:
        ui = getattr(ctx.state.get("agent"), "ui", None)
        # Must be defined on the class: sub-agent/voice __getattr__ silently returns a function for any name.
        ask = getattr(ui, "ask_choice", None) if callable(getattr(type(ui), "ask_choice", None)) else None
        # One text instead of a list: one option per line, never one option per letter.
        options = options.splitlines() if isinstance(options, str) else options
        opts = [str(o).strip() for o in options or [] if str(o).strip()][:6]
        if len(opts) < 2:
            raise ToolError("at least two options are needed")
        if not callable(ask):
            return ToolResult("Choice questions can't be shown in this interface (voice conversation or unattended run). "
                              "Ask the question and the options briefly in your answer, then stop and wait for the user's answer.")
        agent = ctx.state.get("agent")
        later = getattr(ui, "ask_later", None) if callable(getattr(type(ui), "ask_later", None)) else None
        if not wait and callable(later) and not getattr(agent, "is_child", False):
            agent.open_questions.append(later(question, opts, bool(multi)))
            return ToolResult("The question is on the user's screen. Go on with what doesn't depend on it; don't guess the "
                              "answer. It arrives as a message; when nothing else is left, end your answer and it is waited for.")
        from alice.modes import drive

        with drive.question(step=False) as q:  # reaching for the answer is not taking the mouse back (#1581)
            answer = (ask(question, opts, bool(multi)) or "").strip()
            q.allowed = bool(answer)
        if not answer:
            return ToolResult("The user didn't answer or closed the question. Don't assume; ask briefly or stop.")
        from alice.agent import ANSWER_HEAD

        if isinstance(fresh := getattr(agent, "fresh_answers", None), list):
            fresh.append(answer)  # a call beside this one may be a send that the answer holds back
        return ToolResult(f"{ANSWER_HEAD}{answer}")


class SkillTool(Tool):
    name = "skill"
    description = (
        "Invokes a skill: a packaged set of instructions the user set up for a particular kind of "
        "task, sometimes with helper files.\n"
        "- When the task at hand is one that a skill in the 'Skills' list covers, call this FIRST; "
        "its instructions load for you to follow in place of your default approach.\n"
        "- Only names from the list are valid, do not guess names. If it is already loaded this turn,"
        " follow it instead of calling again."
    )
    parameters = obj({"name": {"type": "string", "description": "Skill name (as written in the list)."}}, ["name"])
    risk = READ
    parallel_safe = True

    def run(self, ctx: ToolContext, name: str) -> ToolResult:
        from alice.skills import load_skills

        skills = load_skills(ctx.cwd)
        sk = skills.get(name.strip().lower())
        if sk is None:
            raise ToolError(f"there is no skill called '{name}'. Available: {', '.join(skills) or '(none)'}")
        files = sk.files()
        listing = ("\nFiles in the folder (paths are relative to this folder):\n" + "\n".join(f"- {f}" for f in files)) if files else ""
        return ToolResult(f"# Skill: {sk.name}\nFolder: {sk.path.parent}\n\n{sk.body()}{listing}")


class Projects(Tool):
    name = "projects"
    description = ("Projects on the user's computer (git repositories, Unity, Python, Node, .NET...): list them, find "
                   "them by name/topic, or get a project's details (path, languages, recent commits, folder contents, "
                   "README). For phrases like 'my Unity project', 'my game', 'the ALICE repo', find out here which "
                   "folder it is.")
    parameters = obj({
        "action": {"type": "string", "enum": ["list", "find", "info", "rescan"],
                   "description": "list: most recently worked on | find: those matching query | info: details of the "
                                  "project in query | rescan: scan the disk again (if a new project was added)."},
        "query": {"type": "string", "description": "Project name or topic for find/info, e.g. 'fps', 'alice', "
                                                   "'unity'."},
    }, ["action"])
    risk = READ

    def run(self, ctx: ToolContext, action: str, query: str = "") -> ToolResult:
        from alice import projects as pj

        if action == "rescan":
            found = pj.refresh(ctx.config)
            return ToolResult(f"{len(found)} proje bulundu:\n" + "\n".join(f"- {p.line()}" for p in found[:15]))
        found = pj.get(ctx.config, background=False)
        if not found:
            return ToolResult("no projects found. Add the project folder to config.toml [projects] paths and rescan.")
        if action == "list":
            return ToolResult("\n".join(f"- {p.line()}" for p in found[:25]))
        if not query:
            raise ToolError(f"{action} needs query")
        hits = pj.find(query, found)
        if not hits:
            return ToolResult(f"no project matches '{query}'. Most recently worked on:\n"
                              + "\n".join(f"- {p.line()}" for p in found[:8]))
        if action == "info":
            return ToolResult(pj.info(hits[0]) + ("\nOther candidates: " + ", ".join(p.name for p in hits[1:5])
                                                 if len(hits) > 1 else ""))
        return ToolResult("\n".join(f"- {p.line()}" for p in hits[:10]))


class Feedback(Tool):
    name = "feedback"
    description = ("Call this if the user says they didn't like one of your recent answers ('that answer was bad', "
                   "'you talked nonsense', 'don't say it like that', 'you misunderstood'): the request and answer are "
                   "saved to the test set and tried in later updates. Tell the user briefly that you took it on board "
                   "(no apology formula); if they want you to stop doing something, also add it to memory as a "
                   "preference.")
    parameters = obj({
        "say": {"type": "string", "description": "The user's request before the disliked answer, in their own words."},
        "reply": {"type": "string", "description": "The answer you gave that was disliked."},
        "note": {"type": "string", "description": "What the user said / what was wrong."},
    }, ["note"])
    risk = READ

    def run(self, ctx: ToolContext, note: str, say: str = "", reply: str = "") -> ToolResult:
        from alice.evals import record_feedback

        new = record_feedback(say, reply, note, source="sohbet")
        return ToolResult("saved" + (", added to the test set" if new else ""))


# Files shown with send_file: the "Aç / Klasörde göster" (Open / Show in folder) buttons in the UI can only open these.
SENT_FILES: set[str] = set()
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")


class SendFile(Tool):
    """Equivalent of SendUserFile in Claude Code."""

    name = "send_file"
    parallel_safe = True
    description = (
        "Sends files to the user as cards in the chat (name, size, Open, Show in folder); images are "
        "previewed.\n"
        "- Use it for any file they would want to see: a report, a chart, a document, a screenshot, a"
        " built program. Saying where it is saved is not enough.\n"
        "- Send a deliverable when it is produced, not batched at the end: a complete draft is worth "
        "sending mid-task.\n"
        "- Do NOT send working files: scratch files, debug output, fragments, every save of something"
        " you are still editing. Send a file again only when it changed meaningfully.\n"
        "- The file must already be on disk; this tool doesn't create it."
    )
    parameters = obj({
        "paths": {"type": "array", "items": {"type": "string"}, "description": "Paths of the files to show, absolute "
                                                                               "or relative to the working folder. At "
                                                                               "most 10."},
        "caption": {"type": "string", "description": "One-line note above the card, e.g. 'The error is on line 42'. "
                                                     "Leave empty if the file speaks for itself."},
    }, ["paths"])
    risk = READ

    def summary(self, args: dict[str, Any]) -> str:
        return ", ".join(str(p) for p in (args.get("paths") or [])[:3])

    def run(self, ctx: ToolContext, paths: list[str], caption: str = "") -> ToolResult:
        files, images, missing = [], [], []
        paths = [paths] if isinstance(paths, str) else paths  # one path as text, not a list: not one per letter
        for raw in list(dict.fromkeys(str(p) for p in paths or []))[:10]:
            p = ctx.resolve(str(raw))
            if not p.is_file():
                missing.append(str(p))
                continue
            SENT_FILES.add(str(p))
            files.append({"path": str(p), "name": p.name, "size": p.stat().st_size})
            if p.suffix.lower() in IMAGE_EXT and len(images) < 4:
                try:
                    from alice.tools.imaging import file_to_png_b64

                    images.append(file_to_png_b64(p, int(ctx.config.agent.get("screenshot_max_width", 1366))))
                except Exception:  # noqa: BLE001 - the card is shown even without a preview
                    pass
        if not files:
            raise ToolError("no files to show: " + ", ".join(missing))
        try:
            from alice import work

            work.record_created(files, str(ctx.state.get("session_id") or ""))  # Create lists what ALICE made
        except OSError:
            pass  # the card is shown even if the list can't be written
        text = (f"{caption}\n" if caption else "") + "Shown to the user: " + ", ".join(f["name"] for f in files)
        if missing:
            text += "\nNot found: " + ", ".join(missing)
        return ToolResult(text, images=images, files=files)


class SuggestTask(Tool):
    """A suggested task: a proposal the user accepts or dismisses in Focus."""

    name = "suggest_task"
    parallel_safe = True
    description = ("Puts a proposal in the user's Focus > Suggested: something useful they did not ask for (a "
                   "follow-up you noticed, something from a report or mail, unfinished work). Nothing runs until they "
                   "accept it. Not for what they asked (do it), small things (say them) or repeats.")
    parameters = obj({
        "title": {"type": "string", "description": "Short title the user sees, e.g. 'Update the F16 document'."},
        "prompt": {"type": "string", "description": "The complete task for when it is accepted: what, where, what "
                                                   "should be true when done."},
        "why": {"type": "string", "description": "One sentence: why this is worth doing now."},
        "source_id": {"type": "string", "description": "What it comes from, always the same: a mail's id, a PR url, a "
                                                       "file path. Keeps it from being suggested twice."},
    }, ["title", "prompt"])
    risk = READ

    def summary(self, args: dict[str, Any]) -> str:
        return str(args.get("title") or "")

    def run(self, ctx: ToolContext, title: str, prompt: str, why: str = "", source_id: str = "") -> ToolResult:
        from alice import work

        if work.was_dismissed(title, source_id):
            return ToolResult("Not suggested: the user set this aside lately. Bring it up again only if they do.")

        try:
            row = work.add_suggestion(title, prompt, why, str(ctx.state.get("session_id") or ""), source_id)
        except ValueError as e:
            raise ToolError(str(e)) from None
        publish = ctx.state.get("publish")
        if callable(publish):
            publish({"type": "work"})
        return ToolResult(f"Suggested (the user sees it in Focus > Suggested): {row['title']}",
                          card={"kind": "suggestion", "id": row["id"], "title": row["title"], "why": row.get("why", "")})


class NextStep(Tool):
    """Claude Code's end-of-turn box: short summary, optional question with buttons. Does not block the turn."""

    name = "next_step"
    parallel_safe = True
    description = ("Called when the job is DONE, right before your last answer: puts a short recap box under the "
                   "chat; optionally adds one question about the next step and 1-3 buttons. It does NOT wait; the "
                   "turn ends; if the user presses a button, that text arrives as their new message. If you need an "
                   "answer to continue, use ask_user, not this.\n"
                   "- Use it at the end of multi-step jobs; not needed for short questions and chat.\n"
                   "- recap: where things stand now, what was not done/verified (2-3 short sentences).\n"
                   "- question: the one decision left to the user; the option you recommend is the first button.")
    parameters = obj({
        "recap": {"type": "string", "description": "2-3 short sentences: what changed, where things stand, what is "
                                                   "missing/unverified."},
        "question": {"type": "string", "description": "The one decision left to the user (at most 100 characters). "
                                                      "Empty if none."},
        "options": {"type": "array", "items": {"type": "string", "description": "Button text (1-4 words)."},
                    "description": "Answers to question; the recommended one first. At most 3."},
    }, ["recap"])
    risk = READ

    def run(self, ctx: ToolContext, recap: str, question: str = "", options: list[str] | None = None) -> ToolResult:
        recap = " ".join(str(recap).split())[:400]
        question = " ".join(str(question or "").split())[:140]
        options = options.splitlines() if isinstance(options, str) else options  # one text: a button per line
        opts = [" ".join(str(o).split())[:40] for o in (options or []) if str(o).strip()][:3] if question else []
        return ToolResult("The summary box was shown. Don't repeat the summary in your last answer; don't ask the question again.",
                          card={"kind": "next_step", "recap": recap, "question": question, "options": opts})


class ExitPlanMode(Tool):
    """Equivalent of ExitPlanMode in Claude Code: presents the plan prepared in plan mode for approval."""

    name = "exit_plan_mode"
    description = (
        "Presents your finished plan to the user for approval. Approved: plan mode ends and you may "
        "write files and run commands. Rejected: improve the plan with the user's note.\n"
        "- Only in plan mode, for a task that requires changing code or files. Not for research, "
        "reading or answering questions.\n"
        "- The plan must be complete and unambiguous: what changes, in which files, in what order, "
        "how it will be verified. Settle open questions with ask_user first.\n"
        "- Do NOT ask 'Is this plan okay?' with ask_user: this tool does exactly that."
    )
    parameters = obj({
        "plan": {"type": "string", "description": "The implementation plan (Markdown): steps, files that will change, "
                                                  "verification."},
    }, ["plan"])
    risk = READ

    def summary(self, args: dict[str, Any]) -> str:
        return str(args.get("plan", "")).strip().splitlines()[0][:80] if args.get("plan") else ""

    def run(self, ctx: ToolContext, plan: str) -> ToolResult:
        agent = ctx.state.get("agent")
        perms = getattr(agent, "permissions", None)
        if perms is None or getattr(perms, "mode", "") != "plan":
            raise ToolError("you are not in plan mode; continue the work directly")
        ui = getattr(agent, "ui", None)
        ask = getattr(ui, "ask_choice", None) if callable(getattr(type(ui), "ask_choice", None)) else None
        if not callable(ask):
            return ToolResult("An approval card can't be shown in this interface. Write the plan in your answer and wait for the "
                              "user's approval; don't change files before it comes.")
        approve, change = _("Approve and apply"), _("Change")
        # Whole, however long: the model takes all of it as approved.
        answer = (ask(_("Approve the plan?\n\n") + plan.strip(), [approve, change], False) or "").strip()
        if answer == approve:
            back = getattr(perms, "before_plan", None) or str(ctx.config.agent.get("permission_mode", "auto"))
            perms.mode = back if back != "plan" else "auto"
            return ToolResult(f"The user approved the plan; plan mode is off ({perms.mode}). Carry out the plan.")
        if not answer:
            return ToolResult("The user didn't answer. Stay in plan mode; don't change files.")
        return ToolResult(f"The user didn't approve the plan: {answer}. Stay in plan mode, fix the plan according to their note and "
                          "present it again.")


TOOLS = [TodoWrite(), Memory(), Task(), SubagentsTool(), AgentDefs(), Reflex(), Projects(), SkillTool(), AskUser(),
         Feedback(), SendFile(), SuggestTask(), NextStep(), ExitPlanMode()]
