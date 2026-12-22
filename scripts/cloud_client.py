#!/usr/bin/env python3
"""A small test device for the ALICE account server's cloud chats (#1050): sign up or in, then list, open and write to
cloud chats and read their event stream, exactly as the phone does (signed requests to /v1/app/api/v1/<op>).

  python scripts/cloud_client.py --server https://alice.example.com --home ~/.alice-test/dev1 signup smoke-ab12cd --invite CODE
                                                      (CODE: `alice server invite` on that server)
  python scripts/cloud_client.py --server URL --home DIR signin               (a device that signed up before)
  python scripts/cloud_client.py --server URL --home DIR chat "merhaba"       (new chat, send, stream until the answer)
  python scripts/cloud_client.py --server URL --home DIR new | sessions | state [SID] | history [SID] | hello
  python scripts/cloud_client.py --server URL --home DIR send SID "text" [--wait] [--id UUID]
  python scripts/cloud_client.py --server URL --home DIR events [SID] [--until-turn-done] [--seconds N]
  python scripts/cloud_client.py --server URL --home DIR stop [SID]
  python scripts/cloud_client.py --server URL --home DIR raw GET state?sid=X   (any /v1/app/api/v1/ path; POST takes JSON)

--home holds this device's own keys (device.key), the sealed session (account/session.json) and, for a TEST account,
the name, password and authenticator secret (test-account.json, mode 0600) so signin can run unattended. Never use it
for a real account. Output is one JSON document per line; the exit code is 0 on success, 1 on an error, 2 on usage.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import secrets
import ssl
import sys
import time
import urllib.parse
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from alice.account import api, client, crypto, passwords  # noqa: E402

BASE = "/v1/app/api/v1/"


def die(message: str, code: int = 1) -> "None":
    print(json.dumps({"ok": False, "error": message}), flush=True)
    raise SystemExit(code)


def out(value) -> None:
    print(json.dumps(value, ensure_ascii=False), flush=True)


class Device:
    def __init__(self, server: str, home: Path):
        self.server, self.home = client.check_url(server), home
        home.mkdir(parents=True, exist_ok=True)
        key = home / "device.key"
        if key.exists():
            self.keys = crypto.DeviceKeys.from_bytes(key.read_bytes())
        else:
            self.keys = crypto.DeviceKeys.generate()
            fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(self.keys.to_bytes())
        self.account = client.AccountClient(self.server, self.keys, "phone", "cloud_client.py",
                                            path=home / "account" / "session.json")
        parts = urllib.parse.urlsplit(self.server)
        self.https, self.host, self.port = parts.scheme == "https", parts.hostname, parts.port
        self.prefix = parts.path

    # ------------------------------------------------------------------------------------------------ account
    @property
    def test_file(self) -> Path:
        return self.home / "test-account.json"

    def signup(self, name: str, password: str, invite: str = "") -> dict:
        secret = passwords.new_totp_secret()
        code = passwords.totp_at(secret, int(time.time() // passwords.TOTP_STEP))
        recovery = self.account.sign_up(name, password, secret, code, invite)
        info = {"name": name, "password": password, "totp_secret": crypto.b64(secret), "recovery_code": recovery}
        fd = os.open(self.test_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(info, f)
        return {"ok": True, "account": self.account.account, "device": self.keys.device_id, "name": name}

    def signin(self, name: str = "", password: str = "", totp_secret: str = "", code: str = "") -> dict:
        saved = json.loads(self.test_file.read_text(encoding="utf-8")) if self.test_file.exists() else {}
        name, password = name or saved.get("name", ""), password or saved.get("password", "")
        secret = crypto.unb64(totp_secret or saved.get("totp_secret", "")) if (totp_secret or saved) else b""
        if not name or not password or not (secret or code):
            die("signin needs --name, --password and --totp-secret (or --code), or a --home made by signup")
        # An authenticator code works once: if this account's last one is this step's, the next step's is accepted too.
        end = time.time() + 70
        while True:
            step = int(time.time() // passwords.TOTP_STEP)
            for s in ([step, step + 1] if secret else [0]):
                try:
                    state = self.account.sign_in(name, password, code or passwords.totp_at(secret, s))
                    return {"ok": True, "account": self.account.account, "device": self.keys.device_id, "state": state}
                except client.AccountClientError as e:
                    last = e
            if code or time.time() > end or "code is wrong" not in str(last):
                die(str(last))
            time.sleep(3)

    # ------------------------------------------------------------------------------------------------ the app API
    def connection(self, timeout: float):
        if self.https:
            return http.client.HTTPSConnection(self.host, self.port, timeout=timeout,
                                               context=ssl.create_default_context())
        return http.client.HTTPConnection(self.host, self.port, timeout=timeout)

    def open(self, method: str, rest: str, body: bytes = b"", timeout: float = 60, *, retry: bool = True):
        """Send one signed request; returns (connection, response). A 401 refreshes the tokens once."""
        path = self.prefix + (rest if rest.startswith("/") else BASE + rest)
        access = self.account._tokens.get("access", "")
        if not access:
            die("this device isn't signed in; run signin or signup first")
        headers = {**api.sign_request(self.keys, method, path, body), "Authorization": "Bearer " + access,
                   "Content-Type": "application/json"}
        conn = self.connection(timeout)
        conn.request(method, path, body or None, headers)
        response = conn.getresponse()
        if response.status == 401 and retry and self.account._refresh(access):
            response.read()
            conn.close()
            return self.open(method, rest, body, timeout, retry=False)
        return conn, response

    def call(self, method: str, rest: str, data=None):
        body = b"" if data is None else json.dumps(data).encode()
        conn, response = self.open(method, rest, body)
        try:
            raw = response.read()
        finally:
            conn.close()
        try:
            return response.status, json.loads(raw)
        except ValueError:
            return response.status, {"raw": raw.decode(errors="replace")}

    def events(self, sid: str = "", seconds: float = 120.0, until_done: str = ""):
        """Yield the stream's events; ends after `seconds`, or at the turn_done of message `until_done` ("any" = the
        first one)."""
        rest = "events" + (f"?sid={urllib.parse.quote(sid)}" if sid else "")
        conn, response = self.open("GET", rest, timeout=15)
        if response.status != 200:
            raw = response.read()
            conn.close()
            die(f"events: HTTP {response.status} {raw.decode(errors='replace')[:300]}")
        end = time.monotonic() + seconds
        try:
            while time.monotonic() < end:
                try:
                    line = response.readline()
                except TimeoutError:
                    continue
                if not line:
                    return
                if line.startswith(b"data: "):
                    event = json.loads(line[6:])
                    yield event
                    if until_done and event.get("type") == "turn_done" and until_done in ("any", event.get("client_message_id")):
                        return
        finally:
            conn.close()

    def send(self, sid: str, text: str, mid: str = "") -> tuple[int, dict]:
        return self.call("POST", "send", {"sid": sid, "text": text, "client_message_id": mid or str(uuid.uuid4())})


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="a test device for ALICE cloud chats", formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--server", default=os.environ.get("ALICE_SERVER_URL", ""), help="https://host (or http://127.0.0.1:PORT)")
    p.add_argument("--home", default=os.environ.get("CLOUD_CLIENT_HOME", ""), help="this device's own folder (keys, session)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("signup", help="make a TEST account with this device")
    s.add_argument("--invite", required=True, help="from `alice server invite` on the server")
    s.add_argument("name")
    s.add_argument("--password", default="")
    s = sub.add_parser("signin")
    s.add_argument("--name", default="")
    s.add_argument("--password", default="")
    s.add_argument("--totp-secret", default="", help="base64 secret (test-account.json has it after signup)")
    s.add_argument("--code", default="", help="the 6-digit authenticator code")
    sub.add_parser("hello")
    sub.add_parser("new")
    sub.add_parser("sessions")
    for name in ("state", "history", "stop"):
        s = sub.add_parser(name)
        s.add_argument("sid", nargs="?", default="")
    s = sub.add_parser("send")
    s.add_argument("sid")
    s.add_argument("text")
    s.add_argument("--id", default="", help="client_message_id (a UUID); the same one again is a retry")
    s.add_argument("--wait", action="store_true", help="stream the events until the turn is done")
    s.add_argument("--timeout", type=float, default=120)
    s = sub.add_parser("chat", help="new chat, send TEXT, print the events until the answer is done")
    s.add_argument("text")
    s.add_argument("--timeout", type=float, default=120)
    s = sub.add_parser("events")
    s.add_argument("sid", nargs="?", default="")
    s.add_argument("--until-turn-done", action="store_true")
    s.add_argument("--seconds", type=float, default=60)
    s = sub.add_parser("raw")
    s.add_argument("method", choices=["GET", "POST"])
    s.add_argument("path")
    s.add_argument("body", nargs="?", default="")
    a = p.parse_args(argv)
    if not a.server or not a.home:
        p.error("--server and --home are required (or ALICE_SERVER_URL and CLOUD_CLIENT_HOME)")
    dev = Device(a.server, Path(a.home).expanduser())
    if a.cmd == "signup":
        out(dev.signup(a.name, a.password or secrets.token_urlsafe(18), a.invite))
        return 0
    if a.cmd == "signin":
        out(dev.signin(a.name, a.password, a.totp_secret, a.code))
        return 0
    if a.cmd == "events":
        for event in dev.events(a.sid, a.seconds, "any" if a.until_turn_done else ""):
            out(event)
        return 0
    if a.cmd == "chat":
        status, made = dev.call("POST", "new", {"detached": True})
        if status != 200:
            out({"status": status, **made})
            return 1
        sid = made["sid"]
        out({"event": "new", "sid": sid})
        mid = str(uuid.uuid4())
        return _send_and_follow(dev, sid, a.text, mid, a.timeout)
    if a.cmd == "send":
        mid = a.id or str(uuid.uuid4())
        if a.wait:
            return _send_and_follow(dev, a.sid, a.text, mid, a.timeout)
        status, body = dev.send(a.sid, a.text, mid)
        out({"status": status, **body})
        return 0 if status == 200 else 1
    if a.cmd == "raw":
        status, body = dev.call(a.method, a.path, json.loads(a.body) if a.body else ({} if a.method == "POST" else None))
        out({"status": status, "body": body})
        return 0 if status == 200 else 1
    ops = {"hello": ("GET", "hello", None), "new": ("POST", "new", {"detached": True}), "sessions": ("GET", "sessions", None)}
    if a.cmd in ops:
        method, rest, data = ops[a.cmd]
    elif a.cmd == "history":
        method, rest, data = "GET", "history?brief=1" + (f"&sid={a.sid}" if a.sid else ""), None
    elif a.cmd == "state":
        method, rest, data = "GET", "state" + (f"?sid={a.sid}" if a.sid else ""), None
    else:
        method, rest, data = "POST", "stop", {"sid": a.sid} if a.sid else {}
    status, body = dev.call(method, rest, data)
    out({"status": status, "body": body})
    return 0 if status == 200 else 1


def _send_and_follow(dev: Device, sid: str, text: str, mid: str, timeout: float) -> int:
    """Open the stream first (so no event is missed), send, print events until this message's turn is done."""
    import threading

    events: list = []
    ready = threading.Event()

    def follow() -> None:
        try:
            for event in dev.events(sid, timeout, mid):
                events.append(event)
                ready.set()
                out({"event": event})
        finally:
            ready.set()

    thread = threading.Thread(target=follow, daemon=True)
    thread.start()
    ready.wait(15)  # the stream's first frame is a status
    status, body = dev.send(sid, text, mid)
    out({"event": "sent", "status": status, **body})
    if status != 200:
        return 1
    thread.join(timeout + 5)
    done = [e for e in events if e.get("type") == "turn_done" and e.get("client_message_id") == mid]
    answer = "".join(e.get("text", "") for e in events if e.get("type") == "delta")
    errors = [e for e in events if e.get("type") == "error"]
    status_h, history = dev.call("GET", f"history?brief=1&sid={sid}")
    out({"event": "result", "sid": sid, "client_message_id": mid, "outcome": done[0]["outcome"] if done else "timeout",
         "answer": answer, "errors": [e.get("code") for e in errors], "history": history if status_h == 200 else None})
    return 0 if done and done[0]["outcome"] == "done" else 1


if __name__ == "__main__":
    raise SystemExit(main())
