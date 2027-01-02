"""Which settings belong to the account and which to this machine (#1050).

A cloud chat runs on the server and a PC chat runs on the PC, but both belong to one account. Account settings (how
ALICE talks and thinks: models, roles, routing, notifications, GitHub habits) are shared by every host of the account
and will sync. Host settings stay on the machine they were set on: hardware and devices, local servers and ports,
folders, plugins, and every switch that makes the machine safer or less safe.

Security rule: a setting that decides what may run on a machine (permissions, sandbox, plugins, confirmations) is a
host setting, so a compromised server can never loosen a PC's safety through sync.

Anything not listed here (a new section, a hand-written key) counts as a host setting until it is added, which is
the safe default: it is simply not synced.
"""

from __future__ import annotations

from typing import Any

ACCOUNT, HOST = "account", "host"

# Sections shared by every host of the account. A dotted name covers its sub-tables ("providers" covers
# "providers.gemini").
ACCOUNT_SECTIONS = frozenset({
    "agent", "notify", "gmail", "memory", "images", "brief", "thinking", "roles", "decider", "reflex", "routing", "providers",
    "models", "connect", "buddy", "github",
})

# Sections that stay on the machine they were set on.
HOST_SECTIONS = frozenset({
    "core", "permissions", "plugins", "voice", "sims", "night", "anticipate", "timeline", "hud", "watch", "phone",
    "android", "samsung_tv", "modem", "quick", "app", "live", "cliproxy", "update", "greeting", "kairos", "resources",
    # the double-Esc kill switch (#1378) is about the keyboard of this machine
    "safety",
    # screen control rollout switches (#1383): a regression is about this machine's OS, so they are not synced
    "computer_use",
    # Drive mode (#1375): this machine's mouse and keyboard, and the user's pointer at it
    "drive",
    # Local model servers: the address means this machine.
    "providers.ollama", "providers.cliproxy",
    # Model call traces (#1779) are local only: turning them on on one machine records nothing on another.
    "traces",
})

# Keys inside account sections that still stay on the machine.
HOST_KEYS = frozenset({
    # safety switches (see the security rule above)
    "agent.permission_mode", "agent.app_permission_mode", "agent.default_permission_mode",
    "agent.confirm_outward", "agent.http_hooks", "agent.child_permissions", "agent.taint_guard",
    "agent.sandbox", "agent.sandbox_network", "agent.background_commands",
    # this machine's browser
    "agent.browser_headless", "agent.browser_executable", "agent.browser_cdp", "agent.browser_bridge_port",
    "agent.browser_ext_port",
    # folders on this machine
    "images.folder", "github.clone_dir", "connect.paths",
})


def scope(path: str | tuple[str, ...]) -> str:
    """ACCOUNT or HOST for a section or a key, given as "section.key" or as a tuple of names (use a tuple when a
    name has a dot in it, like a model id)."""
    parts = tuple(path.split(".")) if isinstance(path, str) else tuple(path)
    for n in range(len(parts), 0, -1):
        name = ".".join(parts[:n])
        if name in HOST_KEYS or name in HOST_SECTIONS:
            return HOST
        if name in ACCOUNT_SECTIONS:
            return ACCOUNT
    return HOST


def split(data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Split a config dict into (account settings, host settings), keeping the nesting. Every value lands in
    exactly one of the two."""
    account: dict[str, Any] = {}
    host: dict[str, Any] = {}

    def walk(node: dict[str, Any], parts: tuple[str, ...]) -> None:
        for key, value in node.items():
            here = parts + (str(key),)
            if isinstance(value, dict) and value:
                walk(value, here)
                continue
            target = account if scope(here) == ACCOUNT else host
            for name in here[:-1]:
                target = target.setdefault(name, {})
            target[here[-1]] = value

    walk(data, ())
    return account, host
