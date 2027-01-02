"""ALICE Live for the run: her own chat, session, tools, gates, mouse and keyboard. Only the model may be a stand-in.

A request goes in as one typed into the Live bar. So what the microphone and the understanding of speech add is not in it.
"""

from __future__ import annotations

import copy
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

from evals.screen.cases import Case
from evals.screen.desk import Desk, Screen
from evals.screen.standin import Calls, StandIn
from tests.temp_folders import script_folder

# What works on the windows of a job. The other tools stay in the model's list, as in use, and answer that they are not there.
WORKS = {"reflex", "hands", "play", "ui_elements", "ui_act", "look", "draw", "sketch", "windows", "ask_user", "now"}
WINDOW_ACTIONS = {"list", "find", "focus"}


def own_home() -> Path:
    """ALICE's folder for the run: her memory, chats and logs of it stay out of the user's."""
    home = script_folder("alice-screen-")
    os.environ.update(ALICE_HOME=str(home), ALICE_KASA="0", ALICE_LANG="tr")
    return home


def config(real: bool) -> Any:
    """With the real model the user's own choices for Live hold. They are only read. Call it before `own_home`."""
    from alice.config import DEFAULT_CONFIG_TOML, Config, alice_home

    import tomllib

    data = copy.deepcopy(tomllib.loads(DEFAULT_CONFIG_TOML))
    if real:
        path = alice_home() / "config.toml"
        mine = tomllib.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
        for part in ("live", "drive", "voice", "safety"):
            data[part] = {**data.get(part, {}), **(mine.get(part) or {})}
        gemini = (mine.get("providers") or {}).get("gemini")
    else:
        gemini = {"base_url": "http://stand-in", "api_key_env": "GEMINI_API_KEY"}
        os.environ["GEMINI_API_KEY"] = "test-0000"
    data["live"]["one_model"] = True
    data["roles"] = {role: ["none:none"] for role in ("brain", "fast", "vision")}  # nobody else is asked, or paid
    data["providers"] = {"none": {"base_url": "http://none", "api_key_env": ""}, **({"gemini": gemini} if gemini else {})}
    data["models"] = {}
    data["voice"] = {**data["voice"], "call_live": False, "live_fillers": False}
    data["agent"].update(verify_claims=False, quick_replies=False, suggestions=False)
    data.setdefault("memory", {})["auto_extract"] = False
    data.setdefault("buddy", {})["chatter"] = False
    return Config(data)


class Nobody:
    """In place of the chat model, which a job the live model gives up would go to."""

    name = "none"

    def chat(self, model: str, messages: Any, tools: Any = None, **_kw: Any) -> Any:
        from alice.providers.openai_compat import ChatResult

        return ChatResult({"role": "assistant", "content": "[the live model gave the job up]"}, "none", model, {}, 0.0)


class Alice:
    def __init__(self, desk: Desk, habit: str, cfg: Any, home: Path) -> None:
        from alice.app.server import AppState
        from alice.voice import live_models, one_model

        self.desk, self.habit, self.model = desk, habit, StandIn(habit) if habit else None
        self.used = ""  # the live model's name, once it is known
        self.asked: list[str] = []  # what ALICE asked the user
        self._over = False
        self.session: Any = None
        opens = one_model.ScreenSession._open

        def opened(session: Any) -> Any:
            self.session = session
            if self.model is not None:
                session.model = one_model.MARK + "stand-in"
                return self.model.open()
            line = opens(session)
            self.used = str(session.model).removeprefix(one_model.MARK)
            return line
        one_model.ScreenSession._open = opened  # type: ignore[method-assign]
        if habit:
            from alice.reflex import eye

            live_models.look = lambda key, get=None: None  # type: ignore[assignment]
            eye.where = lambda *a, **k: None  # type: ignore[assignment]  # the stand-in runs without a key and without the net
        self.app = AppState(cfg, home, "auto", provider_factory=lambda pc: Nobody())
        self.chat = self.app.live_chat()
        self.sid = self.chat.sid
        for name, tool in self.chat.agent.tools.items():
            self._keep_in(name, tool)
        desk.send = lambda words: self.app.send(words, sid=self.sid)
        threading.Thread(target=self._answer, daemon=True).start()

    def _keep_in(self, name: str, tool: Any) -> None:
        run = tool.run

        def go(ctx: Any, *a: Any, **kw: Any) -> Any:
            from alice.tools.base import ToolError

            elsewhere = name not in WORKS or name == "windows" and str(kw.get("action") or (a or ("",))[0]) not in WINDOW_ACTIONS
            if elsewhere:
                self.desk.fence.outside.append(name)
                raise ToolError("nothing was done: this task is only about the windows on the screen now")
            return run(ctx, *a, **kw)
        tool.run = go

    def _answer(self) -> None:
        """The user says yes to what ALICE asks before a step, and leaves a choice to her."""
        seen: set[str] = set()
        while not self._over:
            for q in [q for q in list(self.chat.ui.pending.values()) if q["id"] not in seen]:
                seen.add(q["id"])
                self.asked.append(str(q.get("name") or q.get("question") or "?"))
                time.sleep(0.5)
                if q.get("type") == "ask_choice":
                    self.chat.ui.answer_choice(q["id"], "Sen seç")
                else:
                    self.chat.ui.answer(q["id"], "y")
            time.sleep(0.05)

    # ------------------------------------------------------------------ one job
    def begin(self, case: Case, screen: Screen) -> float:
        from alice.modes import drive
        from alice.safety.killswitch import global_kill_switch

        del self.chat.agent.messages[1:]
        self.asked.clear()
        self.desk.fence.outside.clear()
        self.desk.simulated = False
        global_kill_switch.reset()
        drive.new_turn()
        if self.model is not None:
            self.model.begin(case.plan, screen, lambda steps: self.calls(steps, screen, case.say), lambda step: self._known(step, screen, case.say))
        at = time.time()
        ok, why = self.app.send(case.say, sid=self.sid)
        if not ok:
            raise RuntimeError(f"ALICE did not take the request: {why}")
        return at

    def wait(self, limit: float) -> bool:
        """Until the turn is over. False: it had to be stopped."""
        end = time.monotonic() + 5
        while not self.chat.busy and len(self.chat.agent.messages) < 3 and time.monotonic() < end:
            time.sleep(0.01)
        end = time.monotonic() + limit
        while self.chat.busy and time.monotonic() < end:
            time.sleep(0.02)
        if not self.chat.busy:
            return True
        self.app.stop(self.sid)
        end = time.monotonic() + 15
        while self.chat.busy and time.monotonic() < end:
            time.sleep(0.05)
        return False

    def reply(self) -> str:
        m = self.chat.agent.messages[-1]
        return str(m.get("content") or "") if m.get("role") == "assistant" else ""

    def steps(self) -> list[str]:
        """The tool calls of the job, in order."""
        return [str(c["function"]["name"]) for m in self.chat.agent.messages if m.get("role") == "assistant" for c in m.get("tool_calls") or []]

    def trips(self) -> int:
        """How often the model was waited for between two steps: its answers with tool calls in them."""
        return sum(m.get("role") == "assistant" and bool(m.get("tool_calls")) for m in self.chat.agent.messages)

    def arguments(self) -> list[str]:
        """What each of these calls was given."""
        return [str(c["function"]["arguments"])[:400] for m in self.chat.agent.messages if m.get("role") == "assistant" for c in m.get("tool_calls") or []]

    def results(self) -> list[str]:
        return [" ".join(str(m.get("content") or "").split())[:400] for m in self.chat.agent.messages if m.get("role") == "tool"]

    def close(self) -> None:
        self._over = True

    # ------------------------------------------------------------------ a stand-in's steps as a live model calls them
    @staticmethod
    def _ids(step: dict[str, Any]) -> list[str]:
        return [w if isinstance(w, str) else w[0] for w in step.get("at", [])]

    @staticmethod
    def _in_words(thing: str, say: str) -> str:
        """The name of a thing that isn't there yet, when the request itself has it: nobody can foresee any other."""
        name = thing.partition(":")[2]
        return name if len(name) > 2 and name.lower() in say.lower() else ""

    def _known(self, step: dict[str, Any], screen: Screen, say: str) -> bool:
        return all(screen.visible(t) and not screen.covered(t) or self._in_words(t, say) for t in self._ids(step))

    def calls(self, steps: list[dict[str, Any]], screen: Screen, say: str = "") -> Calls:
        from alice.tools import hands

        monitor, _n = hands.the_screen()
        # A model points at what it was shown. Where a thing stands by now it can't know: with that a row that had moved was followed twice
        shown = self.session.seen.base() if self.session is not None else None
        past = screen.then(shown[0]) if shown else screen

        def point(what: Any, off: bool = False) -> list[float]:
            x, y = (past if (what if isinstance(what, str) else what[0]) in past.rects else screen).place(what)
            if off:  # beside it: past its right edge, or past its lower one where something else is there
                w, h = screen.rects[what if isinstance(what, str) else what[0]][3:5]
                x, y = x + w // 2 + 9, y + min(h, 40) // 2 + 6
            return [round((y - monitor.top) / monitor.height * 1000, 1), round((x - monitor.left) / monitor.width * 1000, 1)]
        first = steps[0]
        if first["do"] == "repeat":
            (_name, args), = self.calls([*first["steps"], *([] if len(first["steps"]) > 1 else first["steps"])], screen, say)
            return [("hands", {**args, "repeat": {"times": 10000}})]
        if first["do"] == "sketch":
            return [("sketch", {"svg": first["svg"], "box": [v for corner in first["at"] for v in point(corner)],
                                "colours": [{"colour": c, "at": point(pen)} for c, pen in first["colours"].items()]})]
        if first["do"] == "play":
            row = {"parts": first["parts"], "tempo": first["tempo"]}
            if first["places"]:
                row["places"] = [f"{name} = {', '.join(map(str, point(thing)))}" for name, thing in first["places"].items()]
            if first["keys"]:
                row["keys"] = [f"{name} = {key}" for name, key in first["keys"].items()]
            return [("play", row)]
        if first["do"] == "catch":
            return [("play", {"catch": [{"at": point(first["at"][0]), "press": first["press"], "colour": first["colour"]}], "most": first["most"], "seconds": 30})]
        if len(steps) == 1 and first["do"] in ("click", "right_click") and "seconds" not in first:
            what = first["at"][0]
            name = screen.name(what if isinstance(what, str) else what[0])
            verb = "sağ tıkla" if first["do"] == "right_click" else "tıkla"
            return [("reflex", {"goal": f'"{name}" üzerine {verb}' if name else f"simgeye {verb}", "at": point(what, first.get("off", False))})]
        out = []
        names = [r[6] for r in screen.rects.values()]
        for s in steps:
            row = {k: v for k, v in s.items() if k not in ("at", "off")}
            if self.habit == "ahead" and "at" in s and s["do"] != "scroll":
                on = [self._in_words(t, say) if t not in screen.rects else screen.name(t) if names.count(screen.name(t)) == 1 else "" for t in self._ids(s)]
                if len(on) == 1 and isinstance(s["at"][0], str) and on[0]:
                    row["on"] = on[0]
                    if s["at"][0] in screen.rects:
                        row["points"] = [point(s["at"][0])]
                    out.append(row)
                    continue
            if "at" in s:
                row["points"] = [point(p, s.get("off", False)) for p in s["at"]]
            out.append(row)
        return [("hands", {"steps": out})]


def ready(real: bool) -> str:
    """Why the run can't start here ("" = it can)."""
    if sys.platform not in ("win32", "linux"):
        return "the run needs Windows (or Linux with X11): on a Mac nothing keeps ALICE's inputs inside the practice windows"
    if real:
        from alice.config import alice_home, load_env_file

        load_env_file(alice_home() / ".env")
        if not os.environ.get("GEMINI_API_KEY"):
            return "GEMINI_API_KEY is missing: put it into ~/.alice/.env, or enter it in ALICE's Settings"
        if sys.platform != "win32":
            return "a run with the real model needs Windows: only there ALICE's inputs are kept inside the practice windows"
    return ""
