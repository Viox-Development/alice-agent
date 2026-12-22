"""What the user says or presses while ALICE works on the screen counts before her next input (#1582, #1613, #1619)."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from alice.modes import drive, step_confirm
from alice.modes.interject import Interjection, changes, stop_words
from alice.reflex.agent import ScreenAgent
from alice.reflex.perceive import Item, Screen
from alice.safety import killswitch
from tests.conftest import make_config, tool_call
from tests.test_agent import make_agent
from tests.test_drive_question import hand  # noqa: F401 - the simulated mouse and keyboard
from tests.test_live_session import app, wait_idle  # noqa: F401 - the app with a fake provider
from tests.test_reflex_agent_paths import Script


@pytest.mark.parametrize("text", ["yok, öbürü", "hayır diğer sekme", "Kaydet'e değil Farklı kaydet'e bas", "no, the other one",
                                  "şuna tıklar mısın?", "can you open the second one?", "YouTube'u aç", "bunu neden açtın?",
                                  "ayrıca onu değil bunu aç", "tamam şimdi kaydet", "stop at the third one", "İkinci videoyu aç"])
def test_a_wish_for_something_else_ends_the_job(text):
    assert changes(text) and not stop_words(text)


@pytest.mark.parametrize("text", ["tamam", "Tamam, güzel.", "evet devam et", "ok thanks", "ne kadar kaldı?", "bitti mi", "What are you doing?",
                                  "bir de sonunda ışığı kapat", "then close the window", "", "…", "süper",
                                  "daha hızlı", "daha da hızlan", "faster"])
def test_words_that_change_nothing_let_it_go_on(text):
    assert not changes(text)


class Agent:
    """An agent as far as a screen job sees it."""

    def __init__(self):
        self.cancel = threading.Event()
        self.waiting: list[str] = []
        self.interjection = Interjection(lambda: self.waiting)
        self.ui = None


def context(**drive_cfg):
    config = make_config({})
    config.data["drive"] = {**config.data.get("drive", {}), **drive_cfg}
    agent = Agent()
    return SimpleNamespace(config=config, state={"agent": agent}), agent


@pytest.fixture(autouse=True)
def clean():
    killswitch.global_kill_switch.reset()
    yield
    killswitch.global_kill_switch.reset()


def later(seconds, fn):
    t = threading.Timer(seconds, fn)
    t.daemon = True
    t.start()


# ------------------------------------------------------------------------------------------- before an input
def test_no_input_goes_out_while_the_user_speaks(hand):  # noqa: F811
    ctx, agent = context()
    agent.interjection.listen(True)

    def corrected():
        agent.waiting.append("yok, öbürü")
        agent.interjection.over()

    later(0.1, corrected)
    started = time.monotonic()
    with pytest.raises(drive.UserSpoke):
        drive.before_input(ctx)
    assert 0.08 < time.monotonic() - started < 2


def test_a_step_that_waited_is_chosen_again_and_the_job_goes_on(hand):  # noqa: F811
    ctx, agent = context()
    agent.interjection.listen(True)

    def fine():
        agent.waiting.append("tamam")
        agent.interjection.over()

    later(0.05, fine)
    with pytest.raises(drive.UserResumed):  # the bar had the keyboard meanwhile
        drive.before_input(ctx)
    drive.before_input(ctx)


def test_a_bar_that_is_gone_holds_nothing_up(monkeypatch):
    from alice.modes import interject

    monkeypatch.setattr(interject, "LISTEN", 0.05)
    ctx, agent = context()
    agent.interjection.listen(True)
    drive.hear_out(ctx)
    assert not agent.interjection.speaking


def test_stop_ends_it_even_while_the_user_speaks(hand):  # noqa: F811
    ctx, agent = context()
    agent.interjection.listen(True)
    agent.cancel.set()
    with pytest.raises(drive.JobStopped):
        drive.before_input(ctx)


@pytest.mark.parametrize("on_takeover", ["pause", "stop"])
def test_the_talk_key_is_no_takeover(hand, on_takeover):  # noqa: F811
    ctx, _agent = context(on_takeover=on_takeover)
    ctx.config.data["live"] = {**ctx.config.data.get("live", {}), "talk_key": "<f9>"}
    drive.before_input(ctx)
    for _n in range(3):  # held: the system repeats it
        hand.clock.t += 0.1
        assert not hand.m.key("f9")
    drive.before_input(ctx)
    assert hand.m.key("a") and hand.m.taken


@pytest.mark.parametrize("on_takeover", ["pause", "stop"])
def test_reaching_for_the_bar_never_ends_the_job(hand, on_takeover):  # noqa: F811
    """Ctrl+Space in the bar, or its microphone: she waits, and has the mouse back as soon as they talk."""
    ctx, _agent = context(on_takeover=on_takeover)
    drive.before_input(ctx)
    hand.key("ctrl")
    assert hand.m.paused and not killswitch.global_kill_switch.aborted
    drive.listening()
    assert not hand.m.taken
    drive.before_input(ctx)


def test_a_click_elsewhere_before_they_talk_stays_a_takeover(hand):  # noqa: F811
    ctx, _agent = context()
    drive.before_input(ctx)
    hand.move((300.0, 300.0))
    hand.m.click(at=(300.0, 300.0))
    drive.listening()
    assert hand.m.paused


def test_a_correction_ends_a_pause_at_once(hand):  # noqa: F811
    ctx, agent = context()
    drive.before_input(ctx)
    hand.move((300.0, 300.0))
    agent.waiting.append("yok, öbürü")
    with pytest.raises(drive.UserSpoke):
        drive.wait_for_user(ctx, hand.m, 2.0, sleep=lambda dt: pytest.fail("waited"))


# ------------------------------------------------------------------------------------------- the reflex loop
class Obs:
    kind = "desktop"

    def __init__(self, on_read=lambda n: None):
        self.reads, self.sent, self.on_read = 0, [], on_read

    def screen(self, goal=""):
        self.reads += 1
        self.on_read(self.reads)
        return Screen("App", "desktop", [Item("i1", "ocr", "text", f"Row {self.reads}", (0.1, 0.1, 0.2, 0.2))])

    def act(self, action, item=None, text="", keys="", drop=None):
        self.sent.append(action)


def scroller(ctx, obs):
    """A loop that scrolls until its steps run out."""
    agent = ScreenAgent(obs, Script(*({"action": "scroll_down"} for _n in range(30))), settle=0)
    agent.step_ctx = ctx
    return agent


@pytest.mark.parametrize("how, why", [("stop", "stopped ALICE"), ("words", "said something else")])
def test_the_loop_ends_at_the_step_it_is_on(how, why):
    ctx, agent = context()

    def on_read(n):
        if n == 3:
            agent.cancel.set() if how == "stop" else agent.waiting.append("yok, öbürü")

    obs = Obs(on_read)
    res = scroller(ctx, obs).run("find the last row", max_steps=9)
    assert res.status == "interrupted" and why in res.reason
    assert obs.sent == ["scroll_down", "scroll_down"] and res.steps == 2


def test_words_that_change_nothing_do_not_end_the_loop():
    ctx, agent = context()
    agent.waiting.append("tamam")
    obs = Obs()
    assert scroller(ctx, obs).run("find the last row", max_steps=4).status == "max_steps"
    assert len(obs.sent) == 4


def test_a_plan_and_a_consult_end_too():
    ctx, agent = context()
    obs = Obs(lambda n: agent.cancel.set() if n == 2 else None)
    loop = scroller(ctx, obs)
    loop.consult = lambda situation: pytest.fail("consulted after Stop")
    res = loop.run("a then b", max_steps=9, plan=["a", "b"])
    assert res.status == "interrupted" and obs.reads == 2


# ------------------------------------------------------------------------------------------- inputs placed by sight
def desktop(ctx, monkeypatch, sent):
    from alice.reflex.observers import DesktopObserver
    from alice.tools import computer

    class Pg:
        def __getattr__(self, name):
            return lambda *a, **k: sent.append(name)

    monkeypatch.setattr(computer, "_pyautogui", lambda: Pg())
    ob = DesktopObserver.__new__(DesktopObserver)
    ob.ctx, ob._epoch, ob._rect, ob.title = ctx, None, (0, 0, 1000, 1000), ""
    return ob


@pytest.mark.parametrize("act", [lambda ob: ob.click_at(0.5, 0.5), lambda ob: ob.drag_at(0.1, 0.1, 0.5, 0.5),
                                 lambda ob: ob.act_escalated("click", Item("1", "ax", "Button", "Save", (0.4, 0.4, 0.6, 0.6)))])
def test_every_real_input_of_reflex_passes_the_drive_checks(hand, monkeypatch, act):  # noqa: F811
    sent: list[str] = []
    ctx, agent = context(on_takeover="stop")
    ob = desktop(ctx, monkeypatch, sent)
    act(ob)
    assert sent and hand.m.armed  # the user's hand is watched from here on
    sent.clear()

    hand.move((700.0, 100.0))
    with pytest.raises(drive.UserTakeover):
        act(ob)
    killswitch.global_kill_switch.reset()  # the takeover's abort; a new turn forgets both
    drive.new_turn()
    agent.waiting.append("yok, öbürü")
    with pytest.raises(drive.UserSpoke):
        act(ob)
    agent.waiting.clear()
    ctx.config.data["drive"]["allow_drive_mode"] = False
    with pytest.raises(drive.DriveNotAllowed):
        act(ob)
    assert sent == []


def test_a_click_placed_by_sight_is_asked_about(hand):  # noqa: F811
    ctx, agent = context()
    asked: list[str] = []

    class UI:
        def ask_confirm(self, summary, seconds, target=None):
            asked.append(summary)
            return "cancel"

    agent.ui = UI()
    ctx.state[step_confirm.STATE_KEY] = True
    loop = scroller(ctx, Obs())
    with pytest.raises(step_confirm.StepSkipped) as e:
        loop._ask_seen("click", "what is seen at center")
    assert asked == ["click what is seen at center (reflex)"]
    assert loop._not_sent(e.value, 1, [], Screen("App", "desktop")).status == "needs_confirmation"
    assert loop._not_sent(RuntimeError("x"), 1, [], Screen("App", "desktop")) is None


# ------------------------------------------------------------------------------------------- the slower screen agent
class SlowScreen:
    def __init__(self):
        self.acts: list[dict] = []
        self.raises: list[Exception | None] = []

    def observe(self):
        return SimpleNamespace(png_b64=str(len(self.acts)), elements=[], title="App")

    def act(self, a, shot):
        err = self.raises.pop(0) if self.raises else None
        if err is not None:
            raise err
        self.acts.append(a)
        return "ok"


def screen_agent(screen, ask, ctx):
    from alice.computer_agent import ComputerAgent

    return ComputerAgent(screen, ask, settle=0, learn=False, hear=lambda: drive.hear_out(ctx))


def test_the_screen_agent_does_not_wait_for_its_model_when_the_user_speaks():
    ctx, agent = context()
    answer = threading.Event()

    def ask(messages):
        agent.waiting.append("yok, öbürü")
        answer.wait(5)
        return '{"action": "click", "point": [1, 1]}'

    screen, started = SlowScreen(), time.monotonic()
    res = screen_agent(screen, ask, ctx).run("x")
    answer.set()
    assert res.status == "stopped" and "said something else" in res.summary
    assert screen.acts == [] and time.monotonic() - started < 3


def test_the_screen_agent_ends_where_an_input_is_refused():
    ctx, _agent = context()
    screen = SlowScreen()
    screen.raises = [None, drive.UserResumed("user_resumed: x"), None, drive.UserSpoke("mode_refusal: y")]
    res = screen_agent(screen, lambda m: '{"action": "key", "keys": "down"}', ctx).run("x")
    assert res.status == "stopped" and res.summary == "mode_refusal: y"
    assert len(screen.acts) == 2 and any("user_resumed" in s for s in res.steps)


def test_a_model_error_still_ends_the_screen_agent():
    ctx, _agent = context()

    def ask(messages):
        raise RuntimeError("no model")

    assert screen_agent(SlowScreen(), ask, ctx).run("x").status == "error"


def test_the_screen_agents_inputs_pass_the_drive_checks(hand, monkeypatch):  # noqa: F811
    from alice.computer_agent import Screen as RealScreen
    from alice.tools import computer

    keys: list[str] = []
    monkeypatch.setattr(computer, "press_keys", lambda k: keys.append(k))
    ctx, _agent = context(on_takeover="stop")
    screen = RealScreen(ctx)
    screen.act({"action": "key", "keys": "down"}, None)
    hand.key("a", alice=False)
    with pytest.raises(drive.UserTakeover):
        screen.act({"action": "key", "keys": "down"}, None)
    assert keys == ["down"]


# ------------------------------------------------------------------------------------------- the app
def test_the_turn_keeps_background_results_apart_from_the_user(workdir):
    agent, _provs, _ui = make_agent([], workdir)
    agent.busy = agent._steering = True
    agent.interjection.listen(True)
    assert agent.steer("[task finished] öbürü") and agent._user_waiting() == []
    assert not agent.interjection.redirected()
    assert agent.steer("yok, öbürü") and agent.interjection.redirected()
    assert not agent.interjection.speaking  # the words are here


def test_the_log_says_how_long_the_words_took():
    from alice.config import alice_home

    said = Interjection(lambda: ["yok, öbürü"])
    said.said(300)
    assert said.redirected() and said.redirected()
    lines = (alice_home() / "logs" / "voice-timing.log").read_text(encoding="utf-8").splitlines()
    ours = [line for line in lines if "change_ms=" in line]
    assert len(ours) == 1 and int(ours[0].rsplit("=", 1)[1]) >= 300  # once, and never the words


@pytest.fixture
def working(app, monkeypatch):  # noqa: F811
    """ALICE Live in the middle of a reflex call that goes on until something ends it."""
    from alice.tools.base import ToolResult

    state, client, prov = app
    at_work, seen = threading.Event(), []

    def run(ctx, **kw):
        at_work.set()
        end = time.monotonic() + 10
        while time.monotonic() < end:
            try:
                drive.hear_out(ctx)
            except drive.JobEnded as e:
                seen.append(type(e).__name__)
                return ToolResult(str(e), is_error=True)
            time.sleep(0.01)
        return ToolResult("never ended")

    # on the tool itself: another test's patch there can leave its own `run` in front of the class's
    monkeypatch.setattr(state.live_chat().agent.tools["reflex"], "run", run)
    calls = [tool_call("reflex", {"goal": "x", "target": "desktop"})]
    prov.script = lambda model, messages, tools, **kw: (calls.pop() if calls and tools and any(
        "work on it" in str(m.get("content")) for m in messages) else "done")
    state.cfg.agent["quick_replies"] = False
    assert client.post("/api/send", json={"text": "work on it", "sid": "alice-live"}).json()["ok"]
    assert at_work.wait(10)
    yield SimpleNamespace(state=state, client=client, chat=state.live, seen=seen, prov=prov)
    state.live.agent.stop()
    wait_idle(state.live)


def test_dur_stops_live_without_a_model(working):
    asked = len(working.prov.calls)
    r = working.client.post("/api/send", json={"text": "Dur!", "sid": "alice-live", "word_ms": 200}).json()
    assert r["ok"]
    wait_idle(working.chat)
    assert working.seen == ["JobStopped"] and len(working.prov.calls) == asked


def test_a_correction_reaches_the_running_job_and_the_turn_goes_on(working):
    working.client.post("/api/live/listening", json={"on": True})
    assert working.chat.agent.interjection.speaking
    working.client.post("/api/live/listening", json={"on": False, "words": True})
    assert working.chat.agent.interjection.speaking and working.seen == []
    assert working.client.post("/api/send", json={"text": "yok, öbürü", "sid": "alice-live"}).json()["ok"]
    wait_idle(working.chat)
    assert working.seen == ["UserSpoke"]
    texts = [str(m.get("content")) for m in working.chat.agent.messages]
    assert any("yok, öbürü" in t for t in texts) and "said something else" in " ".join(texts)


def test_nothing_was_said_after_all(working):
    working.client.post("/api/live/listening", json={"on": True})
    working.client.post("/api/live/listening", json={"on": False})
    assert not working.chat.agent.interjection.speaking and working.seen == []


def test_an_idle_live_is_not_held(app):  # noqa: F811
    state, client, _prov = app
    assert client.post("/api/live/listening", json={"on": True}).json()["ok"]
    assert state.live is None or not state.live.agent.interjection.speaking
