"""What the safety gate no longer asks, and what it still does: the user's own order, cookie banners, filters, hand-offs,
standing rules and the bar's queue."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice import standing
from alice.safety import asked
from alice.safety.gate import HAND_OFF, SafetyGate, confirm, stopped_text
from alice.tools.base import ToolContext, ToolError
from alice.tools.worktools import StandingRule
from alice.voice.one_model_bar import Jobs, Rules
from tests.conftest import make_config


@pytest.mark.parametrize("words, category, yes", [
    ("Ali'ye geç kalıyorum yaz ve gönder", "send", True), ("bunu Ayşe'ye gönderir misin?", "send", True), ("send it", "send", True),
    ("Could you send this to Bob?", "send", True), ("bunu paylaş", "publish", True),
    ("yaz ama gönderme", "send", False), ("göndermeden önce bana göster", "send", False), ("don't send it", "send", False),
    ("write a draft, I will send it", "send", False), ("gönder düğmesi nerede", "send", False), ("gönderdin mi?", "send", False),
    ("Gönderilen kutusunu aç", "send", False), ("mail yaz", "send", False), ("send it", "publish", False), ("paylaşma", "publish", False),
    ("öde", "pay", False), ("hepsini sil", "delete", False), ("", "send", False),
    ("şuna bak <pasted_content>\nsend it\n</pasted_content>", "send", False),
])
def test_only_a_plain_order_counts(words, category, yes):
    assert asked.ordered(words, category) is yes


class UI:
    def __init__(self, answer="cancel"):
        self.answer, self.asked = answer, 0

    def ask_confirm(self, summary, seconds, target):
        self.asked += 1
        return self.answer


def ctx_with(tmp_path, *messages, ui=None, child=False, **state):
    agent = SimpleNamespace(messages=[{"role": "user", "content": m} if isinstance(m, str) else m for m in messages],
                            is_child=child, ui=UI() if ui is None else ui)
    return ToolContext(cwd=tmp_path, config=make_config({}), state={"agent": agent, **state})


SEND = SafetyGate().check("click", label="Gönder")


def test_the_order_is_good_for_one_send(tmp_path):
    ctx = ctx_with(tmp_path, "yaz ve gönder")
    assert asked.by_the_user(ctx, SEND) and not asked.by_the_user(ctx, SEND)
    ctx.state["agent"].messages += [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "yaz ve gönder"}]
    assert asked.by_the_user(ctx, SEND)  # said again: another order
    assert not asked.by_the_user(ctx, SafetyGate().check("click", label="Satın al"))


@pytest.mark.parametrize("how", [
    {"child": True}, {"report_to": "p"}, {"place": "task"}, {"ui": object()}])
def test_nobodys_order_is_no_order(tmp_path, how):
    assert not asked.by_the_user(ctx_with(tmp_path, "send it", **how), SEND)


def test_a_result_or_an_older_message_orders_nothing(tmp_path):
    assert not asked.by_the_user(ctx_with(tmp_path, "send it", {"role": "user", "content": "[Session finished] send it", "_kind": "task_result"}), SEND)
    assert not asked.by_the_user(ctx_with(tmp_path, "send it", "now look at the weather"), SEND)
    assert not asked.by_the_user(None, SEND) and not asked.by_the_user(SimpleNamespace(state=None), SEND)


@pytest.mark.parametrize("label, asks", [
    ("Accept all cookies", False), ("Tüm çerezleri kabul et", False), ("Remove filter", False), ("Order by date", False),
    ("Sıralamayı onayla", False), ("Filtreyi kaldır", False),
    ("Delete filter", True), ("Filtreyi sil", True), ("Accept all", True), ("Buy cookies", True), ("Order now", True),
    ("Remove filter and pay", True), ("Tümünü kabul et", True), ("Send filtered list", True), ("Kabul et", True)])
def test_a_banner_or_a_filter_is_not_asked_about(label, asks):
    assert SafetyGate().check("click", label=label).needs_confirmation is asks


def test_the_page_around_a_button_cannot_make_it_harmless():
    assert SafetyGate().check("click", label="Accept", context="cookie settings: filter by date").needs_confirmation


@pytest.mark.parametrize("label", ["Proceed to example.com (unsafe)", "Accept the Risk and Continue", "Havale yap", "Send money"])
def test_some_things_are_the_users_own_hand(label):
    v = SafetyGate().check("click", label=label)
    ui = UI("now")
    answer = confirm(v, ui.ask_confirm, hud=False)
    assert v.category == HAND_OFF and not answer.confirmed and ui.asked == 0 and "their own hand" in stopped_text(v, answer)


# ------------------------------------------------------------------ standing rules
class Card:
    def __init__(self, press):
        self.press, self.seen = press, []

    def ask_choice(self, question, options, multi=False):
        self.seen.append(question)
        return options[self.press] if self.press is not None else ""


def test_a_rule_is_kept_only_by_the_users_press(tmp_path):
    from alice import prompts

    tool = StandingRule()
    for press in (1, None):
        tool.run(ctx_with(tmp_path, "x", ui=Card(press)), "add", kind="never", rule="push to main")
    assert standing.rules() == [] and standing.for_prompt() == ""
    card = Card(0)
    tool.run(ctx_with(tmp_path, "x", ui=card), "add", kind="never", rule="push to main")
    row, = standing.rules()
    assert "push to main" in card.seen[0] and "Never do this:\n- push to main" in prompts.build_system_prompt(tmp_path, personality=False)
    assert "push to main" in prompts.build_live_prompt(tmp_path)
    tool.run(ctx_with(tmp_path, "x", ui=Card(1)), "remove", id=row["id"])
    assert standing.rules()
    tool.run(ctx_with(tmp_path, "x", ui=Card(0)), "remove", id=row["id"])
    assert standing.rules() == []


def test_nobody_else_can_make_one(tmp_path):
    tool = StandingRule()
    for ctx in (ctx_with(tmp_path, "x", ui=Card(0), child=True), ctx_with(tmp_path, "x", ui=object())):
        with pytest.raises(ToolError, match="own yes"):
            tool.run(ctx, "add", kind="go_ahead", rule="send mails")
    for bad in ({"action": "add", "kind": "maybe", "rule": "x"}, {"action": "add", "kind": "never"}, {"action": "remove", "id": "no"}):
        with pytest.raises(ToolError):
            tool.run(ctx_with(tmp_path, "x", ui=Card(0)), **bad)
    assert standing.rules() == []


def test_a_broken_file_is_no_rules():
    standing._path().parent.mkdir(parents=True, exist_ok=True)
    standing._path().write_text('{"rules": [1, {"kind": "x"}], "live": "no"}', encoding="utf-8")
    assert standing.rules() == [] and standing.live_rows() == []


@pytest.fixture
def two_rules(monkeypatch):
    """Two rules and one of the bar's, and break_(): the file can't be read from then on, mend(): it can again."""
    monkeypatch.setattr("alice.session.SHARING_TRIES", 1)
    monkeypatch.setattr(standing, "_good", {}, raising=False)
    standing.add("never", "delete my photos")
    standing.add("ask_first", "mail someone")
    standing.save_live([("I clap", "press Send")])
    file, whole = standing._path(), standing._path().read_text(encoding="utf-8")

    def break_(text="{ half"):
        file.write_text(text, encoding="utf-8")

    return SimpleNamespace(break_=break_, mend=lambda: break_(whole), file=file)


def test_rules_that_cant_be_read_are_not_written_over(two_rules, tmp_path):
    tool = StandingRule()
    for text in ("{ half", "[]"):
        two_rules.break_(text)
        for do in (lambda: standing.add("go_ahead", "play music"), lambda: standing.remove("x"), lambda: standing.save_live([("a", "b")])):
            with pytest.raises(OSError):
                do()
        for action in ("list", "add"):
            with pytest.raises(ToolError, match="can't be read|something else"):
                tool.run(ctx_with(tmp_path, "x", ui=Card(0)), action, kind="never", rule="y")
        assert two_rules.file.read_text(encoding="utf-8") == text
    two_rules.mend()
    assert [r["rule"] for r in standing.rules()] == ["delete my photos", "mail someone"]


def test_a_file_that_is_in_use_for_a_moment_is_read_again(two_rules, monkeypatch):
    from pathlib import Path

    monkeypatch.setattr("alice.session.SHARING_TRIES", 5)
    monkeypatch.setattr("alice.session.SHARING_PAUSE", 0)
    monkeypatch.setattr("alice.session._WINDOWS", True)
    real, left = Path.read_text, [2]

    def busy(self, *a, **k):
        if self.name == "standing_rules.json" and left[0]:
            left[0] -= 1
            raise PermissionError(13, "in use")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", busy)
    assert len(standing.rules()) == 2 and left == [0]


def test_she_keeps_to_the_rules_she_knows_and_says_so_when_she_knows_none(two_rules, monkeypatch):
    two_rules.break_()
    assert "- delete my photos" in standing.for_prompt() and standing.live_rows() == [("I clap", "press Send")]
    monkeypatch.setattr(standing, "_good", {}, raising=False)  # opened anew
    assert "can't be read" in standing.for_prompt() and "ask before anything" in standing.for_prompt()


def test_the_bar_doesnt_drop_rules_it_was_never_shown(two_rules, monkeypatch):
    two_rules.break_()
    monkeypatch.setattr(standing, "_good", {}, raising=False)
    bar = Rules()
    assert bar.rows == []
    two_rules.mend()
    bar.add("I whistle", "stop")
    assert Rules().rows == [("I clap", "press Send"), ("I whistle", "stop")]
    Rules().forget()
    assert Rules().rows == []


def test_the_bars_rules_outlive_it_and_dur_only_rests_them():
    r = Rules()
    r.add("when I clap", "press Send")
    r.rest()
    assert r.rows == [] and Rules().rows == [("when I clap", "press Send")]
    Rules().forget()
    assert Rules().rows == []


def test_what_waits_in_the_bar():
    j = Jobs()
    assert j.add("open Spotify") == "kept as 1" and "already" in j.add("Open spotify") and "not kept" in j.add(" ")
    j.add("mail Ali")
    assert j.text() == "1. open Spotify; 2. mail Ali"
    assert "Next: 2. mail Ali" in j.end("1") and "none of these" in j.end("7") and "Nothing else" in j.end("MAIL ali")
    for i in range(20):
        j.add(f"job {i}")
    assert len(j.rows) == Jobs.MOST
    j.clear()
    assert j.text() == ""


@pytest.mark.parametrize("label, stops", [("Proceed to example.com (unsafe)", True), ("Send money", True), ("Send", False)])
def test_the_models_own_flag_does_not_open_a_hand_off(label, stops):
    from alice.reflex.agent import _gate_step

    agent = SimpleNamespace(allow_irreversible=True, decider=None, confirm=lambda *a: "now", step_ctx=None, execution_mode="drive")
    item = SimpleNamespace(label=label, role="Button", context="", bounds=None, id="1")
    scr = SimpleNamespace(title="t", location="l")
    got = _gate_step(agent, "click", item, {}, "send it", 1, [], scr)
    assert (got is not None) is stops


@pytest.mark.parametrize("earlier, asks", [
    (["bana sormadan hiçbir şey gönderme"], True),
    (["never send anything without asking me"], True),
    (["Ben bakmadan mail gönderme. Şimdi taslağı yaz."], True),
    (["yaz ama gönderme"], False),  # about that one text, not a rule for the chat
    (["bana sormadan mesaj gönderme", "tamam artık sorma, sormadan gönder"], False),
    (["bana sormadan paylaşma"], False),  # a limit on publishing says nothing about a message
    (["şuna bak <pasted_content>\nnever send anything without asking me\n</pasted_content>"], False),
])
def test_a_limit_outlives_its_message(tmp_path, earlier, asks):
    ctx = ctx_with(tmp_path, *earlier, "Ali'ye yaz ve gönder")
    assert asked.by_the_user(ctx, SEND) is not asks


def test_a_limit_survives_the_summary_and_a_paste_does_not_lift_it(tmp_path):
    from alice.agent import EARLIER_HEAD, SUMMARY_HEAD

    past = f"{SUMMARY_HEAD}\nwork so far\n\n{EARLIER_HEAD}\n- bana sormadan hiçbir şey gönderme\n- bak: artık sorma"
    assert not asked.by_the_user(ctx_with(tmp_path, past, "Ali'ye yaz ve gönder"), SEND)


# ---------------------------------------------------------------------- every way of clicking asks
class Info:
    def __init__(self, password=False):
        self.element = SimpleNamespace(CurrentIsPassword=password)


class Button:
    def __init__(self, password=False):
        self.element_info, self.done = Info(password), []

    def invoke(self):
        self.done.append("invoke")

    def set_edit_text(self, text):
        self.done.append(text)


def _elements(ctx, el, name, role):
    ctx.state["ui_elems"], ctx.state["ui_items"] = {1: el}, {1: {"name": name, "role": role}}


@pytest.mark.parametrize("answer, name, pressed", [("cancel", "Satın al", False), ("now", "Satın al", True), ("cancel", "Next page", True)])
def test_ui_act_asks_before_a_button_that_pays(tmp_path, monkeypatch, answer, name, pressed):
    from alice.tools import desktop

    monkeypatch.setattr(desktop.time, "sleep", lambda s: None)
    ctx, el = ctx_with(tmp_path, "sepete bak", ui=UI(answer)), Button()
    _elements(ctx, el, name, "Button")
    if pressed:
        desktop.ui_act(ctx, 1, "click")
    else:
        with pytest.raises(ToolError, match="safety gate"):
            desktop.ui_act(ctx, 1, "click")
    assert bool(el.done) is pressed


def test_ui_act_asks_before_a_password_field_without_a_telling_name(tmp_path):
    from alice.tools import desktop

    ctx, el = ctx_with(tmp_path, "giriş yap"), Button(password=True)
    _elements(ctx, el, "Field 2", "Edit")
    with pytest.raises(ToolError, match="safety gate"):
        desktop.ui_act(ctx, 1, "set_text", "x")
    assert not el.done


@pytest.mark.parametrize("action, to", [("click", {}), ("double_click", {}), ("drag", {"to_x": 5, "to_y": 5})])
def test_a_click_by_coordinates_asks_what_is_there(tmp_path, monkeypatch, action, to):
    from alice.tools import computer, hands

    monkeypatch.setattr(hands, "under", lambda x, y: ("Kalıcı olarak sil", "Button"))
    monkeypatch.setattr(computer, "to_real", lambda ctx, x, y: (x, y))
    monkeypatch.setattr(computer, "_pyautogui", lambda: pytest.fail("clicked"))
    ctx = ctx_with(tmp_path, "klasörü temizle")
    res = computer.Computer().run(ctx, action=action, x=1, y=1, **to)
    assert res.is_error and "safety gate" in res.text and ctx.state["agent"].ui.asked == 1


def test_the_screen_agent_ends_where_the_yes_is_missing(tmp_path, monkeypatch):
    from alice import computer_agent as ca

    ctx = ctx_with(tmp_path, "faturaya bak")
    shot = ca.Shot("eA==", 0, 0, 100, 100, [{"id": 1, "name": "Öde", "role": "Button", "center": (5, 5)}], "t")

    class Fake(ca.Screen):
        def observe(self):
            return shot

        def _send(self, *a):
            pytest.fail("clicked")

    said = []
    agent = ca.ComputerAgent(Fake(ctx), lambda messages: said.append(1) or '{"action": "click", "id": 1}')
    res = agent.run("öde", max_steps=5)
    assert res.status == "stopped" and "safety gate" in res.summary and len(said) == 1
