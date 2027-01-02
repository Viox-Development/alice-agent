"""ALICE command line.

  alice                      interactive session (REPL)
  alice "task"               start REPL with this message
  alice -p "task"            run once, print result, exit (--output-format json|stream-json: for scripts)
  alice init [--force]       create config.toml, .env, and personality.md under ~/.alice
  alice eval [--add|--from-log N]   test set from real conversations: fixed or broken
  alice setup google         Google Calendar + Gmail setup wizard (step-by-step, opens pages on its own)
  alice doctor [--json]      test keys, models, and optional dependencies (--json: for bug reports, no keys)
  alice doctor --computer-use  screen control readiness: OS permissions and where to turn them on
  alice config get|set|list  read and change settings in config.toml (secrets are shown as ***)
  alice completion bash|zsh|fish|powershell   shell completion script for the alice command
  alice models [--refresh] [--write]  benchmark/rank free models live; --write sets roles to auto
  alice reflex "goal"        run Jev/System One reflex loop standalone
  alice app                  open desktop application
  alice update [--check]     update to the latest release on GitHub ([update] channel = "main": the latest commit on main)
  alice connect [name]       service connections (Spotify, Steam, Discord, YouTube, custom APIs)
  alice feeds                feeds that watch connected services and notify when something new happens
  alice log [n]              what ALICE sent on your behalf (message, DM, email) and rejections
  alice shortcut             place ALICE shortcut on Desktop and Start menu (Windows)
  alice core run|install|uninstall|status|mode|stats   background core (monitoring, modes, tasks)
  alice rules [add "phrase"] alert rules ("tell me if GPU overheats for a long time")
  alice tasks [add "phrase"] scheduled tasks ("back up my projects every Sunday night")
  alice voice [audition|use|library|say|test|status|models|install-local|on|off]   voice assistant and voice selection
  alice quick [--open]       quick bar shortcuts (Ctrl+Alt+A / S / C)
  alice dcs install|uninstall|status|kneeboard   DCS connection
  alice watch [status|import <db>]     smartwatch data and sync frequency
  alice phone [--new-token]  phone bridge (ALICE from phone, live pulse)
  alice notes | brief | report         notes, morning brief, weekly computer report
  alice plugins [new <name>] list plugins / create new plugin template
  alice server run|list|add  headless server: one cloud core per account (no PC needed)
  alice hud [--demo]         on-screen HUD: arrows, cards and frames over games, the desktop and the browser
  alice vision region|show|record|test   War Thunder missile warnings read from the RWR on screen
  alice memory restore DIR   put notes from a copy back into ALICE's memory (--apply; without it, only says what)
  alice night                run the night loop now: what ALICE found in its own logs, and dream mode
  alice timeline [status|search|wipe]  the encrypted timeline of text seen on screen
  alice relay [deploy|status|off]      relay server for reaching the computer from outside the home

For details on each command: alice <command> --help
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import time
from pathlib import Path

from rich.console import Console
from rich.markdown import Markdown
from rich.markup import escape
from rich.table import Table

from alice import __version__
from alice.agent import Agent
from alice.config import Config, alice_home, init_home, load_config, refresh_home
from alice.i18n import _, language
from alice.notes import level_of
from alice.decider import Decider
from alice import kasa, termui, traces
from alice.permissions import MODES, Permissions
from alice.providers.router import Router, is_ready, parse_ref, reason_text
from alice.tools import ToolContext, all_tools, attach_mcp, cleanup
from alice.tools.base import ToolResult

console = Console(highlight=False)

HELP = """[bold]Commands[/]
  /help                       this help
  /plan                       plan mode: only reads/researches, writes a plan without changing anything
  /mode [plan|ask|auto|yolo]  show/change the permission mode (Shift+Tab cycles it too)
  /model                      show the role chains and their status
  /model <role> <ref>         pin the role to one model, e.g. /model brain groq:openai/gpt-oss-120b
  /model <role> reset         go back to the chain in config
  /rewind                     rewind to an earlier message (files ALICE changed included)
  /init                       create an ALICE.md instruction file for this project
  /usage                      today's requests/token usage
  /think [role] <level>       thinking level: off | low | medium | high | xhigh | max | default, or mode+effort
                              (on+high, auto+low), e.g. /think brain off; /think ultracode turns ultracode on/off
  /kurul <topic>              ask the review council about the topic (critic, advocate, checker, experts)
  /tools, /mcp                tools / tools from MCP servers
  /memory                     show the lasting memory
  /compact                    summarize the context now
  /clear                      reset the conversation
  /sessions, /resume [id]     saved sessions / restore a session
  /cwd [path]                 show/change the working folder
  /update [apply]             check / pull the latest version from GitHub
  /copy [N]                   copy ALICE's last reply (N: the Nth from the end)
  /export [file]              save this chat as Markdown in the working folder
  /rename [name]              name this chat (no name: one made from the conversation)
  /status, /context           this chat's model, mode, folder / how full the context is
  /diff                       the files ALICE changed in this chat
  /recap                      a short summary of where this chat is
  /review, /security-review   look over the changes for mistakes / for security holes
  /verify                     check that the last change really works
  /deep-research <topic>      research on the web with several helpers
  /writing-style              learn or change how ALICE writes for you
  /simplify [scope]           clean up the changed code (it edits the files; /review only reports)
  /doctor, /config            check the setup / where the settings file is
  /free                       give back the memory ALICE isn't using, before a game or a local model
  /exit                       quit
Other names: /cost and /stats (/usage), /undo (/rewind), /effort (/think), /cd (/cwd), /quit (/exit).
Custom commands: ~/.alice/commands/*.md or .alice/commands/*.md in the project ($ARGUMENTS placeholder).
If you write [bold]@path/to/file[/] in a message, the file's content is added to the message.
While it works, [bold]Ctrl+C[/] stops the current job. Moving the mouse to the top-left corner of the screen cuts mouse/keyboard control."""


COMPACT_TOOLS = {"read_file", "list_dir", "glob", "grep", "web_search", "web_fetch", "system_info", "process_list",
                 "process_output"}


class _Tail:
    """Show the last part that fits the screen while long responses stream (avoid line duplication when Live overflows)."""

    def __init__(self, text: str):
        self.text = text

    def __rich_console__(self, cons, options):
        from rich.segment import Segment

        lines = cons.render_lines(Markdown(self.text), options, pad=False)
        height = max(6, cons.size.height - 4)
        for line in lines[-height:]:
            yield from line
            yield Segment.line()


class RichUI:
    def __init__(self, verbose: bool = False, model_label=lambda: ""):
        self.verbose = verbose
        self.model_label = model_label
        self.agent = None  # the chat this is the screen of, for its PermissionRequest hooks
        self._live = None
        self._spin = None
        self._buf = ""

    # ---------------------------------------------------------------- helpers
    def _spin_start(self, label: str) -> None:
        self._spin_stop()
        self._spin = console.status(f"[dim]{label}[/]", spinner="alice", spinner_style=termui.VIOLET)
        self._spin.start()

    def _spin_stop(self) -> None:
        if self._spin is not None:
            self._spin.stop()
            self._spin = None

    def _live_stop(self) -> None:
        if self._live is not None:
            self._live.stop()
            self._live = None

    # ----------------------------------------------------------------- stream
    def stream_start(self) -> None:
        self._buf = ""
        self._think = ""
        m = self.model_label()
        self._spin_start(_("thinking{model}...", model=" · " + m if m else ""))

    def stream_delta(self, text: str) -> None:
        from rich.live import Live

        self._spin_stop()
        self._buf += text
        if self._live is None:
            self._live = Live(_Tail(self._buf), console=console, refresh_per_second=12, transient=True)
            self._live.start()
        else:
            self._live.update(_Tail(self._buf))

    def thinking_delta(self, text: str) -> None:
        self._think = (getattr(self, "_think", "") + text)[-300:]
        if self._spin is not None and not self._buf:
            last = " ".join(self._think.split())[-70:]
            self._spin.update("[dim]" + _("thinking… {text}", text=escape(last)) + "[/]")

    def stream_reset(self) -> None:
        self._live_stop()
        self._buf = ""
        console.print("[dim]  ↪ " + _("the model dropped mid-stream; a fallback model is starting over") + "[/]")
        self._spin_start(_("retrying..."))

    def stream_end(self, text: str, source: str) -> None:
        self._spin_stop()
        self._live_stop()
        if text:
            console.print(Markdown(text))
            if self.verbose and source:
                console.print(f"[dim]  ({source})[/]")

    # ------------------------------------------------------------------ tools
    def tool_start(self, call_id: str, name: str, summary: str) -> None:
        self._spin_stop()
        if name in COMPACT_TOOLS:
            # Read-only tools (which can also run in parallel) are printed as a single line when done.
            self._pending_summary = getattr(self, "_pending_summary", {})
            self._pending_summary[call_id] = summary
        else:
            console.print(f"[cyan]●[/] [bold]{name}[/] [dim]{escape(summary)}[/]")
        self._spin_start(_("{name} running...", name=name))

    def tool_end(self, call_id: str, name: str, result: ToolResult) -> None:
        self._spin_stop()
        if name in COMPACT_TOOLS:
            summary = getattr(self, "_pending_summary", {}).pop(call_id, "")
            lines = result.text.strip().splitlines()
            tail = lines[0][:90] if len(lines) == 1 else _("{n} lines", n=len(lines))
            color = "red" if result.is_error else "dim"
            console.print(f"[cyan]●[/] [bold]{name}[/] [dim]{escape(summary)}[/]  [{color}]⎿ {escape(tail)}[/]")
            return
        if result.diff:
            print_diff(result.diff)
            if result.is_error:
                console.print(f"  [red]⎿ {escape(result.text[:300])}[/]")
            return
        lines = result.text.strip().splitlines() or [""]
        style = "red" if result.is_error else "dim"
        out = [f"  ⎿ {escape(lines[0][:200])}"] + [f"    {escape(line[:200])}" for line in lines[1:6]]
        if len(lines) > 6:
            out.append("    … +" + _("{n} lines", n=len(lines) - 6))
        if result.images:
            out.append("    (+" + _("{n} images", n=len(result.images)) + ")")
        console.print(f"[{style}]" + "\n".join(out) + "[/]")

    def ask_permission(self, name: str, summary: str, risk: str) -> str:
        self._spin_stop()
        self._live_stop()
        from alice import hooks

        hooks.asking(self, name, summary, risk)
        color = "red" if risk == "danger" else ("magenta" if risk == "send" else "yellow")
        console.print(f"[{termui.GOLD}]{termui.LIGHT}[/] [{color}]" + _("Permission needed") + f"[/] [bold]{name}[/] ({risk})\n  {escape(summary)}")
        _drop_typed()
        lasting = risk not in ("danger", "send")  # nothing that sends or deletes is allowed for good
        keys = [("y", _("yes")), ("n", _("no")), ("a", _("always this session"))]
        keys += [("p", _("always in this project (saved)"))] if lasting else []
        while True:
            try:  # \\[y]: rich takes [y] for a style and shows nothing
                ans = console.input("  " + "  ".join(f"[bold]\\[{k}][/] {escape(what)}" for k, what in keys) + " > ").strip().lower()
            except EOFError:  # `alice -p` in a script: nobody is there to say yes
                console.print(f"[{color}]" + _("Nobody is here to answer: not allowed.") + "[/]")
                return "n"
            if ans in ("y", "e", "evet", "yes") or not ans and risk not in ("danger", "send"):
                return "y"
            if ans in ("n", "h", "hayır", "no"):
                return "n"
            if ans in ("a", "always", "hep"):
                return "a"
            if lasting and ans in ("p", "project", "permanent", "proje", "kalıcı"):
                return "p"

    def ask_choice(self, question: str, options: list[str], multi: bool = False) -> str:
        self._spin_stop()
        self._live_stop()
        console.print(f"[{termui.GOLD}]{termui.LIGHT}[/] {escape(question)}")
        for i, o in enumerate(options, 1):
            console.print(f"  [bold]{i}[/] {escape(o)}")
        hint = _("numbers separated by commas") if multi else _("a number")
        ans = console.input("  " + _("{hint}, or your own answer (empty = cancel)", hint=hint) + " > ").strip()
        picks = [p.strip() for p in ans.split(",")] if ans else []
        if picks and all(p.isdigit() and 1 <= int(p) <= len(options) for p in picks):
            chosen = [options[int(p) - 1] for p in (picks if multi else picks[:1])]
            return ", ".join(chosen)
        return ans

    def info(self, msg: str, level: str = "") -> None:
        self._spin_stop()
        color = {"err": termui.RED, "warn": termui.GOLD}.get(level_of(msg, level), "dim")
        console.print(f"[{color}]{termui.LIGHT} {escape(msg)}[/]")


def _drop_typed() -> None:
    """Forget what was typed before a question was there to be answered: an Enter pressed too early is no yes."""
    try:
        if not sys.stdin.isatty():
            return  # answers from a pipe
        if sys.platform == "win32":
            import msvcrt

            while msvcrt.kbhit():
                msvcrt.getwch()
        else:
            import termios

            termios.tcflush(sys.stdin, termios.TCIFLUSH)
    except (OSError, ValueError, ImportError, AttributeError):
        pass  # no console: nothing waits there


class JsonUI:
    """`alice -p --output-format json|stream-json`: machine-readable output for scripts and automations. Only JSON
    goes to stdout (stream-json: one per line); tools requiring permission are rejected without asking (except yolo)."""

    def __init__(self, out, stream: bool = False):
        self.out = out
        self.stream = stream
        self.models: list[str] = []
        self.tools: list[str] = []
        self.errors: list[str] = []

    def emit(self, ev: dict) -> None:
        if self.stream:
            self.out.write(json.dumps(ev, ensure_ascii=False) + "\n")
            self.out.flush()

    def stream_start(self) -> None:
        pass

    def stream_delta(self, text: str) -> None:
        self.emit({"type": "delta", "text": text})

    def stream_reset(self) -> None:
        self.emit({"type": "reset"})

    def stream_end(self, text: str, source: str) -> None:
        if source and source not in self.models:
            self.models.append(source)
        if text or source:
            self.emit({"type": "assistant", "text": text, "model": source})

    def tool_start(self, call_id: str, name: str, summary: str) -> None:
        self.tools.append(name)
        self.emit({"type": "tool_use", "id": call_id, "name": name, "summary": summary})

    def tool_end(self, call_id: str, name: str, result) -> None:
        self.emit({"type": "tool_result", "id": call_id, "name": name, "is_error": bool(result.is_error),
                   "text": result.text[:4000]})

    def ask_permission(self, name: str, summary: str, risk: str) -> str:
        self.emit({"type": "permission_denied", "name": name, "summary": summary, "risk": risk})
        return "n"

    def info(self, msg: str, level: str = "") -> None:
        self.errors.append(msg)
        self.emit({"type": "info", "text": str(msg), "level": level_of(msg, level)})


def print_diff(diff: str, max_lines: int = 40) -> None:
    lines = diff.splitlines()
    files = [ln[6:] for ln in lines if ln.startswith("+++ b/")]
    added = sum(1 for ln in lines if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in lines if ln.startswith("-") and not ln.startswith("---"))
    console.print(f"  [dim]⎿ {escape(files[0] if files else '')}[/] [green]+{added}[/] [red]-{removed}[/]")
    body = [ln for ln in lines if not ln.startswith(("---", "+++"))]
    for ln in body[:max_lines]:
        if ln.startswith("+"):
            console.print(f"    [green on #0f2a17]{escape(ln)}[/]", soft_wrap=True)
        elif ln.startswith("-"):
            console.print(f"    [red on #2d1215]{escape(ln)}[/]", soft_wrap=True)
        elif ln.startswith("@@"):
            console.print(f"    [cyan]{escape(ln)}[/]")
        else:
            console.print(f"    [dim]{escape(ln)}[/]", soft_wrap=True)
    if len(body) > max_lines:
        console.print("    [dim]… +" + _("{n} lines", n=len(body) - max_lines) + "[/]")


def build(cfg: Config, cwd: Path, mode: str, verbose: bool = False) -> tuple[Agent, Router, ToolContext]:
    router = Router(cfg, on_event=(lambda s: console.print(f"[dim]  ↪ {s}[/]")) if verbose else None)
    ui = RichUI(verbose, model_label=lambda: (router.last_ref.get("brain") or router.first_available("brain") or ""))
    decider = Decider.from_config(cfg, router, on_event=lambda s: console.print(f"[dim]  ↪ {s}[/]"))
    ctx = ToolContext(cwd=cwd, config=cfg, router=router, decider=decider,
                      emit=lambda s: console.print(f"[dim]  {s}[/]"))
    agent = ui.agent = Agent(cfg, router, all_tools(cfg, ctx.emit), ctx, Permissions(mode), ui, decider)
    kasa.attach(agent, "yazı")
    attach_mcp(agent, ctx, emit=lambda s: console.print(f"[dim]  {s}[/]"))
    from alice import hooks
    from alice.tools import monitor

    ctx.state["watch_hooks_off"] = monitor.observe(lambda r: None if r.sid else hooks.watched(r, ctx))  # cleanup() ends it
    return agent, router, ctx


def _check_ready(router: Router, hint: bool = True) -> bool:
    if router.first_available("brain"):
        if hint and not any(pc.needs_key and pc.api_key for pc in router.providers_cfg.values()):
            # The only keyless option is local Ollama; often not installed, tell what to do instead of an error list.
            console.print(_("[yellow]No API key at all; only local Ollama will be tried.[/] Add at least one key to {env} "
                            "(GEMINI_API_KEY is the easiest), then run [bold]alice doctor[/].",
                            env=alice_home() / ".env"))
        return True
    console.print(_("[red]No usable brain model.[/] Run [bold]alice init[/] first and add at least one API key to "
                    "{env} (GEMINI_API_KEY is the easiest).", env=alice_home() / ".env"))
    return False


# ----------------------------------------------------------------------- REPL
def _ktok(n: int) -> str:
    return f"{n / 1_000_000:.1f}M" if n >= 1_000_000 else f"{n / 1000:.1f}k"


def _model_now(router: Router) -> str:
    return ((router.role_overrides.get("brain") or [""])[0] or router.last_ref.get("brain")
            or router.first_available("brain") or "")


def status_line(agent: Agent, router: Router, ctx: ToolContext, width: int = 200) -> termui.Fragments:
    """The line under the input. In a narrow terminal the parts at the end are left out."""
    model = _model_now(router)
    toks = agent.context_tokens()
    window = router.context_limit(model) if model else agent.compact_at
    full = toks / window if window else 0
    mode = agent.permissions.mode
    cwd = str(ctx.cwd)
    if len(cwd) > 40:
        cwd = "…" + cwd[-39:]
    parts: list[termui.Fragments] = [
        [(termui.MODE_COLORS.get(mode, ""), _("mode: {mode}", mode=mode))],
        [("" if model else "ansiyellow", model or _("no model"))],
        [("ansiyellow" if full >= 0.8 else termui.DIM,
          _("context {used}/{window}", used=_ktok(toks), window=_ktok(window)))],
        [(termui.DIM, cwd)],
        [(termui.DIM, _("today {req} requests", req=sum(r["requests"] for r in router.usage.today().values())))],
        [(termui.DIM, _("decider: {dec}", dec=agent.decider.names[0] if agent.decider else "-"))],
    ]
    return termui.fit(parts, width)


def make_prompt_session(agent: Agent, router: Router, ctx: ToolContext):
    from prompt_toolkit import PromptSession
    from prompt_toolkit.history import FileHistory
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.styles import Style

    kb = KeyBindings()

    @kb.add("enter")
    def _enter(event):
        buf = event.current_buffer
        # If line ends with "\", move to next line (method that works across all terminals).
        if buf.document.text_before_cursor.endswith("\\"):
            buf.delete_before_cursor(1)
            buf.insert_text("\n")
        else:
            buf.validate_and_handle()

    @kb.add("tab")
    def _complete(event):
        buf = event.current_buffer
        if buf.complete_state:
            buf.complete_next()
        else:
            buf.start_completion(select_first=True)

    @kb.add("s-tab")  # cycle permission mode
    def _cycle_mode(event):
        order = list(MODES)
        agent.permissions.mode = order[(order.index(agent.permissions.mode) + 1) % len(order)]
        event.app.invalidate()

    @kb.add("escape", "enter")  # Alt+Enter
    @kb.add("c-j")              # Ctrl+J
    def _newline(event):
        event.current_buffer.insert_text("\n")

    alice_home().mkdir(parents=True, exist_ok=True)
    ps: PromptSession = PromptSession(
        history=FileHistory(str(alice_home() / "history")),
        multiline=True,
        key_bindings=kb,
        completer=termui.SlashCompleter(lambda: ctx.cwd),
        complete_while_typing=True,
        style=Style.from_dict(termui.STYLE),
    )
    termui.lay_out(ps, lambda: status_line(agent, router, ctx, ps.app.output.get_size().columns))
    return ps


def _answers(router: Router, model: str) -> bool:
    """Can this model be asked? For a server on this computer (Ollama, the subscription proxy) that means it runs."""
    import socket
    from urllib.parse import urlsplit

    provider = router.providers_cfg.get(model.partition(":")[0])
    if provider is None:
        return False
    url = urlsplit(provider.base_url)
    if url.hostname not in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        with socket.create_connection((url.hostname, url.port or 80), timeout=0.3):
            return True
    except OSError:
        return False


def _uncommitted(cwd: Path) -> int | None:
    """How many files git calls changed; None when it can't say soon (a huge repository must not hold up the chat)."""
    import subprocess

    from alice.gitsafe import harden

    try:  # hardened: this runs in any folder ALICE is started in, and its .git/config may name a program (core.fsmonitor)
        r = subprocess.run(["git", "--no-optional-locks", *harden(["status", "--porcelain"], cwd)], cwd=cwd, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=1.5)
    except (OSError, subprocess.SubprocessError):
        return None
    return len(r.stdout.splitlines()) if r.returncode == 0 else None


def _welcome(agent: Agent, router: Router, ctx: ToolContext) -> termui.Welcome:
    from alice import session as sess
    from alice.app.server import git_branch

    chats = []
    for sid, _cwd, about in sess.list_sessions(3):
        try:
            chats.append((termui.since((sess.sessions_dir() / f"{sid}.json").stat().st_mtime), about))
        except OSError:
            continue  # deleted meanwhile
    model = _model_now(router)
    branch = git_branch(ctx.cwd)
    return termui.Welcome(__version__, model, agent.permissions.mode, ctx.cwd, answers=_answers(router, model),
                          first=not chats and not (alice_home() / "history").exists(), chats=chats, branch=branch,
                          changes=_uncommitted(ctx.cwd) if branch else None)


def _resume(agent: Agent, ctx: ToolContext, wanted: str | None) -> str | None:
    """Go on with a saved chat: its messages and the files it can still put back. Its id, or None when there is none."""
    from alice import session as sess

    try:
        loaded = sess.load(wanted or None)
    except sess.ChatClosed as e:
        console.print(f"[red]{escape(str(e))}[/]")
        return None
    if not loaded:
        return None
    sid, msgs = loaded
    if msgs and msgs[-1].get("_damaged"):  # the line that says so, as the last thing in the chat
        console.print(f"[yellow]{escape(str(msgs[-1].get('content')))}[/]")
        if msgs[-1].get("_asks") and agent.permissions.mode in ("auto", "yolo"):
            agent.permissions.mode = "ask"
    agent.messages = agent.messages[:1] + msgs
    agent.checkpoints = sess.load_checkpoints(sid)
    ctx.state[kasa.SESSION_KEY] = sid
    return sid


def _save(sid: str, agent: Agent, ctx: ToolContext) -> None:
    from alice import session as sess

    sess.save(sid, agent.messages, ctx.cwd, sess.load_extra(sid, to_change=True))
    if said := sess.rescued(sid):
        console.print(f"[yellow]{escape(said)}[/]")
    # Also when they were dropped (summarized, rewound): a resumed chat would get the old ones at the wrong messages.
    if agent.checkpoints or sess.checkpoints_path(sid).exists():
        sess.save_checkpoints(sid, agent.checkpoints)


def repl(agent: Agent, router: Router, ctx: ToolContext, cfg: Config, resume: str | None, first: str = "") -> None:
    """first: what was given on the command line, answered before anything is asked for."""
    from alice import session as sess

    ctx.state[kasa.SESSION_KEY] = sess.new_session_id()  # the memory vault's session is this chat's (a resumed one continues it)

    def save() -> None:
        _save(str(ctx.state[kasa.SESSION_KEY]), agent, ctx)

    agent.on_step = save
    if resume is not None:
        if sid := _resume(agent, ctx, resume):
            console.print(_("[green]Session loaded:[/] {sid} ({n} messages)", sid=sid, n=len(agent.messages) - 1))
        else:
            console.print(_("[yellow]No session to load[/]"))
    if first:
        agent.run_turn(first)
        try:
            save()
        except OSError:
            pass  # saved again after the next message
    ps = make_prompt_session(agent, router, ctx)
    termui.show_welcome(console, _welcome(agent, router, ctx))
    prefill = ""
    while True:
        try:
            console.print()
            text = ps.prompt("› ", default=prefill).strip()
            prefill = ""
        except KeyboardInterrupt:
            continue
        except EOFError:
            break
        if not text:
            continue
        if text.lower() in ("exit", "quit"):  # what every other shell program takes; it used to go to the model
            break
        if text.startswith("/"):
            res = handle_slash(text, agent, router, ctx, cfg)
            if res == "exit":
                break
            if isinstance(res, tuple) and res[0] == "prefill":
                prefill = res[1]
                continue
            if not (isinstance(res, tuple) and res[0] == "run"):
                continue
            text = res[1]
        t0 = time.monotonic()
        agent.run_turn(text)
        console.print("[dim]  " + _("{s} s", s=f"{time.monotonic() - t0:.1f}") + "[/]")
        try:
            save()
        except OSError:
            pass  # the session is saved again after the next message
    cleanup(ctx)


def handle_slash(text: str, agent: Agent, router: Router, ctx: ToolContext, cfg: Config):
    """Returns None, "exit", ("run", message), or ("prefill", text)."""
    from alice import session as sess
    from alice.commands import builtin_prompt, canonical, expand_custom

    parts = text.split()
    cmd, args = parts[0].lower(), parts[1:]
    if cmd in ("/exit", "/quit", "/q"):
        return "exit"
    custom = expand_custom(text, ctx.cwd)
    if custom is not None:
        return ("run", custom)
    prompt = builtin_prompt(text)
    if prompt is not None:
        return ("run", prompt)
    cmd = "/" + canonical(cmd[1:])  # /cost, /undo, /effort, /cd... as Claude Code names them
    if cmd == "/help":
        console.print(_(HELP))
    elif cmd == "/clear":
        agent.reset()
        agent.checkpoints = {}
        # The saved chat is emptied too: it kept the old messages until the next turn (all of them if ALICE was closed
        # right after /clear), and its summarized part stayed in the archive.
        sid = str(ctx.state.get(kasa.SESSION_KEY) or "")
        if sid:
            try:
                sess.delete_copies(sid)
                sess.forget_name(sid, own=False)
                sess.save(sid, agent.messages, ctx.cwd)
                sess.archive_path(sid).unlink(missing_ok=True)
                sess.checkpoints_path(sid).unlink(missing_ok=True)
                sess.delete_pictures(sid)
                traces.delete(sid)
            except OSError:
                pass  # saved again after the next message
        console.print(_("[green]Conversation cleared[/]"))
    elif cmd == "/compact":
        console.print(_("[green]Summarized[/]") if agent.compact() else _("[yellow]Nothing to summarize[/]"))
    elif cmd in ("/mode", "/plan"):
        if cmd == "/plan":
            agent.permissions.mode = "plan"
        elif args and args[0] in MODES:
            agent.permissions.mode = args[0]
        elif args:
            console.print(_("[red]Unknown mode: {mode}[/] (options: {options})", mode=escape(args[0]),
                            options=" | ".join(MODES)))
        console.print(_("Permission mode: [bold]{mode}[/]", mode=agent.permissions.mode))
    elif cmd == "/rewind":
        return rewind_prompt(agent)
    elif cmd == "/mcp":
        mcp = [t for t in agent.tools.values() if t.name.startswith("mcp__")]
        if not mcp:
            console.print("[dim]" + _("No MCP servers. Add {section} to config.toml (there is an example in the README).",
                                     section=escape("[mcp.servers.<name>]")) + "[/]")
        for t in mcp:
            console.print(f"[bold]{t.name}[/] [dim]({t.risk})[/] {t.description[:110]}")
    elif cmd == "/memory":
        code, out = kasa.cli(["recap"]) if kasa.enabled(agent.config) else (1, _("(memory is off)"))
        console.print(out, markup=False)
    elif cmd == "/model":
        if len(args) >= 2:
            role, ref = args[0], args[1]
            if ref == "reset":
                router.role_overrides.pop(role, None)
            else:
                try:
                    parse_ref(ref)
                except ValueError as e:
                    console.print(f"[red]{e}[/]")
                    return None
                router.role_overrides[role] = [ref]
        print_status(router)
    elif cmd == "/think":
        from alice.providers.thinking import LEVELS, valid

        if args and args[-1] == "ultracode":  # a switch, whatever the level
            router.ultracode = not router.ultracode
            console.print("Ultracode: " + (_("On") if router.ultracode else _("Off")))
        elif args and valid(args[-1]):  # a level, or thinking and effort apart: "on+high", "off+low", "auto"
            from alice.providers import reasoning_caps
            from alice.providers.thinking import chosen

            role = args[0] if len(args) >= 2 else "*"
            ref = router.first_available("brain" if role == "*" else role) or ""
            # "/think high" on a model whose thinking is off by default means thinking on at high (as in the app).
            router.thinking_overrides[role] = chosen(reasoning_caps.caps(router, ref), args[-1]) if ref else args[-1]
        roles = ["brain", "fast", "voice", "vision"]
        console.print(_("Thinking: {levels}", levels=", ".join(f"{r}={router.thinking_level(r)}" for r in roles))
                      + "  [dim]" + _("(to keep it, use {section} in config.toml; options: {options})",
                                     section=escape("[thinking]"), options=" | ".join(LEVELS)
                                     + " | on+high | auto+low ...") + "[/]")
    elif cmd == "/usage":
        print_usage(router)
    elif cmd == "/tools":
        for t in agent.tools.values():
            console.print(f"[bold]{t.name}[/] [dim]({t.risk})[/] {t.description.splitlines()[0][:110]}")
    elif cmd == "/sessions":
        for sid, cwd, first in sess.list_sessions():
            console.print(f"[bold]{sid}[/] [dim]{cwd}[/]  {first}")
    elif cmd == "/resume":
        if sid := _resume(agent, ctx, args[0] if args else None):
            console.print(_("[green]Loaded:[/] {sid}", sid=sid))
        else:
            console.print(_("[yellow]No session[/]"))
    elif cmd == "/update":
        from alice import updater

        info = updater.check(cfg)
        if info.error and not info.available:
            console.print(f"[yellow]{escape(info.error)}[/]")
        elif not info.available:
            console.print(_("[green]ALICE is up to date[/] ({branch} @ {commit})", branch=info.branch, commit=info.local[:7]))
        elif args and args[0] in ("apply", "yap"):
            ok, msg = updater.apply_update(info, cfg, force="--force" in args,
                                           emit=lambda s: console.print(f"[dim]{s}[/]"))
            console.print(("[green]" if ok else "[red]") + escape(msg) + "[/] "
                          + (_("[dim](restart ALICE for the new version)[/]") if ok else ""))
        else:
            console.print(_("[bold]New version available:[/] {old} → {new} (CI: {ci})", old=info.local[:7],
                            new=info.remote[:7], ci=info.ci))
            for line in info.commits[:8]:
                console.print(f"  [dim]·[/] {escape(line)}")
            console.print(_("[dim]to update: /update apply[/]"))
    elif cmd == "/cwd":
        if args:
            p = ctx.resolve(" ".join(args))
            if p.is_dir():
                from alice.prompts import build_system_prompt

                ctx.cwd = p  # the text the model reads names the folder and carries the project's rules
                agent.messages[0]["content"] = build_system_prompt(p, config=cfg, place="session")
                agent.refresh_memory(force=True)
            else:
                console.print(_("[red]No such folder: {path}[/]", path=p))
        console.print(str(ctx.cwd))
    elif not more_slash(cmd, args, agent, router, ctx, cfg):
        console.print(_("[red]Unknown command {cmd}[/] (/help)", cmd=cmd))
    return None


# Commands that need the ALICE window: in the terminal they say so instead of "unknown command".
WINDOW_ONLY = {"/btw", "/permissions", "/tasks", "/theme"}  # /btw: the terminal takes no typing while ALICE works


def more_slash(cmd: str, args: list[str], agent: Agent, router: Router, ctx: ToolContext, cfg: Config) -> bool:
    """The commands taken from Claude Code's list (/copy, /export, /rename, /status, /context, /diff, /recap,
    /doctor, /config, /stop) and /free. False: not one of them."""
    from alice import session as sess

    sid = str(ctx.state.get(kasa.SESSION_KEY) or "")
    if cmd == "/copy":
        replies = sess.replies(agent.messages)
        n = int(args[0]) if args and args[0].isdigit() and int(args[0]) > 0 else 1
        if len(replies) < n:
            console.print(_("[yellow]No reply to copy[/]"))
        elif copy_to_clipboard(replies[-n]):
            console.print(_("[green]Copied[/] [dim]({n} characters)[/]", n=len(replies[-n])))
        else:
            # No clipboard (no pyperclip, or no display on Linux): the text is printed to copy by hand.
            console.print(_("[yellow]No clipboard here; the reply is below:[/]"))
            console.print(replies[-n], markup=False, highlight=False)
    elif cmd == "/export":
        path = export_chat(agent, ctx, sid, " ".join(args))
        if path is not None:
            console.print(_("[green]Saved:[/] {path}", path=escape(str(path))))
    elif cmd == "/rename":
        if not sid:
            console.print(_("[yellow]This chat is not saved yet[/]"))
            return True
        title = " ".join(args).strip()[:120]
        if not title:  # as in Claude Code: no name, one is made from the conversation
            sess.set_meta(sid, title="")
            title = sess.ensure_title(router, sid, agent.messages)
        else:
            sess.set_meta(sid, title=title)
        console.print(_("Chat name: [bold]{title}[/]", title=escape(title or _("(automatic)"))))
    elif cmd == "/status":
        print_session_status(agent, router, ctx, sid)
    elif cmd == "/context":
        print_context(agent, router)
    elif cmd == "/diff":
        print_changes(agent, ctx)
    elif cmd == "/recap":
        text = sess.recap_text(router, agent.messages)
        console.print(text or _("[yellow]Nothing to sum up yet[/]"), markup=not text, highlight=False)
    elif cmd == "/doctor":
        doctor(cfg)
    elif cmd == "/free":
        from alice import give_back

        console.print("[dim]" + _("Giving memory back…") + "[/]")
        console.print(give_back.free_unused()["text"], markup=False, highlight=False)
    elif cmd == "/config":
        console.print(_("Settings file: {path}", path=escape(str(cfg.path or alice_home() / "config.toml")))
                      + "  [dim]" + _("(alice config list/get/set changes it from the shell)") + "[/]")
    elif cmd == "/stop":
        console.print("[dim]" + _("Nothing is running. While ALICE works, Ctrl+C stops it.") + "[/]")
    elif cmd in WINDOW_ONLY:
        console.print(_("[yellow]/{name} works in the ALICE window[/] (alice app)", name=cmd[1:]))
    else:
        return False
    return True


def copy_to_clipboard(text: str) -> bool:
    try:
        import pyperclip

        pyperclip.copy(text)
        return True
    except Exception:  # noqa: BLE001 - not installed, or no clipboard (a server without a display)
        return False


def export_chat(agent: Agent, ctx: ToolContext, sid: str, name: str) -> Path | None:
    """/export [file]: the chat as Markdown (the same text as the window's Export) in the working folder. An existing
    file is never overwritten, as in Claude Code."""
    from alice import session as sess
    from alice.app.server import chat_markdown, display_history

    items = display_history(agent.messages, agent.tools, sess.load_archive(sid) if sid else None)
    if not items:
        console.print(_("[yellow]This chat is empty[/]"))
        return None
    meta = sess.load_meta().get(sid) or {} if sid else {}
    first = next((it.get("text", "") for it in items if it.get("type") == "user"), "")
    title = meta.get("title") or meta.get("auto_title") or first[:70].replace("\n", " ").strip()
    if not name:
        name = (re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", title).strip()[:80] or "chat") + ".md"
    path = ctx.resolve(name)
    if path.exists():
        console.print(_("[red]{path} already exists[/] (give another name: /export <file>)", path=escape(str(path))))
        return None
    try:
        path.write_text(chat_markdown(title, items), encoding="utf-8")
    except OSError as e:
        console.print(f"[red]{escape(str(e))}[/]")
        return None
    return path


def _context_numbers(agent: Agent, router: Router) -> tuple[int, int, int]:
    """(tokens in the context, the model's window, where it is summarized)."""
    used, at = agent.context_tokens(), agent.compact_at
    ref = router.last_ref.get("brain") or router.first_available("brain")
    window = router.context_limit(ref) if ref else 0
    return used, window or at, at


def print_context(agent: Agent, router: Router) -> None:
    used, window, at = _context_numbers(agent, router)
    pct = round(100 * used / window) if window else 0
    filled = min(30, round(30 * used / window)) if window else 0
    console.print(f"[bold]{pct}%[/] " + "[cyan]" + "█" * filled + "[/][dim]" + "░" * (30 - filled) + "[/] "
                  + _("{used} of {window} tokens", used=f"{used:,}", window=f"{window:,}"))
    console.print("[dim]" + _("At {at} tokens the older conversation is summarized (/compact does it now).",
                              at=f"{at:,}") + "[/]")


def print_session_status(agent: Agent, router: Router, ctx: ToolContext, sid: str) -> None:
    from alice.app.server import git_branch

    used, window, _at = _context_numbers(agent, router)
    model = ((router.role_overrides.get("brain") or [None])[0] or router.last_ref.get("brain")
             or router.first_available("brain") or _("none"))
    t = Table(show_header=False, box=None)
    for k, v in ((_("Version"), __version__), (_("Model"), model),
                 (_("Effort"), router.thinking_level("brain")), (_("Permission mode"), agent.permissions.mode),
                 (_("Folder"), str(ctx.cwd)), (_("Git branch"), git_branch(ctx.cwd) or "-"),
                 (_("Session"), sid or "-"),
                 (_("Context"), _("{used} of {window} tokens", used=f"{used:,}", window=f"{window:,}"))):
        t.add_row(f"[bold]{k}[/]", escape(str(v)))
    console.print(t)


def print_changes(agent: Agent, ctx: ToolContext) -> None:
    """/diff: each file ALICE changed in this chat, from its first state to now (the window's Changes panel)."""
    from alice.app.server import session_changes

    rows = session_changes(agent.checkpoints, ctx.cwd)
    if not rows:
        console.print("[dim]" + _("ALICE has changed no files in this chat") + "[/]")
    for c in rows:
        if c["binary"]:
            console.print(f"  [dim]⎿ {escape(c['path'])}[/] " + _("(binary file)"))
        else:
            print_diff(c["diff"], max_lines=200)


def rewind_prompt(agent: Agent):
    from alice import session as sess

    turns = [(i, m) for i, m in enumerate(agent.messages)
             if m.get("role") == "user" and not m.get("_image") and not m.get("_nudge") and i > 0
             and not sess.is_summary(str(m.get("content", "")))][-9:]
    if not turns:
        console.print(_("[yellow]No message to rewind to[/]"))
        return None
    for n, (_idx, m) in enumerate(reversed(turns), 1):
        text = m.get("_display") or (m["content"] if isinstance(m["content"], str) else _("(message with an image)"))
        console.print(f"  [bold]{n}[/] {escape(text.splitlines()[0][:90])}")
    ans = console.input(_("Go back to before which message? (number, empty = cancel)") + " > ").strip()
    if not ans.isdigit() or not 1 <= int(ans) <= len(turns):
        return None
    mi = list(reversed(turns))[int(ans) - 1][0]
    text, restored = agent.rewind(mi)
    console.print(_("[green]Rewound[/]") + (_(", {n} files restored", n=len(restored)) if restored else ""))
    return ("prefill", text)


def print_status(router: Router) -> None:
    t = Table(title=_("Role chains"), show_lines=False)
    t.add_column(_("role"))
    t.add_column(_("model"))
    t.add_column(_("status"))
    for role, rows in router.status().items():
        for i, (ref, st) in enumerate(rows):
            style = "green" if is_ready(st) else "dim"
            t.add_row(role if i == 0 else "", ref, f"[{style}]{reason_text(st)}[/]")
    console.print(t)


def print_usage(router: Router) -> None:
    t = Table(title=_("Usage today"))
    for c in (_("model"), _("requests"), _("errors"), _("input tok"), _("output tok")):
        t.add_column(c)
    for ref, row in sorted(router.usage.today().items()):
        t.add_row(ref, str(row["requests"]), str(row["errors"]), str(row["prompt_tokens"]), str(row["completion_tokens"]))
    console.print(t)


# ------------------------------------------------------------------- doctor
def _doctor_connect(cfg: Config) -> None:
    """Connections in a single line: which are ready, which are waiting for keys/permissions."""
    from alice.connect.manifest import discover
    from alice.connect.runner import ready

    manifests, errors = discover(cfg)
    if not manifests:
        return
    ok = [m.label for m in manifests.values() if ready(m)[0]]
    waiting = [f"{m.label} ({ready(m)[1]})" for m in manifests.values() if not ready(m)[0]]
    console.print(_("[bold]Connections:[/] ") + (f"[green]{', '.join(ok)}[/]" if ok else _("[dim]none ready[/]"))
                  + (_("  [dim]waiting: {items}[/]", items="; ".join(waiting)) if waiting else ""))
    for e in errors:
        console.print(f"  [yellow]{escape(e)}[/]")


def _doctor_update(cfg: Config) -> None:
    """Version line: which commit you are on, whether a new version is available, auto-update mode."""
    from alice import updater

    mode = updater.settings(cfg).get("mode", "auto")
    try:
        info = updater.check(cfg, timeout=10, details=False)
    except Exception as e:  # noqa: BLE001 - doctor should never crash at any step
        console.print(_("[dim]could not check the version: {error}[/]", error=e))
        return
    if info.error and not info.available:
        console.print(_("[bold]Version:[/] {version}  [dim]{error}[/]", version=__version__, error=info.error))
    elif info.available:
        console.print(_("[bold]Version:[/] {version} @ {local}  [yellow]new version available[/] ({remote}) · "
                        "update mode: {mode} · [bold]alice update[/]", version=__version__, local=info.local[:7],
                        remote=info.remote[:7], mode=mode))
    else:
        console.print(_("[bold]Version:[/] {version} @ {local}  [green]up to date[/] · update mode: {mode}",
                        version=__version__, local=info.local[:7], mode=mode))


def _optional_components() -> tuple[tuple[str, str], ...]:
    return (("mss", _("screenshots")), ("pyautogui", _("mouse/keyboard")),
            ("pyperclip", _("clipboard, typing non-ASCII text")),
            ("pygetwindow", _("window management (Windows/macOS)")), ("pywinauto", _("UI Automation (Windows)")),
            ("playwright", _("browser")), ("webview", _("app window")), ("pystray", _("tray icon")),
            ("sounddevice", _("microphone and audio playback")),
            ("pynput", _("push-to-talk and quick bar shortcuts")))


def doctor_json(cfg: Config) -> int:
    """`alice doctor --json`: one JSON object on stdout for a bug report; keys masked, the home folder as ~."""
    from alice.doctor import report

    data = report(cfg, package_version(), Path.cwd(), optional=[m for m, _why in _optional_components()])
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return 0


def doctor_computer_use(cfg: Config, as_json: bool = False) -> int:
    """`alice doctor --computer-use` (#1380): 0 when nothing screen work needs is missing, 1 otherwise."""
    from alice.safety.readiness import check_computer_use_readiness

    try:
        router: Router | None = Router(cfg, max_wait=0)
    except Exception:  # noqa: BLE001 - a broken provider config must not hide the permission checks
        router = None
    rep = check_computer_use_readiness(cfg, router)
    if as_json:
        sys.stdout.write(json.dumps(rep.to_dict(), ensure_ascii=False, indent=2) + "\n")
        return 0 if rep.ok else 1
    t = Table(title=_("Computer use readiness ({ms} ms)", ms=f"{rep.elapsed_ms:.0f}"))
    for c in (_("check"), _("result"), _("what to do")):
        t.add_column(c)
    color = {"ok": "green", "missing": "red", "warn": "yellow", "skip": "dim"}
    word = {"ok": _("ok"), "missing": _("missing"), "warn": _("limited"), "skip": _("skipped")}
    for c in rep.checks:
        col = color.get(c.status, "dim")
        t.add_row(c.label, f"[{col}]{escape(word.get(c.status, c.status))}: {escape(c.detail)}[/]", escape(c.fix))
    console.print(t)
    return 0 if rep.ok else 1


def doctor(cfg: Config) -> int:
    router = Router(cfg, max_wait=0)
    console.print(_("[bold]ALICE home:[/] {home}  config: {path}", home=alice_home(), path=cfg.path or _("(default)")))
    for name, why in cfg.provider_errors().items():
        console.print(f"[yellow]{escape(_('[providers.{name}] not used: {why}', name=name, why=why))}[/]")
    _doctor_update(cfg)
    _doctor_connect(cfg)
    from alice.doctor import probe_providers, run_all

    t = Table(title=_("Providers"))
    for c in (_("provider"), _("key"), _("test model"), _("result")):
        t.add_column(c)
    color = {"ok": "green", "fail": "red"}
    for row in probe_providers(cfg):
        detail = (_("working ") if row["status"] == "ok" else "") + row["detail"]
        key = row["key"] if row["key"] != "yok" else _("[dim]no {env}[/]", env=row["env"])
        c = color.get(row["status"])
        t.add_row(row["name"], key, row["model"], f"[{c}]{escape(detail)}[/]" if c else f"[dim]{escape(detail)}[/]")
    console.print(t)

    decider = Decider.from_config(cfg, router)
    console.print(_("[bold]Decision engines:[/] {names}", names=", ".join(decider.names)))
    from alice.decider import Choice, DeciderError, Noul

    try:
        d = decider.decide("A login form is visible with username, password fields and a 'Sign in' button. Goal: sign in.",
                           {"next": Choice("Next action?", {"type_user": "Type username", "click_signin": "Click Sign in",
                                                            "scroll": "Scroll down"}),
                            "done": Noul("Is the user already signed in?")})
        console.print(_("  test decision: next={next} ({confidence}), done={done} [dim]{ms} ms, {engine}[/]",
                        next=d["next"].value, confidence=f"{d['next'].confidence:.2f}", done=f"{d['done'].value:.2f}",
                        ms=f"{d.latency * 1000:.0f}", engine=d.engine))
    except DeciderError as e:
        console.print(_("  [red]decision engine not working: {error}[/]", error=e))

    marks = {"ok": "[green]✓[/]", "warn": "[yellow]![/]", "off": "[dim]–[/]", "fail": "[red]✗[/]"}
    console.print(_("[bold]Features:[/]"))
    for c in run_all(cfg, Path.cwd()):
        console.print(f"  {marks.get(c.status, '?')} {c.name:<24} {escape(c.detail)}"
                      + (f"  [dim]→ {escape(c.fix)}[/]" if c.fix and c.status != "ok" else ""))

    console.print(_("[bold]Optional components:[/]"))
    for mod, why in _optional_components():
        ok = importlib.util.find_spec(mod) is not None
        hint = "" if ok else f"  [dim]{escape(install_hint(mod))}[/]"
        console.print(f"  {'[green]✓[/]' if ok else '[red]✗[/]'} {mod:<12} {why}{hint}")
    return 0


# ------------------------------------------------------------------- models
def models_cmd(cfg: Config, refresh: bool, write: bool) -> int:
    """The order each job tries its models in, and which of them are ready."""
    router = Router(cfg)
    if refresh:
        with console.status(_("reading the providers' model lists...")):
            router.read_lists()
            router.wait_catalogs(timeout=router.CATALOG_TIMEOUT + 4)
        for name, error in router.catalog_errors().items():
            console.print(f"[dim]{name}: {escape(error)}[/]")
    if write:
        path = write_roles({"brain": ["auto", "ollama:qwen3:8b"], "fast": ["auto", "ollama:qwen3:8b"],
                            "vision": ["auto", "gemini:gemini-flash-lite-latest"]})
        console.print(_("[green]config roles set to \"auto\":[/] {path}", path=path))
        router = Router(load_config())
    for role, made in router.orders().items():
        t = Table(title=role + (_(" (your order)") if made["own"] else ""), title_justify="left")
        for i, c in enumerate(("", _("model"), _("status"))):
            t.add_column(c, justify="right" if not i else "left")
        for i, r in enumerate(made["rows"], 1):
            t.add_row(str(i), r["ref"], f"[green]{r['status']}[/]" if r["ok"] else f"[dim]{escape(r['status'])}[/]")
        console.print(t)
    return 0


def write_roles(chains: dict[str, list[str]]) -> Path:
    """Update corresponding role lines in config.toml (do not touch roles with empty recommendations)."""
    # Writes only to the [roles] section (does not touch keys with same name in other sections); works with
    # "[roles]  # comment" headers and missing roles. Previously searched plain text: new role was silently omitted.
    from alice.config import set_config_value

    init_home()
    path = alice_home() / "config.toml"
    for role, refs in chains.items():
        if refs:
            path = set_config_value("roles", role, list(refs))
    return path


# ------------------------------------------------------------------- reflex
def reflex_cmd(cfg: Config, a: argparse.Namespace) -> int:
    from alice.reflex.agent import for_context
    from alice.reflex.observers import BrowserObserver, DesktopObserver
    from alice.tools.base import ToolError
    from alice.tools.browser import NO_SEPARATE

    bad = [kv for kv in a.input or [] if "=" not in kv]
    if bad:
        console.print(_("[red]--input must look like field=text:[/] {value}", value=escape(bad[0])))
        return 2
    inputs = dict(kv.split("=", 1) for kv in a.input or [])
    router = Router(cfg)
    decider = Decider.from_config(cfg, router, on_event=lambda s: console.print(f"[dim]{s}[/]"))
    ctx = ToolContext(cwd=Path.cwd(), config=cfg, router=router, decider=decider)
    from alice.modes.dry_run import scripts_default_to_dry_run

    if getattr(a, "dry_run", False) or (scripts_default_to_dry_run() and not getattr(a, "live", False)):
        # Preview (#1374): the same planning, every step printed and nothing sent; run again with --live to act.
        from alice.tools.meta import _preview_reflex

        try:
            out = _preview_reflex(ctx, a.goal, a.target, a.url, a.title, inputs, "", "", None, None)
        except ToolError as e:
            console.print(f"[red]{escape(str(e))}[/]")
            return 1
        finally:
            cleanup(ctx)
        console.print(escape(out.text))
        console.print(_("[dim]Dry run: nothing was done. Run again with --live to do it.[/]"))
        return 0
    try:
        # The same screen agent the agent's reflex tool runs (#1265), so the command shows what ALICE would do.
        observer = BrowserObserver(ctx, a.url) if a.target == "browser" else DesktopObserver(ctx, a.title, a.goal)
        loop = for_context(ctx, observer, emit=lambda s: console.print(f"[cyan]{escape(s)}[/]"),
                           allow_irreversible=getattr(a, "allow_irreversible", False))
        res = loop.run(a.goal, max_steps=a.max_steps, inputs=inputs)
        console.print(res.report())
        if a.target == "browser" and not a.close:
            console.input(_("[dim]Enter to close the browser[/]"))
    except ToolError as e:
        if str(e) == NO_SEPARATE:  # text written for the model; tell what to do on the command line
            console.print(_("[red]Could not connect to your open browser, and opening a separate window is off.[/] "
                            "Start your browser with --remote-debugging-port=9222, or add "
                            "browser_allow_separate = true to the {section} section of config.toml.",
                            section=escape("[agent]")))
        else:
            console.print(f"[red]{escape(str(e))}[/]")
        return 1
    finally:
        cleanup(ctx)
    return 0 if res.status in ("done", "clicked", "likely_done", "steps_done") else 1


# ------------------------------------------------------------------- update
def update_cmd(argv: list[str]) -> int:
    """alice update [--check] [--force] [--restart]"""
    from alice import updater

    ap = TrArgumentParser(prog="alice update", description=_("Pull ALICE to the latest version on GitHub"))
    ap.add_argument("--check", action="store_true", help=_("only look, don't update"))
    ap.add_argument("--force", action="store_true", help=_("skip the dirty-tree / red-CI warning"))
    ap.add_argument("--restart", action="store_true", help=_("open the app after the update"))
    a = ap.parse_args(argv)

    cfg = load_config()
    info = updater.check(cfg)
    if info.error and not info.available:
        console.print(f"[yellow]{info.error}[/]")
        return 1
    if not info.available:
        console.print(_("[green]ALICE is up to date[/] ({branch} @ {commit})", branch=info.branch, commit=info.local[:7]))
        return 0
    console.print(_("[bold]New version available:[/] {local} → {remote} ({branch}, CI: {ci})", local=info.local[:7],
                    remote=info.remote[:7], branch=info.branch, ci=info.ci))
    for line in info.commits[:10]:
        console.print(f"  [dim]·[/] {escape(line)}")
    if len(info.commits) > 10:
        console.print(_("  [dim]… and {n} more commits[/]", n=len(info.commits) - 10))
    if a.check:
        if info.blocked:
            console.print(_("[yellow]Won't update automatically: {reason}[/]", reason=info.blocked))
        return 0
    ok, msg = updater.apply_update(info, cfg, force=a.force, emit=lambda s: console.print(f"[dim]{s}[/]"))
    console.print(("[green]" if ok else "[red]") + escape(msg) + "[/]")
    if ok and a.restart:
        console.print(_("[dim]ALICE is reopening…[/]"))
        updater.restart([sys.executable, "-m", "alice", "app"])
    return 0 if ok else 1


# ---------------------------------------------------------------------- app
def default_workspace() -> Path:
    """Application starting directory. Home folder is too large (scanned everywhere when saying "this project"), so:
    [app] workspace in config > last used directory > Documents\\ALICE (created if missing)."""
    try:
        ws = (load_config().data.get("app", {}) or {}).get("workspace", "")
    except Exception:  # noqa: BLE001
        ws = ""
    if ws and Path(ws).expanduser().is_dir():
        return Path(ws).expanduser()
    try:
        last = Path((alice_home() / "last_cwd").read_text(encoding="utf-8").strip())
        if last.is_dir():
            return last
    except OSError:
        pass  # no saved folder: fall back to the current one
    docs = Path.home() / "Documents"
    ws_dir = (docs if docs.is_dir() else Path.home()) / "ALICE"
    try:
        ws_dir.mkdir(parents=True, exist_ok=True)
        return ws_dir
    except OSError:
        return Path.home()


def _attach_to_core() -> int | None:
    """If app is open in core, open window to it (starting core if needed). Returns None if unavailable: app is set up
    in its own process as before. Closing window does not stop core; window closes when core stops. `python -m alice
    app` without options does the same from alice.app.attach without loading this module (#1175)."""
    from alice.app import attach

    if attach.TRIED:  # `python -m alice app` already tried in this process (alice/__main__.py)
        return None
    return attach.open_attached(load=load_config, echo=lambda url: console.print(
        _("[bold magenta]ALICE[/] app (in the core): {url}", url=url)))


def app_cmd(argv: list[str]) -> int:
    from alice.app.server import AppServer, AppState, start_mode
    from alice.app.window import open_window

    ap = TrArgumentParser(prog="alice app", description=_("Open the desktop app."))
    ap.add_argument("--cwd", type=Path, help=_("starting working folder (default: config [app] workspace, the last used "
                                               "folder or Documents/ALICE)"))
    ap.add_argument("--port", type=int, default=0, help=_("fixed port (default: random)"))
    ap.add_argument("--mode", choices=MODES, help=_("permission mode (default: config permission_mode)"))
    ap.add_argument("--window", choices=["auto", "webview", "app", "browser", "none"], default="auto",
                    help=_("window type: auto (pywebview > Edge/Chrome app mode > browser); none: don't open a window, "
                           "just print the address"))
    ap.add_argument("--standalone", action="store_true",
                    help=_("don't attach to the core; set the app up in this process (the old behavior)"))
    a = ap.parse_args(argv)
    if not (a.standalone or a.cwd or a.port or a.mode or a.window == "none"):
        attached = _attach_to_core()
        if attached is not None:
            return attached
    cwd = (a.cwd or default_workspace()).resolve()
    cfg = load_config(cwd=cwd)
    # Update on startup: if [update] mode="auto", new commit is pulled and ALICE restarts itself
    # (this call does not return in that case). If mode="notify", only info is returned, announced in UI.
    from alice import updater

    if updater.boot_check() == "rolled":  # new version crashed repeatedly: reverted to previous version, open with it
        console.print(_("[yellow]the new version didn't start; went back to the previous one; restarting[/]"))
        updater.restart(env={"ALICE_RESTARTED": "1"})
    pending = updater.startup_update(cfg, emit=lambda s: console.print(_("[dim]update: {step}[/]", step=s)))
    updater.mark_running()  # if new code hits the disk after this, we suggest "restart"
    updater.watch_health()  # if we stay up for 90s, the new version is healthy
    updater.mark_app()      # prevent core from pulling on its own while app is open
    state = AppState(cfg, cwd, a.mode or start_mode(cfg))  # --mode, else the last pick in the app (#1207)
    state.watch_updates(pending)
    added = refresh_home()  # key lines for new providers from the update are added to .env
    if added:
        state.ui.info(_("New key fields arrived: {names}. You can enter them in Connections → Model keys and accounts.", names=", ".join(added)))
    rb = updater.consume_rollback("app")
    if rb and rb.get("ok") is False:
        state.ui.info(_("The last update ({old}) didn't start, and going back to the previous version didn't work completely. "
                        "Install ALICE again over this one; your chats and settings stay. Reason: {reason}", old=str(rb.get("from"))[:7],
                        reason=rb.get("reason")))
    elif rb:
        state.ui.info(_("The last update ({old}) didn't start, so it went back to the previous version ({new}). "
                        "Reason: {reason}. It will update by itself as soon as it can.", old=str(rb.get("from"))[:7],
                        new=str(rb.get("to"))[:7], reason=rb.get("reason")))
    ann = updater.consume_announcement("app")
    if ann and ann.get("changes"):
        lines = "\n".join(f"- {c}" for c in ann["changes"][:8])
        more = len(ann["changes"]) - 8
        state.ui.info(_("ALICE was updated ({old} → {new}). What changed:\n{lines}", old=ann["from"][:7], new=ann["to"][:7], lines=lines)
                      + (_("\n… and {n} more changes", n=more) if more > 0 else ""))
    from alice.safety.killswitch import listen

    listen(cfg)  # no core here to hear Esc twice
    server = AppServer(state, a.port).start()
    if cfg.data.get("voice", {}).get("enabled"):
        # "Hey Alice" is listened for in core; if core is stopped when app opens, start it too.
        try:
            from alice.core.service import start_detached

            if start_detached():
                state.ui.info(_("The background ALICE core was started for the voice assistant."))
        except Exception:  # noqa: BLE001 - if voice fails to start, app should still open
            pass
    console.print(_("[bold magenta]ALICE[/] app: {url}", url=server.url))
    if not state.router.first_available("brain"):
        state.ui.info(_("No model is available. Enter an API key in Connections → Model keys and accounts (e.g. Gemini, free); no restart "
                        "is needed."))
    try:
        if a.window == "none":
            console.print(_("[dim]Ctrl+C to stop[/]"))
            while True:
                time.sleep(3600)
        else:
            open_window(server.url, prefer=a.window)
    except KeyboardInterrupt:
        pass  # Ctrl+C stops the app
    finally:
        server.stop()
        updater.clear_app()
    return 0


def shortcut_cmd() -> int:
    from alice.app.window import create_shortcut

    init_home()
    for lnk in create_shortcut():
        console.print(_("[green]shortcut created:[/] {path}", path=lnk))
    return 0


# ------------------------------------------------------------ argparse (follows the interface language)
_ARGPARSE_TR = (
    ("unrecognized arguments", "tanınmayan argüman"),
    ("the following arguments are required", "şu argümanlar gerekli"),
    ("invalid choice", "geçersiz seçim"),
    ("choose from", "seçenekler:"),
    ("argument ", "argüman "),
    ("expected one argument", "bir değer bekleniyor"),
    ("invalid int value", "geçersiz sayı"),
    ("invalid float value", "geçersiz sayı"),
    ("ambiguous option", "belirsiz seçenek"),
    ("could match", "şunlardan biri olabilir"),
)


class _TrHelpFormatter(argparse.RawDescriptionHelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):
        return super().add_usage(usage, actions, groups, _("usage: ") if prefix is None else prefix)


class TrArgumentParser(argparse.ArgumentParser):
    """Argparse with its headings and error messages in the interface language."""

    def __init__(self, *args, **kw):
        kw.setdefault("formatter_class", _TrHelpFormatter)
        kw["add_help"] = False
        super().__init__(*args, **kw)
        self._positionals.title = _("arguments")
        self._optionals.title = _("options")
        self.add_argument("-h", "--help", action="help", help=_("show this help and exit"))

    def error(self, message: str):  # type: ignore[override]
        if language() == "tr":  # argparse's own messages are English
            for en, tr in _ARGPARSE_TR:
                message = message.replace(en, tr)
        self.print_usage(sys.stderr)
        self.exit(2, _("{prog}: error: {message} (help: {prog} --help)", prog=self.prog, message=message) + "\n")


def package_version() -> str:
    """Installed package version; if not installed (running from repo folder), version in code."""
    try:
        from importlib.metadata import version

        return version("alice-harness")
    except Exception:  # noqa: BLE001 - PackageNotFoundError or corrupted metadata
        return __version__


# -------------------------------------------------------------- subcommands
SUBCOMMANDS = ("init", "doctor", "models", "reflex", "app", "shortcut", "core", "rules", "tasks", "voice", "quick",
               "dcs", "watch", "phone", "notes", "brief", "report", "plugins", "update", "connect", "feeds",
               "log", "setup", "eval", "hud", "vision", "night", "timeline", "relay", "config", "completion",
               "server", "memory")

# Subcommands without own argparse: shows this text instead of running `alice <command> --help`
# (e.g. prevent `alice phone --help` from opening bridge and waiting, `alice notes --help` listing notes).
_SUB_DOCS: dict[str, tuple[str, str | None]] = {
    "core": ("alice.core.cli", None), "rules": ("alice.core.cli", None), "tasks": ("alice.core.cli", None),
    "feeds": ("alice.core.cli", None), "log": ("", None), "voice": ("alice.voice.cli", None),
    "notes": ("alice.extras.cli", None), "brief": ("alice.extras.cli", None), "report": ("alice.extras.cli", None),
    "watch": ("alice.app.phone", "watch_cmd"), "phone": ("alice.app.phone", "phone_cmd"),
    "dcs": ("alice.sims.dcs", "dcs_cmd"), "relay": ("alice.app.relay", "relay_cmd"), "vision": ("alice.sims.vision", None),
    "night": ("alice.night", None), "timeline": ("alice.timeline", None), "plugins": ("alice.plugins", "plugins_cmd"), "quick": ("", None),
    "config": ("alice.config_cli", None), "completion": ("alice.completion", None), "server": ("alice.cloud", None),
    "hud": ("alice.hud", None), "memory": ("alice.kasa_restore", "memory_cmd"),
}

_HELP_ARGS = ("-h", "--help", "help")

# Optional package -> extra in pyproject.toml. If missing, prints what to install instead of traceback.
OPTIONAL_EXTRAS: dict[str, str] = {
    "mss": "computer", "pyautogui": "computer", "pyperclip": "computer", "pygetwindow": "computer",
    "pywinauto": "computer", "playwright": "browser", "webview": "app", "pystray": "core",
    "sounddevice": "voice", "pynput": "voice", "webrtcvad": "voice", "edge_tts": "voice", "av": "voice",
    "websockets": "voice", "faster_whisper": "voice", "openwakeword": "voice-local",
}


def install_hint(module: str) -> str:
    """Single-line installation suggestion for a missing module."""
    root = module.split(".", 1)[0]
    extra = OPTIONAL_EXTRAS.get(root)
    if extra:
        from alice.deps import install_line

        return install_line(extra)
    return f"pip install {root}"


def subcommand_help(name: str) -> str:
    """`alice <command> --help` text: module's own usage text, otherwise its line in the main help."""
    import importlib

    mod, attr = _SUB_DOCS.get(name, ("", None))
    doc = ""
    if mod:
        m = importlib.import_module(mod)
        doc = (getattr(m, attr).__doc__ if attr else m.__doc__) or ""
    if not doc.strip():
        doc = "\n".join(ln for ln in (__doc__ or "").splitlines() if re.match(rf"\s+alice {re.escape(name)}\b", ln))
    return doc.strip("\n")


def unknown_command_hint(argv: list[str]) -> str | None:
    """If a single-word argument looks like a typo for a subcommand, suggest what was meant.

    Prevents `alice doctr` from opening REPL with a "doctr" message and querying model. For real single words, use `alice -p`."""
    import difflib

    if len(argv) != 1 or not re.fullmatch(r"[a-z][a-z-]{2,}", argv[0]) or argv[0] in SUBCOMMANDS:
        return None
    word = argv[0]
    if word == "status":
        return _("Unknown command: status. For the core's status use alice core status; for keys and models use alice doctor.")
    if word == "version":
        return _("alice {version} (for the version: alice --version)", version=package_version())
    close = difflib.get_close_matches(word, SUBCOMMANDS, n=1, cutoff=0.8)
    if not close:
        return None
    return _('Unknown command: {word}. Did you mean: alice {close}? (To send it to ALICE as a message: alice -p "{word}")',
             word=word, close=close[0])


def _main_parser() -> TrArgumentParser:
    ap = TrArgumentParser(prog="alice", description=_("ALICE: an agent harness that runs on free API models."),
                          epilog=_("subcommands:") + "\n" + "\n".join((__doc__ or "").splitlines()[2:]).rstrip())
    ap.add_argument("prompt", nargs="*", help=_("first message (if given, the REPL starts with it)"))
    ap.add_argument("-p", "--print", dest="oneshot", action="store_true",
                    help=_("run once and exit (reads stdin when there is no message)"))
    ap.add_argument("--output-format", choices=["text", "json", "stream-json"], default="text",
                    help=_("with -p: text (default), json (one object at the end) or stream-json (one event per line)"))
    ap.add_argument("--mode", choices=MODES, help=_("permission mode (default: config permission_mode, usually auto)"))
    ap.add_argument("--yolo", action="store_true", help=_("never ask for permission (full access), same as --mode yolo"))
    ap.add_argument("--cwd", type=Path, help=_("working folder (default: the current folder)"))
    ap.add_argument("--model", help=_("pin the brain role to one model, e.g. gemini:gemini-flash-latest"))
    ap.add_argument("--resume", nargs="?", const="", metavar="ID",
                    help=_("continue the last session (or the one with the given id)"))
    ap.add_argument("-v", "--verbose", action="store_true", help=_("show which model answered"))
    ap.add_argument("--version", action="version", version=f"alice {package_version()}",
                    help=_("show the version and exit"))
    return ap


def completion_cmd(argv: list[str]) -> int:
    """`alice completion <bash|zsh|fish|powershell>`: print the completion script, built from SUBCOMMANDS."""
    from alice import completion
    from alice.config_cli import ACTIONS

    shell = argv[0].lower() if len(argv) == 1 else ""
    if shell not in completion.SHELLS:
        print(_("usage: alice completion <{shells}>", shells="|".join(completion.SHELLS)), file=sys.stderr)
        if argv:
            print(_("unknown shell: {shell}", shell=" ".join(argv)), file=sys.stderr)
        return 2
    options = [o for a in _main_parser()._actions for o in a.option_strings if o.startswith("--")]
    second = {"completion": completion.SHELLS, "config": ACTIONS}
    sys.stdout.write(completion.script(shell, SUBCOMMANDS, options, second))
    return 0


def _reflex_parser() -> TrArgumentParser:
    rp = TrArgumentParser(prog="alice reflex", description=_("Run the Jev/System One reflex loop on its own."))
    rp.add_argument("goal", help=_('goal, e.g. "open the Settings page and switch to the Privacy tab"'))
    rp.add_argument("--target", choices=["browser", "desktop"], default="browser",
                    help=_("browser: a browser page (default), desktop: a Windows window (UI Automation)"))
    rp.add_argument("--url", help=_("browser: open this address first"))
    rp.add_argument("--title", help=_("desktop: part of the window title"))
    rp.add_argument("--input", action="append", help=_("field=text (can be repeated)"))
    rp.add_argument("--max-steps", type=int, default=25, help=_("most steps (default 25)"))
    rp.add_argument("--close", action="store_true", help=_("close the browser right away when done"))
    rp.add_argument("--allow-irreversible", action="store_true",
                    help=_("may press buttons that can't be undone (send, pay, delete); without it reflex stops there"))
    run = rp.add_mutually_exclusive_group()
    run.add_argument("--dry-run", action="store_true",
                     help=_("only plan and show the steps, click and type nothing (default when ALICE_DRY_RUN=1)"))
    run.add_argument("--live", action="store_true", help=_("act on the screen even when ALICE_DRY_RUN=1"))
    return rp


# --------------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:2] == ["-m", "alice"]:
        # A shortcut from 0.9.0 opens Scripts/ALICE.exe, a Python of ours then, with these. pip has put the `alice` command there.
        argv = argv[2:]
    if sys.stdout is None or sys.stderr is None:
        # No stdout under pythonw.exe (console-less shortcut); swallow output.
        import os

        devnull = open(os.devnull, "w", encoding="utf-8")
        try:  # keep errors from being lost: ~/.alice/core.log (rotate when > 2 MB)
            log = alice_home() / "core.log"
            if log.exists() and log.stat().st_size > 2_000_000:
                log.replace(log.with_suffix(".log.1"))
            err = open(log, "a", encoding="utf-8", buffering=1)
        except OSError:
            err = devnull
        sys.stdout = sys.stdout or devnull
        sys.stderr = sys.stderr or err
        console.file = sys.stdout
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            pass  # the console stays in its own encoding
        # Not for `core status` and the like: they are over in a second, and the launchers they began to remake in the
        # background were left half done.
        if argv[:1] == ["app"] or argv[:2] == ["core", "run"]:
            from alice import winident

            winident.claim()  # windows, toasts and the shortcut are "ALICE", not python.exe / PowerShell (#1198)
    try:
        return _dispatch(argv)
    except ModuleNotFoundError as e:
        # Optional package missing (e.g. sounddevice for voice): tell what to install instead of traceback.
        name = e.name or ""
        if name.split(".", 1)[0] not in OPTIONAL_EXTRAS:
            raise
        console.print(_("[red]Missing package: {name}.[/] Install it with: [bold]{hint}[/]", name=escape(name),
                        hint=escape(install_hint(name))))
        return 1
    except KeyboardInterrupt:
        console.print("[dim]" + _("stopped") + "[/]")
        return 130


def _dispatch(argv: list[str]) -> int:
    cmd = argv[0] if argv else ""
    if cmd in _SUB_DOCS and argv[1:2] and argv[1] in _HELP_ARGS:
        console.print(subcommand_help(cmd), markup=False, highlight=False)
        return 0
    if cmd == "help":
        _main_parser().print_help()
        return 0
    if cmd == "init":
        ip = TrArgumentParser(prog="alice init", description=_("Create config.toml, .env and personality.md under ~/.alice "
                                                               "(existing ones are left alone)."))
        ip.add_argument("--force", action="store_true", help=_("overwrite existing files with the defaults"))
        a = ip.parse_args(argv[1:])
        for p in init_home(force=a.force):
            console.print(_("[green]created:[/] {path}", path=p))
        console.print(_("Now write your API keys into {path}, then run [bold]alice doctor[/].", path=alice_home() / ".env"))
        return 0
    if cmd == "log":
        from alice import actionlog

        rows = actionlog.recent(int(argv[1]) if len(argv) > 1 and argv[1].isdigit() else 30)
        for r in reversed(rows):
            console.print(escape(actionlog.format_row(r)))
        if not rows:
            console.print(_("[dim]no records: ALICE hasn't sent anything to anyone[/]"))
        return 0
    if cmd == "setup":
        from alice.setup_google import setup_cmd

        return setup_cmd(argv[1:])
    if cmd == "eval":
        from alice.evals import eval_cmd

        return eval_cmd(argv[1:])
    if cmd == "connect":
        from alice.connect.cli import connect_cmd

        return connect_cmd(argv[1:])
    if cmd == "update":
        return update_cmd(argv[1:])
    if cmd == "doctor":
        dp = TrArgumentParser(prog="alice doctor", description=_("Sends a test request to each provider, tries the decision engine and shows the missing "
                                       "optional packages."))
        dp.add_argument("--json", action="store_true",
                        help=_("print one JSON object for a bug report (no keys, the home folder as ~)"))
        dp.add_argument("--computer-use", action="store_true",
                        help=_("only check screen control: OS permissions, the kill switch, vision, HUD, app "
                               "exclusions; says where to turn on what is missing"))
        args = dp.parse_args(argv[1:])
        if args.computer_use:
            return doctor_computer_use(load_config(), as_json=args.json)
        return doctor_json(load_config()) if args.json else doctor(load_config())
    if cmd == "config":
        from alice.config_cli import config_cmd

        return config_cmd(argv[1:])
    if cmd == "completion":
        return completion_cmd(argv[1:])
    if cmd == "models":
        mp = TrArgumentParser(prog="alice models", description=_("Show the order each job tries its models in."))
        mp.add_argument("--refresh", action="store_true", help=_("read the providers' model lists again first"))
        mp.add_argument("--write", action="store_true", help=_("set the brain/fast/vision chains in config.toml to auto"))
        a = mp.parse_args(argv[1:])
        return models_cmd(load_config(), a.refresh, a.write)
    if cmd == "app":
        try:
            return app_cmd(argv[1:])
        except Exception:
            # Error not visible when launched from shortcut (no console); write to file.
            from alice.app.server import log_error

            log_error()
            raise
    if cmd in ("core", "rules", "tasks", "feeds"):
        from alice.core import cli as core_cli

        return {"core": core_cli.core_cmd, "rules": core_cli.rules_cmd, "tasks": core_cli.tasks_cmd,
                "feeds": core_cli.feeds_cmd}[cmd](argv[1:])
    if cmd in ("notes", "brief", "report"):
        from alice.extras import cli as extras_cli

        return getattr(extras_cli, f"{cmd}_cmd")(argv[1:])
    if cmd in ("watch", "phone"):
        from alice.app import phone

        return (phone.watch_cmd if cmd == "watch" else phone.phone_cmd)(argv[1:])
    if cmd == "relay":
        from alice.app.relay import relay_cmd

        return relay_cmd(argv[1:])
    if cmd == "dcs":
        from alice.sims.dcs import dcs_cmd

        return dcs_cmd(argv[1:])
    if cmd == "quick":
        from alice.app.quick import quick_cmd

        return quick_cmd(argv[1:])
    if cmd == "hud":
        from alice.hud.window import hud_cmd

        return hud_cmd(argv[1:])
    if cmd == "vision":
        from alice.sims.vision import vision_cmd

        return vision_cmd(argv[1:])
    if cmd == "memory":
        from alice.kasa_restore import memory_cmd

        return memory_cmd(argv[1:])
    if cmd == "night":
        from alice.night import night_cmd

        return night_cmd(argv[1:])
    if cmd == "timeline":
        from alice.timeline import timeline_cmd

        return timeline_cmd(argv[1:])
    if cmd == "voice":
        from alice.voice.cli import voice_cmd

        return voice_cmd(argv[1:])
    if cmd == "shortcut":
        TrArgumentParser(prog="alice shortcut", description=_("Place an ALICE shortcut: on Windows the desktop and Start menu, on Linux the application menu "
                                       "and the desktop.")).parse_args(argv[1:])
        return shortcut_cmd()
    if cmd == "plugins":
        from alice.plugins import plugins_cmd

        return plugins_cmd(argv[1:])
    if cmd == "server":
        from alice.cloud import server_cmd

        return server_cmd(argv[1:])
    if cmd == "reflex":
        return reflex_cmd(load_config(), _reflex_parser().parse_args(argv[1:]))

    hint = unknown_command_hint(argv)
    if hint:
        console.print(hint, markup=False, highlight=False)
        return 2
    a = _main_parser().parse_args(argv)

    if a.model:
        try:
            parse_ref(a.model)
        except ValueError as e:
            console.print(_("[red]--model is invalid:[/] {error}, e.g. gemini:gemini-flash-latest", error=escape(str(e))))
            return 2

    json_out = None
    if a.oneshot and a.output_format != "text":
        json_out = sys.stdout  # only JSON to stdout; everything else to stderr
        console.file = sys.stderr
    cwd = (a.cwd or Path.cwd()).resolve()
    if not cwd.is_dir():
        console.print(_("[red]no such folder:[/] {path}", path=escape(str(cwd))))
        return 2
    refresh_home()  # key lines of new providers to .env (does not touch existing ones)
    cfg = load_config(cwd=cwd)
    mode = "yolo" if a.yolo else (a.mode or cfg.agent.get("permission_mode", "auto"))
    prompt = " ".join(a.prompt).strip()
    if a.oneshot and not prompt:
        prompt = sys.stdin.read().strip() if sys.stdin is not None and not sys.stdin.isatty() else ""
        if not prompt:
            console.print(_('[red]No task for -p.[/] Usage: alice -p "task" (or give the task on stdin)'))
            return 2
    agent, router, ctx = build(cfg, cwd, mode, a.verbose)
    if json_out is not None:
        agent.ui = JsonUI(json_out, stream=a.output_format == "stream-json")
    if a.model:
        router.role_overrides["brain"] = [a.model]
    # Without a message to answer first, the chat opens on its first screen, which says when no model can answer.
    if not _check_ready(router, hint=bool(prompt)):
        return 2
    if a.oneshot:
        t0 = time.monotonic()
        if a.resume is not None and not _resume(agent, ctx, a.resume):
            print(_("No session to load"), file=sys.stderr)
            cleanup(ctx)
            return 2
        try:
            out = agent.run_turn(prompt)
            failed = not out or agent.halt_reason in ("error", "limit")  # then the text only says that nobody answered
            if a.resume is not None:
                _save(str(ctx.state[kasa.SESSION_KEY]), agent, ctx)
        finally:
            cleanup(ctx)
        if json_out is not None:
            ui = agent.ui
            json_out.write(json.dumps({"type": "result", "result": out or "", "is_error": failed,
                                       "models": getattr(ui, "models", []), "tools": getattr(ui, "tools", []),
                                       "notes": getattr(ui, "errors", []),
                                       "duration_s": round(time.monotonic() - t0, 2)}, ensure_ascii=False) + "\n")
            json_out.flush()
        return 1 if failed else 0
    repl(agent, router, ctx, cfg, a.resume, prompt)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
