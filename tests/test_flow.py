"""Screen work as a stream of lines (alice/flow.py): what a line means, when it is done, and everything that must stop it."""

from __future__ import annotations

import threading
import time

import pytest
from PIL import Image

from alice import flow
from alice.flow import FlowAgent, Frame, Hand, Lines, Unreadable, read
from alice.modes.drive import JobStopped, UserResumed, UserTakeover
from alice.reflex.close_up import Region
from alice.tools import why
from alice.tools.base import ToolError, ToolResult
from tests.test_hands import desk  # noqa: F401 - the real hands on a fake mouse


# ------------------------------------------------------------------ the language
@pytest.mark.parametrize("line, do, point, rest", [
    ("click 412,630", "click", (412, 630), {"text": "click"}), ("click412,630", "click", (412, 630), {}),
    ("click right 5, 7", "click", (5, 7), {"text": "right_click"}), ("double 1,2", "click", (1, 2), {"text": "double_click"}),
    ("right 1,2", "click", (1, 2), {"text": "right_click"}), ("middle 1,2", "click", (1, 2), {"button": "middle"}),
    ("click", "click", None, {}), ("move 10,20", "move", (10, 20), {}), ("scroll -5 500,500", "scroll", (500, 500), {"amount": -5}),
    ("text  two  spaces ", "text", None, {"text": " two  spaces "}), ("right", "key", None, {"text": "right"}),
    ("enter", "key", None, {"text": "enter"}), ("ctrl+shift+t", "key", None, {"text": "ctrl+shift+t"}),
    ("press $", "key", None, {"text": "$"}), ("hold shift", "hold", None, {"text": "shift"}), ("release", "release", None, {}),
    ("wait 99999", "wait", None, {"amount": 10000}), ("stop Kaydettim.", "stop", None, {"text": "Kaydettim."}),
    ("inspect 100,100", "inspect", (100, 100), {}),
])
def test_a_line_is_read(line, do, point, rest):
    c = read(line)
    assert (c.do, c.point) == (do, point) and all(getattr(c, k) == v for k, v in rest.items())


@pytest.mark.parametrize("line", ["Now I will click it", "click 1200,5", "click the button", "move", "scroll 5,5", "text", "wait soon",
                                  "drag 1,1 to 5,5", "banana", "hold", "{\"action\": \"click\"}", "open", "enter enter"])
def test_what_is_no_command_is_not_guessed(line):
    with pytest.raises(Unreadable):
        read(line)


def test_nothing_is_nothing():
    assert read("") is None and read("  ") is None and read("```") is None


# ------------------------------------------------------------------ the stream
def test_a_line_goes_out_while_the_next_is_written():
    got: list[str] = []
    s = Lines(got.append, lambda: False)
    s.on_delta("click 1")
    assert got == []
    s.on_delta("0,20\ntext he")
    assert got == ["click 10,20"]
    s.finish("ignored: it came in pieces")
    assert got == ["click 10,20", "text he"]


def test_an_answer_begun_again_is_not_done_twice():
    got: list[str] = []
    s = Lines(got.append, lambda: False)
    s.on_delta("click 1,1\nte")
    s.on_reset()
    s.on_delta("click 1,1\n")
    s.finish("click 1,1")
    assert got == ["click 1,1"] and s.dead and s.cancelled()
    fresh = Lines(got.append, lambda: False)  # nothing was done yet: the other model's answer counts
    fresh.on_delta("cli")
    fresh.on_reset()
    fresh.finish("enter")
    assert got[-1] == "enter" and not fresh.dead


# ------------------------------------------------------------------ the hand
class Desk:
    def __init__(self):
        self.did: list[dict] = []
        self.fail: dict[int, BaseException | ToolResult] = {}
        self.same = True
        self.frames = 0
        self.window = 7  # in front
        self.still = False

    def front(self):
        return self.window

    def frame(self):
        self.frames += 1
        return Frame(Region(0, 0, 1000, 1000), 1, None, "pic" if self.still else f"pic{self.frames}", front=self.window)

    def part(self, frame, point):
        return Frame(frame.region, 1, None, "close", frame.region.part(*point, 200))

    def unchanged(self, frame, x, y):
        return self.same

    def step(self, frame, raw):
        self.did.append(raw)
        what = self.fail.get(len(self.did))
        if isinstance(what, BaseException):
            raise what
        return what or ToolResult("done")

    def open(self, target):
        self.did.append({"open": target})
        return "opened"

    def settle(self, monitor):
        pass


def hand(d, *lines, held=None, frame=None, refused=0):
    h = Hand(d, frame or d.frame(), held if held is not None else [], lambda s: None, refused).start()
    for x in lines:
        h.give(x)
    return h.finish(), h


def test_lines_become_steps_of_the_hands():
    d = Desk()
    r, _h = hand(d, "move 10,20", "click", "text Merhaba", "enter", "scroll 3 5,5", "move 7,7")
    assert d.did == [{"do": "click", "points": [[10, 20]]}, {"do": "type", "text": "Merhaba"}, {"do": "key", "keys": "enter"},
                     {"do": "scroll", "points": [[5, 5]], "amount": 3}, {"do": "move", "points": [[7, 7]]}]
    assert len(r.done) == 5 and not r.missed


def test_a_drag_is_one_input_and_never_hangs():
    d = Desk()
    hand(d, "drag 1,1", "move 5,5", "move 9,9", "release")
    assert d.did == [{"do": "drag", "points": [[1, 1], [5, 5], [9, 9]]}]
    r, _h = hand(d, "drag 1,1", "move 5,5")
    assert len(d.did) == 1 and "no release" in r.missed[0]
    r, _h = hand(d, "drag 1,1", "enter", "click 3,3")
    assert len(d.did) == 1 and len(r.missed) == 2


def test_what_is_held_stays_held_until_release():
    d, held = Desk(), []
    hand(d, "hold ctrl", "click 1,1", held=held)
    assert held == ["ctrl"] and d.did[-1]["hold"] == "ctrl"
    r, _h = hand(d, "text no", held=held)
    assert "release" in r.missed[0]
    hand(d, "release", "click 1,1", held=held)
    assert held == [] and "hold" not in d.did[-1]


def test_a_key_and_the_button_stay_down_for_a_while():
    d = Desk()
    hand(d, "hold right", "wait 500", "release")
    assert d.did == [{"do": "wait", "seconds": 0.5, "hold": "right"}]
    d = Desk()
    r, _h = hand(d, "drag 5,5", "wait 4000", "wait 600", "release", "drag 1,1", "move 2,2", "release")
    assert d.did == [{"do": "click", "points": [[5, 5]], "seconds": 4.6}, {"do": "drag", "points": [[1, 1], [2, 2]]}] and not r.missed


@pytest.mark.parametrize("raw", [{"do": "wait", "seconds": 0.5, "hold": "right"}, {"do": "click", "points": [[5, 5]], "seconds": 4.6}])
def test_the_hands_take_what_stays_down(desk, raw):  # noqa: F811 - the fixture
    from alice.tools.hands import read_plan

    step = read_plan([raw], Region(0, 0, 1000, 1000))[0]
    assert step.seconds == raw["seconds"] and step.hold == ([raw["hold"]] if "hold" in raw else [])


def test_the_first_failure_takes_the_rest_with_it():
    d = Desk()
    d.fail[2] = ToolError("NOT TYPED: no field")
    r, h = hand(d, "click 1,1", "text a", "enter", "click 9,9")
    assert len(d.did) == 2 and len(r.missed) == 3 and "NOT TYPED" in r.missed[0] and h.error is None


@pytest.mark.parametrize("e", [JobStopped("stopped"), UserTakeover("user_takeover: x"), why.Failed("x", why.SAFETY), why.Failed("x", why.CORNER)])
def test_a_stop_of_the_user_or_the_gate_ends_the_job(e):
    d = Desk()
    d.fail[1] = e
    r, h = hand(d, "click 1,1", "enter")
    assert h.error is e and len(d.did) == 1


def test_a_skipped_step_ends_it_and_a_hand_on_the_mouse_only_looks_again():
    d = Desk()
    d.fail[1] = ToolResult("SKIPPED", why=why.NOT_ALLOWED)
    assert hand(d, "click 1,1")[1].error is not None
    d = Desk()
    d.fail[1] = UserResumed("user_resumed: look again")
    r, h = hand(d, "click 1,1", "enter")
    assert h.error is None and len(r.missed) == 2


def test_a_place_that_has_changed_is_not_clicked_but_a_moving_screen_doesnt_hold_it_for_ever():
    d = Desk()
    d.same = False
    r, h = hand(d, "click 1,1", "enter")
    assert d.did == [] and "changed there" in r.missed[0] and h.refused == 1
    r, h = hand(d, "click 1,1", refused=flow.REFUSED)
    assert len(d.did) == 1 and h.refused == 0


def test_points_of_a_close_up_are_points_of_it():
    d = Desk()
    f = d.part(d.frame(), (500, 500))
    hand(d, "click 0,1000", frame=f)
    assert d.did[0]["points"] == [[400, 600]]


def test_nothing_goes_out_after_a_new_window_or_too_many_lines():
    d = Desk()
    r, _h = hand(d, "open Notepad", "text hi")
    assert d.did == [{"open": "Notepad"}] and r.missed == ["text hi"]
    d = Desk()
    hand(d, *["enter"] * (flow.MOST_LINES + 5))
    assert len(d.did) == flow.MOST_LINES


def test_it_cannot_say_done_before_it_has_looked():
    r, _h = hand(Desk(), "click 1,1", "stop Oldu")
    assert r.end is None and "look at the picture first" in r.missed[0]
    assert hand(Desk(), "stop Oldu")[0].end == ("done", "Oldu")


# ------------------------------------------------------------------ the loop
def agent(d, *replies, **k):
    seen: list = []
    todo = list(replies)

    def ask(messages, lines):
        seen.append([dict(m) for m in messages])
        r = todo.pop(0) if todo else ""
        if isinstance(r, Exception):
            raise r
        if callable(r):
            return r(lines)
        for ch in r:
            lines.on_delta(ch)
        return r

    a = FlowAgent(d, ask, sleep=lambda s: None, **k)
    return a, seen


def test_a_job_from_picture_to_picture():
    d = Desk()
    a, seen = agent(d, "click 1,1\ntext a\n", "", "inspect 5,5", "stop Bitti")
    res = a.run("write a")
    assert (res.status, res.summary) == ("done", "Bitti") and res.steps == ["click 1,1", "text a"]
    assert "TASK: write a" in seen[0][1]["content"][0]["text"]
    assert "Confirmed commands" in seen[1][-1]["content"][0]["text"] and "Confirmed" not in seen[2][-1]["content"][0]["text"]
    assert "close-up" in seen[3][-1]["content"][0]["text"]
    pictures = [m for m in seen[3] if isinstance(m["content"], list)]
    assert len(pictures) == flow.PICTURES and "TASK: write a" in seen[3][1]["content"]  # the oldest picture went, its words stay


def test_the_first_line_is_done_before_the_reply_is_over():
    d, early = Desk(), []

    def slow(lines):
        lines.on_delta("click 1,1\n")
        end = time.monotonic() + 5
        while not d.did and time.monotonic() < end:
            time.sleep(0.01)
        early.append(len(d.did))
        return "click 1,1\n"

    a, _seen = agent(d, slow, "stop ok")
    assert a.run("x").status == "done" and early == [1] and len(d.did) == 1


def test_a_broken_answer_is_told_and_a_dead_model_ends_it():
    d = Desk()

    def broken(lines):
        lines.on_delta("click 1,1\n")
        lines.on_reset()
        lines.on_delta("click 1,1\nenter\n")
        return "click 1,1\nenter"

    a, seen = agent(d, broken, "stop ok")
    assert a.run("x").status == "done" and len(d.did) == 1 and "broke off" in seen[1][-1]["content"][0]["text"]
    a, _s = agent(Desk(), RuntimeError("429"), RuntimeError("429"))
    assert a.run("x").status == "error"


def test_the_loop_ends_by_itself():
    assert agent(Desk())[0].run("x").status == "fail"  # only empty replies
    assert agent(Desk(), *["Let me think."] * 5)[0].run("x").status == "error"
    assert agent(Desk(), *["enter"] * 9)[0].run("x", max_steps=4).status == "max_steps"
    assert agent(Desk(), "enter", stop=lambda: True)[0].run("x").status == "stopped"
    d = Desk()
    d.fail[1] = why.Failed("STOPPED by the safety gate", why.SAFETY)
    res = agent(d, "click 1,1")[0].run("x")
    assert res.status == "needs_user" and "safety gate" in res.summary

    def spoke():
        raise JobStopped("the user stopped ALICE")

    d = Desk()
    assert agent(d, "enter", hear=spoke)[0].run("x").status == "stopped" and d.did == []


def test_half_a_line_is_not_done():
    d = Desk()

    def cut(lines):
        lines.on_delta("click 1,1\nclick 412,63")
        lines.cut = True
        return "click 1,1\nclick 412,63"

    a, seen = agent(d, cut, "stop ok")
    assert a.run("x").status == "done" and [s["points"] for s in d.did] == [[[1.0, 1.0]]]
    assert "cut off" in seen[1][-1]["content"][0]["text"] and "click 412,63" in seen[1][-1]["content"][0]["text"]
    got: list[str] = []
    s = Lines(got.append, lambda: False)
    s.cut = True
    s.finish("enter\nstop Bit")  # it came whole, and ends in the middle of its last sentence
    assert got == ["enter", "stop Bit"]


@pytest.mark.parametrize("finish, cut", [("length", True), ("cut", True), ("stop", False), ("", False)])
def test_the_provider_says_whether_the_answer_was_whole(finish, cut):
    from types import SimpleNamespace as NS

    lines = Lines(lambda line: None, lambda: False)
    flow.router_ask(NS(chat=lambda *a, **k: NS(text="enter", finish=finish)))([], lines)
    assert lines.cut is cut


def test_nothing_is_typed_into_a_window_that_came_to_the_front_by_itself():
    d = Desk()
    frame = d.frame()
    d.window = 9
    reply, h = hand(d, "text gizli", "enter", frame=frame)
    assert d.did == [] and "another window" in reply.missed[0] and h.error is None
    now = [0.0]
    h = Hand(d, frame, [], lambda s: None, 0, lambda: now[0])
    h._do(read("click 1,1"))  # ALICE's own click may open one
    h._do(read("text a"))
    d.window, now[0] = 11, 60.0
    with pytest.raises(why.Failed):
        h._do(read("enter"))
    d.window = 0  # it can't be told
    h._do(read("enter"))
    assert [x["do"] for x in d.did] == ["click", "type", "key"]


def test_what_follows_the_windows_key_waits_for_the_start_menu():
    d, at = Desk(), []
    real_step = d.step

    def step(frame, raw):
        if raw.get("keys") == "win":
            threading.Timer(0.2, lambda: setattr(d, "window", 8)).start()
        at.append((raw["do"], d.window))
        return real_step(frame, raw)

    d.step = step
    reply, _h = hand(d, "win", "text notepad")
    assert at == [("key", 7), ("type", 8)] and not reply.missed


def test_the_same_message_is_not_sent_twice_without_a_second_look():
    d = Desk()
    send = "click 5,5\ntext geliyorum\nenter\n"
    a, seen = agent(d, send, send, "stop ok")
    assert a.run("x").status == "done" and [x["do"] for x in d.did] == ["click", "type", "key", "click"]
    assert "typed and sent just before" in seen[2][-1]["content"][0]["text"]
    d = Desk()  # written once more after that look: it is meant
    a, _seen = agent(d, send, send, send, "stop ok")
    assert a.run("x").status == "done" and [x["do"] for x in d.did].count("type") == 2


def test_a_job_that_repeats_itself_on_a_still_screen_ends():
    d = Desk()
    d.still = True
    a, seen = agent(d, *["click 1,1"] * 20)
    res = a.run("x")
    assert res.status == "fail" and len(d.did) == flow.OVER and "Try another way" in seen[flow.STILL][-1]["content"][0]["text"]
    d = Desk()  # something changes with every press: a stepper, a game
    assert agent(d, *["click 1,1"] * 20)[0].run("x", max_steps=9).status == "max_steps" and len(d.did) == 9
    d = Desk()
    d.still = True  # it waits for something
    assert agent(d, *["wait 1000"] * 20)[0].run("x", max_steps=9).status == "max_steps"


def test_one_digit_is_a_change_and_the_clock_is_not():
    a = Image.new("RGB", (1000, 1000), "white")
    digit, clock = a.copy(), a.copy()
    digit.paste("black", (500, 500, 504, 510))
    clock.paste("black", (900, 960, 960, 990))
    f = [Frame(Region(0, 0, 1000, 1000), 1, raw, "") for raw in (a, digit, clock)]
    assert flow._alike(f[0], f[2]) and not flow._alike(f[0], f[1])


# ------------------------------------------------------------------ with the real hands
@pytest.fixture
def real(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(flow.close_up, "capture", lambda region: Image.new("RGB", (region.width, region.height), "white"))
    monkeypatch.setattr("alice.tools.computer._announce_frames", lambda ctx, role="": None)
    return desk


def test_the_real_hands_do_it_and_the_gate_stands_in_front(real):
    d = flow.Desk(real.ctx)
    a, _seen = agent(d, "click 500,500\ntext hi\nctrl+s\n", "stop ok")
    assert a.run("x").status == "done"
    assert any(c[0] in ("click", "down") for c in real.pg.calls) and "".join(real.typed) == "hi" and [k[0] for k in real.keys] == ["ctrl+s"]
    real.pg.calls.clear()
    real.names[(-500, 250)] = ("Pay now", "Button")
    res = agent(flow.Desk(real.ctx), "click 500,500\nenter")[0].run("x")
    assert res.status == "needs_user" and "safety gate" in res.summary and not any(c[0] in ("click", "down") for c in real.pg.calls)


def test_three_clicks_on_pay_are_asked_about_as_one_is(real):
    real.names[(-500, 250)] = ("Pay now", "Button")
    res = agent(flow.Desk(real.ctx), "triple 500,500", "stop ok")[0].run("x")
    assert res.status == "needs_user" and not any(c[0] in ("click", "down") for c in real.pg.calls)


def test_nothing_is_opened_after_the_user_has_corrected_her(real, monkeypatch):
    from alice.modes import drive

    opened = []
    monkeypatch.setattr("alice.tools.desktop.open_app", lambda t: opened.append(t) or "opened")

    def over():
        raise drive.UserSpoke("mode_refusal: the user said something else")
    real.ctx.state["talk_over"] = over
    agent(flow.Desk(real.ctx), "open Discord", "stop ok")[0].run("x")
    assert opened == []
    real.ctx.state.pop("talk_over")
    agent(flow.Desk(real.ctx), "open Discord", "stop ok")[0].run("x")
    assert opened == ["Discord"]


def test_the_log_keeps_how_much_was_typed_and_not_what():
    assert flow.for_log("3. text gizli söz @1.20") == "3. text (15 characters)" and flow.for_log("text gizli") == "text (5 characters)"
    assert flow.for_log("2. click 5,5 @0.10") == "2. click 5,5 @0.10" and flow.for_log("4. open Text Editor") == "4. open Text Editor"


def test_guide_mode_sends_nothing(real):
    from alice.modes import policy

    policy.set_mode(real.ctx, "guide")
    res = agent(flow.Desk(real.ctx), "click 500,500")[0].run("x")
    assert res.status == "needs_user" and real.pg.calls == []


def test_computer_task_streams_only_when_it_is_turned_on(real, monkeypatch):
    from alice import computer_agent
    from alice.tools.computer import ComputerTask

    monkeypatch.setattr("alice.safety.readiness.preflight", lambda *a, **k: "")
    ran = []
    monkeypatch.setattr(flow.FlowAgent, "run", lambda self, goal, max_steps: ran.append("flow") or computer_agent.TaskResult("done", "ok", []))
    monkeypatch.setattr(computer_agent.ComputerAgent, "run", lambda self, goal, max_steps, max_seconds: ran.append("old") or computer_agent.TaskResult("done", "ok", []))
    real.ctx.router = object()
    ComputerTask().run(real.ctx, "x")
    real.ctx.config.data["computer_use"] = {"stream_commands": True}
    ComputerTask().run(real.ctx, "x")
    ComputerTask().run(real.ctx, "x", monitor=2)
    assert ran == ["old", "flow", "old"] and not computer_agent.screen_task_running()


def test_no_thread_is_left():
    agent(Desk(), "enter", "stop ok")[0].run("x")
    assert not [t for t in threading.enumerate() if t.name == "alice-flow-hand"]


def test_the_model_is_not_told_that_it_is_slow_when_it_flows():
    from alice.tools import all_tools
    from tests.conftest import make_config

    def text(on):
        cfg = make_config({"brain": ["a:m"]})
        cfg.data["computer_use"] = {"stream_commands": on}
        return next(t.description for t in all_tools(cfg) if t.name == "computer_task")

    assert "SLOW" not in text(True) and "SLOW" in text(False)  # nor does the first leave its mark on the second
    assert 40 <= len(text(True)) <= 1000
