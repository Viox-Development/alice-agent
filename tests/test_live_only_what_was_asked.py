# ruff: noqa: F811  (the fixtures of test_one_model are arguments here)
"""A morning with the live bar in which ALICE did more than she was asked: she sent a text that was only to be put right, began jobs
nobody had asked for, said "deleted" over a text that stood there, and was stopped by questions about ordinary buttons."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from alice.app.server import AppUI
from alice.safety import asked
from alice.safety.gate import SafetyGate, confirm, stopped_text
from alice.reflex.close_up import Region
from alice.tools import hands, pointed, typed
from alice.voice import deeds
from alice.voice.live import LiveError
from alice.voice.one_model_bar import Step, own_step
from tests.test_one_model import app, bar, heard  # noqa: F401


SCREEN = Region(0, 0, 1000, 1000)


def click(label, role=""):
    return SafetyGate().check("click", label=label, role=role)


def enter(name="", role="Edit", window="", keys="enter"):
    return SafetyGate().check("key", keys=keys, label=name, role=role, context=window)


# ------------------------------------------------------------------ the gate
@pytest.mark.parametrize("name, role, window", [
    ("Mesaj yazın", "Edit", ""), ("Type a message", "Edit", "Discord"), ("Asistana göndereceğiniz istemi yazın", "Edit", ""),
    ("Reply to Ada", "Edit", ""), ("Ask or search anything", "Edit", ""), ("", "Group", "Claude"), ("", "Edit", "WhatsApp")])
def test_enter_in_a_message_field_asks_as_its_send_button_does(name, role, window):
    v = enter(name, role, window)
    assert v.needs_confirmation and v.category == "send" and v.tier == 1
    assert enter(name, role, window, "ctrl+enter").category == "send" and enter(name, role, window, "shift+enter").allowed


@pytest.mark.parametrize("name, role, window", [
    ("Ara", "Edit", "WhatsApp"), ("Search messages", "Edit", "Slack"), ("Adres ve arama çubuğu", "Edit", "Yeni sekme"), ("Metin", "Document", "Not Defteri"),
    ("Dosya adı:", "Edit", "Farklı kaydet"), ("", "", ""), ("Ada", "ListItem", "WhatsApp"), ("Konu", "Edit", "Yeni ileti")])
def test_enter_anywhere_else_is_an_ordinary_key(name, role, window):
    assert enter(name, role, window).allowed


def test_the_users_own_send_covers_enter_once_and_put_it_right_does_not():
    assert asked.ordered("bunu yaz ve gönder", "send") and asked.ordered("yaz, enter'a bas", "send")
    assert not asked.ordered("bu metni düzelt, karışıklığı gider", "send") and not asked.ordered("yaz ama enter'a basma", "send")


@pytest.mark.parametrize("name, wants", [("Mesaj", True), ("Ara", False)])
def test_hands_hold_enter_and_a_line_break_at_the_end_to_it(monkeypatch, name, wants):
    seen = []
    monkeypatch.setattr(hands, "typing_into", lambda hand=None: (name, "Edit"))
    monkeypatch.setattr("alice.modes.own.hand_for", lambda ctx: None)
    monkeypatch.setattr("alice.reflex.observers.foreground_title", lambda: "Bir pencere")
    monkeypatch.setattr(asked, "must_pass", lambda ctx, v, where="", place="": seen.append(v.needs_confirmation))
    ctx = SimpleNamespace(state={})
    hands._gate(ctx, hands.Step("key", keys=["enter"]))
    hands._gate(ctx, hands.Step("type", text="merhaba\n"))
    hands._gate(ctx, hands.Step("type", text="merhaba"))
    assert seen == [wants, wants, False]


@pytest.mark.parametrize("label", [
    "Sipariş geçmişi", "Siparişlerim", "Bağışıklık", "Transfer hızı", "Deleted items", "Format painter", "Gönderilenler", "Paylaşım ayarları",
    "Restart later", "Order history (3)", "Sender", "Shared with me", "Ödeme yöntemi", "Gönderiler", "Purchases", "Abonelikler"])
def test_a_name_that_orders_nothing_is_not_asked_about(label):
    assert click(label).allowed


@pytest.mark.parametrize("label", [
    "Gönder", "Mesajı gönder", "Send message", "Sipariş geçmişini sil", "Delete history", "Delete shared files", "Ödeme yap", "Satın al", "Paylaş",
    "Gönderiyi paylaş", "Aboneliği iptal et", "Siparişi onayla", "Place order", "Restart now", "Pay later", "Transfer et", "Bağış yap", "Format disk",
    "Confirm order details", "Siparişi tamamla ve bilgileri gönder"])
def test_what_does_order_something_still_is(label):
    assert click(label, "Button").needs_confirmation


def test_a_click_into_a_text_box_sends_nothing_whatever_it_is_called():
    label = "Göndereceğiniz mesajı buraya yazıp gönder"
    assert click(label, "Edit").allowed and click(label, "Button").needs_confirmation and click(label).needs_confirmation


# ------------------------------------------------------------------ a question that the end of the job took away
def test_a_question_cut_off_by_the_end_of_the_job_is_no_cancel():
    ui = AppUI(SimpleNamespace(publish=lambda ev: None))
    ui.agent = SimpleNamespace(cancel=threading.Event())
    threading.Timer(0.1, ui.agent.cancel.set).start()
    answer = confirm(click("Gönder"), ui.ask_confirm, hud=False)
    assert (answer.confirmed, answer.answer) == (False, "stopped")
    told = stopped_text(click("Gönder"), answer)
    assert "did not answer" in told and "pressed Cancel" not in told


# ------------------------------------------------------------------ keys
def test_ctrl_and_a_are_one_combination():
    assert pointed.combined(["ctrl", "a"]) == ["ctrl+a"] and pointed.combined(["ctrl", "shift", "s", "enter"]) == ["ctrl+shift+s", "enter"]
    assert pointed.combined(["ctrl+a", "backspace"]) == ["ctrl+a", "backspace"] and pointed.combined(["shift"]) == ["shift"] and pointed.combined(None) == []


def test_a_key_held_for_a_press_is_a_combination(monkeypatch):
    monkeypatch.setattr("alice.tools.computer._pyautogui", lambda: SimpleNamespace(KEYBOARD_KEYS=["ctrl", "a", "w"]))
    screen = SCREEN
    step = hands.read_step({"do": "press", "hold": "ctrl", "keys": "a"}, 1, screen, down := [])
    assert step.do == "key" and step.hold == ["ctrl"] and step.keys == ["a"] and not down
    assert hands.read_step({"do": "press", "keys": "w"}, 1, screen, down).do == "press" and down == ["w"]


def test_a_scroll_may_say_here():
    assert hands.read_step({"do": "scroll", "here": True, "amount": -3}, 1, SCREEN).here


@pytest.mark.parametrize("before, after, says", [
    (["eski metin"], ["eski metin"], pointed.STILL_THERE), (["eski metin"], [""], pointed.EMPTY_NOW), (["eski metin"], ["başka"], ""),
    (["eski metin"], [], ""), ([], ["x"], ""), ([""], [""], "")])
def test_deleted_is_what_the_field_says(monkeypatch, before, after, says):
    monkeypatch.setattr(typed, "focus", lambda: typed.Focus("Mesaj", typed.EDIT))
    monkeypatch.setattr(typed, "stood", lambda f, text: after)
    assert pointed._emptied(before, most=0.05) == says
    assert not says or deeds.failed("RESULT: " + says) is (says == pointed.STILL_THERE)


@pytest.mark.parametrize("text, did", [("Tamam, sildim gitti.", True), ("Temizledim orayı, tertemiz", True), ("Deleted it.", True), ("Siliyorum.", False),
                                       ("Bir bakayım", False), ("Anladım.", False)])
def test_done_before_it_is_done(text, did):
    assert deeds.says_it_did(text) is did


# ------------------------------------------------------------------ whose words
def test_a_step_without_anybodys_words_begins_nothing_from_the_open_microphone(monkeypatch):
    s, service = bar(lambda m, w: None)
    s.connect()
    s.open_mic = True
    call = {"id": "c1", "name": "windows", "args": {"action": "focus", "title": "Takvim"}}
    monkeypatch.setattr(s, "WORDS_GRACE", 0.05)
    monkeypatch.setattr(s, "LATE_WORDS", 0.05)
    try:
        with pytest.raises(LiveError, match="no words of the user"):
            s.first(Step(calls=[call], at=time.monotonic()))
        told = service.of("toolResponse")[-1]["functionResponses"][0]["response"]["result"]
        assert "nothing was begun" in told and "ask in one short sentence" in told
        assert s.first(Step(calls=[call], heard="takvimi öne getir", at=time.monotonic())).words == "takvimi öne getir"
        assert s.first(Step(text="Bir şey mi istedin?", at=time.monotonic())).words == own_step(""), "asking is allowed"
    finally:
        s.close()


# ------------------------------------------------------------------ not twice
def test_a_menu_line_that_was_chosen_is_not_sent_back():
    steps = [("reflex", '{"goal": "Tabloya sağ tıkla"}', "done: right click on the point"),
             ("reflex", '{"goal": "\\"Sonraki renk şeması\\" seçeneğine tıkla"}', "done: click on 'Sonraki renk şeması' (MenuItem)")]
    assert deeds.loose_ends("Sağ tık yap, bir sonraki renk şemasına geçiş yap de.", steps) == ""
    note = deeds.look_over("Oldu.", "ikisini de yap", "kaydet", steps)
    assert "never do one of them again" in note and "Tabloya sağ tıkla" in note and "part by part" in note.replace("part by\n", "part by ")


def test_enter_in_a_web_message_form_asks_once(monkeypatch):
    from alice.safety import gate
    from alice.tools import browser

    asks = []
    monkeypatch.setattr(gate, "confirm", lambda *a, **k: asks.append(1) or gate.PillResult(True, "now"))
    page = SimpleNamespace(title=lambda: "Sohbet")
    loc = SimpleNamespace(page=page, evaluate=lambda script, timeout=0: (
        ["Send", "button"] if script == browser.SUBMIT_JS else ["Message", "edit"]))
    browser._ask_enter(SimpleNamespace(state={}), page, loc)
    asked.take_sends()
    assert len(asks) == 1
