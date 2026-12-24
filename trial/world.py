"""Trial only (#1126): ALICE's account server, its cloud supervisor, a PC and a stand-in model, as real processes on
localhost. Everything is made for this run and holds made-up data."""

from __future__ import annotations

import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from alice.account import passwords as pw

KEY = "sk-stand-in-0123456789"
API, PHONE, MODEL = 18445, 18765, 18099
URL = f"http://127.0.0.1:{API}"
NAME, PASSWORD = "trialuser", "a long enough password 1"


class Model(BaseHTTPRequestHandler):
    asked: list[str] = []
    done: dict[str, float] = {}  # a trial word -> when the model had answered it

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "messages" not in body:
            return self.send_error(404)
        user = next((m for m in reversed(body["messages"]) if m["role"] == "user"), {"content": ""})
        words = user["content"] if isinstance(user["content"], str) else json.dumps(user["content"])
        main = bool(body.get("tools"))
        if main and body["messages"][-1]["role"] == "user":
            Model.asked.append(words)
        m = re.search(r"\b(TRIAL\w+)", words)
        said = f"ANSWER-{m.group(1) if m else 'x'}"
        f = re.search(r"SECRETWORD\w+", words)
        if f:
            said += " file says " + f.group(0)
        if main and "BIG" in words:
            said += " " + "word " * 16000
        if main and "SLOW" in words:
            time.sleep(14)
        if main and m:
            Model.done[m.group(1)] = time.time()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream" if body.get("stream") else "application/json")
        self.end_headers()
        msg = {"role": "assistant", "content": said if main else "Trial"}
        if main and "TRIALperm" in words and body["messages"][-1]["role"] == "user":
            msg = {"role": "assistant", "content": None, "tool_calls": [{"index": 0, "id": "c1", "type": "function", "function": {
                "name": "run_command", "arguments": json.dumps({"command": f"date > {World.tmp}/trialcmd.txt"})}}]}
        if body.get("stream"):
            for part in ({"choices": [{"index": 0, "delta": msg}]}, {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}):
                self.wfile.write(b"data: " + json.dumps({"id": "1", "model": "fake", **part}).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            self.wfile.write(json.dumps({"id": "1", "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}]}).encode())

    def log_message(self, *a):
        pass


def http_json(method, url, data=None, headers=None, timeout=60):
    req = urllib.request.Request(url, None if data is None else json.dumps(data).encode(), {"Content-Type": "application/json", **(headers or {})}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raise AssertionError((method, url, e.code, e.read()[:300])) from None


class World:
    tmp: Path

    def __init__(self, logs: Path):
        self.logs = logs
        logs.mkdir(parents=True, exist_ok=True)
        self.tmp = World.tmp = Path(tempfile.mkdtemp(prefix="alt-", dir="/tmp"))
        self.root, self.home = self.tmp / "server", self.tmp / "pc"
        self.root.mkdir(mode=0o700)
        self.home.mkdir()
        self.procs = []
        self.totp_step = 0
        threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", MODEL), Model).serve_forever, daemon=True).start()

    def env(self, home, key):
        e = {k: v for k, v in os.environ.items() if not k.startswith("ALICE")}
        return {**e, "ALICE_HOME": str(home), "ALICE_KEY_FILE": str(self.tmp / key), "ALICE_LANG": "en", "PYTHONUNBUFFERED": "1", "BROWSER": "true"}

    def run(self, name, home, key, *args):
        out = open(self.logs / f"{name}.log", "ab")
        p = subprocess.Popen([sys.executable, "-m", "alice", *args], env=self.env(home, key), stdout=out, stderr=out, cwd=self.tmp)
        self.procs.append(p)
        return p

    def start(self):
        from alice.account import crypto

        for k in ("server.key", "pc.key"):
            p = self.tmp / k
            p.write_bytes(crypto.DeviceKeys.generate().to_bytes()[1:33])
            p.chmod(0o600)
        self.run("api", self.root, "server.key", "server", "api", "--port", str(API))
        self.wait("the account server", lambda: http_json("GET", URL + "/v1/server"))
        code = subprocess.run([sys.executable, "-m", "alice", "server", "invite"], env=self.env(self.root, "server.key"), cwd=self.tmp,
                              capture_output=True, text=True, check=True).stdout.split()[0]
        (self.home / "config.toml").write_text(
            '[memory]\nenabled = false\n'
            f'[providers.standin]\nbase_url = "http://127.0.0.1:{MODEL}/v1"\napi_key_env = "STANDIN_API_KEY"\nmax_input_tokens = 200000\n'
            '[roles]\nbrain = ["standin:fake"]\n[agent]\nauto_models = false\nmax_steps = 4\npermission_mode = "ask"\n[update]\nmode = "off"\n'
            f'[quick]\nenabled = false\n[phone]\nenabled = true\nport = {PHONE}\n')
        (self.home / ".env").write_text(f"STANDIN_API_KEY={KEY}\n")
        subprocess.run([sys.executable, "-m", "alice", "core", "mode", "normal"], env=self.env(self.home, "pc.key"), cwd=self.tmp, check=True)
        self.start_pc()
        self.sign_up(code)
        self.act("recovery_seen")
        self.act("gateway_set", on=True)
        self.wait("the PC's gateway", lambda: self.act("gateway")["connected"], 60)
        self.account = self.panel()["account"]

    def start_pc(self):
        """`alice core run`: the PC's background ALICE, with the app's server, the phone server and the gateway in it."""
        info = self.home / "app.json"
        info.unlink(missing_ok=True)
        self.pc = self.run("pc", self.home, "pc.key", "core", "run")

        def up():
            m = re.search(r"http://127\.0\.0\.1:(\d+)/\?t=([\w-]+)", json.loads(info.read_text())["url"])
            if m and m.group(2) == (self.home / "phone-token").read_text().strip():
                return m
        m = self.wait("the PC's core", up, 90)
        self.desk_port, self.token = int(m.group(1)), m.group(2)

    def wait(self, what, test, seconds=40.0):
        end, last = time.monotonic() + seconds, None
        while time.monotonic() < end:
            try:
                got = test()
                if got:
                    return got
            except Exception as e:  # noqa: BLE001 - tried again
                last = e
            time.sleep(0.4)
        raise AssertionError(f"waited {seconds:g} s for {what}; last error: {last!r}")

    def desk(self, method, path, data=None):
        return http_json(method, f"http://127.0.0.1:{self.desk_port}{path}", data, {"X-Alice-Token": self.token})

    def panel(self):
        return self.desk("GET", "/api/account")

    def act(self, action, **data):
        r = self.desk("POST", "/api/account/action", {"action": action, **data})
        if not r.get("ok"):
            raise AssertionError((action, r))
        return r

    def totp(self):
        """The authenticator's code; a code works once, so it waits for the next one when this one was used."""
        while int(time.time() // pw.TOTP_STEP) <= self.totp_step:
            time.sleep(1)
        self.totp_step = int(time.time() // pw.TOTP_STEP)
        return pw.totp_at(self.secret, self.totp_step)

    def page(self, url):
        """The server's sign-in page over HTTP, as its script calls it."""
        link, cookie = url.partition("#")[2], ""

        def call(action, **data):
            nonlocal cookie
            c = http.client.HTTPConnection("127.0.0.1", API, timeout=30)
            c.request("POST", "/v1/link/" + action, json.dumps({"link": link, "lang": "en", **data}),
                      {"Origin": URL, "Cookie": cookie, "Content-Type": "application/json"})
            r = c.getresponse()
            if r.getheader("Set-Cookie"):
                cookie = r.getheader("Set-Cookie").split(";")[0]
            body = r.read()
            assert r.status == 200, (action, r.status, body)
            return json.loads(body)

        return call

    def sign_up(self, invite):
        """The PC's owner makes the account with an invitation."""
        call = self.page(self.act("connect", url=URL)["url"])
        call("open")
        call("invite", code=invite)
        self.secret = self._secret(call("totp", name=NAME)["text"])
        out = call("password/new", name=NAME, password=PASSWORD, totp_code=self.totp())
        if out["next"] == "create":
            out = call("create")
        assert out["next"] == "done", out
        with urllib.request.urlopen(out["back"], timeout=60) as r:
            r.read()
        self.wait("the PC to be signed in", lambda: self.panel()["state"] == "approved")

    @staticmethod
    def _secret(text):
        import base64

        t = re.sub(r"[\s-]", "", text).upper()
        return base64.b32decode(t + "=" * (-len(t) % 8))

    def start_cloud(self):
        """A cloud core for the account, with the stand-in model in the place of its CLIProxyAPI (the only local address a
        core may call). Its key goes the way a person's does: ticked on the PC, through the vaults, to the core."""
        home = self.root / "accounts" / self.account
        (home / "config.toml").write_text(
            f'[providers.standin]\nbase_url = "http://127.0.0.1:{MODEL}/v1"\napi_key_env = "STANDIN_API_KEY"\nmax_input_tokens = 200000\n'
            '[roles]\nbrain = ["standin:fake"]\n[agent]\nauto_models = false\nmax_steps = 4\n')
        self.run("cloud", self.root, "server.key", "server", "run", "--scan", "2")
        from alice import cloud

        cloud.wake(home)
        proxy = home / "cliproxy" / "config.yaml"
        self.wait("the core's proxy file", proxy.exists, 60)
        proxy.write_text(re.sub(r"(?m)^port: \d+$", f"port: {MODEL}", proxy.read_text()))
        self.act("give", logins=[], keys=["STANDIN_API_KEY"], memory=False)
        self.wait("the cloud's model", lambda: self.desk("GET", "/api/cloud/state")["model_ready"], 150)

    def stop(self):
        for p in self.procs:
            p.terminate()
        for f in (self.home / "gateway.log", self.home / "app.log"):
            if f.exists():
                (self.logs / ("pc-" + f.name)).write_bytes(f.read_bytes())
        for f in (self.root / "accounts").glob("*/core.log"):
            (self.logs / "cloud-core.log").write_bytes(f.read_bytes())


if __name__ == "__main__":
    w = World(Path(sys.argv[1]))
    try:
        w.start()
        print("account", w.account, "gateway", w.act("gateway")["connected"])
        w.start_cloud()
        print("devices", w.act("devices")["devices"])
    finally:
        w.stop()
    del urllib.parse
