"""The phone page's voice call: a call hung up while it is being set up stays hung up, and answering is done once."""

from __future__ import annotations

from tests.test_phone_live_stream import page

HELD = r"""
  await open();
  p.eval(`navigator.mediaDevices = { getUserMedia() {} };
    window.sent = []; window.mics = 0; startLiveMic = () => { window.mics++; };
    const real = api; api = (path, body) => {
      if (!path.startsWith("/api/call/")) return real(path, body);
      window.sent.push(path);
      return path === "/api/call/start" || path === "/api/call/answer" ? new Promise((r) => { window.take = r; }) : Promise.resolve({ ok: true });
    };`);
"""


def test_a_call_hung_up_while_it_is_set_up_is_ended_on_the_computer():
    page(HELD + r"""
      p.eval("startCall(); hangup()");
      p.eval('window.take({ ok: true, id: "c1", live: true })'); await p.settle();
      eq(p.eval("JSON.stringify(window.sent)"), '["/api/call/start","/api/call/hangup"]');
      eq([p.eval("CALL === null"), p.eval("window.mics")], [true, 0]);
    """)


def test_answering_twice_answers_once():
    page(HELD + r"""
      p.eval('incomingCall({ id: "c2" }); answerCall(); answerCall()');
      p.eval('window.take({ ok: true, live: true })'); await p.settle();
      eq(p.eval("JSON.stringify(window.sent)"), '["/api/call/answer"]');
      eq(p.eval("window.mics"), 1);
    """)


def test_a_call_hung_up_while_answering_opens_no_microphone():
    page(HELD + r"""
      p.eval('incomingCall({ id: "c3" }); answerCall(); hangup()');
      p.eval('window.take({ ok: true, live: true })'); await p.settle();
      eq(p.eval("window.mics"), 0);
    """)
