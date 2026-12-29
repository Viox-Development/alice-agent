"""A question shown on two devices takes one answer: the first."""

import threading

from alice.app.server import AppUI, EventBus


def test_second_answer_to_a_permission_question_is_not_taken():
    ui = AppUI(EventBus())
    ui._events["p1"] = threading.Event()  # the question is waiting; its thread has not woken yet
    assert ui.answer("p1", "n")  # the phone says no
    assert not ui.answer("p1", "y")  # the computer's yes comes a moment later
    assert ui._answers["p1"] == "n"


def test_second_answer_to_a_choice_is_not_taken():
    ui = AppUI(EventBus())
    ui._events["c1"] = threading.Event()
    assert ui.answer_choice("c1", "red")
    assert not ui.answer_choice("c1", "blue")
    assert ui._answers["c1"] == "red"
