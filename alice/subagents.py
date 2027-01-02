"""Subagents: agents started by the `task` tool that work with their own clean context (like the Agent tool in
Claude Code).

Before, a subagent locked the chat and ran one at a time, wrote to the main chat's screen, and was forgotten when done:
- Parallel: multiple `task` calls in the same response run at the same time.
- Background: starts with background=true and the chat goes on; when it finishes, its result arrives in the chat as an
  "[Subagent ...]" message.
- Resume: send a new message to a finished subagent by its id; its conversation (what it read and found) is kept.
- Visibility: each subagent's status, step and last tool show live in the side panel's "Agents" tab; from there
  it can be stopped or sent a follow-up message.

Each subagent has its own tool context (a shallow copy of the main chat's state dictionary): pressing Stop in the main
chat must not stop a background subagent's tools, and a subagent's Stop must not affect the main chat. Permission
questions go to the parent first (alice/child_permissions.py): in yolo they pass, in auto the main chat's model decides,
otherwise (or when no model answers) they go to the main chat's interface with the subagent's name (one at a time).
"""

from __future__ import annotations

import itertools
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from alice import worktree_care
from alice.i18n import _
from alice.permissions import Permissions
from alice.tools.base import ToolContext

KEEP = 30  # subagents remembered per chat
LIVE_EVERY = 0.4  # seconds: live status is published at this interval at most
_perm_lock = threading.Lock()  # keeps parallel subagents' permission questions from overlapping
_state_lock = threading.Lock()  # registry and status changes (parallel task calls, two follow-ups to the same agent)


@dataclass
class Sub:
    id: str
    label: str
    prompt: str
    kind: str = ""  # name of the custom agent definition; empty: general
    background: bool = False
    max_steps: int = 40
    status: str = "running"  # running | done | failed | stopped
    result: str = ""
    steps: int = 0
    last: str = ""
    turns: int = 1
    started: float = field(default_factory=time.time)
    ended: float = 0.0
    child: Any = None
    thread: threading.Thread | None = None
    history: list[dict[str, str]] = field(default_factory=list)  # [{"q": request, "a": result}]
    history_messages: list[dict[str, Any]] = field(default_factory=list)  # from disk: conversation (excluding system)
    setup: list[str] = field(default_factory=list)  # what start() chose for it (model, mode, folder), for the result
    options: dict[str, Any] = field(default_factory=dict)  # the picked options, to rebuild it the same way
    workdir: str = ""  # its own working folder (cwd or worktree); empty: the parent's
    telling: bool = False  # in the background: its result is not in the chat yet
    by_user: bool = False  # stopped from the Agents tab: the chat that waits for it is told
    outside: str = ""  # where it read outside content, if it did: its result is data then (alice/guard.py)
    model: str = ""  # the first model of its chain when it started (subagents list/show, #1389); empty: not known
    asked: threading.Event = field(default_factory=threading.Event)  # stop() was called during this turn

    def snapshot(self) -> dict[str, Any]:
        now = self.ended or time.time()
        return {"id": self.id, "label": self.label, "kind": self.kind, "background": self.background,
                "status": self.status, "steps": self.steps, "last": self.last, "turns": self.turns,
                "model": self.model, "workdir": self.workdir,
                "prompt": self.prompt[:600], "result": self.result[:4000], "secs": int(now - self.started),
                "history": [{"q": h["q"][:300], "a": h["a"][:600]} for h in self.history[-5:]]}


class SubUI:
    """The subagent's interface: model and tool events are not written to the main screen, only the status is updated.
    Permission questions go to the parent agent (its mode or its model decides), else to the main chat's interface
    under the subagent's name."""

    def __init__(self, sub: Sub, parent_ui: Any, publish: Callable[[dict[str, Any]], Any] | None,
                 parent: Any = None):
        self.sub, self.parent_ui, self.publish, self.parent = sub, parent_ui, publish, parent
        self.parent_note = ""  # the parent's reason for its last answer (alice/child_permissions.py)
        self._last = 0.0

    def __getattr__(self, name: str):
        return lambda *a, **k: None

    def changed(self, force: bool = False) -> None:
        now = time.monotonic()
        if self.publish is None or (not force and now - self._last < LIVE_EVERY):
            return
        self._last = now
        try:
            self.publish({"type": "subagent", **self.sub.snapshot()})
        except Exception:  # noqa: BLE001 - let the work continue even without an interface
            pass

    def tool_start(self, call_id: str, name: str, summary: str) -> None:
        self.sub.steps += 1
        self.sub.last = f"{name} {summary}".strip()[:160]
        self.changed()

    def info(self, msg: str, level: str = "") -> None:
        if any(w in msg for w in ("adım limiti", "hiçbir model", "step limit", "No model for the")):
            self.sub.last = msg.splitlines()[0][:160]
            self.changed()

    def ask_permission(self, name: str, summary: str, risk: str) -> str:
        from alice import child_permissions

        own = getattr(getattr(self.sub.child, "permissions", None), "mode", "")
        return child_permissions.answer(self.parent, self, f"subagent {self.sub.id} · {self.sub.label}",
                                        self.sub.prompt, name, summary, risk, lambda: self._ask_user(name, summary, risk),
                                        child_mode=own if isinstance(own, str) else "")

    def _ask_user(self, name: str, summary: str, risk: str) -> str:
        ask = getattr(self.parent_ui, "ask_permission", None)
        if ask is None:
            return "n"
        text = f"[alt ajan {self.sub.id} · {self.sub.label}] {summary}"
        child = self.sub.child
        with _perm_lock:
            try:  # the subagent's own Stop closes its question, not the main chat's (refused in a stopped turn)
                ans = ask(name, text, risk, cancelled=child.cancel.is_set if child is not None else None)
            except TypeError:  # interface without cancelled (terminal, tests)
                ans = ask(name, text, risk)
        return "y" if ans == "a" else ans  # "always" stays with the main session


def registry(ctx: ToolContext) -> dict[str, Sub]:
    return ctx.state.setdefault("subagents", {})


def _next_id(ctx: ToolContext) -> str:
    counter = ctx.state.setdefault("subagent_ids", itertools.count(1))
    return f"a{next(counter)}"


def child_context(parent_ctx: ToolContext) -> ToolContext:
    """The subagent's tool context: same folder and config, a shallow copy of the state (browser, processes and publish
    hooks are shared), but `agent` becomes the subagent itself so that Stop does not mix the two up."""
    state = dict(parent_ctx.state)
    # The screen/browser lock belongs to the main chat. If a separate context counted as a separate owner, the subagent
    # would wait on the main chat and deadlock, or never release a lock it took (a subagent never releases it).
    state["lock_owner"] = parent_ctx.state.get("lock_owner") or parent_ctx
    # Own records: foreground commands (killed on Stop, 'Durdur') and browser busy state are kept separate.
    for k in ("subagents", "subagent_ids", "fg_procs", "fg_jobs", "browser_busy"):
        state.pop(k, None)
    above = parent_ctx.state.get("mode_of")
    state["mode_of"] = above if above is not None else parent_ctx.state  # alice/modes/policy.py: it follows the chat's mode
    state["tool_groups"] = set(state.get("tool_groups") or ())  # what it opens isn't added to the chat's own list
    return ToolContext(cwd=parent_ctx.cwd, config=parent_ctx.config, router=parent_ctx.router,
                       decider=parent_ctx.decider, state=state, emit=lambda s: None)


# What needs the user in front of it, or is about the chat itself: in a helper it could only fail, or say "shown to the user" while
# nobody saw anything.
NOT_FOR_HELPERS = frozenset({"ask_user", "next_step", "send_file", "suggest_task", "session", "this_task", "enter_plan_mode",
                             "exit_plan_mode", "react", "phone_call"})


def build_child(parent: Any, kind: str, ui: Any, ctx: ToolContext) -> tuple[Any, int]:
    """(subagent, default step limit). kind: name of the custom agent definition; empty: a copy of the main agent."""
    from alice.agent import Agent
    from alice.prompts import for_helper

    if kind:
        from alice.skills import load_agents, spawn

        adef = load_agents(parent.ctx.cwd).get(kind.strip().lower())
        if adef is None:
            from alice.tools.base import ToolError

            names = ", ".join(load_agents(parent.ctx.cwd)) or "(yok)"
            raise ToolError(f"no subagent named '{kind}'. Defined ones: {names}")
        child = spawn(parent, adef, ctx=ctx, ui=ui)
        steps = adef.max_steps
    else:
        child = Agent(parent.config, parent.router, list(parent.tools.values()), ctx, parent.permissions, ui,
                      getattr(parent, "decider", None), system_prompt=for_helper(parent.messages[0]["content"]), is_child=True)
        steps = 40
    child.tools = {n: t for n, t in child.tools.items() if n not in NOT_FOR_HELPERS}
    ctx.state["agent"] = child
    return child, steps


def _make_ui(sub: Sub, parent: Any, ctx: ToolContext) -> SubUI:
    """Live events go to the chat that started the subagent, even if the main chat later switches to another chat."""
    parent_ui = getattr(parent, "ui", None)
    bus, sid = getattr(parent_ui, "bus", None), str(ctx.state.get("session_id") or "")
    if bus is not None and sid:
        def publish(ev: dict[str, Any]) -> None:
            bus.publish({**ev, "sid": sid})
    else:
        publish = getattr(parent_ui, "publish", None)
    return SubUI(sub, parent_ui, publish, parent=parent)


def start(parent: Any, ctx: ToolContext, prompt: str, kind: str = "", label: str = "", background: bool = False,
          max_steps: int | None = None, options: "Options | None" = None) -> Sub:
    opts = options or Options()
    opts.check()
    with _state_lock:
        sub_id = _next_id(ctx)
    sub = Sub(id=sub_id, label=(label or kind or prompt.split("\n")[0])[:48].strip() or "alt ajan",
              prompt=prompt, kind=kind, background=background)
    cctx = child_context(ctx)
    sub.child, steps = build_child(parent, kind, _make_ui(sub, parent, ctx), cctx)  # an unknown kind opens no worktree
    where = place(parent, ctx, sub_id, opts)
    if where is not None:
        cctx.cwd = where  # the child's own context: the parent's folder stays as it is
    sub.setup = configure(parent, sub.child, sub_id, prompt, opts) + sub.setup
    sub.options = {k: v for k, v in vars(opts).items() if k in ("model", "permission_mode", "thinking") and v}
    if where is not None:
        sub.workdir = str(where)
        sub.setup.insert(0, f"works in {where}" + (f" (git worktree, branch {opts.branch})" if opts.branch else ""))
        prompt = (f"(Your working folder is {where}"
                  + (f", a git worktree on branch {opts.branch}: commit your changes there before you finish"
                     if opts.branch else "")
                  + "; it replaces the working directory named in your instructions.)\n\n" + prompt)
    sub.max_steps = int(max_steps or steps)
    sub.model = model_of(sub.child)
    with _state_lock:
        subs = registry(ctx)
        subs[sub.id] = sub
        for old in [k for k, s in list(subs.items()) if s.status != "running"][:-KEEP]:
            subs.pop(old, None)
    _go(ctx, sub, prompt)
    return sub


MODE_ORDER = {"plan": 0, "ask": 1, "auto": 2, "yolo": 3}


def capped(mode: str, ceiling: str) -> str:
    """`mode`, but never more permissive than `ceiling` (a child of an auto parent can't run in yolo)."""
    if ceiling not in MODE_ORDER:
        return mode
    return mode if MODE_ORDER.get(mode, 3) <= MODE_ORDER[ceiling] else ceiling


class ChildPermissions(Permissions):
    """A child's own permission mode, capped by its parent's mode as it is now: when the user lowers the parent's mode
    the child follows. Rules and session-long "always" answers stay the parent's."""

    def __init__(self, parent: Permissions, mode: str):
        super().__init__(mode, parent.rules)
        self.parent = parent
        self.always_allow = parent.always_allow
        self.in_doubt = parent.in_doubt

    @property
    def mode(self) -> str:
        return capped(self._mode, self.parent.mode)

    @mode.setter
    def mode(self, value: str) -> None:
        Permissions.mode.fset(self, value)  # type: ignore[attr-defined]


@dataclass
class Options:
    """What the parent picks for a new subagent (#1005, #1006). Empty fields keep the parent's choice."""

    model: str = ""  # "", small | medium | large (parent's family), auto (the main order), a role or provider:model
    permission_mode: str = ""  # plan | ask | auto | yolo, capped by the parent's mode
    thinking: str = ""  # off ... max, default
    cwd: str = ""  # a folder inside the parent's working folder
    worktree: bool = False  # a new git worktree on its own branch
    branch: str = ""  # set by place(): the worktree's branch

    def check(self) -> None:
        from alice.providers import thinking
        from alice.tools.base import ToolError

        if self.permission_mode and self.permission_mode not in MODE_ORDER:
            raise ToolError(f"permission_mode must be one of {', '.join(MODE_ORDER)}")
        if self.thinking and self.thinking not in thinking.LEVELS:
            raise ToolError(f"thinking must be one of {', '.join(thinking.LEVELS)}")


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def place(parent: Any, ctx: ToolContext, sub_id: str, opts: Options) -> Path | None:
    """The child's working folder, or None for the parent's. `cwd` must stay inside the parent's working folder unless
    the parent runs in yolo: the permission checks count everything under the working folder as the project, so a
    child started in the home folder would get to write anywhere in it. `worktree` opens a new git worktree (outside
    the repository, under ~/.alice/worktrees) on its own branch, at the same subfolder."""
    from alice.tools.base import ToolError

    if not opts.cwd and not opts.worktree:
        return None
    root = Path(ctx.cwd).resolve()
    where = ctx.resolve(opts.cwd) if opts.cwd else root
    if not where.is_dir():
        raise ToolError(f"cwd is not a folder: {where}")
    mode = getattr(getattr(parent, "permissions", None), "mode", "")
    if not _inside(where, root) and mode != "yolo":
        raise ToolError(f"cwd must be inside the working folder ({root}); the user can widen this only by running "
                        "ALICE in yolo")
    if not opts.worktree:
        return where
    from alice.config import alice_home
    from alice.team import _git

    try:
        r = _git(where, "rev-parse", "--show-toplevel", timeout=20)
    except (OSError, subprocess.SubprocessError) as e:
        raise ToolError(f"worktree needs git: {e}") from e
    if r.returncode != 0:
        raise ToolError(f"worktree needs the folder to be in a git repository ({where})")
    top = Path(r.stdout.strip()).resolve()
    stamp = time.strftime("%m%d-%H%M%S")
    opts.branch = f"alice/sub-{sub_id}-{stamp}"
    tree = alice_home() / "worktrees" / f"{top.name}-{sub_id}-{stamp}"
    tree.parent.mkdir(parents=True, exist_ok=True)
    r = _git(top, "worktree", "add", "-b", opts.branch, str(tree), "HEAD")
    if r.returncode != 0:
        raise ToolError(f"could not open the worktree: {(r.stderr or r.stdout).strip()[:300]}")
    worktree_care.record(tree, "subagent")
    return tree / where.relative_to(top)


def _first(parent: Any) -> str:
    """The first model of the parent's order: the one it uses when nothing served it yet in this chat."""
    try:
        return (list(parent.router.chain(parent.role)) or [""])[0]
    except KeyError:
        return ""


def pick_chain(parent: Any, router: Any, want: str, own: list[str]) -> list[str]:
    """The model order for a child (subagent or task, #1006, #1059): small | medium | large from the family of the model
    that served the parent last, sized to the job; auto (the main order); a role or
    provider:model. `own` is the fallback when the family has no model of that size."""
    from alice.providers import picker
    from alice.tools.base import ToolError

    current = (getattr(parent.router, "last_ref", {}) or {}).get(parent.role) or _first(parent)
    if want.lower() in picker.SIZES and current:
        chain = picker.family_chain(router, current, want.lower(), fallback=own)
    elif want.lower() == "auto":
        chain = list(router.chain("brain"))
    else:
        try:
            chain = list(router.chain(want))
        except KeyError:
            raise ToolError(f"no model '{want}': use small, medium or large (the parent's family), auto, a role "
                            "name (brain, fast...) or provider:model") from None
    if not chain:
        raise ToolError(f"no model available for '{want}'")
    return chain


def configure(parent: Any, child: Any, sub_id: str, prompt: str, opts: Options) -> list[str]:
    """Give the child the picked permission mode, model and thinking level; returns lines for the task result."""

    notes: list[str] = []
    if opts.permission_mode:
        ceiling = parent.permissions.mode
        mode = capped(opts.permission_mode, ceiling)
        child.permissions = ChildPermissions(parent.permissions, opts.permission_mode)
        notes.append(f"permission mode {mode}" + (f" (asked for {opts.permission_mode}, capped at the parent's "
                                                  f"{ceiling})" if mode != opts.permission_mode else ""))
    if not opts.model and not opts.thinking:
        return notes
    router, role = child.router, f"sub:{sub_id}"
    try:
        own = list(router.chain(child.role))
    except KeyError:
        own = []
    if opts.model:
        want = opts.model.strip()
        chain = pick_chain(parent, router, want, own)
        notes.append(f"model {chain[0]}" + (f" ({want})" if want != chain[0] else ""))
    else:
        chain = own
    import copy

    # Shallow copy (as custom agents do): clients, health and quota stay shared; the role mapping and thinking level
    # are this child's alone, so they don't leak into the chat's model menu.
    router = copy.copy(router)
    router.role_overrides = {**router.role_overrides, role: chain}
    if opts.thinking:
        router.thinking_overrides = {**router.thinking_overrides, role: opts.thinking}
        notes.append(f"thinking {opts.thinking}")
    child.router, child.role = router, role
    return notes


def resume(ctx: ToolContext, sub_id: str, text: str, background: bool = False) -> Sub:
    from alice import guard
    from alice.tools.base import ToolError

    with _state_lock:  # check and "running" mark together: two follow-ups must not run one agent twice
        sub = registry(ctx).get(sub_id.strip())
        if sub is None:
            raise ToolError((f"no such subagent: {sub_id}. The ones in this chat: "
                            f"{', '.join(registry(ctx)) or '(none)'}"))
        if sub.status == "running":
            raise ToolError(f"{sub.id} is still running; wait for it to finish or stop it")
        prev_status, sub.status = sub.status, "running"
        sub.asked.clear()  # a stop of the turn before is not one of this turn
    if sub.child is None:  # app was reopened: the subagent is re-created with its conversation from the record
        parent = ctx.state.get("agent")
        try:
            if parent is None:
                raise ToolError("the subagent can't be continued in this context")
            cctx = child_context(ctx)
            if sub.workdir and Path(sub.workdir).is_dir():
                cctx.cwd = Path(sub.workdir)
            if sub.outside:
                guard.mark(cctx, sub.outside)
            sub.child, _unused = build_child(parent, sub.kind, _make_ui(sub, parent, ctx), cctx)
            if sub.options:  # the same model, mode and thinking level it started with
                configure(parent, sub.child, sub.id, sub.prompt, Options(**sub.options))
        except Exception:
            sub.status = prev_status
            raise
        sub.child.messages = sub.child.messages[:1] + sub.history_messages
        sub.history_messages = []
    if source := guard.tainted(ctx):
        guard.mark(getattr(sub.child, "ctx", None), source)  # the follow-up was written after reading it
    sub.turns += 1
    sub.result, sub.ended, sub.background = "", 0.0, background
    sub.started = time.time()
    _go(ctx, sub, text)
    return sub


def _go(ctx: ToolContext, sub: Sub, text: str) -> None:
    from alice import guard, hooks

    ui: SubUI = sub.child.ui
    ui.changed(force=True)
    sid = str(ctx.state.get("session_id") or "")
    to_sid = ctx.state.get("deliver_to")  # (chat, text): to the chat that started it, even if the main chat moved on
    deliver = (lambda t: to_sid(sid, t)) if callable(to_sid) and sid else ctx.state.get("deliver")
    idle = ctx.state.get("procs_idle")  # a task that waited for it (or a chat kept open for it) hears it is over
    parent = ctx.state.get("agent")
    sub.telling = sub.background
    # run_turn clears the stop flag as it begins: a stop before the thread got that far was lost, and the job ran on
    sub.child.stop_check = sub.asked.is_set

    def run() -> None:
        try:
            out = sub.child.run_turn(text, max_steps=sub.max_steps)
            sub.result = out or "(the subagent returned an empty answer)"
            sub.status = "stopped" if sub.child.cancel.is_set() else "done"
        except Exception as e:  # noqa: BLE001 - the subagent's error must not bring down the chat
            sub.result, sub.status = f"the subagent failed: {e}", "failed"
        sub.outside = guard.tainted(getattr(sub.child, "ctx", None)) or sub.outside
        sub.ended = time.time()
        sub.history.append({"q": text, "a": sub.result})
        ui.changed(force=True)
        hooks.tell(ctx, "SubagentStop", lambda: {"id": sub.id, "name": sub.label, "status": sub.status,
                                                 "secs": int(sub.ended - sub.started), "result": hooks.part(sub.result, 6000)})
        # It may have taken the screen lock in the main chat's name: release it if the main chat is not running now
        # (if it is running, it releases the lock itself when its turn ends).
        state = getattr(getattr(sub.child, "ctx", None), "state", None) or {}
        lock, owner = state.get("desktop_lock"), state.get("lock_owner")
        if lock is not None and owner is not None and not getattr(parent, "busy", False):
            lock.release(owner)
        if not sub.background:
            return
        report = ""
        try:
            if sub.status == "stopped" and sub.by_user and callable(deliver):
                report = (f"[Subagent {sub.id} · {sub.label} was stopped by the user]\nIt won't finish. Don't start it again unless they ask; "
                        "go on without it, or say what is left.")
            elif sub.status != "stopped" and callable(deliver):
                report = ((f"[Subagent {sub.id} · {sub.label} {'finished' if sub.status == 'done' else 'failed'}]\n"
                        f"{guard.result(sub.outside, sub.result[:6000])}"
                        + (f"\n[cut: the report has {len(sub.result)} characters. Ask it for the rest]" if len(sub.result) > 6000 else "")
                        + f"\n\n(To continue it: task id={sub.id} prompt=...)"))
            if report:
                try:
                    failed = deliver(report)  # why not, when it couldn't be (app.deliver); empty: delivered
                except Exception as e:  # noqa: BLE001 - said below, like a refusal
                    failed = str(e)
                if failed:
                    _undelivered(ctx, sid, sub, report, failed)
        finally:
            sub.telling = False
            if callable(idle):
                idle()

    sub.thread = threading.Thread(target=run, daemon=True, name=f"alice-sub-{sub.id}")
    sub.thread.start()


def _undelivered(ctx: ToolContext, sid: str, sub: Sub, report: str, why: str) -> None:
    """A report that didn't get into its chat is said on screen, and goes with that chat's next message."""
    ctx.emit(_("The report of subagent {label} could not be delivered: {why}", label=sub.label, why=why), "warn")
    if str(ctx.state.get("session_id") or "") == sid:  # not into another chat this one has moved on to
        ctx.state.setdefault("bg_notes", []).append(report)


def wait(sub: Sub, cancelled: Callable[[], bool]) -> None:
    """Wait for a subagent running in the foreground; if Stop is pressed in the main chat, stop the subagent too."""
    while sub.thread is not None and sub.thread.is_alive():
        if cancelled():
            stop(sub)
        sub.thread.join(0.25)


def stop(sub: Sub, by_user: bool = False) -> bool:
    if sub.status != "running" or sub.child is None:
        return False
    sub.by_user = by_user
    sub.asked.set()
    sub.child.stop()
    return True


def model_of(child: Any) -> str:
    """The model a child agent answers with first: the head of its role's chain (its own pick, or the chat's)."""
    try:
        chain = child.router.chain(child.role)
    except Exception:  # noqa: BLE001 - no router (tests, a terminal without models) or an unknown role
        return ""
    return str(chain[0]) if chain else ""


def remove(ctx: ToolContext, sub_id: str) -> Sub:
    """Drop a finished, failed or stopped subagent from this chat's list (#1389). Bookkeeping only: its worktree and
    files stay. A running one must be stopped first, so nothing keeps working that no list shows."""
    from alice.tools.base import ToolError

    with _state_lock:
        subs = registry(ctx)
        sub = subs.get(sub_id.strip())
        if sub is None:
            raise ToolError(f"no such subagent: {sub_id}. The ones in this chat: {', '.join(subs) or '(none)'}")
        if sub.status == "running":
            raise ToolError(f"{sub.id} is still running; stop it first (action=stop)")
        return subs.pop(sub.id)


WRITE_TOOLS = ("write_file", "edit_file", "multi_edit", "apply_patch", "file_ops", "notebook_edit")


def touched_files(messages: list[dict[str, Any]], limit: int = 20) -> list[str]:
    """Files a subagent's write tools named, in the order it first touched them (from its tool calls; a shell command
    that wrote a file is not counted)."""
    import json

    out: list[str] = []
    for m in messages:
        for c in m.get("tool_calls") or []:
            fn = c.get("function") if isinstance(c, dict) else None
            if not isinstance(fn, dict) or fn.get("name") not in WRITE_TOOLS:
                continue
            args = fn.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    continue
            if not isinstance(args, dict):
                continue
            for key in ("path", "src", "dst", "dest"):
                v = args.get(key)
                if isinstance(v, str) and v and v not in out:
                    out.append(v)
            for f in args.get("files") or []:
                v = f.get("path") if isinstance(f, dict) else None
                if isinstance(v, str) and v and v not in out:
                    out.append(v)
    return out[:limit]


def details(sub: Sub) -> str:
    """One subagent in full for subagents action=show (#1389): what it was asked, how it ended and why, its model and
    folder, the files it wrote and its last turns, so a failed run can be read without starting a new one."""
    msgs = list(sub.child.messages[1:]) if sub.child is not None else list(sub.history_messages)
    ended = {"done": "finished", "failed": "failed", "stopped": "stopped", "running": "still running"}.get(
        sub.status, sub.status)
    if sub.status == "done" and sub.result.strip() in ("", "(the subagent returned an empty answer)"):
        ended = "finished with an empty answer (the model returned nothing)"
    lines = [f"{sub.id} · {sub.label} [{sub.status}]",
             f"ended: {ended}" + (f" · last step: {sub.last}" if sub.last else ""),
             f"model: {sub.model or 'not recorded (the chat model at the time)'}",
             f"folder: {sub.workdir or 'the chat working folder'}",
             f"steps: {sub.steps} in {sub.turns} turn(s)" + (f" · {', '.join(sub.setup)}" if sub.setup else ""),
             f"task: {sub.prompt[:600]}"]
    files = touched_files(msgs)
    lines.append("files it wrote: " + (", ".join(files) if files else "none recorded"))
    for h in sub.history[-3:]:
        lines.append(f"- asked: {h['q'][:200]}\n  answer: {h['a'][:600]}")
    if sub.status == "running":
        lines.append("It is still running: stop it (action=stop) or wait for its message.")
    else:
        lines.append(f"To continue it with its context: action=message id={sub.id} prompt=...; "
                     f"to drop it from the list: action=remove id={sub.id}.")
    return "\n".join(lines)


MAX_SAVED_MESSAGES = 200


def export(ctx: ToolContext) -> list[dict[str, Any]]:
    """Subagents to write to the session file: status, result and conversation (so they can resume after reopening)."""
    from alice.providers.router import SAVED_IMAGE, strip_images

    out = []
    for s in list(registry(ctx).values()):
        msgs = list(s.child.messages[1:]) if s.child is not None else s.history_messages
        out.append({**s.snapshot(), "prompt": s.prompt, "result": s.result, "max_steps": s.max_steps,
                    "options": s.options, "workdir": s.workdir, "model": s.model, "outside": s.outside,
                    "started": s.started, "ended": s.ended, "history": s.history[-10:],
                    "messages": strip_images(msgs[-MAX_SAVED_MESSAGES:], SAVED_IMAGE)})
    return out


def restore(ctx: ToolContext, rows: list[dict[str, Any]]) -> None:
    """Re-create the saved subagents. Those that were closed while running count as "stopped" (durduruldu); all of them
    can be resumed (their conversation is loaded into the subagent re-created by the follow-up message)."""
    subs = registry(ctx)
    top = 0
    for d in rows:
        if not isinstance(d, dict) or not d.get("id"):
            continue
        try:  # one damaged row must not stop the rest (or the chat's workflows and checkpoints) from loading
            sub = Sub(id=str(d["id"]), label=str(d.get("label") or "alt ajan"), prompt=str(d.get("prompt") or ""),
                      kind=str(d.get("kind") or ""), background=bool(d.get("background")),
                      max_steps=int(d.get("max_steps") or 40),
                      status=d.get("status") if d.get("status") in ("done", "failed", "stopped") else "stopped",
                      result=str(d.get("result") or ""), steps=int(d.get("steps") or 0),
                      last=str(d.get("last") or ""), turns=int(d.get("turns") or 1),
                      started=float(d.get("started") or 0), ended=float(d.get("ended") or d.get("started") or 0),
                      # snapshot() reads h["q"] and h["a"] on every panel refresh
                      history=[{"q": str(h.get("q", "")), "a": str(h.get("a", ""))}
                               for h in d.get("history") or [] if isinstance(h, dict)])
            sub.history_messages = [m for m in d.get("messages") or [] if isinstance(m, dict)]
            opts = d.get("options") if isinstance(d.get("options"), dict) else {}
            sub.options = {k: str(v) for k, v in opts.items() if k in ("model", "permission_mode", "thinking") and v}
            sub.workdir = str(d.get("workdir") or "")
            sub.model = str(d.get("model") or "")
            sub.outside = str(d.get("outside") or "")
        except (TypeError, ValueError):
            continue
        subs[sub.id] = sub
        try:
            top = max(top, int(sub.id.lstrip("a")))
        except ValueError:
            pass  # an id in another format doesn't affect numbering
    if top:
        ctx.state["subagent_ids"] = itertools.count(top + 1)


def snapshots(ctx: ToolContext) -> list[dict[str, Any]]:
    return [s.snapshot() for s in reversed(list(registry(ctx).values()))]
