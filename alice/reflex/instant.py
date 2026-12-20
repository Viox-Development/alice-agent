"""Instant-command fast path (issue #1357): unambiguous one-step commands run with zero model calls.

"scroll down", "next tab", "open Notepad", "switch to Chrome", "volume up", "what window is active" are fully
determined by their words. Sending them through the screen agent costs a decision-engine round-trip per step
(~0.5-2 s) for an action the code already knows. `match_instant_command` recognises them with a strict,
high-precision grammar (English and Turkish); anything else, however close ("open the report inside Notion and
delete row 2"), returns None and goes to the planner/reflex loop as before. A false trigger is worse than a miss, so
the matcher refuses on any sign of a second job, a qualifier or a destructive word.

`run_instant` executes a plan under the active execution mode:

- ``guide``: acting commands are refused (Guide mode never touches the screen); read-only queries still answer;
- ``dry_run``: nothing is sent, the plan is only described;
- irreversible commands (``close tab``) still go through the safety gate: without ``allow_irreversible`` they stop
  at ``needs_confirmation``, exactly like the screen agent's irreversible-button gate.

Each run writes a Six Clocks row (task type ``instant``) with ``llm_calls == 0``.
"""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass
from typing import Any, Callable

# Words that mean the request is more than one unambiguous step: conjunctions, sequencing, qualifiers and anything
# destructive or content-bearing. If one appears, the fast path stays out of it.
_COMPOUND = re.compile(
    r"(,|;|\band\b|\bthen\b|\balso\b|\bafter\b|\bbefore\b|\binside\b|\bin the\b|\bwith\b|\bfrom\b|\bto the\b|"
    r"\bdelete\b|\bremove\b|\bsend\b|\btype\b|\bwrite\b|\bsave\b|\bclick\b|\bfind\b|\bsearch\b|\brow\b|\bfile\b|"
    r"\bve\b|\bsonra\b|\bardından\b|\biçinde\b|\biçindeki\b|\bile\b|\bsil\b|\bgönder\b|\byaz\b|\bkaydet\b|"
    r"\btıkla\b|\bara\b|\bbul\b|\bdosya)", re.I)
_POLITE = re.compile(r"^(please|lütfen|alice)[,\s]+|[,\s]+(please|lütfen)$|[.!]+$", re.I)
_MAX_NAME_WORDS = 3

_IS_MAC = sys.platform == "darwin"
_MOD = "command" if _IS_MAC else "ctrl"


@dataclass(frozen=True)
class InstantPlan:
    """What an instant command does. kind: scroll | key | open | focus | query."""

    kind: str
    arg: str = ""  # scroll direction, key combination, app name or window title
    label: str = ""  # readable name of the command ("next tab")
    mutating: bool = True  # changes what is on screen (queries do not)
    irreversible: bool = False  # cannot be taken back (close tab): needs the user's explicit ask

    def describe(self) -> str:
        if self.kind == "scroll":
            return f"scroll {self.arg}"
        if self.kind == "key":
            return f"{self.label} ({self.arg})"
        if self.kind == "open":
            return f"open {self.arg}"
        if self.kind == "focus":
            return f"bring '{self.arg}' to the front"
        return self.label


@dataclass
class InstantResult:
    status: str  # done | acted | needs_confirmation | refused | preview | error
    detail: str
    plan: InstantPlan
    llm_calls: int = 0
    first_action_ms: float | None = None

    def report(self) -> str:
        return f"instant command ({self.plan.describe()}): {self.status}: {self.detail} [0 model calls]"


def _clean(text: str) -> str:
    t = " ".join((text or "").replace("’", "'").split())
    for _ in range(3):
        t = _POLITE.sub("", t).strip()
    return t


_SCROLL = [
    (re.compile(r"^(scroll|kaydır)$", re.I), "down"),
    (re.compile(r"^scroll (down|up|left|right)$", re.I), None),
    (re.compile(r"^(aşağı|yukarı|sola|sağa) (kaydır|in|çık)$", re.I), None),
    (re.compile(r"^(kaydır) (aşağı|yukarı|sola|sağa)$", re.I), None),
]
_TR_DIR = {"aşağı": "down", "yukarı": "up", "sola": "left", "sağa": "right"}

_KEYS: list[tuple[re.Pattern[str], str, str, bool]] = [
    # pattern, key combination, label, irreversible
    (re.compile(r"^(page down|pagedown|sayfa aşağı)$", re.I), "pagedown", "page down", False),
    (re.compile(r"^(page up|pageup|sayfa yukarı)$", re.I), "pageup", "page up", False),
    (re.compile(r"^(next tab|switch to the next tab|go to the next tab|sonraki sekme(ye geç)?)$", re.I),
     "ctrl+tab", "next tab", False),
    (re.compile(r"^(prev|previous|last) tab$|^(switch to|go to) the previous tab$|^önceki sekme(ye (geç|dön))?$",
                re.I), "ctrl+shift+tab", "previous tab", False),
    (re.compile(r"^(new tab|open a new tab|yeni sekme( aç)?)$", re.I), f"{_MOD}+t", "new tab", False),
    (re.compile(r"^(close (this |the )?tab|sekmeyi kapat|bu sekmeyi kapat)$", re.I), f"{_MOD}+w", "close tab", True),
    (re.compile(r"^(volume up|turn (the )?volume up|sesi (aç|artır|yükselt))$", re.I), "volumeup", "volume up", False),
    (re.compile(r"^(volume down|turn (the )?volume down|sesi (kıs|azalt))$", re.I), "volumedown", "volume down",
     False),
    (re.compile(r"^(mute|unmute|sesi kapat)$", re.I), "volumemute", "mute", False),
]

_QUERY = re.compile(r"^(what|which) (window|app|application) is (active|open|in front|focused)\??$|"
                    r"^(hangi|ne) (pencere|uygulama) (aktif|açık|önde)\??$|^(aktif|önde(ki)?) pencere (ne|hangisi)\??$",
                    re.I)

_OPEN_EN = re.compile(r"^(open|launch) (?P<name>.+)$", re.I)
_OPEN_TR = re.compile(r"^(?P<name>.+?)(['](y[iıuü]|n[iıuü]|[iıuü]))? ?(aç|başlat|çalıştır)$", re.I)
_FOCUS_EN = re.compile(r"^(switch to|focus( on)?|bring up) (?P<name>.+)$", re.I)
_FOCUS_TR = re.compile(r"^(?P<name>.+?)(['](y[ae]|n[ae]|[ae]))? ?(geç|dön)$", re.I)
# Article / filler words that may precede an app name ("open the calculator", "switch to my browser").
_LEADING = re.compile(r"^(the|my|an?|uygulama(sı)?) ", re.I)
_NAME_OK = re.compile(r"^[\w .+#&-]+$")
_GENERIC = {"it", "this", "that", "window", "app", "application", "program", "tab", "page", "bunu", "şunu", "onu",
            "pencere", "uygulama", "sekme", "sayfa", "here", "there", "pencereyi", "sekmeyi", "sayfayı", "dosyayı",
            "menüyü", "ayarları", "geri", "ileri", "başa", "sona", "eve", "yukarı", "aşağı", "settings", "menu",
            "back", "home", "ayarlar", "menü", "seçenekler", "tercihler", "options", "preferences"}


def _app_name(raw: str) -> str | None:
    name = _LEADING.sub("", raw.strip(" '\"")).strip()
    name = re.sub(r" (app|application|uygulaması|uygulamasını|programı|programını)$", "", name, flags=re.I).strip()
    if not name or not _NAME_OK.match(name) or len(name.split()) > _MAX_NAME_WORDS:
        return None
    if name.lower() in _GENERIC:
        return None
    return name


def match_instant_command(text: str) -> InstantPlan | None:
    """The instant plan for an unambiguous one-step command, or None (the request goes to the planner)."""
    t = _clean(text)
    if not t or len(t) > 60 or len(t.split()) > 6:
        return None
    if _QUERY.match(t):
        return InstantPlan("query", "", "active window", mutating=False)
    for rx, direction in _SCROLL:
        m = rx.match(t)
        if m:
            if direction is None:
                word = next(g for g in m.groups() if g and g.lower() not in ("scroll", "kaydır", "in", "çık"))
                direction = _TR_DIR.get(word.lower(), word.lower())
            return InstantPlan("scroll", direction, f"scroll {direction}")
    for rx, combo, label, irreversible in _KEYS:
        if rx.match(t):
            return InstantPlan("key", combo, label, irreversible=irreversible)
    if _COMPOUND.search(t):
        return None  # a second job or a qualifier: the planner decides
    for rx, kind in ((_OPEN_EN, "open"), (_FOCUS_EN, "focus"), (_OPEN_TR, "open"), (_FOCUS_TR, "focus")):
        m = rx.match(t)
        if m:
            name = _app_name(m.group("name"))
            if name is None:
                return None
            return InstantPlan(kind, name, f"{kind} {name}")
    return None


# ------------------------------------------------------------------ resolution
def _open_windows() -> list[str]:
    try:
        from alice.tools.desktop import list_windows

        return [w for w in list_windows() if w.strip()]
    except Exception:  # noqa: BLE001 - no window list: nothing resolves
        return []


def known_app(name: str) -> bool:
    """Is `name` an app this machine can open, known without a slow lookup? The Start-menu list counts only once it is
    cached (building it runs PowerShell for seconds); then the PATH, macOS /Applications, and open windows."""
    import shutil
    from pathlib import Path

    try:
        from alice.tools import desktop

        if getattr(desktop, "_START_APPS", None) and desktop.match_start_app(name):
            return True
    except Exception:  # noqa: BLE001
        pass
    if shutil.which(name) or shutil.which(name.lower()):
        return True
    if _IS_MAC and Path("/Applications", f"{name}.app").exists():
        return True
    return any(name.lower() in w.lower() for w in _open_windows())


def resolvable(plan: InstantPlan, *, windows: list[str] | None = None,
               app_known: Callable[[str], bool] | None = None) -> bool:
    """Can this plan run without guessing? "open X" / "switch to X" in a reflex goal often name something inside a
    window ("open Privacy", "Ayarlar'ı aç"), so they take the fast path only when X is a real app or an open window;
    otherwise the screen agent looks for it on screen."""
    if plan.kind == "focus":
        wins = _open_windows() if windows is None else windows
        return any(plan.arg.lower() in w.lower() for w in wins)
    if plan.kind == "open":
        return bool((app_known or known_app)(plan.arg))
    return True


# ------------------------------------------------------------------ execution
def _default_actions() -> dict[str, Callable[..., Any]]:
    def scroll(direction: str) -> None:
        from alice.tools.computer import _pyautogui

        pg = _pyautogui()
        if direction in ("left", "right"):
            pg.hscroll(-600 if direction == "left" else 600)
        else:
            pg.scroll(-600 if direction == "down" else 600)

    def key(combo: str) -> None:
        from alice.tools.computer import press_keys

        press_keys(combo)

    def open_app(name: str) -> str:
        from alice.tools.desktop import open_app as _open

        return _open(name)

    def focus(name: str) -> str:
        from alice.tools.desktop import focus_window

        return focus_window(name)

    def active() -> str:
        from alice.tools.desktop import active_title

        return active_title()

    return {"scroll": scroll, "key": key, "open": open_app, "focus": focus, "active": active}


def run_instant(plan: InstantPlan, *, mode: str = "drive", allow_irreversible: bool = False, title: str | None = None,
                actions: dict[str, Callable[..., Any]] | None = None, trace_dir: Any = None,
                goal: str = "") -> InstantResult:
    """Execute an instant plan with zero model calls. `actions` replaces the OS calls (tests, other backends)."""
    from alice.telemetry.clocks import SixClocksTracker, exception_status

    acts = {**_default_actions(), **(actions or {})}
    clocks = SixClocksTracker("instant", goal or plan.describe(), trace_dir=trace_dir)
    clocks.mark_intent()  # a deterministic route: no model tier, no call counted
    t0 = time.perf_counter()

    def finish(res: InstantResult) -> InstantResult:
        clocks.add_step(1, ms=(time.perf_counter() - t0) * 1000, action=plan.kind, item=plan.arg, mode=mode,
                        outcome="verified" if res.status == "done" else res.status)
        clocks.finalize(status={"done": "verified", "acted": "unverified", "preview": "unverified",
                                "needs_confirmation": "needs_confirmation", "refused": "stopped"}.get(res.status, "failed"),
                        error=res.detail if res.status == "error" else "", meta={"instant": plan.describe()})
        return res

    try:
        mode = (mode or "drive").strip().lower()
        if plan.mutating and mode == "guide":
            return finish(InstantResult("refused", "guide mode: ALICE only shows, it does not act on the screen", plan))
        if plan.irreversible and not allow_irreversible:
            return finish(InstantResult("needs_confirmation", f"'{plan.label}' cannot be undone; ask the user first",
                                        plan))
        if plan.mutating and mode in ("dry_run", "dry-run", "preview"):
            return finish(InstantResult("preview", f"would {plan.describe()} (dry run: nothing was sent)", plan))
        if plan.kind == "query":
            title_now = str(acts["active"]() or "")
            clocks.mark_verified_done()
            return finish(InstantResult("done", f"the active window is '{title_now}'" if title_now
                                        else "no active window could be read", plan))
        if title and plan.kind in ("scroll", "key"):
            acts["focus"](title)  # keys and the wheel go to the foreground window: the one asked for
        clocks.mark_first_action()
        first_ms = round((time.perf_counter() - t0) * 1000, 3)
        if plan.kind == "scroll":
            acts["scroll"](plan.arg)
            return finish(InstantResult("acted", f"scrolled {plan.arg}", plan, first_action_ms=first_ms))
        if plan.kind == "key":
            acts["key"](plan.arg)
            return finish(InstantResult("acted", f"pressed {plan.arg} ({plan.label})", plan, first_action_ms=first_ms))
        if plan.kind == "open":
            out = str(acts["open"](plan.arg) or "")
            return finish(InstantResult("acted", out or f"opened {plan.arg}", plan, first_action_ms=first_ms))
        if plan.kind == "focus":
            got = str(acts["focus"](plan.arg) or "")
            front = str(acts["active"]() or "")
            if front and plan.arg.lower() in front.lower():
                clocks.mark_verified_done()  # the window asked for is in front: read back, not assumed
                return finish(InstantResult("done", f"'{front}' is in front", plan, first_action_ms=first_ms))
            return finish(InstantResult("acted", f"asked to bring '{got or plan.arg}' to the front; the front window "
                                        f"is '{front}'", plan, first_action_ms=first_ms))
        return finish(InstantResult("error", f"unknown instant command kind: {plan.kind}", plan))
    except BaseException as e:
        if not clocks.finalized:
            clocks.finalize(status=exception_status(e), error=f"{type(e).__name__}: {e}")
        if isinstance(e, Exception):
            return InstantResult("error", f"{type(e).__name__}: {e}", plan)
        raise
