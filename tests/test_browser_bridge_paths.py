"""Browser bridge paths the end-to-end tests don't reach: key file errors, upstream failures, heartbeat races,
session bookkeeping, cleanup and client errors, the CLI entry point.

Everything runs against small fake sockets; nothing connects to a real browser.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from types import SimpleNamespace

import pytest

from alice.tools import browser_bridge as bb


class FakeWS:
    """A socket that records what is sent and replays a fixed list of incoming messages."""

    def __init__(self, incoming=(), send_error: Exception | None = None, close_error: Exception | None = None):
        self.incoming = list(incoming)
        self.sent: list[dict] = []
        self.closed: list[tuple] = []
        self.send_error, self.close_error = send_error, close_error
        self.transport = SimpleNamespace(aborted=False)
        self.transport.abort = lambda: setattr(self.transport, "aborted", True)

    async def send(self, raw):
        if self.send_error:
            raise self.send_error
        self.sent.append(json.loads(raw))

    async def close(self, *args):
        self.closed.append(args)
        if self.close_error:
            raise self.close_error

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.incoming:
            raise StopAsyncIteration
        item = self.incoming.pop(0)
        if isinstance(item, Exception):
            raise item
        return item if isinstance(item, str) else json.dumps(item)


# ---------- key file ----------

def test_read_token_without_a_file_is_empty():
    assert not bb.token_path().exists()
    assert bb.read_token() == ""


def test_write_token_survives_chmod_and_label_failures(monkeypatch):
    from alice import sandbox

    def no_chmod(*a, **kw):
        raise OSError("not supported")

    def no_label(p):
        raise RuntimeError("no advapi32")
    monkeypatch.setattr(bb.os, "chmod", no_chmod)
    monkeypatch.setattr(sandbox, "hide_from_sandbox", no_label)
    token = bb.write_token()
    assert len(token) >= 40
    assert bb.read_token() == token


def test_write_token_replaces_the_previous_key():
    first = bb.write_token()
    second = bb.write_token()
    assert first != second
    assert bb.read_token() == second
    assert sorted(p.name for p in bb.token_path().parent.iterdir()) == ["browser-bridge-token"]


# ---------- upstream ----------

def test_default_upstream_finder_is_the_active_devtools_endpoint(monkeypatch):
    from alice.tools import browser

    monkeypatch.setattr(browser, "devtools_active_endpoint", lambda: "ws://127.0.0.1:9222/devtools/browser/a")
    assert bb.Bridge().find_upstream() == "ws://127.0.0.1:9222/devtools/browser/a"


def test_upstream_without_remote_debugging_raises():
    async def main():
        await bb.Bridge(find_upstream=lambda: None)._upstream()

    with pytest.raises(ConnectionError, match="remote debugging is not on"):
        asyncio.run(main())


def test_upstream_is_reused_once_connected():
    made = []

    async def connect(url, **kw):
        made.append(kw)
        return FakeWS()

    async def main():
        b = bb.Bridge(find_upstream=lambda: "ws://x", connect=connect, heartbeat=0)
        first = await b._upstream()
        assert await b._upstream() is first
        assert b._beat is None  # heartbeat 0: no heartbeat task
        await asyncio.wait_for(b.closed.wait(), 2)  # the fake browser has nothing to say and "closes"

    asyncio.run(main())
    assert len(made) == 1
    assert made[0]["open_timeout"] == 120 and made[0]["ping_interval"] is None


def test_pump_logs_a_dropped_browser_and_shuts_down():
    logs = []

    async def main():
        b = bb.Bridge(find_upstream=lambda: None, log=logs.append)
        up = FakeWS([ConnectionResetError("reset")])
        b.up = up
        await b._pump_up(up)
        return b, up

    b, up = asyncio.run(main())
    assert any("dropped: reset" in s for s in logs)
    assert b.closed.is_set() and b.up is None and up.closed


# ---------- heartbeat and shutdown ----------

def test_heartbeat_stops_when_the_link_was_replaced_during_the_wait(monkeypatch):
    real_sleep = asyncio.sleep

    async def main():
        b = bb.Bridge(find_upstream=lambda: None, heartbeat=0.01, heartbeat_timeout=0.01)
        old, new = FakeWS(), FakeWS()
        b.up = old

        async def wait_and_swap(delay):
            # The link is replaced while the heartbeat waits. Doing it inside the heartbeat's own wait, instead of
            # in a second task racing it with another sleep, fixes the order on a slow runner (#1008).
            b.up = new
            await real_sleep(0)
        monkeypatch.setattr(bb.asyncio, "sleep", wait_and_swap)
        await asyncio.wait_for(b._heartbeat(old), 2)
        return b, old, new

    b, old, new = asyncio.run(main())
    assert old.sent == []  # no ping went out on the replaced link
    assert new.sent == []
    assert b.up is new and not b.closed.is_set()


def test_shutdown_aborts_a_socket_whose_close_hangs_and_skips_a_missing_client():
    async def main():
        b = bb.Bridge(find_upstream=lambda: None)
        up = FakeWS(close_error=TimeoutError("stuck"))
        b.up, b.client = up, None
        await b._shutdown(up)
        return b, up

    b, up = asyncio.run(main())
    assert up.transport.aborted
    assert b.closed.is_set() and b.up is None


def test_shutdown_of_a_socket_without_transport_does_not_raise():
    class Bare:
        async def close(self):
            raise OSError("gone")

    async def main():
        b = bb.Bridge(find_upstream=lambda: None)
        await b._shutdown(Bare())
        return b

    assert asyncio.run(main()).closed.is_set()


def test_shutdown_of_an_older_link_keeps_the_current_one():
    async def main():
        b = bb.Bridge(find_upstream=lambda: None)
        current = FakeWS()
        b.up = current
        await b._shutdown(FakeWS())
        return b, current

    b, current = asyncio.run(main())
    assert b.up is current


# ---------- messages from the browser ----------

def _bridge_with_client(client=None):
    b = bb.Bridge(find_upstream=lambda: None)
    b.client = client if client is not None else FakeWS()
    return b


def test_attached_and_detached_events_track_sessions():
    async def main():
        b = _bridge_with_client()
        b.sessions = {"MAIN"}
        await b._from_browser(json.dumps({"method": "Target.attachedToTarget", "params": {"sessionId": "TAB"}}))
        await b._from_browser(json.dumps({"method": "Target.attachedToTarget", "sessionId": "MAIN",
                                          "params": {"sessionId": "FRAME"}}))
        await b._from_browser(json.dumps({"method": "Target.detachedFromTarget", "params": {"sessionId": "TAB"}}))
        return b

    b = asyncio.run(main())
    assert b.sessions == {"MAIN", "FRAME"}
    assert [m["method"] for m in b.client.sent] == ["Target.attachedToTarget", "Target.attachedToTarget",
                                                    "Target.detachedFromTarget"]


def test_child_attach_from_an_old_session_is_dropped():
    async def main():
        b = _bridge_with_client()
        await b._from_browser(json.dumps({"method": "Target.attachedToTarget", "sessionId": "OLD",
                                          "params": {"sessionId": "CHILD"}}))
        return b

    b = asyncio.run(main())
    assert b.sessions == set() and b.client.sent == []


def test_session_from_a_reply_is_remembered():
    async def main():
        b = _bridge_with_client()
        b.gen = 1
        b.pending = {5: (1, 2)}
        await b._from_browser(json.dumps({"id": 5, "result": {"sessionId": "NEW"}}))
        return b

    b = asyncio.run(main())
    assert b.sessions == {"NEW"} and b.client.sent == [{"id": 2, "result": {"sessionId": "NEW"}}]


def test_events_without_a_client_are_dropped():
    async def main():
        b = bb.Bridge(find_upstream=lambda: None)
        await b._from_browser(json.dumps({"method": "Target.targetCreated", "params": {}}))

    asyncio.run(main())  # nothing to send to, nothing raised


def test_a_client_that_fails_to_receive_does_not_break_the_bridge():
    async def main():
        b = _bridge_with_client(FakeWS(send_error=ConnectionError("gone")))
        await b._from_browser(json.dumps({"method": "Target.targetCreated", "params": {}}))
        return b

    assert not asyncio.run(main()).closed.is_set()


# ---------- cleanup ----------

def test_cleanup_without_a_browser_does_nothing():
    async def main():
        b = bb.Bridge(find_upstream=lambda: None)
        b.sessions = {"S"}
        await b._cleanup()
        return b

    assert asyncio.run(main()).sessions == {"S"}


def test_cleanup_stops_at_the_first_send_error():
    async def main():
        b = bb.Bridge(find_upstream=lambda: None)
        b.up = FakeWS(send_error=OSError("closed"))
        b.sessions = {"S1", "S2"}
        await b._cleanup()
        return b

    assert asyncio.run(main()).sessions == set()


def test_cleanup_ids_use_the_bridge_range():
    async def main():
        b = bb.Bridge(find_upstream=lambda: None)
        b.up = FakeWS()
        b.sessions = {"S1"}
        await b._cleanup()
        return b.up.sent

    sent = asyncio.run(main())
    assert [m["id"] for m in sent] == [bb.CLEANUP_BASE + i for i in range(len(sent))]
    assert sent[0] == {"method": "Target.detachFromTarget", "params": {"sessionId": "S1"}, "id": bb.CLEANUP_BASE}
    assert {"method": "Browser.setDownloadBehavior", "params": {"behavior": "default"},
            "id": bb.CLEANUP_BASE + 3} in sent


# ---------- client handling ----------

def test_a_new_client_closes_the_previous_one():
    async def main():
        b = bb.Bridge(find_upstream=lambda: "ws://x", connect=lambda url, **kw: None)
        b.up = FakeWS()
        old = FakeWS()
        b.client = old
        await b.handle(FakeWS())
        return old

    assert asyncio.run(main()).closed == [()]


def test_client_is_refused_when_the_browser_cannot_be_reached():
    logs = []

    async def main():
        b = bb.Bridge(find_upstream=lambda: None, log=logs.append)
        ws = FakeWS([{"id": 1, "method": "Page.navigate"}])
        await b.handle(ws)
        return b, ws

    b, ws = asyncio.run(main())
    assert ws.closed == [(1011, "remote debugging is not on in the browser")]
    assert b.client is None
    assert any("could not connect to the browser" in s for s in logs)


def test_blocked_command_in_a_session_is_answered_with_its_session():
    async def main():
        b = bb.Bridge(find_upstream=lambda: None)
        b.up = FakeWS()
        ws = FakeWS([{"id": 4, "sessionId": "S", "method": "Browser.setDownloadBehavior", "params": {}},
                     {"sessionId": "S", "method": "Browser.setDownloadBehavior", "params": {}}])
        await b.handle(ws)
        return b, ws

    b, ws = asyncio.run(main())
    assert ws.sent == [{"id": 4, "result": {}, "sessionId": "S"}]  # the id-less one gets no reply
    assert all(m["method"] != "Browser.setDownloadBehavior" or m["params"] == {"behavior": "default"}
               for m in b.up.sent)


def test_commands_without_an_id_are_forwarded_as_they_are():
    async def main():
        b = bb.Bridge(find_upstream=lambda: None)
        b.up = FakeWS()
        await b.handle(FakeWS([{"method": "Runtime.runIfWaitingForDebugger", "sessionId": "S"}]))
        return b.up.sent

    assert {"method": "Runtime.runIfWaitingForDebugger", "sessionId": "S"} in asyncio.run(main())


def test_a_broken_client_message_ends_that_client_only():
    logs = []

    async def main():
        b = bb.Bridge(find_upstream=lambda: None, log=logs.append)
        b.up = FakeWS()
        await b.handle(FakeWS(["not json"]))
        return b

    b = asyncio.run(main())
    assert b.client is None and not b.closed.is_set()
    assert logs[-1] == "client disconnected"


def test_a_departed_client_does_not_clear_its_successor():
    async def main():
        b = bb.Bridge(find_upstream=lambda: None)
        b.up = FakeWS()
        first = FakeWS()
        task = asyncio.create_task(b.handle(first))
        await asyncio.sleep(0)
        second = FakeWS()
        b.client = second  # a newer client took over while the first was still finishing
        await task
        return b, second

    b, second = asyncio.run(main())
    assert b.client is second


# ---------- health check ----------

class _Conn:
    def respond(self, status, body):
        return status


@pytest.mark.parametrize("host, status", [("localhost:9339", None), ("[::1]:9339", None), ("LOCALHOST", None),
                                          ("127.0.0.1.evil.test:9339", 403), ("evil.test", 403)])
def test_health_accepts_only_local_host_names(host, status):
    assert bb._health(_Conn(), SimpleNamespace(path=bb.PATH, headers={"Host": host})) == status


def test_health_without_host_header_and_without_token_lets_the_client_in():
    assert bb._health(_Conn(), SimpleNamespace(path=bb.PATH, headers={})) is None
    assert bb._health(_Conn(), SimpleNamespace(path=bb.PATH)) is None


def test_health_with_origin_null_is_refused():
    req = SimpleNamespace(path=bb.PATH, headers={"Host": "127.0.0.1", "Origin": "null"})
    assert bb._health(_Conn(), req) == 403


# ---------- entry point ----------

def test_main_runs_serve_on_the_given_port(monkeypatch):
    seen = {}

    async def fake_serve(port, log):
        seen["port"] = port
        log("hello")
    monkeypatch.setattr(bb, "serve", fake_serve)
    from alice.config import alice_home

    alice_home().mkdir(parents=True, exist_ok=True)
    bb.main(["--port", "9400"])
    assert seen == {"port": 9400}
    assert (alice_home() / "browser-bridge.log").read_text(encoding="utf-8").rstrip().endswith(" hello")


def test_main_logs_a_busy_port(monkeypatch):
    async def busy(port, log):
        raise OSError("address already in use")
    monkeypatch.setattr(bb, "serve", busy)
    from alice.config import alice_home

    alice_home().mkdir(parents=True, exist_ok=True)
    bb.main([])
    assert "could not start the bridge: address already in use" in \
        (alice_home() / "browser-bridge.log").read_text(encoding="utf-8")


def test_main_keeps_going_when_the_log_cannot_be_written(monkeypatch, tmp_path):
    async def fake_serve(port, log):
        log("x")
    monkeypatch.setattr(bb, "serve", fake_serve)
    monkeypatch.setenv("ALICE_HOME", str(tmp_path / "missing" / "dir"))
    bb.main([])  # opening the log fails; nothing raised


def test_module_runs_as_a_script(monkeypatch):
    import runpy

    calls = []
    monkeypatch.setattr(sys, "argv", ["browser_bridge", "--port", "1"])
    monkeypatch.setattr(asyncio, "run", lambda coro: calls.append(coro) or coro.close())
    sys.modules.pop("alice.tools.browser_bridge.__main__", None)
    with pytest.warns(RuntimeWarning, match="found in sys.modules"):
        runpy.run_module("alice.tools.browser_bridge", run_name="__main__")
    assert len(calls) == 1


def test_token_file_lives_in_alice_home():
    from alice.config import alice_home

    assert bb.token_path() == alice_home() / "browser-bridge-token"
    assert os.path.basename(bb.token_path()) == "browser-bridge-token"
