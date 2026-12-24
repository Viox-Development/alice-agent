"""One hard request with a real Gemini Live session: ALICE's own instructions, tools and results, a window that is only a picture.

Three ways of asking the same model are compared: `before` is what ALICE told it until 23 December 2026 (kept in before.json),
`now` is what she tells it today, and `now+low` the same with the model's thinking on. `--tools` asks with the short list of tools
(`now/13`), or with both lists side by side. Words go in as text, so what the microphone
and the understanding of speech add is not in it. Neither are ALICE's own checks of what the model claims (alice/voice/deeds.py).
"""

from __future__ import annotations

import copy
import json
import re
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from evals.mind.cases import Case

ANSWERS = 14  # of the model for one request
PATIENCE = 25.0  # s for one answer


@dataclass
class Way:
    name: str
    old: bool = False
    level: str = ""  # "LOW", ...
    short: bool = False  # with the 13 tools of [live] short_tools


def with_tools(ways: list[Way], tools: str) -> list[Way]:
    """These ways with the full list of tools ("long"), the short one, or each with both. The old way has only its own list."""
    if tools == "long":
        return ways
    short = [replace(w, name=f"{w.name}/13", short=True) for w in ways if not w.old]
    return short if tools == "short" else [x for w, s in zip([w for w in ways if not w.old], short) for x in (w, s)]


WAYS = [Way("before", old=True), Way("now"), Way("now+low", level="LOW")]


@dataclass
class Ran:
    done: bool = False
    first: float = 0.0  # s to the first step, or the first word when there was none
    end: float = 0.0
    steps: int = 0
    said: str = ""
    why: str = ""  # it could not be tried
    usd: float = 0.0
    log: list[str] = field(default_factory=list)


def messages(case: Case) -> list[dict[str, Any]]:
    """What was asked and done before, as ALICE Live's own chat keeps it."""
    out: list[dict[str, Any]] = [{"role": "system", "content": "-"}]
    n = 0
    for said, steps, answer in case.before:
        out.append({"role": "user", "content": said})
        for s in steps:
            n += 1
            out += [{"role": "assistant", "content": "", "tool_calls": [{"id": f"b{n}", "type": "function", "function": {
                "name": "reflex", "arguments": json.dumps({"goal": f'"{s}" öğesine tıkla'}, ensure_ascii=False)}}]},
                {"role": "tool", "tool_call_id": f"b{n}", "content": "RESULT: done"}]
        out.append({"role": "assistant", "content": answer})
    return out


class Asker:
    """Holds ALICE's side: what she tells the model, and the stronger model behind `think`."""

    def __init__(self, cfg: Any, agent: Any, router: Any) -> None:
        self.cfg, self.agent, self.router = cfg, agent, router
        self.frozen = json.loads((Path(__file__).parent / "before.json").read_text(encoding="utf-8"))
        self._lock = threading.Lock()

    def setup(self, way: Way, model: str, case: Case) -> dict[str, Any]:
        from alice.voice import live_mind
        from alice.voice.one_alice import recent
        from alice.voice.one_model_bar import BarSession

        told = messages(case)
        if way.old:
            setup = copy.deepcopy(self.frozen)
            part = setup["systemInstruction"]["parts"][0]
            part["text"] = part["text"].replace("{date}", f"{datetime.now():%Y-%m-%d %A}")
            before = recent(told, 6)
            if before:
                part["text"] += "\n# Before this (read \"it\", \"the other one\" in its light)\n" + before
        else:
            with self._lock:
                self.agent.messages[1:] = told[1:]
                self.cfg.data.setdefault("live", {})["short_tools"] = way.short
                s = BarSession(self.cfg, self.agent, open_mic=True)
                s._level = lambda model: way.level  # type: ignore[method-assign]
                setup = copy.deepcopy(s._setup(model)["setup"])
                assert bool(way.level) == ("thinkingConfig" in setup["generationConfig"]) and live_mind.level(way.level or "low", model) in ("LOW", way.level)
        setup["model"] = f"models/{model}"
        return setup


def ask(asker: Asker, way: Way, model: str, case: Case, connect: Callable[[], Any]) -> Ran:
    """The request from its first word to the end of the job."""
    from alice.voice import live_mind, live_usage
    from alice.voice.live import decode

    ran, world = Ran(), case.world
    picture = {"inlineData": {"mimeType": "image/jpeg", "data": world.jpeg()}}
    ws = connect()
    made: list[dict[str, Any]] = []  # this request's messages, as the chat has them
    try:
        ws.send(json.dumps({"setup": asker.setup(way, model, case)}, ensure_ascii=False))
        msg = decode(ws.recv(timeout=15))
        if "setupComplete" not in msg:
            raise ConnectionError(str(msg)[:200])

        def say(parts: list[dict[str, Any]], over: bool) -> None:
            ws.send(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": parts}], "turnComplete": over}}, ensure_ascii=False))
        note = "[The screen now, as the user begins to speak" + ("]" if way.old else f". It is {live_mind.clock()}.]")
        say([{"text": note}, picture], False)
        say([{"text": case.say}], True)
        asked, cut, into = time.monotonic(), False, case.into
        wish = case.say
        for _n in range(ANSWERS):
            calls, text, silent = [], "", False
            while True:
                try:
                    msg = decode(ws.recv(timeout=PATIENCE))
                except TimeoutError:
                    silent = True
                    break
                if way.level:
                    msg = live_mind.only_the_end(msg)
                ran.usd += live_usage.cost(msg.get("usageMetadata") or {}) if msg.get("usageMetadata") else 0
                sc = msg.get("serverContent") or {}
                cut = cut or bool(sc.get("interrupted"))
                text += str((sc.get("outputTranscription") or {}).get("text") or "")
                calls = (msg.get("toolCall") or {}).get("functionCalls") or []
                if (calls or text.strip()) and not ran.first:
                    ran.first = time.monotonic() - asked
                if calls:
                    break
                if sc.get("turnComplete"):
                    if cut and not text.strip():
                        cut = False
                        continue
                    break
            ran.said, cut = f"{ran.said} {text.strip()}{' [silent]' if silent else ''}".strip(), False
            if not calls:
                break
            out: list[dict[str, Any]] = []
            handed = False
            for fc in calls:
                name, args = str(fc.get("name")), {k: v for k, v in (fc.get("args") or {}).items() if k not in ("left", "expect")}
                ran.steps += 1
                close = None
                if name == "hand_over":
                    handed, result = True, "the main model does it now"
                    world.do(name, args)
                elif name == "think":
                    result = _think(asker, args, world, made, case)
                else:
                    result, close = world.do(name, args)
                ran.log.append(f"{name} {json.dumps(args, ensure_ascii=False)[:160]} -> {result.splitlines()[0][:80]}")
                made += [{"role": "assistant", "content": "", "tool_calls": [{"id": fc.get("id"), "function": {"name": name, "arguments": json.dumps(args)}}]},
                         {"role": "tool", "tool_call_id": fc.get("id"), "content": result}]
                row: dict[str, Any] = {"id": fc.get("id"), "name": name, "response": {"result": result}}
                if close:
                    row["parts"] = [{"inlineData": {"mimeType": "image/jpeg", "data": close}}]
                out.append(row)
            if handed:
                ran.said += " [handed over]"
                break
            out[-1].setdefault("parts", [{"inlineData": {"mimeType": "image/jpeg", "data": world.jpeg()}}])
            out[-1]["response"]["the_user_asked"] = wish
            if not way.old and len(made) >= 6:
                out[-1]["response"]["steps_behind_you"] = live_mind.steps_so_far(made)[:900]
            ws.send(json.dumps({"toolResponse": {"functionResponses": out}}, ensure_ascii=False))
            if into:
                say([{"text": into}], True)
                wish, into, cut = f"{wish} / {into}", "", True
        ran.end = time.monotonic() - asked
        ran.done = ("[handed over]" not in ran.said or case.over) and bool(case.done(world, ran.said))
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001 - it is over either way
            pass
    return ran


def _think(asker: Asker, args: dict[str, Any], world: Any, made: list[dict[str, Any]], case: Case) -> str:
    from alice.voice import live_mind

    model = live_mind.advisor(asker.cfg, asker.router)
    if not model:
        return "no answer. Work it out yourself from the picture."
    got: list[str] = []

    def run() -> None:
        try:
            got.append(live_mind.advise(asker.router, model, str(args.get("question") or case.say), world.jpeg(), live_mind.story(messages(case) + made)))
        except Exception:  # noqa: BLE001 - as in ALICE: she goes on without it
            pass
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(live_mind.PATIENCE)
    return got[0] if got else "no answer in time. Work it out yourself from the picture, and say so if you are not sure."


def without(secret: str, text: str) -> str:
    """An error's words, without the key that may be in its address."""
    return re.sub(r"key=[^&\s'\"]+", "key=***", text.replace(secret, "***") if secret else text)
