"""The ALICE account's cryptography (#1054): signatures, sealed boxes, symmetric data, key wrapping, recovery codes."""

from __future__ import annotations

import pytest

from alice.account import crypto
from alice.account.crypto import CryptoError, DeviceKeys


@pytest.fixture
def alice():
    return DeviceKeys.generate()


@pytest.fixture
def bob():
    return DeviceKeys.generate()


def flip(data: bytes, i: int) -> bytes:
    return data[:i] + bytes([data[i] ^ 1]) + data[i + 1:]


def test_device_keys_survive_a_round_trip(alice):
    again = DeviceKeys.from_bytes(alice.to_bytes())
    assert again.public == alice.public and again.device_id == alice.device_id
    assert alice.device_id.startswith("dev_") and len(alice.device_id) == 36


def test_two_devices_never_share_an_id(alice, bob):
    assert alice.device_id != bob.device_id


@pytest.mark.parametrize("bad", [b"", bytes(64), bytes([2]) + bytes(64), bytes([1]) + bytes(63)])
def test_broken_key_bytes_are_refused(bad):
    with pytest.raises(ValueError):
        DeviceKeys.from_bytes(bad)


def test_a_signature_verifies_only_for_its_message_key_and_context(alice, bob):
    sig = alice.sign("approve-device", b"dev_x")
    crypto.verify(alice.public, "approve-device", b"dev_x", sig)
    with pytest.raises(CryptoError):
        crypto.verify(alice.public, "approve-device", b"dev_y", sig)
    with pytest.raises(CryptoError):
        crypto.verify(alice.public, "chat-message", b"dev_x", sig)  # same bytes, another purpose
    with pytest.raises(CryptoError):
        crypto.verify(bob.public, "approve-device", b"dev_x", sig)
    with pytest.raises(CryptoError):
        crypto.verify(alice.public, "approve-device", b"dev_x", flip(sig, 5))


def test_a_sealed_box_opens_only_for_its_recipient_and_context(alice, bob):
    box = crypto.seal(bob.public, b"secret", "chat", aad=b"session-1")
    assert b"secret" not in box
    got = bob.open(box, "chat", aad=b"session-1")
    assert got == b"secret"
    for attempt in (lambda: alice.open(box, "chat", aad=b"session-1"),
                    lambda: bob.open(box, "other", aad=b"session-1"),
                    lambda: bob.open(box, "chat", aad=b"session-2"),
                    lambda: bob.open(box[:-1], "chat", aad=b"session-1"),
                    lambda: bob.open(b"", "chat")):
        with pytest.raises(CryptoError):
            attempt()


def test_every_byte_of_a_sealed_box_is_protected(bob):
    box = crypto.seal(bob.public, b"secret", "chat")
    for i in range(len(box)):
        with pytest.raises(CryptoError):
            bob.open(flip(box, i), "chat")


def test_sealing_twice_gives_different_boxes(bob):
    assert crypto.seal(bob.public, b"x", "chat") != crypto.seal(bob.public, b"x", "chat")


def test_a_low_order_recipient_key_is_refused():
    bad = crypto.PublicKeys(bytes(32), bytes(32))
    with pytest.raises(CryptoError):
        crypto.seal(bad, b"x", "chat")


def test_symmetric_data_is_bound_to_key_context_and_item():
    key = crypto.new_key()
    blob = crypto.encrypt(key, b"token", "vault-item", aad=b"openai")
    assert crypto.decrypt(key, blob, "vault-item", aad=b"openai") == b"token"
    for k, ctx, aad, data in ((crypto.new_key(), "vault-item", b"openai", blob),
                              (key, "device-keys", b"openai", blob),
                              (key, "vault-item", b"github", blob),
                              (key, "vault-item", b"openai", flip(blob, len(blob) - 1)),
                              (key, "vault-item", b"openai", b"\x01short")):
        with pytest.raises(CryptoError):
            crypto.decrypt(k, data, ctx, aad=aad)


@pytest.mark.parametrize("bad", [b"", bytes(31), bytes(33), "x" * 32])
def test_keys_have_one_size(bad):
    with pytest.raises(ValueError):
        crypto.encrypt(bad, b"x", "vault-item")


@pytest.mark.parametrize("ctx", ["", "a\x00b", "ç", "x" * 65])
def test_contexts_are_short_ascii_names(ctx, bob):
    with pytest.raises(ValueError):
        crypto.seal(bob.public, b"x", ctx)


def test_a_wrapped_key_opens_only_with_its_device_and_label(alice, bob):
    key = crypto.new_key()
    wrapped = crypto.wrap_key(bob.public, key, "account")
    assert crypto.unwrap_key(bob, wrapped, "account") == key
    with pytest.raises(CryptoError):
        crypto.unwrap_key(bob, wrapped, "cloud-vault")
    with pytest.raises(CryptoError):
        crypto.unwrap_key(alice, wrapped, "account")
    with pytest.raises(CryptoError):  # a sealed chat message is no wrapped key
        crypto.unwrap_key(bob, crypto.seal(bob.public, key, "chat"), "account")


def test_a_recovery_code_round_trips_and_catches_typos():
    key = bytes(range(32))  # fixed, so the typo below is always the same one
    code = crypto.recovery_code(key)
    groups = code.split("-")
    assert len(groups) == 14 and all(1 <= len(g) <= 4 for g in groups)
    assert crypto.parse_recovery_code(code) == key
    assert crypto.parse_recovery_code(code.lower().replace("-", " ")) == key
    assert crypto.parse_recovery_code(code.replace("O", "0").replace("I", "1")) == key
    swapped = code[:5] + ("A" if code[5] != "A" else "B") + code[6:]
    with pytest.raises(ValueError):
        crypto.parse_recovery_code(swapped)
    with pytest.raises(ValueError):
        crypto.parse_recovery_code(code[:-2])


def test_the_recovery_wrap_key_is_derived_not_the_code_itself():
    key = crypto.new_key()
    wrap = crypto.recovery_wrap_key(key)
    assert len(wrap) == 32 and wrap != key and crypto.recovery_wrap_key(key) == wrap


def test_public_keys_round_trip_as_text(alice):
    assert crypto.PublicKeys.from_dict(alice.public.to_dict()) == alice.public
    with pytest.raises(ValueError):
        crypto.PublicKeys.from_dict({"sign": "abc", "box": "abc"})
