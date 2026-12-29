"""The phone's account code (alice/app/static/account.js) against the Python side, byte for byte (#1050 step 10):
the same device ids, signatures, sealed envelopes both ways, request signatures and device log checks."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from alice.account import api, crypto, envelope as ev
from alice.account import devicelog as dl

ROOT = Path(__file__).resolve().parent.parent
NOW = 1_800_000_000
ACCOUNT = "acc_" + "ab" * 12


def node_with_webcrypto() -> bool:
    if shutil.which("node") is None:
        return False
    probe = ("crypto.subtle.generateKey({name:'Ed25519'},false,['sign']).then(()=>crypto.subtle.generateKey("
             "{name:'X25519'},false,['deriveBits'])).then(()=>process.exit(0),()=>process.exit(1))")
    return subprocess.run(["node", "-e", probe], capture_output=True, timeout=30).returncode == 0


pytestmark = pytest.mark.skipif(not node_with_webcrypto(), reason="needs Node with Ed25519 and X25519 in WebCrypto")


def run(job: dict) -> dict:
    p = subprocess.run(["node", str(ROOT / "tests" / "js" / "account_check.js")], input=json.dumps(job),
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def tampered(record: dict, **change) -> dict:
    entry = json.loads(record["e"])
    entry.update(change)
    return {"e": dl._canonical(entry), "s": record["s"]}


@pytest.fixture(scope="module")
def world():
    pc, phone, laptop, rogue = (crypto.DeviceKeys.generate() for _ in range(4))
    recovery = crypto.DeviceKeys.generate()
    state = dl.State(ACCOUNT)
    log = []
    for record in (
        dl.root(ACCOUNT, pc, "pc", NOW),
        lambda s: dl.make(s, pc, pc.device_id, "recovery", keys=recovery.public, now=NOW),
        lambda s: dl.make(s, pc, pc.device_id, "add", phone.device_id, phone.public, "phone", NOW),
        lambda s: dl.make(s, phone, phone.device_id, "add", laptop.device_id, laptop.public, "desktop", NOW),
        lambda s: dl.make(s, pc, pc.device_id, "revoke", laptop.device_id, now=NOW),
    ):
        r = record(state) if callable(record) else record
        state = dl.check(state, r)
        log.append(r)
    return {"pc": pc, "phone": phone, "laptop": laptop, "rogue": rogue, "state": state, "log": log}


def test_the_phone_and_the_pc_agree_on_everything(world):
    pc, phone, rogue, state, log = world["pc"], world["phone"], world["rogue"], world["state"], world["log"]
    message = b"POST\n/v1/x\n1800000000\nnonce\n2\n{}"
    to_phone = ev.seal(pc, phone.public, ACCOUNT, "reply", "merhaba, ğüşiöç 😀".encode(), now=NOW)

    def changed(env, **kw):
        return {**env, **kw}

    other = dict(to_phone)
    other_header = json.loads(crypto.unb64(to_phone["h"]))
    bad_envelopes = [
        changed(to_phone, c=crypto.b64(crypto.unb64(to_phone["c"])[:-1] + b"x")),  # body changed
        ev.seal(rogue, phone.public, ACCOUNT, "message", b"hi", now=NOW),  # not a device of the account
        ev.seal(world["laptop"], phone.public, ACCOUNT, "message", b"hi", now=NOW),  # removed from the account
        ev.seal(pc, phone.public, ACCOUNT, "message", b"hi", now=NOW - 3600),  # too old
        ev.seal(pc, phone.public, "acc_other", "message", b"hi", now=NOW),  # another account
        ev.seal(pc, pc.public, ACCOUNT, "message", b"hi", now=NOW),  # for another device
        changed(other, h=crypto.b64(json.dumps({**other_header, "kind": "stop"}).encode())),  # not canonical
    ]
    bad_logs = [
        {"log": log[:-1] + [tampered(log[-1], time=NOW + 1)], "pinned": None},  # changed entry
        {"log": [log[0], log[2]], "pinned": None},  # one dropped from the middle
        {"log": log[:3], "pinned": {"seq": len(log), "head": state.head}},  # rolled back
        {"log": [dl.root(ACCOUNT, rogue, "pc", NOW)] + log[1:], "pinned": None},  # another root
        {"log": log + [dl.sign(state, rogue, rogue.device_id, "add", rogue.device_id, rogue.public, "phone", NOW)],
         "pinned": None},  # added by a stranger
        {"log": [], "pinned": None},
    ]
    canon = [{"b": "a\x7fé😀\x01\n\"\\/", "a": [1, None, True, False, -5], "ç": {"z": "", "ä": 0}}, "plain"]
    out = run({
        "phone_keys": crypto.b64(phone.to_bytes()), "pc_public": pc.public.to_dict(), "account": ACCOUNT,
        "now": NOW, "canonical": canon, "log": log, "bad_logs": bad_logs, "envelope": to_phone,
        "bad_envelopes": bad_envelopes,
        "signed": {"message": crypto.b64(message), "signature": crypto.b64(pc.sign("request", message))},
    })

    assert (out["phone_id"], out["pc_id"]) == (phone.device_id, pc.device_id)
    assert out["canonical"] == [json.dumps(c, sort_keys=True, separators=(",", ":"), ensure_ascii=True) for c in canon]
    assert out["verified"] is True
    assert out["wrong_context"] == "bad signature"
    assert (out["fingerprint"], out["seq"], out["head"]) == (state.fingerprint, state.seq, state.head)
    assert out["approved"] == sorted(state.approved)
    assert out["bad_logs"] == ["refused"] * len(bad_logs)
    assert out["opened"] == {"sender": pc.device_id, "kind": "reply", "payload": "merhaba, ğüşiöç 😀"}
    assert out["bad_envelopes"] == ["refused"] * (len(bad_envelopes) + 1)  # the first is a replay

    def lookup(device_id):
        found = state.approved.get(device_id)
        return ev.Sender(found[0], found[1], "approved") if found else None

    opened = ev.open_(out["reply"], pc, ACCOUNT, lookup, ev.Seen(), now=NOW)
    assert (opened.sender, opened.kind, opened.payload) == (phone.device_id, "message", b"from the phone")

    h = out["request_headers"]
    assert h["X-Alice-Device"] == phone.device_id
    signed = api.request_message("POST", "/v1/gateway/send", h["X-Alice-Time"], h["X-Alice-Nonce"], b"{}")
    crypto.verify(phone.public, "request", signed, crypto.unb64(h["X-Alice-Proof"]))

    fresh = crypto.PublicKeys.from_dict(out["fresh"]["keys"])
    assert fresh.device_id == out["fresh"]["id"]
    crypto.verify(fresh, "request", b"hi", crypto.unb64(out["fresh"]["signature"]))


def test_only_the_servers_own_no_ends_a_sign_in():
    busy = [[500, {}], [502, {}], [429, {"error": "slow down"}], [200, {}], [400, {}]]
    over = [[400, {"error": "Sign in again."}], [401, {"error": "Sign in again."}], [403, {"error": "no"}]]
    p = subprocess.run(["node", str(ROOT / "tests" / "js" / "account_refresh_check.js")], input=json.dumps(busy + over),
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout)
    assert [o["signedIn"] for o in out] == [True] * len(busy) + [False] * len(over)
    assert all(o["error"] != 401 for o in out[:len(busy)])  # not taken for a sign-out by the tunnel
    assert [o["error"] for o in out[len(busy):]] == [401] * len(over)


def test_a_phone_signs_in_and_reaches_the_pc(tmp_path, monkeypatch):
    """The whole way: a real account server over HTTP, a PC signed up with its bridge on, and the phone's own code
    signing in, being approved on the PC, and calling the PC's phone server through the gateway."""
    phone_reaches_the_pc(["node", str(ROOT / "tests" / "js" / "phone_e2e.js")], tmp_path, monkeypatch)


def phone_reaches_the_pc(command: list[str], tmp_path, monkeypatch) -> None:
    """Run a phone program (account.js in Node, or the Android app's Java) against a real server and PC: one JSON
    line in and one out per step (tests/js/phone_e2e.js says what each step does)."""
    import threading
    import time

    from alice.account import client as cl
    from alice.account import passwords as pw
    from alice.account import store as st
    from alice.app import gatewaybridge as gb

    monkeypatch.setattr(pw, "MEMORY_KIB", 64)
    monkeypatch.setattr(pw, "ITERATIONS", 1)
    monkeypatch.setattr(pw, "LANES", 1)
    monkeypatch.setattr(gb, "POLL_WAIT", 2)
    monkeypatch.setattr(gb, "alice_home", lambda: tmp_path / "home")
    offset = [0.0]

    def clock():
        return time.time() + offset[0]

    accounts = st.AccountStore(tmp_path / "accounts.sqlite3", b"s" * 32, clock=clock)
    server_keys = crypto.DeviceKeys.generate()
    httpd = api.make_server(api.AccountAPI(accounts, server_keys.public, clock=clock), port=0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    pc = cl.AccountClient(url, crypto.DeviceKeys.generate(), "pc", "PC", clock=clock, path=tmp_path / "pc.json")
    secret, _text = pc.new_totp()
    pc.sign_up("hayat", "a long enough password 1", secret, pw.totp_at(secret, int(clock() // pw.TOTP_STEP)))
    offset[0] += pw.TOTP_STEP  # the next code: a code works once

    stop = threading.Event()
    sent: list[int] = []

    def forward(method, path, headers, body, stream):
        if path == "/api/events":
            def events():
                for i in range(100):
                    if stop.is_set():
                        return
                    sent.append(i)
                    yield f"data: {i}\n\n".encode()
                    time.sleep(0.05)
            return 200, {"Content-Type": "text/event-stream"}, events()
        if path == "/api/echo":
            return 200, {"Content-Type": "text/plain"}, iter([body])
        return 200, {"Content-Type": "application/json"}, iter([json.dumps({"path": path}).encode()])

    bridge = gb.GatewayBridge(lambda: pc, forward, is_on=lambda: True).start()
    phone = subprocess.Popen(command, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        assert phone.stdin and phone.stdout
        phone.stdin.write(json.dumps({"url": url, "name": "hayat", "password": "a long enough password 1",
                                      "totp": pw.totp_at(secret, int(clock() // pw.TOTP_STEP))}) + "\n")
        phone.stdin.flush()
        asked = json.loads(phone.stdout.readline() or "{}")
        assert asked.get("state") == "pending", phone.stderr.read() if phone.poll() is not None else asked
        pc.approve(asked["device"], asked["code"], asked["fingerprint"])
        phone.stdin.write(json.dumps({"pc": pc.keys.device_id}) + "\n")
        phone.stdin.flush()
        line = phone.stdout.readline()
        assert line, phone.stderr.read()
        out = json.loads(line)
        expected_fingerprint = pc.account_fingerprint()
        time.sleep(1)  # the stop reaches the PC with its next poll
    finally:
        stop.set()
        bridge.stop()
        phone.kill()
        httpd.shutdown()
        httpd.server_close()
        accounts.close()

    assert out["state"] == "approved"
    assert out["session_has_plain_tokens"] is False
    assert out["fingerprint"] == expected_fingerprint
    assert out["computers"] == [{"id": pc.keys.device_id, "online": True}]
    assert out["state_answer"] == {"status": 200, "type": "application/json", "body": '{"path": "/api/state"}'}
    assert out["echo"] == {"status": 200, "body": "ğüş " * 1000}
    assert out["both"] == ['{"path": "/api/a"}', '{"path": "/api/b"}']
    assert "".join(out["events"]).startswith("data: 0\n\ndata: 1\n\n")  # sent in batches, in order
    assert 0 < len(sent) < 100  # the phone's cancel stopped the stream on the PC
    assert out["refused"] == 0
