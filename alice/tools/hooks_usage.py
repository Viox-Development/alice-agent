"""hooks tool (add/remove/test hooks from chat) and usage tool (where tokens went in this session)."""

from __future__ import annotations

from typing import Any

from alice.i18n import english
from alice.tools.base import DANGER, EXEC, READ, Tool, ToolContext, ToolError, ToolResult, obj


class HooksTool(Tool):
    name = "hooks"
    description = (
        "Manages the user's hooks: shell commands that run by themselves at certain moments (like Claude Code hooks). "
        "For requests like 'run ruff after every file edit', 'run the tests when done', 'message me when a job ends'.\n"
        "Events: PostToolUse (after a tool; exit code 2 = stderr fed back to you), PreToolUse (before a tool; 2 = "
        "block), Stop (when the answer ends; 2 = continue), UserPromptSubmit (on every message; stdout is added to "
        "the message), SessionStart (on the first message; stdout is added to the context). Only told, never waited for: TaskEnd, SubagentStop, "
        "Watch, PermissionRequest, SessionEnd. matcher: tool name regex "
        "(e.g. 'edit_file|write_file|multi_edit'). The command can use $ALICE_TOOL_PATH (the tool's path argument), "
        "$ALICE_TOOL, $ALICE_CWD; the event JSON comes on stdin.\n"
        "action: list | add | remove (index) | test (index: run it once with a sample event). A hook is permanent and "
        "runs in every conversation: tell the user what it will do before adding it.")
    parameters = obj({
        "action": {"type": "string", "enum": ["list", "add", "remove", "test"], "description": "The operation to "
                                                                                               "perform."},
        "event": {"type": "string", "enum": ["PostToolUse", "PreToolUse", "Stop", "UserPromptSubmit",
                                              "SessionStart", "TaskEnd", "SubagentStop", "Watch", "PermissionRequest",
                                              "SessionEnd"],
                  "description": "add: the moment the hook runs."},
        "command": {"type": "string", "description": "Shell command to run. If a PostToolUse command writes "
                                                     "{\"updatedToolOutput\": \"...\"} to stdout, the tool output is "
                                                     "replaced with it (e.g. to hide secrets)."},
        "matcher": {"type": "string", "description": "PreToolUse/PostToolUse: tool name regex; empty = every tool."},
        "timeout": {"type": "number", "description": "add: seconds before the hook is stopped and counted as broken "
                                                     "(see on_failure). Default 30."},
        "on_failure": {"type": "string", "enum": ["ignore", "block"],
                       "description": "add: what happens if the hook itself breaks (times out/doesn't run). For "
                                      "checking PreToolUse hooks use 'block' (if it breaks, the tool doesn't go "
                                      "through)."},
        "background": {"type": "boolean", "description": "add: for PostToolUse and SessionStart, don't wait for the hook; "
                                                         "what it prints is not used then. For hooks that only log or notify."},
        "index": {"type": "integer", "description": "remove/test: the number from list."},
    }, ["action"])
    risk = READ

    def risk_for(self, args: dict[str, Any]) -> str:
        # An added hook runs commands automatically in every chat, a removed one may have been what stopped ALICE: both ask.
        return {"add": DANGER, "remove": DANGER, "test": EXEC}.get(str(args.get("action")), READ)

    def summary(self, args: dict[str, Any]) -> str:
        a = args.get("action", "list")
        if a == "add":
            return f"hook ekle: {args.get('event')} {args.get('matcher') or '*'} → {str(args.get('command'))[:60]}"
        return f"hook {a}" + (f" #{args['index']}" if "index" in args else "")

    def run(self, ctx: ToolContext, action: str = "list", event: str = "", command: str = "", matcher: str = "",
            timeout: float = 30.0, index: int = -1, on_failure: str = "ignore", background: bool = False) -> ToolResult:
        from alice import hooks as hk

        try:
            if action == "add":
                h = hk.add_hook(event, command, matcher, timeout, on_failure, background=background is True)
                return ToolResult(f"added ({hk.hooks_path()}): {h.event} [{h.matcher or 'every tool'}] {h.label}. "
                                  "Applies right away, open chats included.")
            if action == "remove":
                h = hk.remove_hook(int(index))
                return ToolResult(f"removed: {h.event} {h.label}")
            if action == "test":
                rows = hk.file_hooks()
                if not 0 <= int(index) < len(rows):
                    raise ToolError(f"no such hook: {index}")
                h = rows[int(index)]
                r = hk.Hooks([h], ctx.cwd, ctx.config)._run_one(h, *hk.sample(h.event))
                return ToolResult(f"exit code {r.code}" + (" (blocks / gives feedback)" if r.blocked else "")
                                  + (f"\nstdout: {r.stdout}" if r.stdout else "") + (f"\nstderr: {r.stderr}" if r.stderr
                                                                                     else ""))
        except ValueError as e:
            raise ToolError(getattr(e, "english", str(e))) from e
        return ToolResult(describe_hooks(ctx))


def _last_run(h: Any) -> str:
    """ · last run 2 Jan 14:03, 0.4 s, exit 1, failed 3 times in a row: <error>"""
    import time

    r = h.last()
    if not r:
        return " · never ran"
    when = lambda ts: time.strftime("%Y-%m-%d %H:%M", time.localtime(float(ts or 0)))  # noqa: E731
    out = f" · last run {when(r.get('at'))}, {r.get('secs')} s, exit {r.get('code')}"
    if r.get("fails"):
        return out + f", failed {r['fails']} times in a row: {r.get('error')}"
    return out + (f" (last error {when(r.get('error_at'))}: {r['error']})" if r.get("error") else "")


def describe_hooks(ctx: ToolContext) -> str:
    from alice import hooks as hk

    source, in_config = hk.read_file(), hk.config_hooks(ctx.config)
    later = lambda h: "" if h.waited else ", in the background"  # noqa: E731
    out = [f"{i}. {h.event} [{h.matcher or 'every tool'}] {h.label} (timeout {h.timeout:g} s{later(h)}){_last_run(h)}"
           for i, h in enumerate(source.hooks)]
    out += [f"-. {h.event} [{h.matcher or 'every tool'}] {h.label} (in config.toml; it can't be removed from here{later(h)})"
            + _last_run(h)
            for h in in_config.hooks]
    wrong = [text for s in (source, in_config) if (text := english(s.text))]
    return "\n".join([*wrong, *(out or ["no hooks"])])


def _k(n: float) -> str:
    return f"{n / 1000:.1f}k" if n >= 1000 else str(int(n))


class Usage(Tool):
    name = "usage"
    description = ("Breaks down where tokens went in this session: calls, input (including from the cache), output "
                   "and time per model; output added to the context per tool; how the context is split right now "
                   "(system prompt, tool definitions, messages). Use it for 'where did my tokens go', 'why did it "
                   "spend so much', 'show the usage'.")
    parameters = obj({}, [])
    risk = READ

    def run(self, ctx: ToolContext) -> ToolResult:
        agent = ctx.state.get("agent")
        if agent is None or not hasattr(agent, "usage_breakdown"):
            raise ToolError("no session statistics in this context")
        u = agent.usage_breakdown()
        total_in = u["input"] or 1
        lines = [f"{u['turns']} turns, {u['steps']} model calls · model {u['llm_s']} s, tools {u['tool_s']} s",
                 f"Input {_k(u['input'])} (from cache {_k(u['cached'])}, {100 * u['cached'] // total_in}%), "
                 f"output {_k(u['output'])}", "", "Models:"]
        lines += [f"  {m['model']}: {m['calls']} calls, input {_k(m['input'])} (cache {_k(m['cached'])}), "
                  f"output {_k(m['output'])}, {m['seconds']} s" for m in u["models"]] or ["  (no calls yet)"]
        lines += ["", "Tool outputs (~tokens added to the context):"]
        lines += [f"  {t['tool']}: {t['calls']} times, ~{_k(t['tokens'])}" + (f", {t['errors']} errors" if t["errors"]
                                                                              else "") for t in u["tools"][:12]] \
            or ["  (no tools used)"]
        c = u["ctx"]
        lines += ["", f"Context is now ~{_k(c['total'])}: system prompt {_k(c['system'])}, tool definitions "
                      f"{_k(c['tools'])}, messages {_k(c['messages'])}"]
        return ToolResult("\n".join(lines), card={"kind": "usage", **u})


TOOLS: list[Tool] = [HooksTool(), Usage()]
