"""What ALICE knows about itself and the place it runs in.

Two parts:
  * facts for the system prompt's Environment block (version, OS with its real Windows name, time zone, interface
    language, home city, which features are on, which services are connected). They change rarely, so they sit in the
    dynamic tail of the system prompt and are written again for each new chat (`refresh` in alice/prompts.py).
  * the line at the end of every user message: the local time with the date and the UTC offset (a chat or an app left
    open past midnight used to keep yesterday's date), where the message was written (the phone app: the user is not at
    this computer), the core's mode when it is not normal (flight, quiet, dev), and the model and permission mode when
    a chat starts or they change. It rides on the user's message, which is new anyway, so the prompt cache stays.

Every probe here is best effort: a missing package, a broken config or an unreadable state file leaves that fact out,
never the message.
"""

from __future__ import annotations

import platform
import sys
from datetime import datetime
from typing import Any

DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
# The phone app's messages carry this client name (X-Alice-Client header, alice/app/static/m.js).
PHONE = "phone"
# How long the computer has to be idle before a phone message mentions it (the user is clearly away from it).
IDLE_NOTE_S = 10 * 60
# Core modes worth a word in every message: "normal" is the default and says nothing.
MODE_NOTES = {
    "flight": "flight (a game or simulator is running; notifications are quiet; keep answers short)",
    "quiet": "quiet (notifications are muted)",
    "dev": "development",
}


def windows_name(release: str, version: str, machine: str) -> str:
    """'Windows 11 (build 26100, AMD64)'. platform.release() says '10' on Windows 11 with older Pythons and the
    version string starts with 10.0 on both: only the build number tells them apart (11 starts at build 22000)."""
    parts = version.split(".")
    build = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0  # an odd string: the release name alone
    name = "11" if build >= 22000 else (release or "?")
    return f"Windows {name} (build {build or version}, {machine})"


def os_name() -> str:
    if sys.platform == "win32":
        return windows_name(platform.release(), platform.version(), platform.machine())
    if sys.platform == "darwin":
        mac = platform.mac_ver()[0]
        if mac:
            return f"macOS {mac} ({platform.machine()})"
    return f"{platform.system()} {platform.release()} ({platform.machine()})"


def _aware(now: datetime | None) -> datetime:
    now = now or datetime.now()
    return now if now.tzinfo is not None else now.astimezone()


def utc_offset(now: datetime | None = None) -> str:
    """'UTC+03:00' for the computer's local time zone (or for `now`'s own zone when it has one)."""
    now = _aware(now)
    off = now.utcoffset()
    if off is None:
        return "UTC"
    mins = int(off.total_seconds() // 60)
    sign = "+" if mins >= 0 else "-"
    mins = abs(mins)
    return f"UTC{sign}{mins // 60:02d}:{mins % 60:02d}"


def time_zone(now: datetime | None = None) -> str:
    """'UTC+03:00 (Turkey Standard Time)': the offset, and the zone's name when the OS gives a real one."""
    now = _aware(now)
    name = now.tzname() or ""
    off = utc_offset(now)
    # Some systems only give '+03' as the name: that says nothing the offset doesn't.
    return f"{off} ({name})" if name and any(c.isalpha() for c in name) and name != "UTC" else off


def version() -> str:
    from alice import __version__

    return __version__


def _features(cfg: Any) -> tuple[list[str], list[str]]:
    from alice.features import FEATURES, installed

    on, off = [], []
    for f in FEATURES:
        if f.windows_only and sys.platform != "win32":
            continue
        title = f.title.get("en", f.id)
        try:
            (on if installed(f, cfg) else off).append(title)
        except Exception:  # noqa: BLE001 - one broken probe must not hide the rest
            off.append(title)
    return on, off


def _services() -> list[str]:
    from alice.connect import store

    return sorted(store.names())


def environment_lines(cfg: Any = None, now: datetime | None = None) -> list[str]:
    """Extra lines for the Environment block. Without a config only what needs none."""
    lines = [f"- ALICE version: {version()} (Python {platform.python_version()}, {sys.executable})",
             f"- Time zone: {time_zone(now)}"]
    try:
        from alice.i18n import language

        lines.append(f"- Interface language: {language()}")
    except Exception:  # noqa: BLE001
        pass
    if cfg is None:
        return lines
    city = str((cfg.data.get("brief", {}) or {}).get("city") or "").strip()
    if city:
        lines.append(f"- Home city (from settings, for weather and local questions): {city}")
    try:
        on, off = _features(cfg)
        lines.append(f"- Features on: {', '.join(on) or 'none'}" + (f"; off: {', '.join(off)}" if off else ""))
    except Exception:  # noqa: BLE001
        pass
    try:
        services = _services()
        if services:
            lines.append(f"- Connected services (signed in): {', '.join(services)}")
    except Exception:  # noqa: BLE001
        pass
    return lines


# ------------------------------------------------------------------------------------------------ per message
def clock(now: datetime | None = None) -> str:
    """'saat 14:55, Wed 2026-12-16, UTC+03:00'. It starts with 'saat' like the old stamp: the app strips a trailing
    '[saat ...]' from text it shows (lumiere.js), and tools are not guessed from it."""
    now = now or datetime.now()
    return f"saat {now:%H:%M}, {DAYS[now.weekday()]} {now:%Y-%m-%d}, {utc_offset(now)}"


def core_mode() -> str:
    """The core's mode when it is worth a word, '' otherwise (normal, unknown or the core not running)."""
    try:
        from alice.core.service import read_state

        state = read_state()
    except Exception:  # noqa: BLE001
        return ""
    if not state.get("running"):
        return ""
    mode = str(state.get("mode") or "")
    return MODE_NOTES.get(mode, "")


def _idle_text(seconds: float) -> str:
    mins = int(seconds // 60)
    if mins < 60:
        return f"{mins} min"
    return f"{mins // 60} h {mins % 60} min" if mins % 60 else f"{mins // 60} h"


def source_note(client: str) -> str:
    """Where the message was written, '' for the computer itself (the default)."""
    if client != PHONE:
        return ""
    note = "from the phone"
    try:
        from alice.presence import idle_seconds

        idle = idle_seconds()
    except Exception:  # noqa: BLE001
        idle = None
    if idle is not None and idle >= IDLE_NOTE_S:
        note += f" (this computer has been idle for {_idle_text(idle)})"
    return note


def model_ref(agent: Any) -> str:
    """The model this turn will go to first: the one the router used last for this role, else the first available."""
    router = getattr(agent, "router", None)
    role = getattr(agent, "role", "brain")
    if router is None:
        return ""
    try:
        last = (getattr(router, "last_ref", None) or {}).get(role)
        return str(last or router.first_available(role) or "")
    except Exception:  # noqa: BLE001
        return ""


def message_line(agent: Any, client: str = "", now: datetime | None = None) -> str:
    """The bracketed context line for the end of a user message."""
    parts = [clock(now)]
    src = source_note(client)
    if src:
        parts.append(src)
    mode = core_mode()
    if mode:
        parts.append(f"core mode: {mode}")
    perm = str(getattr(getattr(agent, "permissions", None), "mode", "") or "")
    model = model_ref(agent)
    seen = agent.__dict__.get("_aware_seen")
    shown_in = agent.__dict__.get("_aware_msg")
    # Shown on the first message, when either changes, and again when the message that showed them is gone (the
    # conversation was summarized or reset).
    still_there = shown_in is not None and any(m is shown_in for m in getattr(agent, "messages", ()))
    if (model, perm) != seen or not still_there:
        if model:
            parts.append(f"model: {model}")
        if perm:
            parts.append(f"permission mode: {perm}")
        agent.__dict__["_aware_seen"] = (model, perm)
        agent.__dict__["_aware_pending"] = True
    # ']' would end the bracket early (the app finds the stamp with [^\]]*); '[' is changed too, to keep it readable.
    return "\n\n[" + "; ".join(p.replace("]", ")").replace("[", "(") for p in parts) + "]"


def mark_shown(agent: Any, msg: dict[str, Any]) -> None:
    """Remember the message that carried the model and permission mode (see message_line)."""
    if agent.__dict__.pop("_aware_pending", False):
        agent.__dict__["_aware_msg"] = msg
