"""The Android app's account code (android/.../account/*.java) and the Python side agree byte for byte (#1050 step 10).

The Java tests (AccountCryptoTest, run by the Android workflow) read android/app/src/test/resources/account_vectors.json:
keys, signatures, a sealed session, an envelope and the device log made here, plus damaged ones that must be refused.
This test checks that the file still holds for the Python code, so a change on either side shows up in CI.

Regenerate after a deliberate format change: python -m tests.test_account_java
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from alice.account import api, crypto, envelope as ev, vault
from alice.account import devicelog as dl

ROOT = Path(__file__).resolve().parent.parent
VECTORS = ROOT / "android" / "app" / "src" / "test" / "resources" / "account_vectors.json"
NOW = 1_800_000_000
ACCOUNT = "acc_" + "cd" * 12
CANON = [{"b": "a\x7fé😀\x01\n\"\\/\t\b\f\r", "a": [1, None, True, False, -5], "ç": {"z": "", "ä": 0},
          "\U0001f600": 1, "￿": 2}, "plain", [], {}]


def tampered(record: dict, **change) -> dict:
    entry = json.loads(record["e"])
    entry.update(change)
    return {"e": dl._canonical(entry), "s": record["s"]}


def make() -> dict:
    pc, phone, laptop, rogue, recovery = (crypto.DeviceKeys.generate() for _ in range(5))
    state = dl.State(ACCOUNT)
    log = []
    for step in (
        lambda s: dl.root(ACCOUNT, pc, "pc", NOW),
        lambda s: dl.make(s, pc, pc.device_id, "recovery", keys=recovery.public, now=NOW),
        lambda s: dl.make(s, pc, pc.device_id, "add", phone.device_id, phone.public, "phone", NOW),
        lambda s: dl.make(s, phone, phone.device_id, "add", laptop.device_id, laptop.public, "desktop", NOW),
        lambda s: dl.make(s, pc, pc.device_id, "revoke", laptop.device_id, now=NOW),
    ):
        record = step(state)
        state = dl.check(state, record)
        log.append(record)

    to_phone = ev.seal(pc, phone.public, ACCOUNT, "reply", "merhaba, ğüşiöç 😀".encode(), now=NOW)
    header = json.loads(crypto.unb64(to_phone["h"]))
    bad_envelopes = [
        {**to_phone, "c": crypto.b64(crypto.unb64(to_phone["c"])[:-1] + b"x")},
        ev.seal(rogue, phone.public, ACCOUNT, "message", b"hi", now=NOW),
        ev.seal(laptop, phone.public, ACCOUNT, "message", b"hi", now=NOW),
        ev.seal(pc, phone.public, ACCOUNT, "message", b"hi", now=NOW - 3600),
        ev.seal(pc, phone.public, "acc_other", "message", b"hi", now=NOW),
        ev.seal(pc, pc.public, ACCOUNT, "message", b"hi", now=NOW),
        {**to_phone, "h": crypto.b64(json.dumps({**header, "kind": "stop"}).encode())},
        {**to_phone, "v": 2},
        {**to_phone, "s": 5},
    ]
    bad_logs = [
        {"log": log[:-1] + [tampered(log[-1], time=NOW + 1)], "pinned": None},
        {"log": [log[0], log[2]], "pinned": None},
        {"log": log[:3], "pinned": {"seq": len(log), "head": state.head}},
        {"log": log, "pinned": {"seq": 2, "head": "00" * 32}},
        {"log": [dl.root(ACCOUNT, rogue, "pc", NOW)] + log[1:], "pinned": None},
        {"log": log + [dl.sign(state, rogue, rogue.device_id, "add", rogue.device_id, rogue.public, "phone", NOW)],
         "pinned": None},
        {"log": [], "pinned": None},
    ]
    recovery_key = crypto.new_key()
    cloud = vault.VaultKey("cloud", 3, crypto.new_key())
    wrapped = vault.wrap_for(cloud, ACCOUNT, phone.public, "phone")
    keys = {
        "recovery": crypto.b64(recovery_key), "recovery_code": crypto.recovery_code(recovery_key),
        "recovery_signer": crypto.recovery_signer(recovery_key).device_id,
        "verifier": crypto.b64(vault.recovery_verifier(recovery_key)),
        "vault": cloud.vault, "generation": cloud.generation, "key": crypto.b64(cloud.key), "pin": _pin(cloud),
        "wrapped": crypto.b64(wrapped),
        "wrap_message": crypto.b64(vault.wrap_message(ACCOUNT, cloud.vault, cloud.generation, phone.device_id, wrapped)),
        "recovery_wrapped": crypto.b64(vault.recovery_wrap(cloud, ACCOUNT, recovery_key)),
        "note_key": crypto.b64(cloud.key),
        "note": crypto.b64(crypto.encrypt(cloud.key, b'{"code":"x"}', "device-join", aad=phone.device_id.encode())),
    }
    message = b"POST\n/v1/x\n1800000000\nnonce\n2\n{}"
    session_aad = b"https://alice.example\x00" + phone.device_id.encode()
    return {
        "now": NOW,
        "account": ACCOUNT,
        "keys": {"phone": crypto.b64(phone.to_bytes()), "pc": crypto.b64(pc.to_bytes())},
        "ids": {"phone": phone.device_id, "pc": pc.device_id},
        "public": {"phone": phone.public.to_dict(), "pc": pc.public.to_dict()},
        "fingerprints": {"phone": _fingerprint(phone.public), "pc": _fingerprint(pc.public)},
        "canonical": [{"value": c, "text": json.dumps(c, sort_keys=True, separators=(",", ":"), ensure_ascii=True)}
                      for c in CANON],
        "signed": {"context": "request", "message": crypto.b64(message),
                   "signature": crypto.b64(pc.sign("request", message))},
        "request": {"method": "post", "path": "/v1/gateway/send", "stamp": "1800000000", "nonce": "abc",
                    "body": crypto.b64(b'{"a":1}'),
                    "message": crypto.b64(api.request_message("POST", "/v1/gateway/send", "1800000000", "abc",
                                                              b'{"a":1}'))},
        "sealed": {"context": "account-session", "aad": crypto.b64(session_aad), "plaintext": "{\"access\":\"x\"}",
                   "box": crypto.b64(crypto.seal(phone.public, b'{"access":"x"}', "account-session", session_aad))},
        "envelope": to_phone,
        "opened": {"sender": pc.device_id, "kind": "reply", "payload": "merhaba, ğüşiöç 😀"},
        "bad_envelopes": bad_envelopes,
        "log": log,
        "log_state": {"seq": state.seq, "head": state.head, "fingerprint": state.fingerprint,
                      "approved": sorted(state.approved)},
        "bad_logs": bad_logs,
        "urls": [[u, _checked(u)] for u in URLS],
        "vault": keys,
    }


def _pin(key: vault.VaultKey) -> str:
    from alice.account import client
    return client._key_digest(key)


URLS = ["https://alice.example/", "HTTPS://alice.example/x/", "https://a.example:8443/x//", "http://localhost:8080",
        "http://127.0.0.1/", "http://a.example", "https://a.example/?x=1", "https://a.example/#x", "ftp://a.example",
        "https://u:p@a.example", "https://", ""]


def _checked(url: str) -> str | None:
    try:
        return _check_url(url)
    except Exception:  # noqa: BLE001 - any refusal
        return None


def _fingerprint(pub: crypto.PublicKeys) -> str:
    from alice.account import client
    return client.fingerprint(pub)


def test_the_java_vectors_still_hold_for_python():
    if not VECTORS.exists():
        pytest.fail(f"{VECTORS} is missing: run python -m tests.test_account_java")
    v = json.loads(VECTORS.read_text(encoding="utf-8"))
    phone = crypto.DeviceKeys.from_bytes(crypto.unb64(v["keys"]["phone"]))
    pc = crypto.DeviceKeys.from_bytes(crypto.unb64(v["keys"]["pc"]))
    assert (phone.device_id, pc.device_id) == (v["ids"]["phone"], v["ids"]["pc"])
    assert (phone.public.to_dict(), pc.public.to_dict()) == (v["public"]["phone"], v["public"]["pc"])
    assert v["fingerprints"] == {"phone": _fingerprint(phone.public), "pc": _fingerprint(pc.public)}
    for c in v["canonical"]:
        assert json.dumps(c["value"], sort_keys=True, separators=(",", ":"), ensure_ascii=True) == c["text"]
    s = v["signed"]
    signature = crypto.b64(pc.sign(s["context"], crypto.unb64(s["message"])))
    assert signature == s["signature"]  # Ed25519: deterministic
    r = v["request"]
    assert api.request_message(r["method"], r["path"], r["stamp"], r["nonce"], crypto.unb64(r["body"])) \
        == crypto.unb64(r["message"])
    box = v["sealed"]
    opened = phone.open(crypto.unb64(box["box"]), box["context"], crypto.unb64(box["aad"]))
    assert opened.decode() == box["plaintext"]

    state = dl.replay(v["account"], v["log"])
    assert {"seq": state.seq, "head": state.head, "fingerprint": state.fingerprint,
            "approved": sorted(state.approved)} == v["log_state"]
    for bad in v["bad_logs"]:
        pinned = (bad["pinned"]["seq"], bad["pinned"]["head"]) if bad["pinned"] else None
        with pytest.raises(dl.LogError):
            dl.replay(v["account"], bad["log"], pinned)

    def lookup(device_id):
        found = state.approved.get(device_id)
        return ev.Sender(found[0], found[1], "approved") if found else None

    seen = ev.Seen()
    opened = ev.open_(v["envelope"], phone, v["account"], lookup, seen, now=v["now"])
    assert {"sender": opened.sender, "kind": opened.kind, "payload": opened.payload.decode()} == v["opened"]
    for bad in v["bad_envelopes"]:
        with pytest.raises((ev.EnvelopeError, crypto.CryptoError)):
            ev.open_(bad, phone, v["account"], lookup, ev.Seen(), now=v["now"])

    k = v["vault"]
    recovery = crypto.unb64(k["recovery"])
    assert crypto.recovery_code(recovery) == k["recovery_code"] and crypto.parse_recovery_code(k["recovery_code"]) == recovery
    assert crypto.recovery_signer(recovery).device_id == k["recovery_signer"]
    assert crypto.b64(vault.recovery_verifier(recovery)) == k["verifier"]
    opened_key = vault.unwrap(phone, v["account"], k["vault"], k["generation"], crypto.unb64(k["wrapped"]))
    assert crypto.b64(opened_key.key) == k["key"] and _pin(opened_key) == k["pin"]
    assert vault.recovery_unwrap(recovery, v["account"], k["vault"], k["generation"],
                                 crypto.unb64(k["recovery_wrapped"])) == opened_key
    assert crypto.b64(vault.wrap_message(v["account"], k["vault"], k["generation"], phone.device_id,
                                         crypto.unb64(k["wrapped"]))) == k["wrap_message"]
    assert crypto.decrypt(crypto.unb64(k["note_key"]), crypto.unb64(k["note"]), "device-join",
                          aad=phone.device_id.encode()) == b'{"code":"x"}'

    assert v["urls"] == [[u, _checked(u)] for u in URLS]


@pytest.mark.skipif(not os.environ.get("ALICE_ANDROID_TEST_CLASSPATH"),
                    reason="needs the Android account code compiled: ALICE_ANDROID_TEST_CLASSPATH (see the docstring)")
def test_the_android_code_signs_in_and_reaches_the_pc(tmp_path, monkeypatch):
    """The Android app's own client and tunnel (PhoneE2e.java), the same steps as the Node phone: sign in, be approved
    on the PC, then GET, POST, two at once and an event stream through the gateway. Locally:

        ALICE_ANDROID_TEST_CLASSPATH=<compiled main and test classes>:<tink, gson, org.json jars> pytest ...
    """
    from tests.test_account_js import phone_reaches_the_pc

    phone_reaches_the_pc(["java", "-cp", os.environ["ALICE_ANDROID_TEST_CLASSPATH"],
                          "com.hayatexe.alice.account.PhoneE2e"], tmp_path, monkeypatch)


def _check_url(url: str) -> str:
    from alice.account import client
    return client.check_url(url)


if __name__ == "__main__":
    VECTORS.parent.mkdir(parents=True, exist_ok=True)
    VECTORS.write_text(json.dumps(make(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {VECTORS}")
