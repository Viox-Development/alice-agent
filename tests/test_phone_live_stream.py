"""The phone sees what happens as it happens: every way to the computer passes an event stream on piece by piece, and the
page notices a stream that says nothing, shows what was sent at once and never shows it twice."""

from __future__ import annotations

import base64
import http.server
import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from alice.app import gatewaybridge, relay

NODE = shutil.which("node")
PIECES = [b'data: {"type": "status"}\n\n', b'data: {"type": "delta", "text": "Mer"}\n\n', b'data: {"type": "delta", "text": "haba"}\n\n']


@pytest.fixture
def core():
    """A server that says the next piece only when the one before has been seen by the phone."""
    seen, late = threading.Semaphore(0), []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if "/plain" not in self.path else "application/json")
            self.end_headers()
            for piece in PIECES:
                self.wfile.write(piece)
                self.wfile.flush()
                if not seen.acquire(timeout=5):
                    late.append(piece)
                    return

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], seen, late
    srv.shutdown()
    srv.server_close()


@pytest.mark.parametrize("path", ["/api/events?t=x", "/api/v1/events?beat=1&t=x", "/api/cloud/events"])
def test_the_relay_passes_each_piece_on_as_it_comes(core, path):
    port, seen, late = core
    client, got = relay.RelayClient("https://r.example", "k" * 32, port), []

    def send(obj):
        if obj["t"] == "data":
            got.append(base64.b64decode(obj["b"]))
            seen.release()
        return True

    client._send = send
    t0 = time.monotonic()
    client._forward(relay._Req("a", "GET", path, {}))
    assert got == PIECES and late == [] and time.monotonic() - t0 < 4


@pytest.mark.parametrize("path", ["/api/events", "/api/v1/events?beat=1", "/api/cloud/events"])
def test_the_account_bridge_passes_each_piece_on_as_it_comes(core, path):
    port, seen, late = core
    bridge, got = gatewaybridge.GatewayBridge(lambda: None, gatewaybridge.local_forward(port, lambda: "t"), is_on=lambda: True), []

    def answer(c, to, rid, n, status, headers, data, end):
        if data:
            got.append(data)
            seen.release()
        return True

    bridge._answer = answer
    bridge._running[("phone", "a")] = threading.Event()
    bridge._run(None, "phone", "phone", "a", "GET", path, {}, b"")
    assert got == PIECES and late == []


def test_an_ordinary_answer_is_no_stream():
    assert not relay.is_stream("/api/history?x=/api/v1/events", {"Content-Type": "application/json"})
    assert relay.is_stream("/api/other", {"content-type": "text/event-stream; charset=utf-8"})


def test_a_full_house_ends_the_oldest_stream_not_the_new_one():
    """The streams a phone left behind when it changed networks filled the account's places, and the new one was refused."""
    import queue
    from types import SimpleNamespace

    from alice.account import cloud_chat

    hub = SimpleNamespace(lock=threading.RLock(), subs={}, status=lambda sid: {})
    streams = [queue.Queue() for _ in range(cloud_chat.MAX_STREAMS + 1)]
    for q in streams:
        assert cloud_chat.Chats.subscribe(hub, "", "", q)[0] == 200
    assert streams[0] not in hub.subs and streams[-1] in hub.subs and len(hub.subs) == cloud_chat.MAX_STREAMS


# ------------------------------------------------------------------------------------------------------------- the page
PAGE = Path(__file__).with_name("phone_page.js")
WORLD = r"""
const { phone, Event } = require(%s);
const eq = (a, b, why) => { if (JSON.stringify(a) !== JSON.stringify(b)) throw new Error((why || "") + ": " + JSON.stringify(a) + " is not " + JSON.stringify(b)); };
let history = [], sendAnswer = { ok: true }, down = false;
const answer = (m, path) => {
  if (down) return "down";
  if (path.startsWith("/api/state")) return { session: "A", busy: false, main: "A" };
  if (path.startsWith("/api/history")) return history;
  if (path === "/api/send") return typeof sendAnswer === "function" ? sendAnswer() : sendAnswer;
  return { ok: true };
};
(async () => {
  const p = await phone({ answer, place: "" });
  const es = () => p.streams[p.streams.length - 1];
  const open = async () => { es().readyState = 1; es().onopen && es().onopen(); await p.settle(); };
  const say = async (ev) => { es().onmessage({ data: JSON.stringify(ev) }); await p.settle(); };
  const mine = () => p.$$("#msgs .turn-user").map((r) => r.dataset.say);
  const hers = () => p.$$("#msgs .turn-ai").map((r) => r.textContent);
  const write = async (text) => { p.$("#q").value = text; p.$("#go").click(); await p.settle(); };
  const count = (path) => p.asked.filter((a) => a[1].startsWith(path)).length;
  %s
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
"""


def page(script: str) -> None:
    if NODE is None:
        pytest.skip("node is not installed")
    r = subprocess.run([NODE, "-e", WORLD % (json.dumps(str(PAGE)), script)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-3000:]


def test_the_page_asks_for_a_sign_of_life():
    page('if (!es().url.includes("/api/events?beat=1")) throw new Error(es().url);')


def test_a_sent_message_shows_at_once_and_only_once():
    page(r"""
      await open(); await say({ type: "status", session: "A" });
      let taken; sendAnswer = () => new Promise((r) => { taken = r; });
      await write("selam");
      eq([mine(), p.$("#q").value], [["selam"], ""], "before the server answered");
      const mid = p.asked.find((a) => a[1] === "/api/send")[2].client_message_id;
      await say({ type: "user", sid: "A", text: "selam", mid });
      eq(mine(), ["selam"], "the stream brought it");
      taken({ ok: true }); await p.settle();
      await say({ type: "user", sid: "A", text: "selam", mid: "of-another-device" });
      eq(mine(), ["selam", "selam"], "the same words from the computer are another message");
      sendAnswer = { ok: true };
      await write("eski sürüm");
      await say({ type: "user", sid: "A", text: "eski sürüm" });
      eq(mine().slice(2), ["eski sürüm"], "an older ALICE doesn't name it");
    """)


def test_a_refused_message_goes_back_into_the_box():
    page(r"""
      await open(); await say({ type: "status", session: "A" });
      sendAnswer = { ok: false, error: "no" };
      await write("olmaz");
      eq([mine(), p.$("#q").value], [[], "olmaz"]);
    """)


def test_a_message_the_history_brings_is_not_drawn_again():
    page(r"""
      history = [{ type: "user", text: "ok" }, { type: "assistant", text: "tamam" }];
      await open(); await say({ type: "status", session: "A" });
      await p.win.loadHistory();
      eq(mine(), ["ok"]);
      await write("ok");
      await p.win.loadHistory();                       // it isn't in the history yet
      eq(mine(), ["ok", "ok"], "still there");
      history = history.concat([{ type: "user", text: "ok" }]);
      await p.win.loadHistory();
      eq(mine(), ["ok", "ok"], "the history has it");
      const mid = p.asked.filter((a) => a[1] === "/api/send").pop()[2].client_message_id;
      await say({ type: "user", sid: "A", text: "ok", mid });
      eq(mine(), ["ok", "ok"], "its event came late");
    """)


def test_a_stream_that_is_open_and_silent_is_opened_again_and_the_chat_read():
    page(r"""
      await open();                                     // the head came, and then nothing: held back on the way
      history = [{ type: "user", text: "soru" }, { type: "assistant", text: "cevap" }];
      const before = p.streams.length;
      p.clock.now += 9000; p.win.watchStream(); await p.settle();
      eq(p.streams.length, before + 1, "opened again");
      await open();
      eq(hers().some((t) => t.includes("cevap")), true, "the answer is there without changing chats");
      history = history.concat([{ type: "assistant", text: "devam" }]);
      for (let i = 0; i < 4; i++) { p.win.watchStream(); await p.settle(); }
      eq(hers().some((t) => t.includes("devam")), true, "and goes on coming");
    """)


def test_a_stream_with_beats_that_stops_is_noticed_and_a_quiet_one_is_left_alone():
    page(r"""
      await open(); await say({ type: "status", session: "A" });
      const n = p.streams.length;
      p.clock.now += 600000; p.win.watchStream();
      eq(p.streams.length, n, "an older ALICE sends the page no beat: quiet is quiet");
      await say({ type: "beat" });
      p.clock.now += 30000; p.win.watchStream(); eq(p.streams.length, n);
      p.clock.now += 11000; p.win.watchStream(); eq(p.streams.length, n + 1);
    """)


def test_an_answered_request_does_not_hide_a_dead_stream():
    page(r"""
      await open();
      p.clock.now += 9000; p.win.watchStream(); await p.settle();
      await p.win.api("/api/state");
      eq(p.eval("[S.online, S.stream]"), [true, false]);
    """)


def test_coming_back_to_the_app_reads_the_chat():
    page(r"""
      await open(); await say({ type: "status", session: "A" });
      history = [{ type: "assistant", text: "sen yokken" }];
      p.doc.hidden = true; p.doc.dispatchEvent(new Event("visibilitychange"));
      p.clock.now += 5000;
      p.doc.hidden = false; p.doc.dispatchEvent(new Event("visibilitychange")); await p.settle();
      eq(hers().some((t) => t.includes("sen yokken")), true);
      const n = p.streams.length;
      p.doc.hidden = true; p.doc.dispatchEvent(new Event("visibilitychange"));
      p.clock.now += 60000;
      p.doc.hidden = false; p.doc.dispatchEvent(new Event("visibilitychange")); await p.settle();
      eq(p.streams.length, n + 1, "a stream of a minute ago isn't trusted");
    """)


def test_a_send_whose_events_came_before_its_answer_leaves_the_stream_alone():
    page(r"""
      await open(); await say({ type: "status", session: "A" });
      const late = [], real = p.win.setTimeout;
      p.win.setTimeout = (f, ms, ...a) => (ms === 5000 ? (late.push(f), 0) : real(f, ms, ...a));
      let taken; sendAnswer = () => new Promise((r) => { taken = r; });
      await write("selam");
      const mid = p.asked.find((a) => a[1] === "/api/send")[2].client_message_id;
      p.clock.now += 100;
      await say({ type: "user", sid: "A", text: "selam", mid });   // the stream is quicker than the answer
      await say({ type: "busy", sid: "A", value: true });
      p.clock.now += 100;
      const n = p.streams.length;
      taken({ ok: true }); await p.settle();
      p.clock.now += 5000; late.splice(0).forEach((f) => f()); await p.settle();
      eq(p.streams.length, n, "a stream that just spoke is not opened again");
      sendAnswer = { ok: true };
      await write("duyuyor musun");                                // and one that brings nothing is
      p.clock.now += 5000; late.splice(0).forEach((f) => f()); await p.settle();
      eq(p.streams.length, n + 1, "nothing came of this one");
    """)
