"""What the hunt of 22 December found and its first fixes left: a request that an error ended is over for every model, ALICE's
own bar is not what a click lands on, and what she can't say or use is shown."""

from __future__ import annotations

import ctypes
import sys
from types import SimpleNamespace as NS

import pytest

from alice import config as C
from alice.modes import drive
from alice.reflex.instant import match_instant_command
from alice.reflex.observers import BAR_TITLE, DesktopObserver
from alice.reflex.perceive import Item
from alice.tools import computer, desktop
from alice.tools.base import ToolContext, ToolError
from alice.voice import assistant as A
from alice.voice import floor, one_alice
from alice.voice.live_command import CommandSession
from tests.conftest import make_config
from tests.test_agent import make_agent
from tests.test_live_direct_voice import session as live_session
from tests.test_voice_assistant_paths import make as make_voice
from tests.test_voice_floor import Mic, listening_va

# ------------------------------------------------------------------------------------------------- a request that failed
FAILED = [{"role": "system", "content": "s"}, {"role": "user", "content": "gruba gelmiyorum yaz"},
          {"role": "assistant", "content": "None of the models could answer.\n\nraw text", "_notice": True, "_error": True},
          {"role": "user", "content": "merhaba"}]


def test_a_request_that_crashed_is_closed_for_the_model(workdir):
    seen: list[list[dict]] = []

    def script(model, messages, tools, **kw):
        seen.append(messages)
        if len(seen) == 1:
            raise RuntimeError("boom")
        return "Merhaba!"

    agent, _p, _ui = make_agent(script, workdir)
    with pytest.raises(RuntimeError):
        agent.run_turn("gruptaki herkese yarın gelmiyorum yaz")
    agent.run_turn("merhaba")
    assert [m["role"] for m in seen[-1][1:]] == ["user", "assistant", "user"] and "not finished" in seen[-1][2]["content"]
    from alice.app.server import display_history

    assert not any("not finished" in str(i.get("text")) for i in display_history(agent.messages))


def test_the_live_models_know_that_a_request_came_to_nothing():
    asked = live_session(None, NS(tools={}, messages=FAILED, ctx=NS(state={}), ui=NS()))
    assert isinstance(asked, CommandSession)
    for text in (one_alice.recent(FAILED), asked._recent()):
        rows = text.split("\n")
        assert len(rows) == 3 and rows[1].startswith("ALICE: [") and "not finished" in rows[1] and "raw text" not in text


def test_the_one_live_models_request_that_nobody_could_answer_is_closed_too(workdir):
    from alice.providers.openai_compat import ProviderError
    from alice.voice.one_model_bar import BarSession

    agent, _p, _ui = make_agent(lambda *a, **k: ProviderError("unreachable", "connection refused"), workdir)

    class Gone:  # the live model's connection ended in the job, and the chat model can't be reached either
        def chat(self, *a, **k):
            raise RuntimeError("the connection ended")

        def take_words(self):
            return ""

        def leave(self):
            pass

    agent.pilot = Gone()
    agent.run_turn("mavi videoya tıkla")
    rows = BarSession(agent.config, agent)._recent().split("\n")
    assert rows[0].endswith("mavi videoya tıkla") and "not finished" in rows[1] and len(rows) == 2


# ------------------------------------------------------------------------------------------------- the bar over the place of a click
BAR, APP = 7, 5


class User32:
    """The bar at 640 to 1280, 936 to 1008, over an app that fills the screen."""

    def __init__(self, title=BAR_TITLE, goes=True):
        self.title, self.goes, self.shown, self.log = title, goes, True, []
        u = self

        class Under:
            argtypes = restype = None

            def __call__(self, p):
                return BAR if u.shown and 640 <= p.x < 1280 and 936 <= p.y < 1008 else APP

        self.WindowFromPoint = Under()

    def FindWindowW(self, _cls, title):
        return BAR if title == self.title else 0

    def GetAncestor(self, h, _how):
        return getattr(h, "value", h)

    def GetWindowTextW(self, h, buf, _n):
        buf.value = self.title if h.value == BAR else "Paint"

    def ShowWindowAsync(self, h, how):
        assert h.value == BAR
        self.log.append(("show", how))
        self.shown = bool(how) or not self.goes


@pytest.fixture
def screen(monkeypatch):
    def begin(**kw):
        u = User32(**kw)

        class Mouse:
            def __getattr__(self, name):
                def call(*a, **k):
                    if name in ("click", "doubleClick", "rightClick", "dragTo"):
                        u.log.append((name, "bar" if u.shown and kw.get("title") is None else "app"))
                return call

        monkeypatch.setattr(ctypes, "windll", NS(user32=u), raising=False)
        monkeypatch.setattr(drive.sys, "platform", "win32")
        monkeypatch.setattr(computer, "_pyautogui", lambda: Mouse())
        monkeypatch.setattr(drive, "driving", lambda ctx, mon=None: __import__("contextlib").nullcontext())
        monkeypatch.setattr(drive, "BAR_GOES", 0.05, raising=False)
        monkeypatch.setattr(drive, "BAR_STAYS_AWAY", 0.0, raising=False)
        return u

    return begin


def observer(tmp_path):
    obs = DesktopObserver(ToolContext(cwd=tmp_path, config=make_config({"fast": ["a:m"]}), state={"execution_mode": "drive"}), "Paint")
    obs._rect = (0, 0, 1920, 1040)
    obs._guard = lambda action: None
    obs._live_point = obs._point
    return obs


UNDER = Item("i1", "ocr", "Text", "Save", (0.48, 0.92, 0.52, 0.95))
FREE = Item("i2", "ocr", "Text", "Open", (0.1, 0.1, 0.2, 0.2))


@pytest.mark.parametrize("act", [lambda o: o.click_at(0.5, 0.935), lambda o: o.drag_at(0.1, 0.1, 0.5, 0.935), lambda o: o.act("click", UNDER),
                                 lambda o: o.act("double_click", UNDER), lambda o: o.act("right_click", UNDER),
                                 lambda o: o.act("drag", FREE, drop=UNDER), lambda o: o.act_escalated("click", UNDER)])
def test_a_click_under_the_bar_reaches_the_window_under_it(screen, tmp_path, act):
    u = screen()
    act(observer(tmp_path))
    assert u.log[0] == ("show", 0) and u.log[1][1] == "app" and u.log[2:] == [("show", 8)]


def test_elsewhere_the_bar_stays_and_a_window_of_another_name_too(screen, tmp_path):
    u = screen()
    observer(tmp_path).act("click", FREE)
    assert u.log == [("click", "bar")]  # shown all the time
    u = screen(title="ALICE Live notes - Notepad")
    observer(tmp_path).act("click", UNDER)
    assert u.log == [("click", "app")]


def test_a_bar_that_does_not_go_away_is_not_clicked(screen, tmp_path):
    u = screen(goes=False)
    with pytest.raises(ToolError, match="nothing was sent"):
        observer(tmp_path).click_at(0.5, 0.935)
    assert u.log == [("show", 0), ("show", 8)]


def test_an_element_without_invoke_is_clicked_under_the_bar(screen):
    u = screen()
    el = NS(rectangle=lambda: NS(left=900, top=940, right=1000, bottom=1000),
            click_input=lambda: u.log.append(("click", "bar" if u.shown else "app")))
    desktop._with_mouse(el)
    assert u.log == [("show", 0), ("click", "app"), ("show", 8)]


def test_the_computer_tool_clicks_under_the_bar_too(screen, tmp_path, monkeypatch):
    u = screen()
    ctx = observer(tmp_path).ctx
    monkeypatch.setattr(computer, "to_real", lambda ctx, x, y: (x, y))
    monkeypatch.setattr(computer, "_screen_signature", lambda *a: None)
    computer.Computer().run(ctx, action="click", x=960, y=970)
    assert u.log == [("show", 0), ("click", "app"), ("show", 8)]


@pytest.mark.skipif(sys.platform == "win32", reason="the other systems")
def test_other_systems_ask_nothing():
    with drive.clear_of_bar((960, 970), None):
        pass


# ------------------------------------------------------------------------------------------------- the sound
@pytest.mark.parametrize("said, key", [("sesi düşür", "volumedown"), ("sesi biraz düşürür müsün", "volumedown"), ("ses kıs", "volumedown"),
                                       ("ses düşür", "volumedown"), ("ses aç", "volumeup"), ("sesi aç", "volumeup")])
def test_the_computers_sound_needs_no_model(said, key):
    plan = match_instant_command(said)
    assert plan is not None and (plan.kind, plan.arg) == ("key", key)


@pytest.mark.parametrize("said", ["sesini kıs", "sesini biraz kısar mısın", "sesini aç", "sesini azalt", "sesini kapat", "videonun sesini kıs"])
def test_its_sound_is_for_the_model(said):
    assert match_instant_command(said) is None


# ------------------------------------------------------------------------------------------------- "Hey Alice"
@pytest.mark.parametrize("muted, island, shown, said", [(True, False, ["Fatura gönderilemedi"], 0), (True, True, [], 0), (False, False, [], 1)])
def test_a_result_after_alice_dur_is_shown_somewhere(monkeypatch, muted, island, shown, said):
    from alice.hud import views

    told: list[str] = []
    va, _agent, sp = make_voice(on_trouble=told.append)
    monkeypatch.setattr(views, "speech", lambda text: island)
    va.muted = muted
    va._announce("Fatura gönderilemedi")
    assert told == shown and len(sp.said) == said


def test_that_the_bar_has_the_ear_is_in_the_log_once_each_time(monkeypatch):
    log: list[str] = []
    va, _agent, _sp = listening_va(monkeypatch)
    monkeypatch.setattr(A, "voice_log", log.append)
    does = {8: lambda: floor.take(floor.BAR), 5: lambda: floor.free(floor.BAR), 3: lambda: floor.take(floor.CALL)}
    va._listen(Mic(va, 9, lambda n: does.get(n, lambda: None)()), None, None)
    floor.free(floor.CALL)
    assert [line for line in log if "hears nothing" in line] == [f'"Hey Alice" hears nothing now: the {who} listens' for who in ("bar", "call")]


# ------------------------------------------------------------------------------------------------- keys
def test_a_system_variable_in_place_of_a_saved_key_is_said(monkeypatch, tmp_path):
    from alice import doctor
    from alice.app.server import AppState
    from tests.conftest import FakeProvider

    monkeypatch.setattr(C, "read_env", lambda path=None: {"GROQ_API_KEY": "saved-1234567890", "MISTRAL_API_KEY": "same-1234567890"})
    monkeypatch.setenv("GROQ_API_KEY", "of-the-system-0987")
    monkeypatch.setenv("MISTRAL_API_KEY", "same-1234567890")
    row = doctor.check_keys()
    assert row.status == "warn" and "GROQ_API_KEY" in row.detail and "MISTRAL" not in row.detail and "0987" not in row.detail
    st = AppState(make_config({"brain": ["a:m"]}), tmp_path, "yolo", provider_factory=lambda pc: FakeProvider("a", lambda *a, **k: ""))
    rows = {k["key"]: k for k in st.keys()["keys"]}
    assert "GROQ_API_KEY in the system's" in rows["GROQ_API_KEY"]["preview"] and rows["GROQ_API_KEY"]["preview"].startswith("••••7890")
    assert rows["MISTRAL_API_KEY"]["preview"] == "••••7890"
    monkeypatch.setenv("GROQ_API_KEY", "saved-1234567890")
    assert doctor.check_keys().status == "ok"
