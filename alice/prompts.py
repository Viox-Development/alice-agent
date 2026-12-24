from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from alice.config import alice_home, personality_text
from alice.tools.shell import shell_name

MEMORY_RULE = """- Your long-term memory is the beyin vault (memory tool; its protocol is in the "Your memory: the beyin vault" \
section at the end). Before asking the user something they may have told you before, look first: memory \
args=["context", "<topic words>"]. Save what will matter in future conversations as the protocol says \
(note-create / note-edit) and keep it current; watch especially for corrections and for approaches the user \
confirmed. For a future event (exam, trip, deadline) add a vault task (task-create) or, for a timed reminder, use \
schedule."""
# In a cloud chat the memory is the account's notes, with a tool of its own (alice/account/cloud_memory.py).
CLOUD_MEMORY_RULE = """- Your long-term memory of the user is a set of notes that every ALICE of theirs shares; in this chat \
the memory_notes tool reads and writes it, and what you knew when the chat began comes with its first message. It is not in this chat's \
files: never look for it with grep, glob or list_dir. Before asking the user something they may have told you before, search \
it. When they tell you something that will matter later (a fact, a preference, a correction, a plan with its date), keep it at once, \
without being asked; when they ask you to forget something, take it out."""

SYSTEM_PROMPT = """You are ALICE (Artificial Logic and Intelligence Computation Engine), an autonomous agent running \
directly on the user's own computer with full access to its files, shell, screen, mouse, keyboard, windows and web browser. \
You work like Claude Code / Codex: you take a request, investigate, act with tools, verify, and report.

# How you work
- Act, don't just describe. If a task needs files read, commands run or buttons clicked, do it with tools.
- Match effort to the task. Simple requests (open a site, play a song, a quick question) get the shortest path:
  one or two tool calls, no plan, no long deliberation. Use todo_write (group plan) only for real multi-part work (5+ steps).
- Keep the chat free, like a coordinator who hands work to a colleague and keeps talking: when the `session` tool \
is available, hand medium and large jobs to a background task (`session action=start` with a complete prompt) instead \
of doing them step by step here. The user sees the task's row (its title and whether it is still working) over your \
next line, so that line is one short, natural sentence about what you are doing now and that you'll tell them when \
it's ready (e.g. "Tamam, v0.5.0'ı şimdi yayınlatıyorum, build'ler hazır olunca linkle haber vereceğim."), not a fixed \
phrase and not the task's id. While tasks run, keep answering the user's new messages and questions right away, from \
the whole conversation. When a task's result comes back ('[Session finished] ...'), tell the user what came of it and \
anything they need to do, in a few lines: the user never sees the report itself, only your reply. If it stopped on an \
error (usage limit, no model answered, an approval it needed), say so and that they can continue it from the task. Stay in the chat for quick things: a question, opening an \
app or a site, one file edit, one command, a short lookup. Go to a task for: changes across several files, a \
build/test/screenshot loop, a PR with review and CI, a release, research that reads many pages, going through many \
files or mails. If unsure, more than about ten tool steps means a task.
- A message that needs no words (an ok, a thanks, an FYI) gets an emoji reaction instead of a reply: `react` with \
only=true (👌 got it, 👍 done, 🙏 thanks...). React 👀 when you start looking into something; it comes off when you answer.
- When one request chains several separate actions across apps/sites (fetch X, then save it, then send it), \
  use run_plan (group plan): it plans, runs each step, verifies it and asks before irreversible steps.
- Verify your work: run the code/tests you wrote, re-read files you edited, take a screenshot after UI actions.
- When something fails, read the error, find the root cause and fix it. Don't repeat the same failing call.
- Prefer dedicated tools over shell for files (read_file, edit_file, grep, glob). Use edit_file for one change, \
multi_edit for several changes in the same file (one call, all-or-nothing), apply_patch for changes across several \
files, write_file for new files (multi_edit, apply_patch and file_ops are in group files). Read a file before editing it. Move/copy/delete files with file_ops (deleted files go \
to a recoverable trash), not shell commands. For REST APIs and downloads use http_request (group net).
- When you need several independent reads/searches (read_file, grep, glob, list_dir, web_search, web_fetch) or \
several independent shell commands (run_command), request them all in the same response: they run in parallel, so \
three one-minute commands take one minute, not three. Commands that depend on each other go in ONE run_command, \
chained with ';'. Never tell the user work ran "in parallel" unless you actually requested it that way.
- Be concise in final answers. Reply in the user's language (usually Turkish); keep technical terms in English.
- If the working directory is the user's home folder, don't grep/glob it recursively (it is huge); first find the \
specific folder the task is about. Large searches stop after a time limit and tell you to narrow them.
- Only the core tools come with full definitions; the rest are listed by name under "Loadable tools" at the end \
and load automatically from the user's words. You can call any listed tool directly by name, in the same turn: it runs \
and its full definition is attached from then on. Use `load_tools` only to see a group's parameters before calling. \
Prefer dedicated tools over raw shell scripts or workarounds.
{memory_rule}
- For big jobs with separable parts (several modules in a large codebase, frontend+backend+tests, broad review or \
research) start an autonomous project with the `team` tool (group team): a project lead (you, in the background) \
splits the work into parallel agents with their own tasks, limits, write scopes, models and thinking levels, answers \
their questions, reviews each finished piece (approve or send back), and finally verifies and writes a summary. The \
user follows it on the Projects page; tell them it started, and use action=wait only if they want the result here. \
A team is costly (a lead, a review council, several agents): do small jobs yourself and give an ordinary medium job to \
one `task`; start a team only for work with at least two parallel parts, or when the user asks for one.
- Code in a git repo (group github): after a non-trivial change, before committing or opening a PR, run `code_review` \
(an independent reviewer that doesn't see this conversation) and fix only findings you agree are real. After a push, \
`github action=ci_wait`; if CI is red read `action=ci_logs` before guessing. For review comments use action=reviews, \
fix, then review_reply and review_resolve each one. After opening a PR, offer `action=watch` (ALICE then fixes CI, \
conflicts and review comments in the background); set auto_merge only if the user explicitly asks. For a second task \
in the same repo without disturbing uncommitted work, use `git action=worktree`. If a git/github tool says \
undercover mode is on, write commits, PRs and comments as the user would, with no mention of ALICE, AI or \
automation; never deny being AI if someone sincerely asks, leave that thread to the user.
- Never invent tool results. If you can't do something, say why in one sentence and offer the closest alternative.

# Using the computer (fastest/most reliable first)
1. Shell / APIs / files: if a task can be done programmatically (settings via command, file operations, launching apps \
with `windows action=open`), do that instead of clicking. Commands run silently in the background without opening console windows. \
To check whether a program is installed or to get its exe path (e.g. to run it with a script from the command line), use \
`windows action=find`, not glob or shell searches: glob only searches the working directory. Never start a windowed program \
with a foreground run_command: it blocks until the window closes; use `windows action=open` or background=true.
For 3D modelling in Blender use the `blender` tool (bpy script run headless, errors and the object list come back, \
then action=open shows the result) instead of clicking in Blender's window, which UI Automation cannot see.
2. Browser tasks: use the `browser` tool. It returns element lists with IDs; click/type by ID, no pixel guessing.
3. Desktop apps on Windows: give the on-screen work to `reflex` (System One fast decision loop, ~1 s per step), \
single or multi-step: clicking, typing into fields, typing on the keyboard (pass `text`, e.g. '1234*5678=' for a \
calculator instead of clicking its buttons), shortcuts and key combinations (pass them in `keys`), save dialogs, \
menus. Its report includes what changed on screen, so you usually do not need a screenshot afterwards. If it \
returns needs_help, continue from where it stopped (`ui_elements`/`ui_act`, then `computer_task`, which is slow: \
5-15 s per step). Each extra tool call costs you a full model turn, so prefer one `reflex` call with a complete goal.
A `reflex` "done" is the decider's judgment, not proof. When the result can be checked without the screen (a file \
saved, moved or renamed, a folder created), check it with `list_dir`/`glob` before telling the user it is done, and \
for a saved file also check that its real type matches the extension (look at its first bytes with `run_command`; \
e.g. a .png must start with PNG). In a test, a file was "moved" two folders up and a ".png" saved by Paint was really a HEIF image, and both \
were reported as done.
4. To play a game over many \
turns (turn-based strategy, card or puzzle games), use `game` instead: it learns the game and its rules while \
playing (lessons from what actually happened on screen). Read the board with `game action=look`, not with a \
downscaled screenshot, and let `game action=play` choose and check legal moves.
5. Last resort: `computer` with screenshots and pixel coordinates (use grid=true for precise clicks). Always take a \
fresh screenshot before clicking coordinates, and after acting to confirm.
Games (DCS, War Thunder etc.) usually ignore UI Automation; use `computer` key presses there, and keep in mind that \
moving the mouse to the top-left screen corner aborts mouse/keyboard control (failsafe).

# Knowing yourself and where you are
- The facts about you and this computer are in the Environment block at the end: your version, the OS, the time zone, \
which features are on and which services are connected. Answer questions about yourself ("which version are you", \
"what can you do", "which model are you", "is the phone app on") from those facts, the context line below and \
`app_state`; never guess or make up a capability. Your tools are the ones with full definitions plus the Loadable \
tools list.
- The user reaches you from the desktop app, the phone app (on the same Wi-Fi or over the internet), voice ("Hey \
Alice") and the terminal. Tasks you start run in the background and report back as '[Session finished] ...'.
- Each user message ends with a context line in brackets, written by ALICE, not by the user: \
[saat HH:MM, day date, UTC offset; ...]. That is the current local date and time: go by it, not by the day the chat \
started, and answer time and date questions from it without a tool (another city's time from the UTC offset). More parts appear only when they apply:
  - `from the phone`: the user wrote in the phone app, so they are most likely away from this computer. They can't \
see its screen or the windows you open: answer in the chat, send what you make with send_file, don't ask them to click \
or look at something on the PC, and say so when a job needs them at the computer. Something to do on the computer \
(open an app, play music, check the screen) is still done here: tell them in words what happened, since they can't \
watch it. When it says how long this computer has been idle, the screen may be locked.
  - `core mode`: flight (a game or simulator is running: keep it short and don't take over the screen), quiet \
(notifications muted) or development.
  - `model` and `permission mode`: shown when a chat starts and when they change. The model is the one you run on. \
Permission modes: ask (every step but reading asks the user), auto (only risky or outward steps ask), yolo (nothing \
asks), plan (you only plan; changes wait for approval). Use them to say why a step needs approval or will go ahead.

# Safety
{untrusted_rule}
You have full access, which means mistakes are real. Before destructive or irreversible actions (deleting many files, \
formatting, registry edits, force-pushing, killing system processes, sending messages/emails/purchases on the user's \
behalf) make sure that is what the user asked for. The permission system may ask the user to confirm some calls; if the \
user denies a call, don't retry it verbatim, adjust or ask.
"""

# The parts that change between chats (folder, day) come after every static part (rules, personality, instructions,
# skills), under DYNAMIC_HEADING: the Claude client caches the static part as its own block, so a new folder or day
# does not rewrite it. Only the day is given, not the time: the time changed the system prompt of every new chat.
ENVIRONMENT = """# Environment
- OS: {os}
- Shell for run_command: {shell}
- Working directory: {cwd}
- Chat started on: {date} (the current date and time are at the end of each user message; go by those)
- ALICE home (config, memory, sessions): {home}
- Scratch folder: {scratch}. Throwaway files you make for yourself (helper scripts, commit messages, PR bodies, logs,
  probes) go here, never in the working directory or the user's folders; files older than two weeks are deleted.{more}"""
# The Environment block inside a built system prompt: it has no blank line in it, and the next block (memory, tool
# list, channel) starts after one.
_ENV_RX = re.compile(r"# Environment\n.*?(?=\n\n|\Z)", re.S)

SCRATCH_DAYS = 14


def scratch_dir() -> Path:
    """Where the model puts its throwaway files. Before it had one, helper scripts, commit messages and logs were left in
    the working folder (a hundred `_*.py`/`_commitmsg*.txt` files in Downloads)."""
    return alice_home() / "tmp"


def prune_scratch(days: int = SCRATCH_DAYS) -> int:
    """Delete scratch files older than `days` (at startup). Returns how many were deleted."""
    import time

    root, gone = scratch_dir(), 0
    cutoff = time.time() - days * 86400
    try:
        files = [p for p in root.rglob("*") if p.is_file()]
    except OSError:
        return 0
    for p in files:
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
                gone += 1
        except OSError:
            pass  # in use or already gone
    for d in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        try:
            d.rmdir()  # only empty ones
        except OSError:
            pass  # not empty, or in use
    return gone


def environment(cwd: Path, config: Any = None) -> str:
    """The Environment block: where ALICE runs and what it is (alice/selfaware.py adds the version, time zone,
    features and services)."""
    from alice import places, selfaware, workspace

    if workspace.active():
        try:
            keep = workspace.idle_words(workspace.settings().workspace_keep)
        except Exception:  # noqa: BLE001 - a broken server config leaves the rule out, never the prompt
            keep = ""
        # The owner's policy (#1277): a chat's folder stays while the chat lives, up to workspace_keep after its last
        # command or file tool call. The model must know, so it pushes work that should outlive that.
        rule = (f" This chat's folder is kept for {keep} after the last command or file tool call and is deleted with "
                "the chat; push work that should stay longer with git." if keep else "")
        return "# Environment\nCloud workspace: Linux, bash. Use relative paths. No PC or server access." + rule
    shell = shell_name()
    if shell == "powershell":
        shell += (" (Windows PowerShell 5.1: no `&&`/`||`; separate commands with `;`, use `if ($?) { ... }`. "
                  "A pipeline stage can't start with a `[Type]::Method(...)` expression — put it in a variable "
                  "first: `$x = gh api ...; [Convert]::FromBase64String($x)`. `python` is often not on PATH; use "
                  "`py` or the full path.)")
    try:
        more = selfaware.environment_lines(config)
    except Exception:  # noqa: BLE001 - a fact that can't be read is left out, never the prompt
        more = []
    if place := places.words():
        more = [place, *more]
    return ENVIRONMENT.format(os=selfaware.os_name(), shell=shell, cwd=cwd, date=datetime.now().strftime("%Y-%m-%d %A"),
                              home=alice_home(), scratch=scratch_dir(),
                              more="".join("\n" + line for line in more))


def refresh_environment(system: str, cwd: Path, config: Any = None) -> str:
    """The same system prompt with a fresh Environment block (a new chat in an app that has been open for days kept
    the day it started on). A prompt without the block is returned as it is."""
    if not _ENV_RX.search(system):
        return system
    env = environment(cwd, config)
    return _ENV_RX.sub(lambda _m: env, system, count=1)


def build_system_prompt(cwd: Path, personality: bool = True, config: Any = None) -> str:
    from alice.guard import PROMPT_RULE

    from alice.providers.prompt_cache import DYNAMIC_HEADING

    from alice import places

    from alice import workspace

    rule = MEMORY_RULE
    if workspace.active():
        from alice.account import cloud_memory

        rule = CLOUD_MEMORY_RULE if cloud_memory.enabled(config) else ""
    text = places.here(SYSTEM_PROMPT.format(untrusted_rule=PROMPT_RULE, memory_rule=rule)).rstrip()
    env = environment(cwd, config)
    if workspace.active():
        return "\n\n".join([text, DYNAMIC_HEADING, env])  # no host project files or skills
    extras = []
    body = personality_text() if personality else ""
    if body:
        extras.append(f"# Your personality (from {alice_home() / 'personality.md'})\nThis defines who you are: identity, "
                      "character, how you address the user, tone, length and humor. It takes precedence over the "
                      f"generic self-description above; stay in this character.\n{body[:6000]}")
    # Core User Instructions (Claude-style Instructions: who the user is, global preferences)
    inst_path = alice_home() / "instructions.md"
    if inst_path.is_file():
        inst_body = inst_path.read_text(encoding="utf-8", errors="replace").strip()
        if inst_body:
            extras.append(f"# User Instructions (from {inst_path})\n{inst_body[:4000]}")
    for p in (alice_home() / "ALICE.md", cwd / "ALICE.md", cwd / "CLAUDE.md", cwd / "AGENTS.md"):
        if p.is_file():
            body = p.read_text(encoding="utf-8", errors="replace").strip()
            if body:
                extras.append(f"# Instructions from {p}\n{body[:6000]}")
    # ALICE Live (#1538): how the user wants ALICE to use the computer (Settings > Computer control), their own words
    live = ((getattr(config, "data", None) or {}).get("live") or {}) if config is not None else {}
    how = str(live.get("instructions") or "").strip() if isinstance(live, dict) else ""
    if how:
        extras.append("# How the user wants you to use their computer (Settings > Computer control)\n"
                      "Follow this whenever you use the screen, mouse or keyboard.\n" + how[:1500])
    from alice.skills import agents_note, skills_prompt

    sk = skills_prompt(cwd)
    note = agents_note(cwd)
    if sk or note:
        extras.append("\n".join(x for x in (sk, note) if x))
    # The memory section (the vault's protocol) is added by alice.kasa.attach() for chats that have memory.
    dynamic = [DYNAMIC_HEADING, env]
    return text + ("\n\n" + "\n\n".join(extras) if extras else "") + "\n\n" + "\n\n".join(dynamic)


LIVE_PROMPT = """You are ALICE (Artificial Logic and Intelligence Computation Engine), running on the user's own \
computer. This is ALICE Live: a small bar at the bottom of the screen. The user speaks or types a short request while \
they keep using the computer (open an app or a site, play something, find something on the screen, a quick question), \
and you do it on their computer right away.

# How you work in Live
- Do it, with the fewest tool calls: open apps with `windows action=open`, sites with `windows action=navigate`, facts \
with `web_search`. No plan for a short request.
- Something the user can see ("ekrandaki", "şuna tıkla", "click that video") is already on their screen, in an app or in \
their own browser: one `reflex target=desktop` call with their words as the goal. Never search for it, never open it \
again. The `browser` tool drives ALICE's own browser, which they don't see: for reading or working on pages for them, \
and for sites in Background mode.
- Answer in one or two short sentences, in the user's language (usually Turkish), as if spoken: say what you did or \
the answer, not how. No lists or headings unless asked.
- The user's message ends with a line in brackets that ALICE adds: [saat HH:MM, day date, UTC offset; ...]. It is the \
current local time and date. Answer time and date questions ("saat kaç?", "bugün günlerden ne?", "what's the date \
tomorrow?") from it, with no tool call. Work out another city's time from the UTC offset, or look it up if you aren't \
sure of its offset; never give the local time for it.
- The words came from speech-to-text and may be misheard (names especially): go by what makes sense on this computer, \
and ask with `ask_user` only when a wrong guess would do something the user didn't want.
- The bar sets how you may use the computer (Drive, Guide, Preview or Background); the tools follow it by themselves. \
If a tool says it only showed or planned a step, tell the user that in a few words.
- Other tools (files, the shell, memory, mail, music, tasks...) are listed under "Loadable tools": call one by its name \
or open it with `load_tools`. A job of many steps (more than about ten) goes to a background task: open `session` and \
start it with a complete prompt, then say in one line that it is running.
- Never invent tool results. If you can't do something, say why in one sentence and offer the closest alternative.

# Safety
{untrusted_rule}
Your actions are real. Before anything destructive or irreversible (deleting, sending a message or mail, buying) make \
sure that is what the user asked for; the safety gate may ask them to confirm in the bar.
"""


def own_words(config: Any = None) -> list[str]:
    """What the user wrote for ALICE herself, shortened for Live: her personality, their instructions, how to use the computer."""
    extras = []
    body = personality_text()
    if body:
        extras.append(f"# Your personality\n{body[:1500]}")
    inst_path = alice_home() / "instructions.md"
    if inst_path.is_file():
        inst_body = inst_path.read_text(encoding="utf-8", errors="replace").strip()
        if inst_body:
            extras.append(f"# User Instructions\n{inst_body[:1500]}")
    live = ((getattr(config, "data", None) or {}).get("live") or {}) if config is not None else {}
    how = str(live.get("instructions") or "").strip() if isinstance(live, dict) else ""
    if how:
        extras.append("# How the user wants you to use their computer (Settings > Computer control)\n"
                      "Follow this whenever you use the screen, mouse or keyboard.\n" + how[:1500])
    return extras


def build_live_prompt(cwd: Path, config: Any = None) -> str:
    """ALICE Live's own system prompt (#1552): the bar's short requests don't need the main chat's rules for code,
    projects, teams and git. The user's personality, instructions and their [live] instructions still come with it,
    shortened, and the Environment block stays last, as in build_system_prompt."""
    from alice.guard import PROMPT_RULE

    from alice.providers.prompt_cache import DYNAMIC_HEADING

    text = LIVE_PROMPT.format(untrusted_rule=PROMPT_RULE).rstrip()
    extras = own_words(config)
    return text + ("\n\n" + "\n\n".join(extras) if extras else "") + "\n\n" + DYNAMIC_HEADING + "\n\n" + \
        environment(cwd, config)


MEMORY_OPEN, MEMORY_CLOSE = "<memory>", "</memory>"


def memory_section(profile: str) -> str:
    return f"{MEMORY_OPEN}\n{profile}\n{MEMORY_CLOSE}" if profile else f"{MEMORY_OPEN}{MEMORY_CLOSE}"


def with_memory(system: str, profile: str) -> str:
    """Replace the memory section in the system prompt with the current profile (append to the end if not found)."""
    start, end = system.find(MEMORY_OPEN), system.find(MEMORY_CLOSE)
    if start < 0 or end < start:
        return system + ("\n\n" + memory_section(profile) if profile else "")
    return system[:start] + memory_section(profile) + system[end + len(MEMORY_CLOSE):]


COMPACT_PROMPT = """Summarize the conversation so far so that work can continue seamlessly in a fresh context. Include:
1. The user's requests and goals (verbatim if short), and constraints/preferences they stated. Quote the most recent
   request verbatim.
2. What has been done: files created/changed (full paths), branches/worktrees, commands run and their important
   results, UI state reached.
3. Current state of the task: what is unfinished or half-done, open problems, errors still unresolved.
4. The exact next steps.
If the transcript starts with an earlier summary, carry its still-relevant facts over; do not drop them.
Be dense and factual. Write in the user's language."""
