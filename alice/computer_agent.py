"""Computer use agent: performs tasks using mouse and keyboard by viewing the screen, like Codex / Claude computer use.

Each step:
  1. observe -> screenshot + foreground window's UI Automation elements; elements are marked on the image
                with numbered boxes (set-of-marks), so the model can click by number instead of pixel guessing
  2. decide  -> vision model (vision role) inspects the goal, past steps, and image to pick a SINGLE action (JSON)
  3. act     -> mouse/keyboard (also works in their own windows: Blender, games, apps that do not provide UIA)
  4. repeat  -> outcome is observed in the next screenshot, model self-corrects

In voice conversation (Live), this loop runs in the background; when finished, the result is written to chat and Alice speaks it.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from alice.i18n import language_name
from alice.reflex.close_up import Region
from alice.telemetry import request
from alice.telemetry.clocks import (SixClocksTracker, estimate_messages_tokens, estimate_text_tokens,
                                    exception_status, normalize_status)

SYSTEM = """You operate a Windows computer for the user with the mouse and keyboard, like a careful human.
Each step you get: the GOAL, what you already did, and a fresh SCREENSHOT of the screen. Interactive elements of
the foreground window are marked with numbered boxes on the screenshot and listed as ELEMENTS.
Reply with the next action as a JSON object, nothing else:
{"thought": "<short: what you see and why this action>", "action": "<action>", ...arguments}
When several actions are certain from the CURRENT screenshot (e.g. click the message box, type the text, press
Enter), send them together to save time, up to 5, executed in order:
{"thought": "...", "actions": [{"action": "click", "id": 7}, {"action": "type", "text": "merhaba", "enter": true}]}
Do not batch past something you cannot see yet (a menu that will open, a page that will load).
Actions:
- click / double_click / right_click: {"id": <element number>} or {"point": [y, x]} (y,x normalized 0-1000)
- type: {"text": "..."} types into the focused field (click the field first); add "enter": true to press Enter after
- key: {"keys": "ctrl+s"} | "enter" | "win" | "alt+tab" | "escape" ...
- scroll: {"point": [y, x], "direction": "down"|"up", "amount": 1-10}
- drag: {"point": [y, x], "to": [y, x]}
- open: {"target": "<app name, file path or URL>"} launches an app/file/site (faster than clicking through menus)
- wait: {"seconds": 1-5} when something is loading
- zoom: {"point": [y, x], "size": 80-500} a sharp close-up of the part round that point (size in the same 0-1000 units,
  250 if left out). It costs a whole step, so only when the target has no element number and is too small or too blurred
  to tell from what is next to it. It clicks nothing: you get the close-up and then choose, with points IN THE CLOSE-UP
- done: {"summary": "<what was achieved, in USER_LANGUAGE, one sentence>"} when the GOAL is visibly achieved
- fail: {"summary": "<why it cannot be done, in USER_LANGUAGE>"} if impossible or it needs the user (login, payment...)
Rules: prefer element ids over points. Prefer keyboard shortcuts when reliable. Check the screenshot to verify
the previous action worked before continuing; if it did not, try a different way. Never enter passwords or pay.
Do not close or delete the user's things unless the GOAL says so."""


@dataclass
class Shot:
    png_b64: str  # image sent to model (resized, marked); JPEG (legacy name)
    left: int
    top: int
    width: int  # real pixels
    height: int
    elements: list[dict[str, Any]] = field(default_factory=list)
    title: str = ""
    close: Any = None  # a close-up (#1605): its pixels as captured, to compare with the screen before the click

    @property
    def region(self) -> Region:
        return Region(self.left, self.top, self.width, self.height)


@dataclass
class TaskResult:
    status: str  # done | fail | max_steps | error | stopped
    summary: str
    steps: list[str]
    clocks: dict[str, Any] | None = None  # Six Clocks trace row of the task (issue #1353)

    def report(self) -> str:
        tail = "\n".join(self.steps[-12:])
        return f"{self.status}: {self.summary}" + (f"\nsteps:\n{tail}" if tail else "")


def parse_action(text: str) -> dict[str, Any]:
    text = text or ""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError(f"JSON yok: {text[:120]}")
    a = json.loads(m.group(0))
    if isinstance(a.get("action"), dict):  # {"action": {"action": "click", ...}} or {"action": {"point": ...}}
        inner = a.pop("action")
        a = {**a, **inner}
        a.setdefault("action", "click" if ("point" in inner or "id" in inner) else "")
    return a


ACTIONS = {"click", "double_click", "right_click", "type", "key", "scroll", "drag", "open", "wait", "done", "fail",
           "zoom"}


def normalize_action(b: dict[str, Any]) -> dict[str, Any]:
    """The model sometimes forgets the action name or confuses fields: {"key": "ctrl+f"},
    {"type": "stalk", "enter": true}. Infer what it meant from the fields."""
    b = dict(b)
    kind = b.get("action")
    if isinstance(b.get("type"), str) and b["type"] not in ACTIONS and kind in (None, "", "type"):
        b.setdefault("text", b.pop("type"))  # {"type": "text"}: text to type
        kind = b["action"] = "type"
    if isinstance(b.get("key"), str) and not b.get("keys"):
        b["keys"] = b.pop("key")
    if not kind:
        if b.get("type") in ACTIONS:
            kind = b.pop("type")
        elif b.get("keys"):
            kind = "key"
        elif "text" in b:
            kind = "type"
        elif b.get("target"):
            kind = "open"
        elif "seconds" in b:
            kind = "wait"
        elif "to" in b and "point" in b:
            kind = "drag"
        elif "direction" in b:
            kind = "scroll"
        elif "point" in b or "id" in b:
            kind = "click"
        elif "summary" in b:
            kind = "done"
        b["action"] = kind or ""
    return b


_RUNNING = threading.Lock()  # mouse/keyboard is single: only one screen task at a time


def screen_task_running() -> bool:
    return _RUNNING.locked()


def log_line(text: str) -> None:
    """Write screen task steps to voice.log (so it is understood afterwards why it failed)."""
    try:
        from alice.config import alice_home

        with open(alice_home() / "voice.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} computer_task {text[:400]}\n")
    except OSError:
        pass  # logging must not break the task


# The legacy settle (diff_perception = false, #1383): 0-255 mean pixel difference in a small grayscale image, below
# this means "screen settled".
STABLE_DIFF = 1.5


class Screen:
    """Real screen: image + UIA elements + mouse/keyboard."""

    # 1280 width: 3440x1440 screen was downscaled to 1280x536, right-click menu text was illegible and missed
    # when clicking "View", reopening the menu 3 times (2026-11-02, 11 steps).
    def __init__(self, ctx, max_width: int = 1920, max_elements: int = 60, monitor: int = 0):
        self.ctx = ctx
        self.monitor = monitor  # 0: foreground window's monitor
        self.max_width = max_width
        self.max_elements = max_elements

    def observe(self) -> Shot:
        from alice.tools.imaging import screen_capture
        from PIL import Image, ImageDraw

        from alice.tools.computer import _dpi_aware

        _dpi_aware()
        request.saw(self.ctx)
        elements: list[dict[str, Any]] = []
        title = ""
        try:
            from alice.tools.desktop import collect_ui_elements

            title, items = collect_ui_elements(self.ctx, limit=self.max_elements)
            elements = [i for i in items if i.get("rect")]
        except Exception:  # noqa: BLE001 - image only if no UIA
            pass
        with screen_capture() as sct:
            mon = sct.monitors[self.monitor] if 0 < self.monitor < len(sct.monitors) else self._monitor(sct)
            raw = sct.grab(mon)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        scale = min(1.0, self.max_width / img.width)
        if scale < 1:
            img = img.resize((round(img.width * scale), round(img.height * scale)))
        d = ImageDraw.Draw(img)
        for e in elements:
            l, t, r, b = e["rect"]
            box = [(l - mon["left"]) * scale, (t - mon["top"]) * scale, (r - mon["left"]) * scale,
                   (b - mon["top"]) * scale]
            if box[2] < 0 or box[3] < 0 or box[0] > img.width or box[1] > img.height:
                continue
            d.rectangle(box, outline=(255, 0, 200), width=2)
            d.rectangle([box[0], box[1], box[0] + 7 + 7 * len(str(e["id"])), box[1] + 13], fill=(255, 0, 200))
            d.text((box[0] + 2, box[1]), str(e["id"]), fill=(255, 255, 255))
        buf = io.BytesIO()
        # JPEG: at 1920 width PNG was ~1 MB, uploaded to and read by the model every step; JPEG is ~5x smaller, text
        # and marker boxes remain readable.
        img.save(buf, "JPEG", quality=82)
        self._announce()
        return Shot(base64.b64encode(buf.getvalue()).decode(), mon["left"], mon["top"], mon["width"],
                    mon["height"], elements, title)

    def close_up(self, a: dict[str, Any], shot: Shot) -> Shot:
        """A sharp picture of the part round a point of `shot`, taken now (#1605). Its points are its own."""
        from alice.reflex import close_up
        from alice.tools.computer import _dpi_aware

        _dpi_aware()
        y, x = _yx(a.get("point"))
        size = a.get("size")
        part = shot.region.part(y, x, close_up.SIZE if size is None else float(size))
        raw = close_up.capture(part)
        self._announce()
        inside = [e for e in shot.elements if part.holds(*e.get("center", (part.left - 1, part.top - 1)))]
        return Shot(close_up.jpeg(raw), part.left, part.top, part.width, part.height, inside,
                    shot.title, close=raw)

    def _announce(self) -> None:
        from alice.tools.computer import _announce_frames

        agent_cfg = getattr(getattr(self.ctx, "config", None), "agent", None)
        _announce_frames(self.ctx, str((agent_cfg if isinstance(agent_cfg, dict) else {}).get("computer_role", "vision")))

    @staticmethod
    def _still_there(shot: Shot, spot: tuple[int, int]) -> None:
        """A close-up is one model answer older than the screen: look again before clicking what was seen in it."""
        from alice.reflex import close_up

        if shot.close is not None and not close_up.same_spot(shot.close, close_up.capture(shot.region), shot.region, *spot):
            raise ValueError("the screen changed there after the close-up; nothing was clicked. Look at the new screenshot")

    def wait_stable(self, max_wait: float = 0.8, every: float = 0.1) -> float:
        """Wait until the screen settles after an action; returns elapsed time. Dirty-region diffing (#1358): it
        returns as soon as the changed region stops changing, and a screen that does not react at all ends after a
        short reaction window instead of the full wait. Small motion (video, clock, cursor) does not hold it up."""
        from alice.feature_flags import enabled
        from alice.reflex.diff_capture import settle
        from alice.safety.killswitch import abortable_sleep, global_kill_switch
        from alice.tools.imaging import screen_capture
        from PIL import Image

        if not enabled("diff_perception", getattr(self.ctx, "config", None)):
            return self._wait_stable_legacy(max_wait, every)
        with screen_capture() as sct:
            mon = sct.monitors[self.monitor] if 0 < self.monitor < len(sct.monitors) else self._monitor(sct)

            def grab() -> Any:
                if global_kill_switch.aborted:
                    return None
                raw = sct.grab(mon)
                return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

            out = settle(grab, max_wait=max_wait, every=every, react=min(0.15, max_wait), clock=time.monotonic,
                         sleep=lambda s: abortable_sleep(s, time.sleep, time.monotonic),
                         aborted=lambda: global_kill_switch.aborted)
        return float(out["elapsed"])

    def _wait_stable_legacy(self, max_wait: float, every: float) -> float:
        """[computer_use] diff_perception = false (#1383): the wait from before #1358, two small frames in a row that
        match (mean difference under STABLE_DIFF) or max_wait."""
        from alice.safety.killswitch import abortable_sleep, global_kill_switch
        from alice.tools.imaging import screen_capture
        from PIL import Image, ImageChops, ImageStat

        t0 = time.monotonic()
        prev = None
        with screen_capture() as sct:
            mon = sct.monitors[self.monitor] if 0 < self.monitor < len(sct.monitors) else self._monitor(sct)
            while time.monotonic() - t0 < max_wait and not global_kill_switch.aborted:
                raw = sct.grab(mon)
                small = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX").resize((96, 54)).convert("L")
                if prev is not None and ImageStat.Stat(ImageChops.difference(small, prev)).mean[0] < STABLE_DIFF:
                    break
                prev = small
                if abortable_sleep(every, time.sleep, time.monotonic):
                    break
        return time.monotonic() - t0

    @staticmethod
    def _monitor(sct) -> dict[str, int]:
        from alice.reflex.observers import user_monitor

        return user_monitor(sct.monitors)

    def act(self, a: dict[str, Any], shot: Shot) -> str:
        from alice.safety.killswitch import abortable_sleep

        kind = a.get("action")
        from alice.modes import drive, step_confirm

        if kind != "wait":
            skipped = step_confirm.gate(self.ctx, "computer_task", str(kind), target=self._named(a, shot),
                                        text=str(a.get("text") or ""), keys=str(a.get("keys") or ""))
            if skipped is not None:
                raise step_confirm.StepSkipped(skipped)
        if kind not in ("open", "wait"):
            from alice.hud import views

            pace = drive.speed(getattr(self.ctx, "config", None))
            spot = None if kind in ("type", "key") else self.point(a, shot)
            with views.Aim(*(spot or (0, 0)), str(kind), on=spot is not None) as aim:
                aim.settle(pace.preview)  # as long as the Drive speed says (#1597)
                self._ask_first(str(kind), a, shot, spot)
                if spot is not None:
                    self._still_there(shot, spot)
                with drive.driving(self.ctx):  # the same checks as every other real input, for each one (#1613)
                    request.acted(self.ctx)
                    from alice import actionlog
                    from alice.safety import asked

                    said = self._send(str(kind), a, shot, spot or (0, 0), pace.type_interval)
                    if said != "aborted":  # this loop is no tool call of the agent's: it writes its sends down itself
                        actionlog.log_screen("computer_task", asked.take_sends())
                    return said
        drive.hear_out(self.ctx)
        if kind == "open":
            from alice.tools.desktop import open_app
            from alice.tools.desktop import is_script_target

            target = str(a.get("target") or "").strip()
            if not target:  # empty target was treated as Path("") = "." on Windows, opening the working directory
                raise ValueError("open: target is required")
            if is_script_target(target):  # do not run a script read from the screen without confirmation
                raise ValueError("a script/installer file isn't opened from a screen task; ask the user")
            request.acted(self.ctx)
            res = open_app(target)
            if abortable_sleep(1.5, time.sleep, time.monotonic):
                return "aborted"
            # "Opening" an already open app again does not bring it to foreground on Windows (foreground lock):
            # if window exists bring it to foreground, otherwise let the model know foreground is still the old window.
            name = target.strip()
            if name and "://" not in name and "\\" not in name and "/" not in name:
                from alice.tools.desktop import WindowNotInFront, focus_window

                try:
                    focus_window(name)
                except WindowNotInFront as e:
                    # By type, not by text: the check for "could not bring it to the front" never matched the real
                    # message ("could not bring 'Notepad' to the front ..."), so the model wasn't told.
                    res += f"; {e}"
                except Exception:  # noqa: BLE001 - no such window (yet): open_app's own answer stands
                    pass
            return res
        if abortable_sleep(max(0.5, min(float(a.get("seconds", 1)), 5.0)), time.sleep, time.monotonic):
            return "aborted"
        return "waited"

    def _ask_first(self, kind: str, a: dict[str, Any], shot: Shot, spot: tuple[int, int] | None) -> None:
        """The same questions as before every other click and key (a send, a payment, a deletion, a password)."""
        from alice.safety import asked
        from alice.tools.computer import ask_first

        asked.take_sends()  # what an earlier action noted and never got done
        el = next((e for e in shot.elements if str(e.get("id")) == str(a["id"])), {}) if a.get("id") is not None else {}
        end = self.point({"point": a.get("to")}, shot) if kind == "drag" else spot
        ask_first(self.ctx, kind, end, str(a.get("keys") or ""), "" if kind == "drag" else str(el.get("name") or ""),
                  "" if kind == "drag" else str(el.get("role") or ""))
        if kind == "type" and (a.get("enter") or str(a.get("text") or "").endswith("\n")):  # that may send what is written
            ask_first(self.ctx, "key", keys="enter")

    @staticmethod
    def _named(a: dict[str, Any], shot: Shot) -> str:
        """What the action is for, in the question to the user: the element's name, else the place."""
        if a.get("target"):
            return str(a["target"])
        if a.get("id") is not None:
            for e in shot.elements:
                if str(e.get("id")) == str(a["id"]):
                    return str(e.get("name") or e.get("role") or f"element {a['id']}")
        return f"point {a['point']}" if a.get("point") else ""

    def _send(self, kind: str, a: dict[str, Any], shot: Shot, spot: tuple[int, int], interval: float) -> str:
        from alice.safety.killswitch import mouse_button_held
        from alice.tools.computer import _pyautogui, notch, press_keys, type_text

        if kind == "type":
            type_text(str(a.get("text", "")), interval=interval)
            if a.get("enter"):
                press_keys("enter")
            return f"typed: {str(a.get('text', ''))[:60]}"
        if kind == "key":
            press_keys(str(a.get("keys", "")))
            return f"key: {a.get('keys')}"
        pg = _pyautogui()
        x, y = spot
        if kind in ("click", "double_click", "right_click"):
            pg.click(x, y, clicks=2 if kind == "double_click" else 1, button="right" if kind == "right_click" else "left",
                     interval=0.08)
            return f"{kind} ({x},{y})"
        if kind == "scroll":
            pg.moveTo(x, y)
            n = max(1, min(int(a.get("amount", 3)), 10))
            pg.scroll((n if a.get("direction") == "up" else -n) * notch())
            return f"scrolled {a.get('direction', 'down')} {n}"
        if kind == "drag":
            tx, ty = self.point({"point": a.get("to")}, shot)
            pg.moveTo(x, y)
            with mouse_button_held("left"):  # an abort during the drag lifts the left button
                pg.dragTo(tx, ty, duration=0.5, button="left")
            return f"dragged ({x},{y}) -> ({tx},{ty})"
        raise ValueError(f"unknown action: {kind}")

    @staticmethod
    def point(a: dict[str, Any], shot: Shot) -> tuple[int, int]:
        if a.get("id") is not None:
            for e in shot.elements:
                if e["id"] == int(a["id"]):
                    return tuple(e["center"])  # type: ignore[return-value]
            raise ValueError(f"no element {a['id']}")
        return shot.region.point(*_yx(a.get("point")))


def _yx(p: Any) -> tuple[float, float]:
    if not isinstance(p, (list, tuple)) or len(p) != 2:
        raise ValueError("id or point is required")
    return float(p[0]), float(p[1])


# ------------------------------------------------------------------------------- experience
# Steps of finished tasks (~/.alice/computer_recipes.json): passed as hint to the model when a similar goal arrives.
# Successful path says "it worked in this order", failed trial says "avoid this path"; avoids searching from scratch.
RECIPES_MAX = 80


def recipes_path():
    from alice.config import alice_home

    return alice_home() / "computer_recipes.json"


def load_recipes() -> list[dict[str, Any]]:
    try:
        data = json.loads(recipes_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    # A hand-edited or half-written file: skip rows that would crash save/similar/hint instead of losing all recipes
    return [r for r in data if isinstance(r, dict) and isinstance(r.get("goal"), str)]


def save_recipe(goal: str, status: str, summary: str, steps: list[str], title: str = "") -> None:
    from alice.textkit import terms

    mine = set(terms(goal))
    rows = [r for r in load_recipes() if not (set(terms(r.get("goal", ""))) == mine and r.get("status") == status)]
    rows.append({"goal": goal[:300], "status": status, "summary": summary[:300], "title": title[:120],
                 "steps": [re.sub(r"\s*\([^()]*\)$", "", s)[:220] for s in steps[-12:]], "ts": time.time()})
    path = recipes_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows[-RECIPES_MAX:], ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass  # recipes are a convenience; the task itself is done


def similar_recipes(goal: str, min_score: float = 0.5) -> list[dict[str, Any]]:
    """Past success and failure that best match the goal (at most one of each)."""
    from alice.textkit import terms

    mine = set(terms(goal))
    if not mine:
        return []
    best: dict[str, tuple[float, dict[str, Any]]] = {}
    for r in load_recipes():
        other = set(terms(r.get("goal", "")))
        if not other:
            continue
        score = len(mine & other) / len(mine | other)
        st = "done" if r.get("status") == "done" else "fail"
        if score >= min_score and score >= best.get(st, (0.0, {}))[0]:
            best[st] = (score, r)
    return [r for _, r in best.values()]


def recipe_hint(goal: str) -> str:
    out = []
    for r in similar_recipes(goal):
        steps = r.get("steps")
        r = {**r, "steps": [s for s in steps if isinstance(s, str)] if isinstance(steps, list) else []}
        if r.get("status") == "done":
            out.append(f"PAST SUCCESS on a similar goal ('{r['goal']}'). These steps worked; follow them if the screen "
                       "matches, verify each one:\n" + "\n".join(r.get("steps", [])))
        else:
            out.append(f"PAST FAILED ATTEMPT on a similar goal ('{r['goal']}'): {r.get('summary', '')}. Its last steps "
                       "(try a different way):\n" + "\n".join(r.get("steps", [])[-5:]))
    return "\n".join(out)


class ComputerAgent:
    def __init__(self, screen, ask: Callable[[list[dict[str, Any]]], str], emit: Callable[[str], None] = lambda s: None,
                 settle: float = 0.5, stop: Callable[[], bool] = lambda: False, learn: bool = True,
                 hear: Callable[[], None] | None = None):
        self.screen = screen
        self.ask = ask  # messages -> model response (text)
        self.emit = emit
        self.settle = settle
        self.stop = stop
        self.hear = hear  # waits while the user speaks; raises JobEnded when they stopped this or want something else
        self.learn = learn  # persist steps of finished task, provide hints on similar tasks
        self.trace_dir: Any = None  # Six Clocks JSONL directory (None: ~/.alice/tmp/traces)
        self._clocks: SixClocksTracker | None = None

    # ------------------------------------------------------------------ six clocks
    def _say(self, line: str) -> None:
        """Emit a HUD line and note it as the task's first feedback (Six Clocks)."""
        self.emit(line)
        if self._clocks is not None:
            self._clocks.mark_feedback()

    def _asked(self, messages: list[dict[str, Any]], answer: str) -> None:
        """One successful vision model call (System Two), counted in the Six Clocks trace."""
        if self._clocks is not None:
            self._clocks.mark_intent(tier="s2", tokens=estimate_messages_tokens(messages)
                                     + estimate_text_tokens(answer))

    def _step_done(self, n: int, **fields: Any) -> None:
        """One line of the Six Clocks per-step trace."""
        if self._clocks is not None:
            self._clocks.add_step(n, **fields)

    def run(self, goal: str, max_steps: int = 30, max_seconds: float = 180.0) -> TaskResult:
        clocks = SixClocksTracker("computer_agent", goal, trace_dir=self.trace_dir)
        self._clocks = clocks
        try:
            hint = recipe_hint(goal) if self.learn else ""
            if hint:
                self._say("past steps of a similar job were given as a hint")
            res = self._run(goal, max_steps, max_seconds, hint)
            if self.learn and res.status in ("done", "fail", "max_steps") and res.steps:
                # unfinished task is also a lesson: next time it hints "this path didn't finish, try another"
                save_recipe(goal, "done" if res.status == "done" else "fail", res.summary, res.steps)
        except BaseException as e:
            clocks.finalize(status=exception_status(e), error=f"{type(e).__name__}: {e}")
            raise
        finally:
            self._clocks = None
        status = normalize_status(res.status)
        res.clocks = clocks.finalize(status=status, error=res.summary if status == "failed" else "",
                                     meta={"result": res.status, "summary": res.summary})
        return res

    def _answer(self, messages: list[dict[str, Any]]) -> str:
        """The model's answer. It takes seconds, and what the user says meanwhile must not wait for it (#1582): the
        call is left behind when they end the job."""
        if self.hear is None:
            return self.ask(messages)
        import contextvars

        box: dict[str, Any] = {}
        done = threading.Event()
        context = contextvars.copy_context()

        def work() -> None:
            try:
                box["answer"] = context.run(self.ask, messages)
            except BaseException as e:  # noqa: BLE001 - raised again below, in the loop's thread
                box["error"] = e
            finally:
                done.set()

        threading.Thread(target=work, daemon=True, name="alice-screen-model").start()
        while not done.wait(0.05):
            self.hear()
        if "error" in box:
            raise box["error"]
        return box["answer"]

    CLOSE_UPS = 3  # per job (#1605): each costs a model answer
    CLOSE_NOTE = ("THE PICTURE IS THE CLOSE-UP YOU ASKED FOR, a part of the screen made larger. Points are 0-1000 IN IT. "
                  "Click there if the target is in it; if it is not, choose another way.\n")
    NO_MORE_CLOSE_UPS = "NOTE: no close-ups are left for this job; choose from the screenshot.\n"
    EXTEND_STEPS = 10  # extend once by this much if step limit is reached while making progress
    STUCK_NOTE = ("NOTE: you repeated the same action 3 times without success. Do NOT repeat it. Try a different "
                  "approach: keyboard shortcut, search box, scrolling, another element.\n")
    SAME_NOTE = ("NOTE: your last action did not change the screen at all. It probably missed: pick a different "
                 "element, use a keyboard shortcut, or scroll first.\n")

    def _run(self, goal: str, max_steps: int, max_seconds: float, hint: str = "") -> TaskResult:
        from alice.modes.drive import DriveNotAllowed, JobEnded, UserResumed, UserTakeover
        from alice.modes.step_confirm import StepSkipped
        from alice.safety.killswitch import abortable_sleep, global_kill_switch
        from alice.tools import why

        steps: list[str] = []
        last: list[str] = []
        model_errors = 0
        deadline = time.monotonic() + max_seconds
        limit, extended, nudged = max_steps, False, False
        prev_hash: str | None = None
        changed: list[bool] = []  # whether screen changed after each step (measure of progress)
        note = ""
        close: Shot | None = None  # the close-up the model asked for: the next answer is about it
        close_ups = 0
        n = 0
        while n < limit:
            n += 1
            step_t0 = time.monotonic()
            if self.stop():
                return TaskResult("stopped", "stopped", steps)
            if global_kill_switch.aborted:  # double Esc: stop the loop right here (#1378)
                return TaskResult("stopped", "kill switch: aborted by the user (double Esc)", steps)
            if time.monotonic() > deadline:
                return TaskResult("fail", f"did not finish within {max_seconds:.0f} s", steps)
            shot, close = close, None
            zoomed = shot is not None
            if shot is None:
                try:
                    shot = self.screen.observe()
                except Exception as e:  # noqa: BLE001
                    return TaskResult("error", f"could not read the screen: {e}", steps)
                h = hashlib.sha1(str(shot.png_b64).encode("ascii", "ignore")).hexdigest()
                if prev_hash is not None:
                    changed.append(h != prev_hash)
                    if h == prev_hash and steps and not note:
                        note = self.SAME_NOTE  # click had no effect: prevent the model from clicking the same spot again
                prev_hash = h
            elems = "\n".join(f"[{e['id']}] {e.get('role', '')} '{e.get('name', '')}'"
                              + (f" value='{e['value']}'" if e.get("value") else "") for e in shot.elements[:60])
            text = (f"GOAL: {goal}\n" + (f"{hint}\n" if hint else "") + note
                    + f"FOREGROUND WINDOW: {shot.title or '?'}\n"
                    f"DONE SO FAR:\n{chr(10).join(steps[-10:]) or '(nothing yet)'}\n"
                    f"ELEMENTS:\n{elems or '(none: use points)'}\nNext action JSON:")
            note = ""
            messages = [{"role": "system", "content": SYSTEM.replace("USER_LANGUAGE", language_name())},
                        {"role": "user", "content": [{"type": "text", "text": text}, {"type": "image_url", "image_url": {
                            "url": f"data:image/jpeg;base64,{shot.png_b64}"}}]}]
            try:
                answer = self._answer(messages)
                if self.hear is not None:
                    self.hear()
            except JobEnded as e:
                return TaskResult("stopped", str(e), steps)
            except Exception as e:  # noqa: BLE001 - quota/connection: do not continue blindly
                model_errors += 1
                self._say(f"vision model error: {str(e)[:200]}")
                if model_errors >= 2:
                    low = str(e).lower()
                    quota = "429" in low or "quota" in low or "soğumada" in low or "cooling down" in low or "rate" in low
                    return TaskResult("error", "the vision model can't be used" + (
                        " (the daily free quota is used up)" if quota else f": {str(e)[:120]}"), steps)
                continue
            model_errors = 0
            self._asked(messages, answer)
            try:
                a = parse_action(answer)
            except Exception as e:  # noqa: BLE001
                steps.append(f"{n}. could not read the model's answer: {e}")
                continue
            batch = a.get("actions") if isinstance(a.get("actions"), list) else [a]
            batch = [normalize_action(b) for b in batch if isinstance(b, dict)][:5]
            if not batch:
                steps.append(f"{n}. empty action")
                continue
            kind = batch[0].get("action", "")
            if kind in ("done", "fail"):
                if kind == "done" and self._clocks is not None:
                    # the screenshot taken after the last action showed the goal reached: post-action read-back
                    self._clocks.mark_verified_done()
                self._step_done(n, ms=(time.monotonic() - step_t0) * 1000, action=str(kind),
                                items=len(shot.elements))
                return TaskResult(kind, str(batch[0].get("summary") or a.get("summary", "")), steps)
            if kind == "zoom":  # a look, not a step: nothing is sent, and the job's step limit stays
                limit += 1 if close_ups < self.CLOSE_UPS else 0
                if close_ups >= self.CLOSE_UPS:
                    note = self.NO_MORE_CLOSE_UPS
                    prev_hash = None
                    continue
                close_ups += 1
                try:
                    close = self.screen.close_up(batch[0], shot)
                    note = self.CLOSE_NOTE
                    self._say(f"{n}. looked closer ({str(a.get('thought', ''))[:100]})")
                except Exception as e:  # noqa: BLE001 - no close-up: go on from the whole screen
                    note = f"NOTE: the close-up failed ({str(e)[:120]}); choose from the screenshot.\n"
                    prev_hash = None
                continue
            if zoomed:  # one action from a close-up; what follows may only go to the field it opened
                batch = batch[:1] + [b for b in batch[1:] if b.get("action") in ("type", "key")]
            key = json.dumps([{k: v for k, v in b.items() if k != "thought"} for b in batch], sort_keys=True,
                             ensure_ascii=False)
            last.append(key)
            if len(last) >= 3 and len(set(last[-3:])) == 1:
                if nudged:
                    return TaskResult("fail", "the same step keeps repeating; couldn't make progress", steps)
                nudged = True  # recover once: try another way instead of repeating the same action a third time
                last.clear()
                note = self.STUCK_NOTE
                steps.append(f"{n}. (stuck: the same step 3 times, another way will be tried)")
                self._say(steps[-1])
                continue
            results = []
            over = ""
            for b in batch:
                if b.get("action") in ("done", "fail", "zoom"):
                    break
                try:
                    if self._clocks is not None:
                        self._clocks.mark_first_action()
                    t_act = time.monotonic()
                    results.append(self.screen.act(b, shot))
                except (JobEnded, UserTakeover, DriveNotAllowed, StepSkipped) as e:  # not a failed step: there is no other way
                    over = str(e)
                    break
                except UserResumed as e:  # nothing was sent: the same step on the next screen is not a repetition
                    results.append(str(e))
                    last.pop()
                    deadline += time.monotonic() - t_act
                    break
                except Exception as e:  # noqa: BLE001
                    if why.of_error(e) == why.SAFETY:  # the user's yes is missing: the job must not look for another way
                        over = str(e)
                        break
                    results.append(f"ERROR {e}")
                    break  # subsequent actions might depend on this step
                if abortable_sleep(0.25, time.sleep, time.monotonic):  # abort between batched actions
                    break
            if over:
                if results:
                    steps.append(f"{n}. {key[:160]} -> {'; '.join(results)}")
                return TaskResult("stopped", over, steps)
            line = f"{n}. {key[:160]}{' in a close-up' if zoomed else ''} -> {'; '.join(results)} ({str(a.get('thought', ''))[:100]})"
            steps.append(line)
            self._say(line)
            self._step_done(n, ms=(time.monotonic() - step_t0) * 1000, action=str(kind), batch=len(batch),
                            acted=len(results), items=len(shot.elements), changed=changed[-1] if changed else None)
            stable = getattr(self.screen, "wait_stable", None)
            if stable is not None and self.settle > 0:
                stable(self.settle)  # did screen settle: resume immediately once settled, up to old fixed wait at most
                if global_kill_switch.aborted:
                    return TaskResult("stopped", "kill switch: aborted by the user (double Esc)", steps)
            elif abortable_sleep(self.settle, time.sleep, time.monotonic):
                return TaskResult("stopped", "kill switch: aborted by the user (double Esc)", steps)
            if n == limit and not extended and sum(changed[-5:]) >= 2:
                extended, limit = True, limit + self.EXTEND_STEPS  # screen is changing: do not abandon halfway
                self._say(f"progress made, {self.EXTEND_STEPS} more steps")
        return TaskResult("max_steps", "the step limit ran out", steps)


def router_asker(router, role: str = "vision", effort: str = "low") -> Callable[[list[dict[str, Any]]], str]:
    # Low reasoning: makes the same decision on the same screen ~2x faster (benchmark: 4.7 s -> 2.4 s).
    extra = {"reasoning_effort": effort} if effort else None

    def ask(messages: list[dict[str, Any]]) -> str:
        return router.chat(role, messages, temperature=0, max_tokens=2000, gemini_extra=extra).text

    return ask
