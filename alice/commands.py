"""Slash commands: built-ins + custom commands written by the user.

A custom command is a Markdown file. ~/.alice/commands/ (valid everywhere) or
the project folder's .alice/commands/ (.claude/commands/ is also read, for Claude Code compatibility).

  ~/.alice/commands/review.md:
      ---
      description: Review changes
      ---
      Review the recent changes in this project and list the bugs. Focus: $ARGUMENTS

Typing `/review performans` sends the file body to ALICE as a normal message, with $ARGUMENTS replaced by
"performans" (Turkish for "performance"); the words after the name can be in any language.

A command can also be said in ALICE Live (#1562): `phrases:` in its header lists what to say for it, separated by
commas or `|`. A request to the bar that starts with one of them (case, punctuation and extra spaces don't matter)
runs the command, and the words after the phrase are its $ARGUMENTS:

      ---
      description: Start my morning
      phrases: good morning, günaydın rutini
      ---
      Open my mail and calendar and tell me today's first three things. $ARGUMENTS
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from alice.config import alice_home
from alice.i18n import _

# English; catalog() shows them in the interface language.
BUILTINS: dict[str, str] = {
    "help": "Show the commands",
    "clear": "Clear this conversation",
    "compact": "Summarize the context now",
    "btw": "Ask a side question while a job runs: it doesn't interrupt the job and isn't written into the conversation (/btw <question>)",
    "mode": "Permission mode: plan | ask | auto | yolo",
    "plan": "Switch to plan mode (only reads, writes a plan)",
    "model": "Role chains / pin the model",
    "think": "Thinking level: off | low | medium | high | xhigh | max | default, or mode+effort such as on+high (a role "
             "can be given: /think brain off; also /effort)",
    "rewind": "Rewind to the previous message, files included (also /undo)",
    "usage": "Today's requests and token usage (also /cost, /stats)",
    "cwd": "Show/change the working folder (also /cd)",
    "tools": "List of tools",
    "mcp": "Connected MCP servers and their tools",
    "init": "Create an ALICE.md instruction file for this project",
    "memory": "Show the lasting memory",
    "kurul": "Ask the review council about something: the critic, advocate, checker and experts debate and vote",
    "review": "Review the changes (git diff, or a given PR/branch) for bugs and risks; /review deep: separate reviewer "
              "agents (performance, tests and docs are possible too)",
    "security-review": "Look for security holes in the changes (leaked secrets, injection, authorization, unsafe commands)",
    # Taken from Claude Code's command list (code.claude.com/docs/en/commands), where ALICE has the same thing to do.
    "simplify": "Clean up the changed code: reuse, simpler logic, less duplication (it changes the files; /review only "
                "reports)",
    "deep-research": "Research a question on the web with up to 40 agents: several angles, every claim checked twice, a report "
                     "with sources (/deep-research <question>)",
    "copy": "Copy ALICE's last reply (/copy 2: the one before it)",
    "export": "Save this chat as a Markdown file",
    "rename": "Rename this chat (/rename <name>)",
    "resume": "Open a past chat (also /sessions)",
    "status": "Version, model, permission mode, folder and context of this chat",
    "context": "How full the model's context is, and when it is summarized",
    "diff": "The files ALICE changed in this chat, with their changes",
    "recap": "A short summary of where this chat is",
    "stop": "Stop the running job",
    "doctor": "Check the setup: models, keys, optional packages",
    "config": "Open the settings (also /settings)",
    "permissions": "Permission rules and modes",
    "tasks": "Background tasks and the approval box",
    "theme": "Theme: light | dark | system",
    "update": "Check for a new version (/update apply in the terminal)",
}

# Other names for a command, as Claude Code has them: typed in full they run the command, the list shows only the
# command itself (its description names them).
ALIASES: dict[str, str] = {
    "cost": "usage", "stats": "usage", "undo": "rewind", "checkpoint": "rewind", "effort": "think", "cd": "cwd",
    "settings": "config", "quit": "exit",
}


def canonical(name: str) -> str:
    """The command an alias stands for (lower case); any other name as it is, in lower case."""
    name = name.lower()
    return ALIASES.get(name, name)

# If the user has a custom command with the same name, theirs wins (old ~/.alice/commands/review.md files keep working).
OVERRIDABLE = {"review", "security-review", "simplify"}

REVIEW_PROMPT = (
    "Do a code review. Scope: {target}. First find the change: look at status and diff with the git tool (if the scope "
    "is a PR or a branch, follow that); read the relevant parts of the changed files. Report only REAL problems: wrong "
    "logic, edge cases, race conditions, broken calls, missing error handling, behavior the tests miss. For each "
    "finding: file:line, what is wrong, which input breaks it, the suggested fix. Order by severity (critical, major, "
    "minor). Put style tastes and guesses you're unsure of under a separate 'maybe' heading. Do NOT change anything; "
    "only report. Write the report in the user's language."
)
# /review deep|derin|performans|test ...: run the code_review tool with that focus, using independent agent(s).
DEEP_WORDS = {"deep": "deep", "derin": "deep", "performance": "performance", "performans": "performance",
              "tests": "tests", "test": "tests", "docs": "docs", "doküman": "docs", "dokuman": "docs"}
TOOL_REVIEW_PROMPT = (
    "Run the code_review tool with focus={focus}. Scope: {target} (if a PR number is given, pass target=pr and "
    "number). Show me the findings in order of severity; do NOT change anything, fix things when I ask. Answer in "
    "the user's language."
)
SECURITY_PROMPT = (
    "Do a security review. Scope: {target}. Find the change with the git tool and read the changed code. Look for: "
    "keys and passwords that got into the code/commit, command/SQL/path injection, untrusted input reaching a shell or "
    "eval, missing authorization checks, unsafe deserialization, turning off TLS verification, logging sensitive "
    "data, content from outside being treated as instructions. For each finding: file:line, the attack scenario "
    "(who, with what input, what they get), severity (critical/high/medium/low), the fix. If there are no findings, say "
    "'no findings' plainly. Do NOT change anything. Write the report in the user's language."
)

SIMPLIFY_PROMPT = (
    "Clean up the changed code. Scope: {target}. Find the change with the git tool and read the changed code and "
    "what it calls. Look for: code that repeats something the project already has (reuse it), logic that can be "
    "simpler, dead code, needless copies or work done twice, names that hide what a thing is. Keep the behavior "
    "exactly the same and leave bugs and style tastes alone (/review is for bugs). Make the changes, run the tests "
    "that cover them, then list what you changed and why, in the user's language."
)


def builtin_prompt(text: str) -> str | None:
    """Built-in commands sent to the model as a message (/init, /kurul, /review, /security-review, /simplify); else
    None."""
    name, args = _split(text.strip())
    name = name.lower()
    if name == "init":
        return INIT_PROMPT
    if name == "kurul":
        return council_prompt(args)
    if name == "review":
        words = args.split()
        focus = next((DEEP_WORDS[w.lower()] for w in words if w.lower() in DEEP_WORDS), "")
        if focus:
            rest = " ".join(w for w in words if w.lower() not in DEEP_WORDS)
            return TOOL_REVIEW_PROMPT.format(focus=focus, target=rest or "local changes (target=local)")
    if name == "deep-research":
        return RESEARCH_PROMPT.format(question=args or "what we last talked about in this conversation")
    if name == "simplify":
        return SIMPLIFY_PROMPT.format(target=args or "the uncommitted changes in the working folder, or the last "
                                                     "commit if there are none")
    if name in ("review", "security-review"):
        target = args or "the uncommitted changes in the working folder, or the last commit if there are none"
        return (REVIEW_PROMPT if name == "review" else SECURITY_PROMPT).format(target=target)
    return None


RESEARCH_PROMPT = (
    "Research this thoroughly: {question}\n\n"
    "First check whether the question is specific enough to research. If the answer depends on something I haven't said "
    "(for 'which one should I buy': the budget, what it is for, the country), ask me 2 or 3 short questions with ask_user "
    "and work the answers into the question. Don't ask about what you know from this chat or from memory. Then call the "
    "workflow tool with name='deep-research' and args={{\"question\": the full question, \"language\": my language}}; "
    "this command is my request for the many agents. It takes some minutes; its result comes as a message.\n"
    "When it is there: the answer first, then the findings with how sure each is and a link to its sources, then what is "
    "disputed or stays open. Name claims that were refuted if I am likely to meet them elsewhere. If it says that checks or "
    "pages failed, say so; don't fill the gap from memory."
)

INIT_PROMPT = (
    "Study the project in this folder (structure, languages, build/test commands, important files, code style) and "
    "create a short, dense instruction file named ALICE.md at the project root. Write everything an agent that works "
    "on this project in the future will need: how to run it, how to test it, the folder structure, rules to watch. "
    "Build on the README and on existing ALICE.md/CLAUDE.md/AGENTS.md files if there are any; don't repeat them."
)


def council_prompt(args: str) -> str:
    """/kurul <topic>: the message that asks the review council about the topic."""
    topic = args.strip() or "the topic or change we last talked about in this conversation"
    return (f"Ask the review council about this (council tool; critical=true if the topic is critical): {topic}\n\n"
            "Summarize briefly for me the council's decision, the verified findings and who defended what and why. "
            "Answer in the user's language.")


@dataclass
class CustomCommand:
    name: str
    description: str
    body: str
    path: Path
    phrases: list[str] = field(default_factory=list)  # what to say for it in ALICE Live (#1562)

    def expand(self, args: str) -> str:
        if "$ARGUMENTS" in self.body:
            return self.body.replace("$ARGUMENTS", args)
        return self.body + (f"\n\n{args}" if args else "")


def _parse(path: Path) -> CustomCommand:
    text = path.read_text(encoding="utf-8", errors="replace")
    desc = ""
    phrases: list[str] = []
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            for line in text[3:end].splitlines():
                k, _sep, v = line.partition(":")
                if k.strip() == "description":
                    desc = v.strip()
                elif k.strip() == "phrases":
                    phrases = [p.strip().strip("\"'") for p in re.split(r"[,|]", v)]
            text = text[end + 4:]
    body = text.strip()
    if not desc:
        desc = body.splitlines()[0][:80] if body else ""
    return CustomCommand(path.stem.lower(), desc, body, path, [p for p in phrases if norm_phrase(p)][:10])


def load_custom(cwd: Path) -> dict[str, CustomCommand]:
    out: dict[str, CustomCommand] = {}
    # Later entries overwrite earlier ones: project commands take priority over personal commands.
    for d in (alice_home() / "commands", cwd / ".claude" / "commands", cwd / ".alice" / "commands"):
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.md")):
            try:
                cmd = _parse(f)
            except OSError:
                continue
            if cmd.name not in BUILTINS or cmd.name in OVERRIDABLE:
                out[cmd.name] = cmd
    return out


def catalog(cwd: Path) -> list[dict[str, str]]:
    custom = load_custom(cwd)
    items = [{"name": n, "description": _(d), "kind": "builtin"} for n, d in BUILTINS.items() if n not in custom]
    items += [{"name": c.name, "description": c.description, "kind": "custom"} for c in custom.values()]
    return items


def expand_custom(text: str, cwd: Path) -> str | None:
    """If '/name args' is a custom command, return the expanded message; otherwise None."""
    if not text.startswith("/"):
        return None
    name, args = _split(text)
    cmd = load_custom(cwd).get(name.lower())
    return cmd.expand(args) if cmd else None


def norm_phrase(text: str) -> str:
    """Words only, lower case, one space between them: "Günaydın, rutini!" and "günaydın rutini" are the same. The
    Turkish dotted capital İ lowers to i (not i plus a combining dot), and ı counts as i, since a capital I lowers to
    i in Python and speech-to-text writes either: "GÜNAYDIN" matches "günaydın"."""
    text = unicodedata.normalize("NFC", str(text or "")).replace("İ", "i")
    words = re.findall(r"[\w']+", text.lower().replace("ı", "i"))
    return " ".join(w.strip("'") for w in words if w.strip("'"))


def match_phrase(text: str, cwd: Path) -> tuple[CustomCommand, str] | None:
    """A request said to ALICE Live that starts with one of a custom command's phrases: (the command, the words after
    the phrase). The longest matching phrase wins; a phrase only matches whole words."""
    said = norm_phrase(text)
    if not said:
        return None
    best: tuple[int, CustomCommand, str] | None = None
    for cmd in load_custom(cwd).values():
        for p in cmd.phrases:
            n = norm_phrase(p)
            if n and (said == n or said.startswith(n + " ")) and (best is None or len(n) > best[0]):
                # the words after the phrase as they were said (their case and punctuation), not normalized
                rest = str(text).split()[len(n.split()):]
                best = (len(n), cmd, " ".join(rest).lstrip(",.;:!?-– ").strip())
    return (best[1], best[2]) if best else None


def _split(text: str) -> tuple[str, str]:
    """'/name args' -> (name, args). The name ends at the first space or at the end of the line:
    "/kurul\\nkonu" (Shift+Enter). It used to split only at a space, so the name became "kurul\\nkonu" and
    "bilinmeyen komut" ("unknown command") was reported."""
    parts = text[1:].split(None, 1)
    return (parts[0] if parts else ""), (parts[1].strip() if len(parts) > 1 else "")
