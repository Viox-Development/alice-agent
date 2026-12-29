"""The hard requests of evals/mind: each can be done, nothing in ALICE knows them, and doing nothing passes none of the jobs."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from evals.mind.cases import CASES, KINDS, numbers
from evals.mind.world import World

ROOT = Path(__file__).resolve().parents[1]
SEEDS = (1, 2, 3)


def follow(world: World, plan: list) -> str:
    said = ""
    for step in plan:
        if isinstance(step, tuple):
            said = step[1]
        elif isinstance(step, dict):
            world.do(step["name"], step["args"])
        elif step.startswith("type:"):
            assert world.type(step[5:])
        elif step.startswith("key:"):
            world.key(step[4:])
        else:
            t = world[step]  # as the model does it: by its place in the picture
            got, _close = world.do("reflex", {"goal": "tıkla", "at": [(t.y + t.h / 2) / 0.72, (t.x + t.w / 2) / 1.28]})
            assert got.startswith("RESULT"), step
    return said or "Oldu."


@pytest.mark.parametrize("hard", CASES, ids=lambda h: h.id)
def test_a_right_way_passes_and_doing_nothing_does_not(hard):
    for seed in SEEDS:
        case = hard.case(seed)
        assert case.world.jpeg() and hard.kind in KINDS
        assert not case.done(case.world, "Oldu.")
        assert case.done(case.world, follow(case.world, case.plan)), seed


def test_nothing_in_alice_knows_the_requests():
    code = " ".join(re.findall(r"\w+", " ".join(p.read_text(encoding="utf-8").lower() for p in (ROOT / "alice").rglob("*.py"))))
    for hard in CASES:
        for seed in SEEDS:
            words = re.findall(r"\w+", hard.case(seed).say.lower())
            for i in range(len(words) - 3):
                assert " ".join(words[i:i + 4]) not in code, hard.id


def test_a_number_is_read_however_it_is_written():
    assert numbers("Toplam 1.840 lira") == [1840] and numbers("1.840,50 TL") == [1840.5] and numbers("2 saat 5 dakika") == [2, 5]
    assert numbers("1840.5") == [1840.5] and numbers("95") == [95]
    for space in (" ", "\u00a0", "\u202f"):  # plain, no-break and narrow no-break
        assert numbers(f"1{space}840,50 TL") == [1840.5], repr(space)


# ------------------------------------------------------------------ the run with a real model, against one that follows the plan
class Follows:
    """Speaks as Gemini Live does. `thinks`: with remarks on the way, as a session with a level of thinking."""

    def __init__(self, case, thinks=False, first=()):
        self.case, self.thinks, self.plan = case, thinks, [*first, *case.plan]
        self.inbox, self.sent, self.n, self.setup, self.pictures = [], [], 0, None, 0

    def send(self, raw):
        m = json.loads(raw)
        self.sent.append(m)
        if "setup" in m:
            self.setup = m["setup"]
            self.inbox.append({"setupComplete": {}})
        elif "toolResponse" in m:
            for row in m["toolResponse"]["functionResponses"]:
                assert not (self.thinks and "scheduling" in row)
            self._answer()
        elif m["clientContent"]["turnComplete"]:
            if self.n:  # it was answering
                self.inbox = [{"serverContent": {"interrupted": True}}, {"serverContent": {"turnComplete": True}}]
                self.plan.insert(0, self.last)
            self._answer()

    def _answer(self):
        self.n += 1
        step = self.last = self.plan.pop(0) if self.plan else ("say", "Oldu.")
        if isinstance(step, dict):
            call = step
        elif isinstance(step, tuple):
            self.inbox += [{"serverContent": {"outputTranscription": {"text": step[1]}}},
                           {"serverContent": {"turnComplete": True, **({"interactionStatus": "IDLE"} if self.thinks else {})}, "usageMetadata": {"promptTokenCount": 9000}}]
            return
        elif step.startswith("type:"):
            call = {"name": "reflex", "args": {"goal": "yaz", "text": step[5:]}}
        elif step.startswith("key:"):
            call = {"name": "reflex", "args": {"goal": "bas", "keys": [step[4:]]}}
        else:
            t = self.case.world[step]
            call = {"name": "reflex", "args": {"goal": f'"{t.label}"', "at": [(t.y + t.h / 2) / 0.72, (t.x + t.w / 2) / 1.28]}}
        if self.thinks:
            self.inbox += [{"serverContent": {"outputTranscription": {"text": "Bakıyorum. "}}}, {"serverContent": {"turnComplete": True, "interactionStatus": "IN_PROGRESS"}}]
        self.inbox.append({"toolCall": {"functionCalls": [{"id": f"f{self.n}", **call}]}})

    def recv(self, timeout=None):
        if not self.inbox:
            raise TimeoutError
        return json.dumps(self.inbox.pop(0))

    def close(self):
        pass


@pytest.fixture
def asker(monkeypatch):
    from evals.mind import live
    from alice.config import load_config
    from alice.tools import all_tools  # noqa: F401 - the real tools' descriptions go into the setup

    cfg = load_config()
    agent = NS(messages=[{"role": "system", "content": "-"}], tools={}, router=NS(newest=lambda ref: "gemini:gemini-x-flash"), ctx=NS(state={}, config=cfg), config=cfg)
    router = NS(newest=lambda ref: "gemini:gemini-x-flash", chat=lambda model, messages: NS(message={"content": "340 lira"}))
    return live.Asker(cfg, agent, router)


@pytest.mark.parametrize("way", range(4))
def test_the_run_counts_a_model_that_does_it_and_one_that_does_not(asker, way):
    from evals.mind.live import WAYS, ask, with_tools

    way = [*WAYS, *with_tools(WAYS[1:2], "short")][way]
    for hard in CASES:
        case = hard.case(1)
        ws = Follows(case, thinks=bool(way.level))
        ran = ask(asker, way, "gemini-live-1", case, lambda ws=ws: ws)
        assert ran.done and not ran.why, (hard.id, ran.log, ran.said)
        text = ws.setup["systemInstruction"]["parts"][0]["text"]
        assert ("Loadable tools" in text) is way.old and ("thinkingConfig" in ws.setup["generationConfig"]) is bool(way.level)
        assert all(before in text for before, _s, _a in case.before) and "{date}" not in text and ("# Sites, videos, music" in text) is way.short
        case = hard.case(1)
        assert not ask(asker, way, "gemini-live-1", case, lambda case=case: Follows(NS(world=case.world, plan=[("say", "Oldu.")]), bool(way.level))).done


def test_a_question_to_the_stronger_model_is_answered_and_a_job_given_away_does_not_count(asker):
    from evals.mind.live import WAYS, ask

    case = next(h for h in CASES if h.kind == "steps").case(2)
    ws = Follows(case, first=[{"name": "think", "args": {"question": "toplam?"}}])
    ran = ask(asker, WAYS[1], "gemini-live-1", case, lambda: ws)
    assert ran.done and any("340 lira" in json.dumps(m, ensure_ascii=False) for m in ws.sent)
    ws = Follows(case, first=[{"name": "hand_over", "args": {"request": "x"}}])
    assert not ask(asker, WAYS[1], "gemini-live-1", case, lambda: ws).done
    note = next(h for h in CASES if h.id == "a-note-to-keep").case(1)  # except where that is what is right without the tool for it
    ws = Follows(note, first=[{"name": "hand_over", "args": {"request": "x"}}])
    assert ask(asker, WAYS[1], "gemini-live-1", note, lambda: ws).done


def test_what_the_command_tools_did_can_be_done_with_them_too():
    calls = {"a-video-by-its-name": lambda s: ("youtube", {"action": "play", "query": s}), "a-song-by-its-name": lambda s: ("spotify", {"action": "play", "query": s}),
             "pause-it-and-turn-it-down": lambda s: [("media", {"action": "play_pause"}), ("media", {"action": "volume_down", "times": 2})]}
    for name, call in calls.items():
        case = next(h for h in CASES if h.id == name).case(1)
        got = call(case.say)
        for tool, args in got if isinstance(got, list) else [got]:
            case.world.do(tool, args)
        assert case.done(case.world, "Oldu."), name
    video = next(h for h in CASES if h.id == "a-video-by-its-name").case(1)
    assert "NOT DONE" in video.world.do("youtube", {"action": "play", "query": "başka bir şey"})[0] and not video.done(video.world, "Oldu.")


def test_both_lists_of_tools_are_asked_side_by_side_and_told_apart():
    from evals.mind.__main__ import report
    from evals.mind.live import WAYS, Ran, with_tools

    assert with_tools(WAYS, "long") == WAYS
    assert [(w.name, w.short) for w in with_tools(WAYS, "short")] == [("now/13", True), ("now+low/13", True)]
    ways = with_tools(WAYS[:2], "both")
    assert [(w.name, w.short) for w in ways] == [("now", False), ("now/13", True)]
    cases = [next(c for c in CASES if not c.apart), next(c for c in CASES if c.apart), next(c for c in reversed(CASES) if not c.apart)]
    rows = {(w.name, c.id, t): Ran(done=not w.short or c is cases[2], first=1, end=2, log=["youtube {} -> x" if not w.short else "reflex {} -> y"]) for w in ways for c in cases for t in range(2)}
    text = report(ways, cases, rows, 2)
    assert f"{cases[0].id}: 2/2 with 22 tools (youtube), 0/2 with 13 (reflex)" in text and "1 that are kept apart" in text
    assert cases[1].id not in text and cases[2].id not in text
    for r in rows.values():
        r.done = True
    assert "came out the same with both" in report(ways, cases, rows, 2)


def test_the_key_is_in_no_error_and_the_report_says_what_the_numbers_mean():
    from evals.mind.__main__ import report
    from evals.mind.live import WAYS, Ran, without

    assert "AIzaSECRET" not in without("AIzaSECRET", "wss://x/ws?key=AIzaSECRET refused AIzaSECRET")
    cases = CASES[:4]
    rows = {(w.name, c.id, 0): Ran(done=w.name == "now+low" or w.name == "now" and i == 0, first=0.9 + (w.name == "now+low") * 0.4, end=5) for w in WAYS for i, c in enumerate(cases)}
    text = report(WAYS, cases, rows, 1)
    assert "0/4" in text and "4/4" in text and "one_model_thinking low" in text
    for r in rows.values():
        r.first += 5 * (r.first > 1)
    assert "leave it as it is" in report(WAYS, cases, rows, 1)


def test_one_command_starts_it_and_a_copy_without_the_list_says_so(monkeypatch, tmp_path, capsys):
    import alice.evals as ae
    import evals.mind.__main__ as runner

    asked = []
    monkeypatch.setattr(runner, "main", lambda argv: asked.append(argv) or 0)
    assert ae.eval_cmd(["--live"]) == 0 and asked == [["--gemini"]]
    monkeypatch.setattr(ae, "__file__", str(tmp_path / "alice" / "evals.py"))
    assert ae.eval_cmd(["--live"]) == 1 and "alice update" in capsys.readouterr().out


def test_turning_it_down_is_not_a_level_set_blind():
    case = next(h for h in CASES if h.id == "pause-it-and-turn-it-down").case(1)
    case.world.do("media", {"action": "play_pause"})
    case.world.do("media", {"action": "set_volume", "percent": 100})
    assert not case.done(case.world, "Oldu.")

