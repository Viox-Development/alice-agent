"""Signed, end-to-end encrypted messages between one account's devices (#1054 step 5, #1050 step 6).

A phone or desktop talks to a PC chat through the server's gateway, and the PC answers the same way. The server only
routes these envelopes: it can't read them (each is sealed to the recipient device's key) and it can't make or change
one (each is signed by the sender device's key, over the header and the ciphertext). The recipient checks, before it
acts on anything:

* the signature, against the sender's keys from the account's device registry, and that the sender is an approved
  device of this account and not the server;
* that the envelope is for this device and this account;
* the time (a few minutes either way) and that its id hasn't been seen before, so a recorded envelope can't be
  played again.

Wire form: {"v": 1, "h": header, "c": sealed body, "s": signature}, each base64. The header is canonical JSON that
the sealed body is bound to as associated data, so a header can't be moved onto another body.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from alice.account import crypto

VERSION = 1
CONTEXT = "device-message"
KINDS = ("message", "stop", "answer", "event", "reply")  # what a device may send another
WINDOW = 300  # seconds an envelope stays valid either way, for clocks that disagree
MAX_BODY = 4 * 1024 * 1024
SERVER_KIND = "server"


class EnvelopeError(Exception):
    """The envelope isn't valid for this device: don't act on it."""


@dataclass(frozen=True)
class Sender:
    """A device as the account's registry lists it."""

    keys: crypto.PublicKeys
    kind: str
    state: str


Lookup = Callable[[str], "Sender | None"]


def _header_bytes(header: dict[str, Any]) -> bytes:
    return json.dumps(header, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _signed(header: bytes, sealed: bytes) -> bytes:
    return len(header).to_bytes(4, "big") + header + sealed


def seal(sender: crypto.DeviceKeys, recipient: crypto.PublicKeys, account: str, kind: str, payload: bytes,
         *, now: float | None = None) -> dict[str, Any]:
    """An envelope from this device to another of the same account."""
    if kind not in KINDS:
        raise EnvelopeError(f"unknown kind {kind!r}")
    if len(payload) > MAX_BODY:
        raise EnvelopeError("too large")
    header = _header_bytes({"v": VERSION, "id": crypto.b64(os.urandom(16)), "account": account,
                            "from": sender.device_id, "to": recipient.device_id, "kind": kind,
                            "time": int(time.time() if now is None else now)})
    sealed = crypto.seal(recipient, payload, CONTEXT, aad=header)
    signature = sender.sign(CONTEXT, _signed(header, sealed))
    return {"v": VERSION, "h": crypto.b64(header), "c": crypto.b64(sealed), "s": crypto.b64(signature)}


def route(envelope: Any) -> tuple[str, str, str]:
    """(account, sender device id, recipient device id), read without opening anything: what the gateway needs to
    deliver it. The gateway checks the account and sender against the device that sent it; the recipient checks
    everything else."""
    header = _parse(envelope)[0]
    return header["account"], header["from"], header["to"]


def _parse(envelope: Any) -> tuple[dict[str, Any], bytes, bytes, bytes]:
    if not isinstance(envelope, dict) or envelope.get("v") != VERSION:
        raise EnvelopeError("not an envelope of this version")
    try:
        raw = crypto.unb64(envelope["h"])
        sealed = crypto.unb64(envelope["c"])
        signature = crypto.unb64(envelope["s"])
        header = json.loads(raw.decode("ascii"))
    except (KeyError, TypeError, ValueError, UnicodeDecodeError):
        raise EnvelopeError("damaged envelope") from None
    if len(sealed) > MAX_BODY + 1024:
        raise EnvelopeError("too large")
    fields = {"v": int, "id": str, "account": str, "from": str, "to": str, "kind": str, "time": int}
    if not isinstance(header, dict) or set(header) != set(fields) \
            or any(type(header[k]) is not t for k, t in fields.items()) or header["v"] != VERSION:
        raise EnvelopeError("damaged envelope")
    if raw != _header_bytes(header):  # only the canonical form is signed, so there is one byte form per header
        raise EnvelopeError("damaged envelope")
    return header, raw, sealed, signature


class Seen:
    """Ids of envelopes already opened, kept as long as they could still pass the time check."""

    def __init__(self, window: float = WINDOW):
        self._window = window
        self._ids: dict[str, float] = {}
        self._lock = threading.Lock()

    def add(self, envelope_id: str, sent: float, now: float) -> bool:
        """False if this id was seen before (a replay)."""
        with self._lock:
            for k in [k for k, t in self._ids.items() if t < now - 2 * self._window]:
                del self._ids[k]
            if envelope_id in self._ids:
                return False
            self._ids[envelope_id] = max(sent, now)
            return True


@dataclass(frozen=True)
class Opened:
    sender: str
    kind: str
    payload: bytes
    sent: int


def open_(envelope: Any, me: crypto.DeviceKeys, account: str, lookup: Lookup, seen: Seen,
          *, now: float | None = None) -> Opened:
    """Check an envelope meant for this device and open it. Raises EnvelopeError for anything not to act on."""
    header, raw, sealed, signature = _parse(envelope)
    if header["account"] != account or header["to"] != me.device_id:
        raise EnvelopeError("not for this device")
    if header["kind"] not in KINDS:
        raise EnvelopeError("unknown kind")
    sender = lookup(header["from"])
    if sender is None or sender.state != "approved" or sender.kind == SERVER_KIND \
            or sender.keys.device_id != header["from"]:
        raise EnvelopeError("not from an approved device of this account")
    try:
        crypto.verify(sender.keys, CONTEXT, _signed(raw, sealed), signature)
    except crypto.CryptoError:
        raise EnvelopeError("bad signature") from None
    t = time.time() if now is None else now
    if abs(t - header["time"]) > WINDOW:
        raise EnvelopeError("too old or from the future (check the clock)")
    try:
        payload = me.open(sealed, CONTEXT, aad=raw)
    except crypto.CryptoError:
        raise EnvelopeError("can't open") from None
    # Last, so a forged or broken envelope can't use up an id: only one that passed every check is remembered.
    if not seen.add(header["id"], header["time"], t):
        raise EnvelopeError("already received")
    return Opened(header["from"], header["kind"], payload, header["time"])
