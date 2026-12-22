"""The account's signed device log (#1108): who may speak for the account, checked on every device.

The server keeps the account's device list, but a device can't take the server's word for it: a server that was
broken into could list a device of its own and receive what the user's devices send each other (gateway.py), or the
vault keys of the next rotation. So every change to the set of approved devices is an entry in a hash-chained log,
signed by whoever made the change, and every device replays the whole log itself:

* "root", the account's first device, signed by itself;
* "add", a device approved by an approved device, or by the recovery key when the user recovered with the code;
* "revoke", a device removed by an approved device;
* "recovery", a new recovery key, set by an approved device. Its keys sign the "add" of a recovered device.

Each entry names the hash of the one before it, so the server can't change, reorder or drop an entry in the middle.
A device pins the head it last checked and refuses a log that doesn't extend it, so the server can't roll it back
either. What the server can still do is keep new entries from a device (for example hide a revocation for a while);
the server's own state is checked separately, and the account fingerprint, the hash of the root entry, lets the user
check on two devices that they see the same account.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass, field
from typing import Any

from alice.account import crypto

VERSION = 1
CONTEXT = "device-log"
ACTIONS = ("root", "add", "revoke", "recovery")
KINDS = ("phone", "desktop", "pc", "server")
RECOVERY = "recovery"  # "by" of an entry signed by the recovery key
MAX_ENTRY = 4096
_FIELDS = {"v", "account", "seq", "prev", "action", "device", "keys", "kind", "by", "time"}


class LogError(Exception):
    pass


@dataclass
class State:
    """The account as the log says it is after its last entry."""

    account: str
    approved: dict[str, tuple[crypto.PublicKeys, str]] = field(default_factory=dict)  # id: (keys, kind)
    revoked: set[str] = field(default_factory=set)
    recovery: crypto.PublicKeys | None = None
    seq: int = 0  # number of entries
    head: str = ""  # hash of the last entry
    root: str = ""  # hash of the first entry

    @property
    def fingerprint(self) -> str:
        """The account fingerprint: the root entry's hash, grouped for reading aloud. The same on every device of
        the account."""
        text = self.root[:20].upper()
        return " ".join(text[i:i + 4] for i in range(0, len(text), 4))


def _canonical(entry: dict[str, Any]) -> str:
    return json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _hash(record: dict[str, str]) -> str:
    return hashlib.sha256(b"ALICE-device-log-v1\0" + record["e"].encode() + b"\0" + record["s"].encode()).hexdigest()


def sign(state: State, signer: crypto.DeviceKeys, by: str, action: str, device: str = "",
         keys: crypto.PublicKeys | None = None, kind: str = "", now: float = 0.0) -> dict[str, str]:
    """The next entry after state, signed by signer (whose id, or RECOVERY, is by), without checking it."""
    entry = {"v": VERSION, "account": state.account, "seq": state.seq, "prev": state.head, "action": action,
             "device": device, "keys": keys.to_dict() if keys else None, "kind": kind, "by": by,
             "time": int(now)}
    text = _canonical(entry)
    return {"e": text, "s": crypto.b64(signer.sign(CONTEXT, text.encode()))}


def make(state: State, signer: crypto.DeviceKeys, by: str, action: str, device: str = "",
         keys: crypto.PublicKeys | None = None, kind: str = "", now: float = 0.0) -> dict[str, str]:
    """sign(), then check() as the server and every other device will; LogError if it wouldn't pass."""
    record = sign(state, signer, by, action, device, keys, kind, now)
    check(state, record)
    return record


def root(account: str, keys: crypto.DeviceKeys, kind: str, now: float = 0.0) -> dict[str, str]:
    return make(State(account), keys, keys.device_id, "root", keys.device_id, keys.public, kind, now)


def _parse(state: State, record: Any) -> dict[str, Any]:
    if not isinstance(record, dict) or set(record) != {"e", "s"} or not all(isinstance(v, str) for v in
                                                                             record.values()):
        raise LogError("Bad device log entry.")
    if len(record["e"]) > MAX_ENTRY:
        raise LogError("Device log entry too long.")
    try:
        entry = json.loads(record["e"])
    except ValueError:
        raise LogError("Bad device log entry.") from None
    if not isinstance(entry, dict) or set(entry) != _FIELDS or _canonical(entry) != record["e"]:
        raise LogError("Bad device log entry.")
    if type(entry["v"]) is not int or type(entry["seq"]) is not int:  # true and 1.0 equal 1 here, but not elsewhere
        raise LogError("Bad device log entry.")
    if entry["v"] != VERSION or entry["account"] != state.account or entry["seq"] != state.seq \
            or entry["prev"] != state.head or entry["action"] not in ACTIONS:
        raise LogError("The device log entry doesn't follow the log.")
    if not all(isinstance(entry[k], str) for k in ("device", "kind", "by")) or type(entry["time"]) is not int:
        raise LogError("Bad device log entry.")
    return entry


def _keys(entry: dict[str, Any]) -> crypto.PublicKeys:
    try:
        keys = crypto.PublicKeys.from_dict(entry["keys"])
    except (KeyError, TypeError, ValueError):
        raise LogError("Bad keys in the device log.") from None
    if set(entry["keys"]) != {"sign", "box"}:
        raise LogError("Bad keys in the device log.")
    return keys


def check(state: State, record: Any) -> State:
    """The state after record, or LogError when record isn't a valid next entry. state is not changed."""
    entry = _parse(state, record)
    action, device, by = entry["action"], entry["device"], entry["by"]
    if (action == "root") != (state.seq == 0):
        raise LogError("Only the first entry is the root.")
    keys = _keys(entry) if action != "revoke" else None
    if action == "revoke" and (entry["keys"] is not None or entry["kind"]):
        raise LogError("Bad device log entry.")
    if action in ("root", "add"):
        assert keys is not None
        if device != keys.device_id or entry["kind"] not in KINDS:
            raise LogError("Bad device in the device log.")
        if device in state.approved or device in state.revoked:
            raise LogError("That device is already in the log.")
    if action == "recovery" and (device != "" or entry["kind"]):
        raise LogError("Bad device log entry.")
    if action == "revoke" and device not in state.approved:
        raise LogError("Only an approved device can be removed.")

    if action == "root":
        if by != device:
            raise LogError("The root signs itself.")
        signer = keys
    elif by == RECOVERY:
        if action != "add" or state.recovery is None:
            raise LogError("The recovery key can only add a device.")
        signer = state.recovery
    elif by in state.approved:
        signer = state.approved[by][0]
    else:
        raise LogError("The device log entry isn't signed by an approved device.")
    assert signer is not None
    try:
        crypto.verify(signer, CONTEXT, record["e"].encode(), crypto.unb64(record["s"]))
    except (crypto.CryptoError, ValueError):
        raise LogError("A device log signature is wrong.") from None

    new = State(state.account, dict(state.approved), set(state.revoked), state.recovery, state.seq + 1,
                _hash(record), state.root)
    if action in ("root", "add"):
        assert keys is not None
        new.approved[device] = (keys, entry["kind"])
    elif action == "revoke":
        del new.approved[device]
        new.revoked.add(device)
    else:
        new.recovery = keys
    if action == "root":
        new.root = new.head
    return new


def replay(account: str, records: list[Any], pinned: tuple[int, str] | None = None) -> State:
    """Check a whole log. pinned is (seq, head) from an earlier check on this device: the log must still contain that
    entry with that hash, so the server can't roll this device back to an older log or a different one."""
    if not isinstance(records, list) or not records:
        raise LogError("The account has no device log.")
    state = State(account)
    for record in records:
        state = check(state, record)
        if pinned and state.seq == pinned[0] and not secrets.compare_digest(state.head, pinned[1]):
            raise LogError("The device log changed since this device last read it. Don't trust this server.")
    if pinned and state.seq < pinned[0]:
        raise LogError("The device log is shorter than this device last saw. Don't trust this server.")
    return state
