"""Give back at once what ALICE isn't using right now: `/free`, for the moment before a game or a local model (#1175).

The idle rules ([resources] in config.toml, alice/resources.py) close each part after some minutes without use. This does
the same for all of them now. What can be given back registers itself with `track()` when it is made, and has a
`give_back()` that answers with one of:

* FREED: closed or unloaded now
* BUSY: something is using it, so it stays
* KEPT: the settings say it is never closed for being idle (0 in [resources])
* "": there was nothing to give back

All of them come back by themselves when they are needed next, exactly as after an idle spell. How much memory that was is
read from the system before and after (alice/resources.py measure), never estimated.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
import weakref
from typing import Any, Callable, TypeVar

from alice.i18n import _

log = logging.getLogger(__name__)
FREED, BUSY, KEPT = "freed", "busy", "kept"
RECENT = 15.0  # s: used this lately, it may be in the middle of something (the panel asks for the browser's picture)
SETTLE = 3.0   # s: closed programs, and the window's browser, get this long to be gone before the second measurement
T = TypeVar("T")

_lock = threading.Lock()
_holders: weakref.WeakSet[Any] = weakref.WeakSet()
_agents: weakref.WeakSet[Any] = weakref.WeakSet()
_one = threading.Lock()  # two at once would measure each other


def track(holder: T) -> T:
    """`holder` can give memory back: it has give_back() and `gives`, the name of what it holds (NAMES)."""
    with _lock:
        _holders.add(holder)
    return holder


def watch(agent: T) -> T:
    """What this agent uses during a turn stays until the turn is over (its `busy` and `busy_from`)."""
    with _lock:
        _agents.add(agent)
    return agent


def in_use(last_used: float) -> bool:
    """Was it used in a turn that still runs, or a moment ago? last_used: time.monotonic()."""
    with _lock:
        agents = list(_agents)
    since = min((a.busy_from for a in agents if a.busy), default=float("inf"))
    return last_used >= min(since, time.monotonic() - RECENT)


def _names() -> dict[str, str]:
    return {"browser": _("the built-in browser"), "mcp": _("MCP servers"), "wake": _("the \"Hey Alice\" model"),
            "voiceprint": _("the voiceprint model"), "speech": _("the local speech recognition model"),
            "voice": _("the local voice"), "hud": _("the on-screen drawings")}


def release_here() -> dict[str, list[str]]:
    """Everything this process holds: {"freed": [...], "busy": [...], "kept": [...]}, each a list of names."""
    from alice import resources

    out: dict[str, list[str]] = {FREED: [], BUSY: [], KEPT: []}
    with _lock:
        holders = list(_holders)
    # a browser before the connections to it: those are only of no use once it is closed
    for h in sorted(holders, key=lambda h: getattr(h, "gives_last", False)):
        try:
            did = h.give_back()
        except Exception:  # noqa: BLE001 - one part that can't be closed must not keep the others
            log.warning("could not give back %s", getattr(h, "gives", h), exc_info=True)
            continue
        if did and h.gives not in out[did]:
            out[did].append(h.gives)
    resources.release_memory()
    return out


def _ask_core() -> dict[str, list[str]] | None:
    """The same in the running core, when this is another process (the terminal). None: there is no other core."""
    from alice.app import host

    try:
        here = json.loads(host.info_path().read_text(encoding="utf-8")).get("pid") == os.getpid()
    except (OSError, ValueError, AttributeError):
        return None
    url = host.read_url()
    if here or not url:
        return None
    parts = urllib.parse.urlsplit(url)
    token = (urllib.parse.parse_qs(parts.query).get("t") or [""])[0]
    req = urllib.request.Request(f"{parts.scheme}://{parts.netloc}/api/system/action",
                                 data=json.dumps({"action": "free_memory", "measure": False}).encode(),
                                 headers={"Content-Type": "application/json", "X-Alice-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 - ALICE's own address on this computer
            answer = json.loads(r.read())
    except (OSError, ValueError):
        log.warning("the core did not give its memory back", exc_info=True)
        return None
    return {k: [str(x) for x in answer.get(k) or []] for k in (FREED, BUSY, KEPT)} if isinstance(answer, dict) else None


def _amount(m: dict[str, Any], part: str = "") -> float:
    """MB held by all of ALICE, or by one part: what only its processes hold, where the system tells."""
    row = m["total"] if not part else next((r for r in m["parts"] if r["part"] == part), None)
    if row is None:
        return 0.0
    return float(row["ram_mb"] if row["private_mb"] is None else row["private_mb"])


def _wait_gone(before: dict[str, Any], seconds: float) -> None:
    """Until the programs that were asked to close have ended, or the time is up (they may be in use and stay)."""
    import psutil

    pids = [p["pid"] for p in before["processes"] if p["part"] in ("browser", "mcp", "window")]
    end = time.monotonic() + seconds
    while time.monotonic() < end and any(psutil.pid_exists(p) for p in pids):
        time.sleep(0.1)


def free_unused(measure: Callable[..., dict[str, Any]] | None = None, settle: float = SETTLE) -> dict[str, Any]:
    """Give back everything ALICE isn't using, here and in the core. {"freed", "busy", "kept", "freed_mb", "vram_mb" (None:
    the system doesn't say), "now_mb", "window_mb" (its window, still open), "text": all of it in words}."""
    if measure is None:
        from alice.resources import measure
    with _one:
        before = measure(cpu_seconds=0)
        did = release_here()
        for k, names in (_ask_core() or {}).items():
            did[k] += [n for n in names if n not in did[k]]
        _wait_gone(before, settle)
        after = measure(cpu_seconds=0)
    vram = [m["total"]["vram_mb"] for m in (before, after)]
    out: dict[str, Any] = {
        **did, "freed_mb": round(_amount(before) - _amount(after)), "now_mb": round(_amount(after)),
        "vram_mb": None if None in vram else round(vram[0] - vram[1]), "window_mb": round(_amount(after, "window"))}
    out["text"] = "\n".join(lines(out))
    return out


def _window_rests() -> bool:
    from alice.app.window import window_idle_close

    return sys.platform == "win32" and window_idle_close() > 0


def lines(r: dict[str, Any]) -> list[str]:
    """The result in words, one sentence or two a line."""
    names = _names()

    def said(which: str) -> str:
        return ", ".join(names.get(n, n) for n in r[which])

    mb, vram = r["freed_mb"], r["vram_mb"] or 0
    if mb >= 1 and vram >= 1:
        out = [_("{mb} MB of memory and {vram} MB of graphics memory are free again. ALICE uses {now} MB now.", mb=mb, vram=vram,
                 now=r["now_mb"])]
    elif mb >= 1:
        out = [_("{mb} MB of memory are free again. ALICE uses {now} MB now.", mb=mb, now=r["now_mb"])]
    elif vram >= 1:
        out = [_("{vram} MB of graphics memory are free again. ALICE uses {now} MB of memory now.", vram=vram, now=r["now_mb"])]
    elif r[FREED]:
        out = [_("No measurable memory came back. ALICE uses {now} MB now.", now=r["now_mb"])]
    else:
        out = [_("There was nothing to give back. ALICE uses {now} MB now.", now=r["now_mb"])]
    if r[FREED]:
        out.append(_("Closed until needed: {what}.", what=said(FREED)))
    if r[BUSY]:
        out.append(_("In use, so it stayed: {what}.", what=said(BUSY)))
    if r[KEPT]:
        out.append(_("Kept in memory because your settings say so: {what}.", what=said(KEPT)))
    if "wake" in r[FREED]:
        out.append(_("\"Hey Alice\" goes on listening: her model comes back when someone speaks, and takes its memory again until it "
                     "has been quiet for a while."))
    if r["window_mb"] >= 1:
        out.append(_("ALICE's window takes {mb} MB while it is open. Minimize it in the next minutes, with the settings closed and nothing "
                     "unsent in it, and that comes back too.", mb=r["window_mb"]) if _window_rests() else
                   _("ALICE's window takes {mb} MB while it is open.", mb=r["window_mb"]))
    return out
