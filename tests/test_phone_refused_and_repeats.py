"""The phone page: a send refused after another chat was opened waits in its own chat, a repeated short message is one
bubble also in a long chat, and the Android status line keeps naming the way it is connected."""

from __future__ import annotations

from pathlib import Path

from tests.test_phone_live_stream import page

ROOT = Path(__file__).resolve().parents[1]


def test_a_send_refused_after_a_chat_switch_waits_in_its_chat_with_its_attachments():
    page(r"""
      await open();
      let refuse;
      sendAnswer = () => new Promise((r) => { refuse = r; });
      p.eval('S.images = ["aGk="]; S.files = [{ name: "a.txt", size: 1, sent: 1, text: "x", isText: true }]; drawAttachments()');
      await write("for A");
      p.eval('setSid("B")'); await p.settle();
      p.$("#q").value = "";
      refuse({ ok: false, error: "no" }); await p.settle();
      eq([p.$("#q").value, p.eval("S.images.length"), p.eval("S.files.length")], ["", 0, 0], "B's box is left alone");
      eq(p.$("#toast").textContent, "Not sent. Your message is waiting in the chat you wrote it in.");
      p.$("#q").value = "newer";
      p.eval('setSid("A")'); await p.settle();
      eq(p.$("#q").value, "for A\nnewer");
      eq([p.eval("S.images.length"), p.eval("S.files.length")], [1, 1]);
      p.eval('setSid("B")'); p.eval('setSid("A")'); await p.settle();
      eq(p.$("#q").value, "for A\nnewer", "only once");
    """)


def test_a_repeated_short_message_is_one_bubble_in_a_long_chat():
    page(r"""
      history = [{ type: "user", text: "ok" }];
      for (let i = 0; i < 79; i++) history.push({ type: "assistant", text: "a" + i });
      await open(); await p.win.loadHistory();
      await write("ok");                               // the 80 drawn items have one "ok": the old one
      history = history.concat([{ type: "user", text: "ok" }]);  // the old one leaves them as the new one comes
      await p.win.loadHistory(true);
      eq(mine(), ["ok"]);
      eq(p.eval("S.echoes.length"), 0, "the history has it");
    """)


def test_a_repeated_message_not_in_the_history_yet_stays_after_older_ones_left_the_screen():
    page(r"""
      history = [{ type: "user", text: "ok" }];
      for (let i = 0; i < 79; i++) history.push({ type: "assistant", text: "a" + i });
      await open(); await p.win.loadHistory();
      await write("ok");
      history = history.concat([{ type: "assistant", text: "more" }]);
      await p.win.loadHistory(true);
      eq(mine(), ["ok"], "the sent one is still shown");
      eq(p.eval("S.echoes.length"), 1);
    """)


def test_the_android_status_line_names_the_route_after_an_answered_question():
    src = (ROOT / "android/app/src/main/java/com/hayatexe/alice/EventService.java").read_text(encoding="utf-8")
    assert src.count("setStatus(connectedText())") == 2
    assert src.count("R.string.status_connected)") == 1  # only inside connectedText()
