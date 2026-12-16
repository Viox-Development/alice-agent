"""The gateway between an account's devices (#1050 step 6): queues on the server, signed and sealed envelopes on the
devices."""

from __future__ import annotations

import threading
import time

import pytest

from alice.account import client as cl
from alice.account import crypto
from alice.account import envelope as ev
from alice.account import gateway as gw
from tests.test_account_client import PASSWORD, Server, add, device, sign_up
from tests.test_account_client import fast_argon as fast_argon  # noqa: F401  (autouse fixture)


@pytest.fixture
def server(tmp_path):
    s = Server(tmp_path)
    yield s
    s.store.close()


@pytest.fixture
def pair(server, tmp_path):
    phone, secret, _ = sign_up(server, tmp_path)
    pc = add(server, tmp_path, phone, secret, "pc", kind="pc")
    return phone, pc, secret


class TestGatewayQueues:
    def envelope(self, account, sender, to):
        recipient = crypto.DeviceKeys.generate()
        env = ev.seal(sender, recipient.public, account, "message", b"hi", now=1_800_000_000.0)
        env_route = ev.route(env)
        assert env_route[2] == recipient.device_id
        return env, recipient.device_id

    def test_send_then_poll_hands_over_once(self):
        now = [1_800_000_000.0]
        g = gw.Gateway(clock=lambda: now[0])
        sender = crypto.DeviceKeys.generate()
        env, to = self.envelope("acct", sender, None)
        got_to = g.send("acct", sender.device_id, env, 100)
        assert got_to == to
        first = g.poll("acct", to, 0)
        second = g.poll("acct", to, 0)
        assert first == [env]
        assert second == []

    def test_refuses_another_sender_or_account(self):
        g = gw.Gateway(clock=lambda: 1_800_000_000.0)
        sender = crypto.DeviceKeys.generate()
        env, _ = self.envelope("acct", sender, None)
        with pytest.raises(gw.GatewayError):
            g.send("acct", "someone-else", env, 100)
        with pytest.raises(gw.GatewayError):
            g.send("other", sender.device_id, env, 100)
        with pytest.raises(gw.GatewayError):
            g.send("acct", sender.device_id, {"v": 1}, 10)

    def test_old_envelopes_are_dropped(self):
        now = [1_800_000_000.0]
        g = gw.Gateway(clock=lambda: now[0], ttl=10)
        sender = crypto.DeviceKeys.generate()
        env, to = self.envelope("acct", sender, None)
        g.send("acct", sender.device_id, env, 100)
        now[0] += 11
        got = g.poll("acct", to, 0)
        assert got == []

    def test_queue_limits(self, monkeypatch):
        monkeypatch.setattr(gw, "MAX_QUEUED", 2)
        g = gw.Gateway(clock=lambda: 1_800_000_000.0)
        sender = crypto.DeviceKeys.generate()
        recipient = crypto.DeviceKeys.generate()
        for _ in range(2):
            g.send("acct", sender.device_id, ev.seal(sender, recipient.public, "acct", "message", b"x",
                                                    now=1_800_000_000.0), 10)
        with pytest.raises(gw.GatewayError):
            g.send("acct", sender.device_id, ev.seal(sender, recipient.public, "acct", "message", b"x",
                                                    now=1_800_000_000.0), 10)

    def test_queue_byte_limit(self, monkeypatch):
        monkeypatch.setattr(gw, "MAX_QUEUED_BYTES", 150)
        g = gw.Gateway(clock=lambda: 1_800_000_000.0)
        sender = crypto.DeviceKeys.generate()
        env, _ = self.envelope("acct", sender, None)
        g.send("acct", sender.device_id, env, 100)
        with pytest.raises(gw.GatewayError):
            g.send("acct", sender.device_id, env, 100)

    def test_long_poll_wakes_on_send(self):
        g = gw.Gateway()
        sender = crypto.DeviceKeys.generate()
        recipient = crypto.DeviceKeys.generate()
        got: list = []
        t = threading.Thread(target=lambda: got.extend(g.poll("acct", recipient.device_id, 5)))
        t.start()
        time.sleep(0.2)
        env = ev.seal(sender, recipient.public, "acct", "message", b"x")
        started = time.monotonic()
        g.send("acct", sender.device_id, env, 10)
        t.join(5)
        assert got == [env]
        assert time.monotonic() - started < 2

    def test_online_and_forget(self):
        now = [1_800_000_000.0]
        g = gw.Gateway(clock=lambda: now[0])
        g.poll("acct", "pc", 0)
        listed = g.online("acct")
        assert listed == ["pc"]
        other = g.online("other")
        assert other == []
        now[0] += gw.ONLINE + 1
        stale = g.online("acct")
        assert stale == []
        g.poll("acct", "pc", 0)
        g.forget("acct", "pc")
        gone = g.online("acct")
        assert gone == []


class TestThroughTheAPI:
    def test_phone_to_pc_and_back(self, pair):
        phone, pc, _ = pair
        phone.send(pc.keys.device_id, "message", b"open the build log")
        got, refused = pc.receive(wait=0)
        assert refused == 0
        assert [(o.sender, o.kind, o.payload) for o in got] == [(phone.keys.device_id, "message",
                                                                b"open the build log")]
        pc.send(phone.keys.device_id, "reply", b"done")
        back, _ = phone.receive(wait=0)
        assert [(o.sender, o.kind, o.payload) for o in back] == [(pc.keys.device_id, "reply", b"done")]

    def test_online_lists_polling_devices(self, pair):
        phone, pc, _ = pair
        pc.receive(wait=0)
        listed = phone.online()
        assert listed == [pc.keys.device_id]

    def test_the_server_cannot_read_or_change_an_envelope(self, pair, server):
        phone, pc, _ = pair
        phone.send(pc.keys.device_id, "message", b"secret words")
        bodies = b"".join(body for path, _, body in server.seen if path == "/v1/gateway/send")
        assert b"secret words" not in bodies
        queued = server.api.gateway._queues[(phone.account, pc.keys.device_id)]
        env = queued[0][2]
        env["c"] = env["c"][:-4] + ("AAAA" if env["c"][-4:] != "AAAA" else "BBBB")
        got, refused = pc.receive(wait=0)
        assert got == []
        assert refused == 1

    def test_a_replayed_envelope_is_refused(self, pair, server):
        phone, pc, _ = pair
        phone.send(pc.keys.device_id, "message", b"once")
        queued = server.api.gateway._queues[(phone.account, pc.keys.device_id)]
        env = dict(queued[0][2])
        first, _ = pc.receive(wait=0)
        assert len(first) == 1
        server.api.gateway.send(phone.account, phone.keys.device_id, env, 10)
        again, refused = pc.receive(wait=0)
        assert again == []
        assert refused == 1

    def test_pending_device_cannot_use_the_gateway(self, pair, server, tmp_path):
        phone, _, secret = pair
        new = device(server, tmp_path, "laptop", "desktop")
        state = new.sign_in("hayat", PASSWORD, server.code(secret))
        assert state == "pending"
        with pytest.raises(cl.AccountClientError) as e:
            new.receive(wait=0)
        assert "Approve" in str(e.value)
        with pytest.raises(cl.AccountClientError):
            new.online()

    def test_send_to_unknown_or_self_is_refused(self, pair):
        phone, _, _ = pair
        with pytest.raises(cl.AccountClientError):
            phone.send("nope", "message", b"x")
        with pytest.raises(cl.AccountClientError):
            phone.send(phone.keys.device_id, "message", b"x")

    def test_server_refuses_a_forged_sender(self, pair, server):
        phone, pc, _ = pair
        forger = crypto.DeviceKeys.generate()
        env = ev.seal(forger, pc.keys.public, phone.account, "message", b"x", now=server.clock())
        status = server.api.handle("POST", "/v1/gateway/send", {}, b"", "1.2.3.4").status
        assert status in (400, 401)
        with pytest.raises(gw.GatewayError):
            server.api.gateway.send(phone.account, phone.keys.device_id, env, 10)

    def test_revoked_device_loses_its_queue(self, pair, server):
        phone, pc, _ = pair
        phone.send(pc.keys.device_id, "message", b"x")
        phone.revoke(pc.keys.device_id)
        key = (phone.account, pc.keys.device_id)
        queued = key in server.api.gateway._queues
        assert not queued
        with pytest.raises(cl.AccountClientError):
            phone.send(pc.keys.device_id, "message", b"y")
