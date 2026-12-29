"""The phone page: answers go where they belong and nothing that is typed gets lost (audit of Dec 28)."""

from __future__ import annotations

import json
import re

from alice.app import gatewaybridge
from tests.test_phone_live_stream import page
from tests.test_slash_commands_pages import _src


def test_a_question_that_takes_several_answers_sends_all_of_them():
    page(r"""
      await open(); await say({ type: "status", session: "A" });
      await say({ type: "ask_choice", id: "c1", sid: "A", question: "Which?", options: ["one — x", "two", "three"], multi: true });
      p.eval('show("bell"); DM.tasksTab = "pending"; renderBell()'); await p.settle();
      const box = p.$(".ask2");
      await p.tap("one", box); await p.tap("three", box);
      eq(count("/api/choice"), 0, "nothing goes out before Send");
      await p.tap("Send", box);
      eq(p.asked.filter((a) => a[1] === "/api/choice").map((a) => a[2]), [{ id: "c1", answer: "one — x, three" }]);
    """)


def test_an_answer_being_written_outlives_the_next_drawing():
    page(r"""
      await open(); await say({ type: "status", session: "A" });
      await say({ type: "ask_choice", id: "c1", sid: "A", question: "Which?", options: ["one"] });
      p.eval('show("bell"); DM.tasksTab = "pending"; renderBell()'); await p.settle();
      const inp = p.$(".ask2 input"); inp.value = "half of it"; inp.dispatchEvent(new Event("input"));
      await say({ type: "ask_choice", id: "c2", sid: "A", question: "And?", options: ["two"] });
      eq(p.$$(".ask2").length, 2);
      eq(p.$$(".ask2 input").map((i) => i.value).filter(Boolean), ["half of it"]);
    """)


def test_another_chats_thoughts_and_errors_stay_there():
    page(r"""
      await open(); await say({ type: "status", session: "A" });
      await say({ type: "info", level: "err", text: "not here", sid: "B" });
      if (p.$("#msgs").textContent.includes("not here")) throw new Error("shown in the wrong chat");
      await say({ type: "info", level: "err", text: "here", sid: "A" });
      if (!p.$("#msgs").textContent.includes("here")) throw new Error("its own error is missing");
    """)


def test_the_computer_hears_that_the_phone_wrote():
    request = json.dumps({"rid": "r", "m": "POST", "p": "/api/send", "h": {"X-Alice-Client": "phone", "Cookie": "x"}, "b": ""})
    headers = gatewaybridge.parse_request(request.encode())[3]
    assert {k.lower() for k in headers} == {"x-alice-client"}


def test_an_answer_of_the_computer_fits_the_phones_limit():
    assert gatewaybridge.CHUNK * 16 / 9 + 12_000 < 1_000_000


def test_a_side_question_does_not_cancel_the_waiting_work():
    from alice.app import server

    src = open(server.__file__, encoding="utf-8").read()
    assert re.search(r'aside = .*"/btw"', src) and "not background and not aside" in src


def test_the_quick_bar_keeps_what_was_said():
    from tests.test_slash_commands_pages import _function

    body = _function(_src("quick.js"), "send")
    assert body.count("keepSaid(text)") == 3
