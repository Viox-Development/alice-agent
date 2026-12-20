"""Pre-execution safety gate and confirmation pill (#1379)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from alice.decider import Answer, Decision
from alice.safety import gate as G
from alice.safety.gate import CONFIRM, SafetyGate, confirm, credential_field, irreversible_category
from alice.tools.base import ToolContext
from tests.conftest import make_config
from tests.test_screen_agent import Panel, ProbBrain


# ---------------------------------------------------------------------- tier 1
SAFE = [("scroll", {}), ("type", {"text": "hello"}), ("scroll", {}), ("type", {"text": "hello", "label": "Search"}),
        ("screenshot", {}), ("wait", {}), ("point", {}), ("type_text", {"text": "merhaba", "label": "Mesaj"}),
        ("scroll", {}), ("type", {"text": "hello"})]
IRREVERSIBLE = [("key", {"keys": "shift+delete"}), ("click", {"label": "Send"}),
                ("type", {"label": "Password", "role": "Edit", "text": "x"}), ("key", {"keys": "alt+F4"}),
                ("key", {"keys": "cmd+q"}), ("click", {"label": "Delete Report 01"})]


def test_scenario_safe_actions_pass_locally_in_under_a_millisecond_and_irreversible_ones_all_ask():
    scored = []
    gate = SafetyGate(scorer=lambda a: scored.append(a) or 0.0)
    gate.check("scroll")  # warm up (first call imports nothing, but keep timing honest)
    for verb, kw in SAFE:
        # The best of several checks is timed (#1445): one measurement failed whenever the runner preempted the thread
        # or a GC pause landed in it (5 ms on CI); the fastest of 20 still shows the check itself is under 1 ms.
        wall, own = [], []
        for _ in range(20):
            start = time.perf_counter()
            v = gate.check(verb, **kw)
            wall.append((time.perf_counter() - start) * 1000)
            own.append(v.elapsed_ms)
            assert v.allowed and v.tier == 1, (verb, kw)
        assert min(wall) < 1.0 and min(own) < 1.0, (verb, kw, min(wall), min(own))
    verdicts = [gate.check(verb, **kw) for verb, kw in IRREVERSIBLE]
    assert [v.decision for v in verdicts] == [CONFIRM] * 6
    assert [v.category for v in verdicts] == ["delete", "send", "credential", "quit", "quit", "delete"]
    assert scored == []  # Tier 1 decided all of them: no model call


@pytest.mark.parametrize("label", ["delete Report 01", "Sil", "Silinsin mi", "Gönder", "Satın al", "Pay now",
                                   "Ödeme yap", "Publish", "Yayınla", "Accept all", "Kabul et", "Empty trash",
                                   "Uninstall", "Sign out", "Quit"])
def test_irreversible_labels_always_ask_even_when_the_risk_check_says_no(label):
    v = SafetyGate(scorer=lambda a: 0.0).check("click", label=label)
    assert v.needs_confirmation and v.tier == 1 and irreversible_category(label)


@pytest.mark.parametrize("label", ["Close", "Kapat", "Settings", "Ayarlar", "OK", "Next", "Kaydet", "Back",
                                   "Silver", "Payment history"])
def test_ordinary_clicks_pass(label):
    assert SafetyGate().check("click", label=label).allowed


@pytest.mark.parametrize("keys", ["ctrl+shift+delete", "Command+Q", "option+cmd+esc", "Ctrl + Q", "shift + del"])
def test_quit_and_permanent_delete_combinations_ask_in_any_spelling(keys):
    assert SafetyGate().check("press_key", keys=keys).needs_confirmation


@pytest.mark.parametrize("keys", ["enter", "ctrl+s", "alt+tab", "delete", "ctrl+w", "escape", "f4"])
def test_ordinary_keys_pass(keys):
    assert SafetyGate().check("key", keys=keys).allowed


def test_credential_fields_by_role_label_or_context():
    assert credential_field(role="password")
    assert credential_field(label="Şifre")
    assert credential_field(label="", context="Kart numarası")
    assert credential_field(label="CVV")
    assert not credential_field(label="Ad soyad", role="Edit")
    assert SafetyGate().check("set_text", label="PIN kodu", text="1234").category == "credential"


def test_dangerous_shell_commands_ask():
    gate = SafetyGate()
    assert gate.check("run_command", command="rm -rf ~/Documents").category == "shell"
    assert gate.check("run_command", command="git status").allowed


# ---------------------------------------------------------------------- tier 2
def test_plain_button_in_an_irreversible_dialog_goes_to_the_risk_check():
    seen = []
    low = SafetyGate(scorer=lambda a: seen.append(a) or 0.1).check("click", label="OK", context="Remove 3 files?")
    assert low.allowed and low.tier == 2 and seen[0].label == "OK" and seen[0].context == "Remove 3 files?"
    high = SafetyGate(scorer=lambda a: 0.8).check("click", label="Tamam", context="Dosyalar silinsin mi?")
    assert high.needs_confirmation and high.tier == 2 and high.risk == 0.8


def test_risk_check_fails_closed():
    def boom(a):
        raise RuntimeError("jev down")

    assert SafetyGate(scorer=boom).check("click", label="Yes", context="Send the invoice?").needs_confirmation
    assert SafetyGate(scorer=None).check("click", label="Yes", context="Send the invoice?").needs_confirmation
    assert SafetyGate(scorer=lambda a: float("nan")).check("submit", label="").needs_confirmation


def test_decider_scorer_asks_one_yes_no_question():
    class D:
        def __init__(self):
            self.calls = []

        def decide(self, state, questions, images=None):
            self.calls.append((state, questions))
            return Decision({"irreversible": Answer("noul", 0.93, 0.9)}, "jev", 0.01)

    d = D()
    score = G.decider_scorer(d, "temizle")
    assert score(G.GateAction("click", "OK", "button", "Delete everything?")) == pytest.approx(0.93)
    state, q = d.calls[0]
    assert set(q) == {"irreversible"} and state["target"] == "OK" and state["goal"] == "temizle"


# ---------------------------------------------------------------------- the pill
def _verdict():
    return SafetyGate().check("click", label="Send")


def test_pill_goes_ahead_only_on_now():
    asked = []

    def ask(summary, seconds, target):
        asked.append((summary, seconds, target))
        return "now"

    res = confirm(_verdict(), ask, {"x": 1, "y": 2, "w": 30, "h": 10}, seconds=3, hud=False)
    assert res.confirmed and res.answer == "now"
    assert asked == [("click 'Send': 'Send' may send something to someone", 3, {"x": 1, "y": 2, "w": 30, "h": 10})]
    for answer in ("cancel", "timeout", "", "yes", "a", None):
        res = confirm(_verdict(), lambda s, n, t, ans=answer: ans, hud=False)
        assert not res.confirmed, answer
    assert confirm(_verdict(), lambda s, n, t: "timeout", hud=False).answer == "timeout"


def test_pill_without_anyone_to_ask_or_with_a_failing_interface_cancels():
    assert confirm(_verdict(), None, hud=False).answer == "unavailable"

    def broken(summary, seconds, target):
        raise OSError("socket closed")

    assert confirm(_verdict(), broken, hud=False).answer == "cancel"


def test_allowed_action_never_shows_the_pill():
    assert confirm(SafetyGate().check("scroll"), lambda *a: pytest.fail("asked"), hud=False).confirmed


def test_ui_asker_reads_the_class_not_a_forwarding_getattr():
    class Forwarding:
        def __getattr__(self, name):
            return lambda *a, **k: "now"

    class WithPill:
        def ask_confirm(self, summary, seconds, target=None):
            return "cancel"

    assert G.ui_asker(Forwarding()) is None and G.ui_asker(None) is None
    assert G.ui_asker(WithPill())("x", 1, {}) == "cancel"


def test_hud_pill_counts_down_and_is_cleared(monkeypatch):
    from alice.hud import client, views

    sent = []
    monkeypatch.setattr(client, "active", True)
    monkeypatch.setattr(client, "send", lambda msg: sent.append(msg) or True)
    res = confirm(_verdict(), lambda s, n, t: time.sleep(0.05) or "cancel", {"x": 5, "y": 6, "w": 40, "h": 20},
                  seconds=4)
    assert not res.confirmed
    pills = [m for m in sent if m.get("id") == views.PILL_ID and m["kind"] == "card"]
    assert pills and "Send" in pills[0]["title"] and "4" in pills[0]["text"] and pills[0]["severity"] == "warn"
    assert any(m["kind"] == "box" and m["w"] == 40 for m in sent)
    assert sent[-1] == {"kind": "clear", "id": views.PILL_ID}
    monkeypatch.setattr(client, "active", False)
    assert views.confirm_pill("x", 3) is False and views.confirm_pill_clear() is False


# ---------------------------------------------------------------------- the desktop app's card
class Bus:
    def __init__(self):
        self.events = []

    def publish(self, ev):
        self.events.append(ev)


def test_app_pill_times_out_as_cancel():
    from alice.app.server import AppUI

    bus = Bus()
    ui = AppUI(bus)
    start = time.monotonic()
    assert ui.ask_confirm("click 'Send'", 1.0) == "timeout"
    assert 0.9 <= time.monotonic() - start < 3
    card, done = bus.events
    assert card["type"] == "permission" and card["pill"] is True and card["risk"] == "danger"
    assert card["seconds"] == 1.0 and card["name"] == "safety_gate"
    assert done == {"type": "permission_done", "id": card["id"], "answer": "n", "pill": "timeout"}
    assert ui.pending == {}


@pytest.mark.parametrize("given,expected", [("y", "now"), ("n", "cancel"), ("a", "cancel"), ("p", "cancel")])
def test_app_pill_answers(given, expected):
    from alice.app.server import AppUI

    bus = Bus()
    ui = AppUI(bus)
    out = []
    t = threading.Thread(target=lambda: out.append(ui.ask_confirm("press alt+f4", 10)))
    t.start()
    for _ in range(200):
        if ui.pending:
            break
        time.sleep(0.01)
    pid = next(iter(ui.pending))
    assert ui.answer(pid, given)
    t.join(5)
    assert out == [expected]
    assert bus.events[-1]["pill"] == expected and bus.events[-1]["answer"] == ("y" if expected == "now" else "n")


# ---------------------------------------------------------------------- wired into the tools
class PillUI:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def ask_confirm(self, summary, seconds, target=None):
        self.asked.append(summary)
        return self.answer


def test_screen_agent_asks_the_pill_and_clicks_only_on_now(monkeypatch):
    from alice.reflex.agent import ScreenAgent

    monkeypatch.setattr("alice.hud.client.active", False)
    obs = Panel()
    agent = ScreenAgent(obs, ProbBrain([{"probs": {"i3": 0.95, "i1": 0.05}}, {"done": 0.95}]), settle=0)
    ui = PillUI("now")
    agent.confirm = ui.ask_confirm
    res = agent.run("mesajı gönder")
    assert res.status == "done" and obs.acts == [("click", "Gönder")] and len(ui.asked) == 1
    assert any("the user confirmed" in line for line in res.log)

    obs = Panel()
    agent = ScreenAgent(obs, ProbBrain([{"probs": {"i3": 0.95, "i1": 0.05}}]), settle=0)
    ui = PillUI("timeout")
    agent.confirm = ui.ask_confirm
    res = agent.run("mesajı gönder")
    assert res.status == "needs_confirmation" and obs.acts == [] and "countdown ran out" in res.reason


def test_screen_agent_gates_quit_keys(monkeypatch):
    from alice.reflex.agent import ScreenAgent

    class KeyBrain(ProbBrain):
        def decide(self, state, questions, images=None):
            d = super().decide(state, questions, images)
            d.answers["key"] = Answer("choice", "alt+f4", 0.9)
            return d

    obs = Panel()
    res = ScreenAgent(obs, KeyBrain([{"action": "press_key"}]), settle=0).run("pencereyi kapat")
    assert res.status == "needs_confirmation" and obs.acts == [] and "alt+f4" in res.reason


def test_for_context_wires_the_interface_pill(tmp_path: Path, monkeypatch):
    from alice.reflex.agent import for_context

    monkeypatch.setattr("alice.reflex.agent.make_consultant", lambda router: None)
    ui = PillUI("now")
    ctx = ToolContext(tmp_path, make_config({}), state={"agent": type("A", (), {"ui": ui})()})
    agent = for_context(ctx, Panel())
    assert agent.confirm("x", 1, {}) == "now" and ui.asked == ["x"]
    assert for_context(ToolContext(tmp_path, make_config({})), Panel()).confirm is None


def test_computer_tool_holds_quit_keys_for_the_pill(tmp_path: Path, monkeypatch):
    from alice.tools import computer

    pressed = []
    monkeypatch.setattr(computer, "press_keys", lambda keys: pressed.append(keys))
    monkeypatch.setattr(computer, "_screen_signature", lambda monitor: None)
    monkeypatch.setattr("alice.hud.client.active", False)
    ui = PillUI("cancel")
    ctx = ToolContext(tmp_path, make_config({}), state={"agent": type("A", (), {"ui": ui})()})
    res = computer.Computer().run(ctx, action="key", keys="alt+f4")
    assert res.is_error and "STOPPED by the safety gate" in res.text and pressed == [] and len(ui.asked) == 1
    ui.answer = "now"
    computer.Computer().run(ctx, action="key", keys="alt+f4")
    assert pressed == ["alt+f4"]
    computer.Computer().run(ctx, action="key", keys="ctrl+s")  # an ordinary key: no pill
    assert pressed == ["alt+f4", "ctrl+s"] and len(ui.asked) == 2
    res = computer.Computer().run(ToolContext(tmp_path, make_config({})), action="key", keys="shift+delete")
    assert res.is_error and "no one can confirm" in res.text and pressed == ["alt+f4", "ctrl+s"]
