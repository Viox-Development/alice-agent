"""What ALICE can do where she runs for this person, in one table.

She runs on a computer of theirs ("pc"), or for a browser in a small computer of their own on the account server ("web",
alice/account/web.py): Linux without a screen, their own files, commands and background work, nobody at the machine. The
account's cloud chats (ALICE_HOST=cloud, alice/tools/placement.py) are something else: many accounts, no machine of
their own.

Everybody asks here: the model's tool list, the core, the pages (GET /api/hello and /api/state: "place" and "missing").
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from alice import hosts

if TYPE_CHECKING:
    from alice.tools.base import Tool

# ---------------------------------------------------------------------------------------------------- for the pages
# What isn't there on the web, and why: the reasons are names, and alice/app/static/place.js has the words for each.
MISSING_ON_WEB: dict[str, str] = {
    "screen": "screen", "live": "screen", "computer_control": "screen", "timeline": "screen",
    "hey_alice": "hey", "voiceprint": "hey", "core_voice": "speaker", "welcome": "speaker",
    "hotkeys": "hotkey", "quick_bar": "hotkey", "hud": "desktop", "desktop_notifications": "desktop",
    "folders": "folder", "games": "game", "pc_metrics": "metrics", "local_models": "model",
    "subscriptions": "subscription", "autostart": "setting", "updates": "setting", "pc_sync": "setting",
    "phone_lan": "wifi",
}

# ------------------------------------------------------------------------------------------------------ for the model
# tools/placement.py says which tools need a person's own computer. These of them need only a computer, and work on the
# container's own disk or in a browser of its own.
WEB_TOOLS = frozenset({"find_files", "projects", "report"})
BROWSER_TOOLS = frozenset({"browser", "preview"})  # where the image has a Chromium
# What runs programs, for an account whose server owner hasn't allowed that (set_limited()).
COMMAND_TOOLS = frozenset({
    "run_command", "process_output", "process_stop", "process_wait", "process_kill", "process_list", "test_run", "git",
    "code_review", "code_intel", "monitor", "hooks", "make_tool", "mcp_resources", "browser", "preview",
})

# ------------------------------------------------------------------------------------------------------- for the core
# What of the core's work runs where. Feeds, rules, schedules, tasks, mail, memory care and watched pull requests aren't
# listed: they run everywhere.
CORE: dict[str, frozenset[str]] = {
    **dict.fromkeys(("pc_monitor", "watch_export", "net_watch", "phone_watch", "game_health", "update", "account_sync",
                     "greeting", "voice_latency", "weekly", "anticipation", "morning", "hud", "clipboard", "worktree_cleanup"), frozenset({"pc"})),
    "kairos": frozenset({"pc", hosts.WEB}),
    "night": frozenset({"pc", hosts.WEB}),
}

# Buttons of the pages that change ALICE's own installation, or this machine: (panel, action): whose they are. The
# panels are the last part but one of the address (/api/<panel>/action).
SERVERS, THEIRS = "server", "setting"
REFUSED: dict[tuple[str, str], str] = {
    **dict.fromkeys((("features", "install"), ("features", "apply"), ("system", "start"), ("system", "stop"),
                     ("system", "restart"), ("system", "install")), SERVERS),
    **dict.fromkeys((("system", "autostart"), ("system", "voice"), ("system", "mic_test"), ("setup", "phone_enable"),
                     ("setup", "phone_new_token"), ("setup", "dcs_install"), ("setup", "dcs_kneeboard"),
                     ("setup", "shortcut")), THEIRS),
    # A ChatGPT sign-in waits for a browser on this machine, and a hosted app needs OpenAI's word for it.
    ("setup", "chatgpt_login"): "subscription",
}

_limited = False


def set_limited(on: bool) -> None:
    """This ALICE may not run programs: the server's owner hasn't allowed it for the account. alice/app/inside.py also
    takes the ability itself away; this keeps what would fail out of the lists."""
    global _limited
    _limited = on


def is_limited() -> bool:
    return _limited


def core_runs(what: str, where: str) -> bool:
    return where in CORE[what]


@lru_cache(1)
def _has_browser() -> bool:
    from alice.app.builtin_browser import find_chromium

    try:
        return find_chromium() is not None
    except OSError:  # it looks by running programs, which may be forbidden here
        return False


def missing() -> dict[str, str]:
    """{feature: reason} for the pages. Nothing on a computer."""
    if hosts.place() != hosts.WEB:
        return {}
    out = dict(MISSING_ON_WEB)
    if _limited:
        out["commands"] = out["memory"] = "commands"  # the memory vault's engine is a program too
    if _limited or not _has_browser():
        out["browser"] = "browser"
    return out


def gives(tool: Tool) -> bool:
    """May the model have this built-in tool here?"""
    from alice.tools.base import ANYWHERE
    from alice.tools.placement import place

    if hosts.place() != hosts.WEB:
        return True
    if _limited and tool.name in COMMAND_TOOLS:
        return False
    return place(tool) == ANYWHERE or tool.name in WEB_TOOLS or (tool.name in BROWSER_TOOLS and _has_browser())


def tools(found: Iterable[Tool]) -> list[Tool]:
    return [t for t in found if gives(t)]


_ON_PC = "directly on the user's own computer with full access to its files, shell, screen, mouse, keyboard, windows and web browser."
_ON_WEB = ("on ALICE's server, in a small Linux computer that is the user's own, with full access to its files. It has no "
           "screen; the user is in a web browser somewhere else.")


def here(prompt: str) -> str:
    """The system prompt's first sentence, true for where she runs."""
    return prompt.replace(_ON_PC, _ON_WEB, 1) if hosts.place() == hosts.WEB else prompt


def words() -> str:
    """For the system prompt's Environment block: where she is, so that she says what needs their computer. "" on one."""
    if hosts.place() != hosts.WEB:
        return ""
    line = ("- Place: the user talks to you in a web browser, and you run on ALICE's server, in a Linux computer of their "
            "own without a screen. Files and commands here are on that computer, not on theirs; give them files with "
            "send_file. Their own computer is out of your reach: its screen, mouse and keyboard, windows, programs, "
            "games, folders, sound and \"Hey Alice\". When a request needs it, say in one sentence that it needs ALICE "
            "installed on their computer, and offer what you can do here instead.\n"
            "- Nobody has a terminal or root here: sudo and apt don't work, for the user neither. Install what is missing "
            "yourself, without asking the user to: pip install, uv, npm install -g (they go into the user's own folder; "
            "imageio-ffmpeg brings an ffmpeg). Leave the user no step on this computer (a command, config.toml, .env): "
            "only an API key and signing in to a service are theirs, in Settings, Connections.")
    if _limited:
        line += (" You can't run commands or programs here either: the owner of this server hasn't allowed it for this "
                 "account yet. Say so when a request needs it.")
    return line


def refusal(panel: str, action: str) -> dict[str, Any] | None:
    """The answer to a button that isn't theirs to press here, or None."""
    from alice.i18n import _

    reason = REFUSED.get((panel, action)) if hosts.place() == hosts.WEB else None
    if reason is None:
        return None
    return {"ok": False, "code": "needs_pc" if reason != SERVERS else SERVERS, "reason": reason, "error": {
        SERVERS: _("Whoever runs this server takes care of that."),
        THEIRS: _("This is a setting of ALICE on your own computer. Open it there."),
        "subscription": _("This subscription can only be used by ALICE on your own computer. Here, add an API key.")}[reason]}


def way(command: str) -> str:
    """Where the person connects a service: this command on a computer, a page where nobody has a terminal."""
    from alice.i18n import _

    return _("Settings, Connections, Services") if hosts.place() == hosts.WEB else command


def no_github_key() -> str:
    from alice.i18n import _

    return _("No GitHub key yet. Make a token with access to your repositories (github.com/settings/tokens) and paste it "
             "in Settings, Connections, Services, under Other services.")


def needs(feature: str) -> dict[str, str]:
    """{"needs": reason} for something in a list (a task's template) that only a computer of theirs can do."""
    reason = missing().get(feature)
    return {"needs": reason} if reason else {}


def view() -> dict[str, Any]:
    return {"place": hosts.place(), "missing": missing()}
