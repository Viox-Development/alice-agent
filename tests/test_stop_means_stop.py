"""What the bug hunt of 22 December found where ALICE acts (docs of the cases: the names of the tests).

Each of these ran green before, because the tests stopped a job in the middle of an action, never while a model was still
choosing one, or asked only for the orders, never for their opposites."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest
from PIL import Image

from alice.modes import drive, dry_run, step_confirm
from alice.reflex import instant, observers, target
from alice.reflex.agent import ScreenAgent
from alice.reflex.observers import DesktopObserver
from alice.reflex.perceive import Item, Screen
from alice.safety import killswitch
from alice.tools import computer, desktop
from alice.tools.base import ToolContext, ToolError
from tests.conftest import FakeProvider, make_config, tool_call
from tests.test_agent import make_agent
from tests.test_multistep import plan
from tests.test_screen_agent import Brain


class Pointer:
    """pyautogui, recording what would really be sent."""

    FAILSAFE, FAILSAFE_POINTS = True, [(0, 0)]

    def __init__(self):
        self.sent: list[str] = []

    def __getattr__(self, name):
        def call(*a, **k):
            if name == "position":
                return (500, 500)
            self.sent.append(name)

        return call


@pytest.fixture
def pg(monkeypatch):
    p = Pointer()
    monkeypatch.setattr(computer, "_pyautogui", lambda: p)
    monkeypatch.setattr(drive.monitor, "listen", lambda: True)
    killswitch.global_kill_switch.reset()
    drive.new_turn()
    yield p
    killswitch.global_kill_switch.reset()
    drive.new_turn()


def context(tmp_path, mode="drive", **state):
    return ToolContext(cwd=tmp_path, config=make_config({"fast": ["a:m"]}), state={"execution_mode": mode, **state})


def esc_twice():
    killswitch.global_kill_switch.notify_esc()
    killswitch.global_kill_switch.notify_esc()


SAVE = Item("i1", "ocr", "Text", "Save", (0.4, 0.4, 0.6, 0.6))


def window(ctx, title="Paint"):
    obs = DesktopObserver(ctx, title)
    obs._rect = (100, 100, 800, 600)
    obs.screen = lambda goal="": Screen(title, "desktop", [SAVE], image=Image.new("RGB", (800, 600), "white"))
    return obs


# ------------------------------------------------------------------------------------------------- Esc twice
def test_esc_twice_while_the_model_chooses_sends_nothing(pg, tmp_path):
    ctx = context(tmp_path)

    class Slow(Brain):
        def decide(self, *a, **k):
            esc_twice()  # the answer is on its way
            return super().decide(*a, **k)

    agent = ScreenAgent(window(ctx), Slow([{"action": "click", "item": "Save"}]), settle=0)
    agent.step_ctx = ctx
    res = agent.run("save it, then close the window", max_steps=3)
    assert pg.sent == [] and res.status == "aborted"


@pytest.mark.parametrize("act", [lambda ob: ob.click_at(0.5, 0.5), lambda ob: ob.drag_at(0.1, 0.1, 0.5, 0.5),
                                 lambda ob: ob.act("click", SAVE), lambda ob: ob.act_escalated("click", SAVE)])
def test_no_input_passes_after_esc_twice(pg, tmp_path, act):
    ob = window(context(tmp_path))
    esc_twice()
    with pytest.raises(drive.JobStopped):
        act(ob)
    assert pg.sent == []


def test_a_browser_click_doesnt_pass_either(tmp_path):
    ob = observers.BrowserObserver.__new__(observers.BrowserObserver)
    ob.ctx, ob.b = context(tmp_path), SimpleNamespace(page=None)
    esc_twice()
    try:
        for act in (lambda: ob.click_at(0.5, 0.5), lambda: ob.drag_at(0, 0, 1, 1), lambda: ob.act("click", SAVE)):
            with pytest.raises(drive.JobStopped):
                act()
    finally:
        killswitch.global_kill_switch.reset()


def test_drive_needs_its_emergency_stop(pg, tmp_path):
    ctx = context(tmp_path)
    ctx.config.data["safety"] = {"kill_switch": False}
    with pytest.raises(drive.DriveNotAllowed, match="kill switch is disabled"):
        drive.before_input(ctx)
    with pytest.raises(ToolError):
        desktop.ui_act(ctx, 1, "click")


def test_alices_own_escapes_are_not_the_users(pg, monkeypatch):
    switch = killswitch.global_kill_switch
    class Poller(Pointer):  # GetAsyncKeyState sees her key like any other
        def __getattr__(self, name):
            if name == "press":
                return lambda key: switch.notify_esc()
            return super().__getattr__(name)

    monkeypatch.setattr(computer, "_pyautogui", lambda: Poller())
    computer.press_keys("escape")
    computer.press_keys("esc")
    assert not switch.aborted
    assert not switch.notify_esc(100.0) and switch.notify_esc(100.1)  # a clock of its own, as other tests use
    switch.reset()
    # Windows' clock moves in steps of 16 ms: 60 ms could read as 47, which is still her own key's 50.
    time.sleep(switch.OWN_TAIL + 0.05)
    esc_twice()
    assert switch.aborted


# ------------------------------------------------------------------------------------------------- Preview
def test_preview_never_moves_the_mouse(pg, tmp_path):
    ctx = context(tmp_path, "dry_run")
    p = dry_run.PreviewPlan("draw a rectangle")
    real = window(ctx)
    seen = dry_run.RecordingObserver(real, p, hud=False)
    agent = ScreenAgent(real, Brain([{"action": "draw_across", "item": "Save"}]), settle=0)
    agent.execution_mode, agent.step_ctx = "dry_run", ctx
    dry_run.preview_reflex(agent, seen, p, "draw a rectangle", ["draw a rectangle on the canvas"])
    seen.drag_at(0.1, 0.1, 0.5, 0.5)
    assert pg.sent == [] and p.steps[-1].verb == "drag"
    for name in ("act_escalated", "press_enter", "back", "scroll"):
        with pytest.raises(RuntimeError):
            getattr(seen, name)
    for act in (lambda: real.click_at(0.5, 0.5), lambda: real.drag_at(0, 0, 1, 1)):  # the second lock
        with pytest.raises(dry_run.PreviewOnly):
            act()
    assert pg.sent == []


# ------------------------------------------------------------------------------------------------- the words
@pytest.mark.parametrize("words", [
    "Kaydet'e tıklama", "sakın Kaydet'e tıklama", "Kaydet'e tıkladın mı", "şuna tıklama", "buna tıklayamıyorum",
    "bu linke tıkladım", "buna tıklayayım mı", "bu videoyu oynatma", "bu videoyu başlatma", "Satın Al'a tıklama",
    "don't click Save", "should I click this button", "did you click this button", "what happens if I click this button"])
def test_not_an_order_to_click(words):
    assert target.parse(words) is None and not target.on_screen_request(words)


@pytest.mark.parametrize("words", [
    "Kaydet'e tıkla", "şuna tıklar mısın", "Kaydet'e tıklayabilir misin", "bu videoyu oynat", "bu videoyu başlatsana",
    "ilk videoya tıklayıver", "can you click this", "click the Save button", 'click the "Don\'t save" button'])
def test_still_an_order_to_click(words):
    assert target.parse(words) is not None


# ------------------------------------------------------------------------------------------------- opening an app
def test_a_word_in_a_window_title_is_not_an_app(monkeypatch):
    import shutil

    monkeypatch.setattr(shutil, "which", lambda n: None)
    monkeypatch.setattr(instant, "_windows", lambda: [SimpleNamespace(title="Artist - Song", process="Spotify.exe")])
    monkeypatch.setattr(instant, "_open_windows", lambda: [
        "kedi videoları - YouTube - Opera", "Kitap özeti - Google Dokümanlar - Opera", "#genel | Sunucu - Discord"])
    monkeypatch.setattr(desktop, "_START_APPS", [("Ses Kaydedicisi", "r"), ("Filmler ve TV", "t"), ("Not Defteri", "n"),
                                                 ("Opera GX Tarayıcısı", "o")])
    for name in ("kitap", "kedi", "YouTube", "Google", "ses", "film", "not", "deft"):
        assert not instant.known_app(name), name
    for name in ("Discord", "discord", "Spotify", "Opera", "Not Defteri", "Ses Kaydedicisi"):
        assert instant.known_app(name), name


def test_an_app_nobody_knows_is_not_done():
    told = "instant command (open kitap): acted: 'kitap' was not found among installed programs; the start command was sent anyway. [0 model calls]"
    assert instant.closing_words(told) == ""


# ------------------------------------------------------------------------------------------------- ui_act
class Button:
    def __init__(self, name, sent):
        self.name, self.sent = name, sent

    def invoke(self):
        self.sent.append(self.name)


def test_ui_act_is_a_drive_step(pg, tmp_path):
    sent: list[str] = []
    ctx = context(tmp_path, ui_elems={1: Button("Open", sent)}, ui_items={1: {"id": 1, "role": "Button", "name": "Open"}})
    desktop.ui_act(ctx, 1, "click")
    assert sent == ["Open"]
    ctx.config.data["drive"] = {**ctx.config.data.get("drive", {}), "allow_drive_mode": False}
    with pytest.raises(drive.DriveNotAllowed):
        desktop.ui_act(ctx, 1, "click")
    assert sent == ["Open"]
    lists = desktop.UIElements()
    assert lists.risk_for({}) == "read" and lists.risk_for({"action": "click", "element_id": 1}) == "computer"


def test_a_look_while_the_user_speaks_leaves_the_jobs_numbers_and_the_focus_alone(pg, tmp_path, monkeypatch):
    from alice.voice.stream_pipeline import passive_capture

    sent: list[str] = []
    on_screen = ["Cancel", "Archive"]

    def collect(ctx, title=None, limit=0, **k):
        ctx.state["ui_elems"] = {n: Button(name, sent) for n, name in enumerate(on_screen, 1)}
        items = [{"id": n, "role": "Button", "name": name, "value": "", "auto_id": "", "enabled": True, "rect": None}
                 for n, name in enumerate(on_screen, 1)]
        ctx.state["ui_items"] = {i["id"]: i for i in items}
        return "Mail", items

    focused: list[str] = []
    monkeypatch.setattr(desktop, "collect_ui_elements", collect)
    monkeypatch.setattr(desktop, "focus_window", lambda t, *a, **k: focused.append(t) or t)
    monkeypatch.setattr(observers, "focused_control", lambda: "")
    monkeypatch.setattr(observers, "front_title", lambda: "Mail")
    monkeypatch.setattr(observers.DesktopObserver, "snapshot", lambda self, hwnd=0: None)  # Windows: no mss on the runner
    ctx = context(tmp_path)
    collect(ctx)  # the job's list: 2 is Archive
    on_screen[:] = ["Cancel", "Delete all", "Archive"]
    passive_capture(ctx)()
    desktop.ui_act(ctx, 2, "click")
    assert sent == ["Archive"] and focused == []


# ------------------------------------------------------------------------------------------------- ask before each step
def asking(answer):
    asked: list[str] = []

    class UI:
        def ask_confirm(self, what, seconds, target=None):
            asked.append(what)
            return answer

    return asked, UI()


def test_every_action_of_the_screen_agent_is_asked_about(pg, tmp_path):
    from alice.computer_agent import Screen as Real

    asked, ui = asking("cancel")
    ctx = context(tmp_path, agent=SimpleNamespace(ui=ui), **{step_confirm.STATE_KEY: True})
    shot = SimpleNamespace(elements=[{"id": 3, "name": "Buy now", "center": (5, 5)}])
    with pytest.raises(step_confirm.StepSkipped):
        Real(ctx).act({"action": "click", "id": 3}, shot)
    assert pg.sent == [] and "Buy now" in asked[0]


def test_windows_asks_before_it_closes_one(workdir, monkeypatch):
    closed: list[str] = []
    monkeypatch.setattr(desktop, "window_op", lambda title, op: closed.append(title) or title)
    agent, _p, _ui = make_agent(["ok"], workdir)
    asked, ui = asking("cancel")
    agent.ctx.state.update({"agent": SimpleNamespace(ui=ui), "execution_mode": "drive", step_confirm.STATE_KEY: True})
    out = agent._run_tool(desktop.Windows(), {"action": "close", "title": "Tez.docx - Word"})
    assert closed == [] and out.text.startswith("SKIPPED") and "Tez.docx" in asked[0]
    agent.ctx.state[step_confirm.STATE_KEY] = False
    agent._run_tool(desktop.Windows(), {"action": "close", "title": "Tez.docx - Word"})
    assert closed == ["Tez.docx - Word"]


# ------------------------------------------------------------------------------------------------- "dur"
def test_stop_ends_a_plan_with_several_steps(workdir):
    script = [plan({"goal": "1. dosya"}, {"goal": "2. dosya"}, {"goal": "3. dosya"})]
    for i in (1, 2, 3):
        script += [tool_call("write_file", {"path": f"{i}.txt", "content": "x"}, cid=f"s{i}"), "RESULT: DONE - yazıldı"]
    agent, _p, _ui = make_agent(script, workdir)
    from alice.multistep import TaskRunner

    runner = TaskRunner(agent.ctx, "üç dosya")
    agent.ctx.state.update(active_task=runner, agent=agent)
    real = runner._do_step

    def step(*a, **k):
        out = real(*a, **k)
        agent.stop()  # "Alice dur", said to her while the first step ends
        return out

    runner._do_step = step
    assert runner.run().startswith("stopped")
    assert (workdir / "1.txt").exists() and not (workdir / "2.txt").exists()


def test_a_stopped_request_is_closed_for_the_model(workdir):
    seen: list[list[dict]] = []

    def script(model, messages, tools, **kw):
        seen.append(messages)
        if len(seen) == 1:
            agent.stop()
            raise KeyboardInterrupt
        return "Merhaba!"

    agent, _p, _ui = make_agent(script, workdir)
    agent.run_turn("gruptaki herkese yarın gelmiyorum yaz")
    agent.run_turn("merhaba")
    roles = [m["role"] for m in seen[1][1:]]
    assert roles == ["user", "assistant", "user"] and "stopped this here" in seen[1][2]["content"]
    from alice.app.server import display_history

    assert not any("stopped this here" in str(i.get("text")) for i in display_history(agent.messages))


# ------------------------------------------------------------------------------------------------- the moment before a turn
@pytest.fixture
def live_chat(tmp_path, monkeypatch):
    from alice.app.server import AppState

    did: list[str] = []
    asked: list[list[str]] = []

    def model(m, messages, tools, **kw):
        if tools:
            asked.append([x["content"] for x in messages if x["role"] == "user"])
        return "tamam"

    monkeypatch.setattr(instant, "_default_actions", lambda: {"scroll": lambda d, n: did.append(d)})
    monkeypatch.setattr(instant, "front_window", lambda *a: None)
    monkeypatch.setattr(drive.monitor, "listen", lambda: True)
    st = AppState(make_config({"brain": ["a:m"], "fast": ["a:m"]}), tmp_path, "yolo", provider_factory=lambda pc: FakeProvider("a", model))
    chat = st.live_chat()
    gate = threading.Event()
    chat.run(gate.wait)  # the window is being read on the chat's thread, ahead of the turn
    yield SimpleNamespace(st=st, chat=chat, gate=gate, did=did, asked=asked)
    gate.set()


def over(chat, limit=10.0):
    end = time.monotonic() + limit
    while chat.busy and time.monotonic() < end:
        time.sleep(0.01)
    assert not chat.busy


@pytest.mark.parametrize("how", ["button", "dur"])
def test_a_stop_before_the_turn_begins_is_kept(live_chat, how):
    s = live_chat
    assert s.st.send("aşağı kaydır", sid=s.chat.sid)[0]
    s.st.stop(s.chat.sid) if how == "button" else s.st.send("dur", sid=s.chat.sid)
    s.gate.set()
    over(s.chat)
    assert s.did == [] and s.chat.outcome == "stopped"
    assert s.st.send("aşağı kaydır", sid=s.chat.sid)[0]  # and only that one
    over(s.chat)
    assert s.did == ["down"]


def test_words_said_before_the_turn_begins_are_not_lost(live_chat):
    s = live_chat
    assert s.st.send("hava nasıl", sid=s.chat.sid)[0]
    assert s.st.send("yarın nasıl olacak", sid=s.chat.sid) == (True, None)
    s.gate.set()
    over(s.chat)
    assert "yarın nasıl olacak" in str(s.asked)


def test_only_the_stopped_turn_is_abandoned(live_chat, monkeypatch):
    s = live_chat
    monkeypatch.setattr(s.st, "STOP_GRACE", 0.4)
    gone: list[object] = []
    monkeypatch.setattr(s.st, "_abandon", gone.append)
    s.chat.turn_no, s.chat.queued = 7, True
    s.st._unstick(s.chat, 6)  # the turn that was stopped is over, the next one works
    assert gone == []
    s.st._unstick(s.chat, 7)
    assert gone == [s.chat]
    s.chat.queued = False

