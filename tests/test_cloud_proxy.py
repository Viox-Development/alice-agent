"""Each account's own CLIProxyAPI on the server (#1050 step 9): alice/cloud_proxy.py. A fake program and a fake
installer, no network."""

from __future__ import annotations

import hashlib
import io
import os
import re
import stat
import sys
import tarfile
import textwrap
import time
from pathlib import Path

import httpx
import pytest

from alice import cloud, cloud_proxy, hosts
from alice.app import cliproxy, cliproxy_setup
from alice.config import Config, default_config_dict

posix = pytest.mark.skipif(sys.platform == "win32", reason="a shebang program and file modes")
# The account proxy runs on the Linux server; these tests read /proc to see the child end.
linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the account proxy runs on the Linux server")


class Proc:
    def __init__(self, cmd, env=None):
        self.cmd, self.env = cmd, env or {}
        self.code = None
        self.pid = 4242
        self.terminated = False

    def poll(self):
        return self.code

    def terminate(self):
        self.terminated = True
        self.code = -15

    def kill(self):
        self.code = -9

    def wait(self, timeout=None):
        return self.code


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def make(tmp_path, login=True, **kw):
    home = tmp_path / "accounts" / "ayse"
    home.mkdir(parents=True)
    if login:  # the proxy runs only for an account with a login (#1271)
        (home / "cliproxy" / "auths").mkdir(parents=True)
        (home / "cliproxy" / "auths" / "gemini-a@b.c.json").write_text("{}", encoding="utf-8")
    spawned, installs = [], []
    clock = Clock()

    def spawn(cmd, cwd, log, env):
        p = Proc(cmd, env)
        spawned.append(p)
        return p

    def install(version, dest):
        installs.append((version, dest))
        dest.mkdir(parents=True)
        (dest / cliproxy.binary_name()).write_bytes(b"BIN")
        return {"ok": True}

    kw.setdefault("bin_root", tmp_path / "bin")
    p = cloud_proxy.AccountProxy(home, spawn=spawn, install=install, clock=clock, log=lambda s: None, **kw)
    p.spawned, p.installs, p.clock_ = spawned, installs, clock
    return p


def cfg():
    return Config(default_config_dict())


def test_config_is_private_loopback_and_has_the_port_line_the_chat_reads(tmp_path):
    p = make(tmp_path)
    port = p.prepare(cfg())
    text = p.config_path.read_text(encoding="utf-8")
    m = re.search(r"(?m)^port:\s*(\d{1,5})\s*$", text)  # alice/account/cloud_chat.py: _own_proxy_ports
    assert m and int(m.group(1)) == port
    assert 'host: "127.0.0.1"' in text
    assert f'auth-dir: "{(p.home / "cliproxy" / "auths").as_posix()}"' in text
    keys = p.keys()
    assert f'"{keys["api_key"]}"' in text and keys["management_key"] not in text
    assert (p.dir / "auths").is_dir()
    if sys.platform != "win32":
        assert stat.S_IMODE(p.config_path.stat().st_mode) == 0o600
        assert stat.S_IMODE((p.dir / "keys.txt").stat().st_mode) == 0o600
        assert stat.S_IMODE(p.dir.stat().st_mode) == 0o700


def test_the_port_and_keys_are_kept_while_the_port_is_free(tmp_path):
    p = make(tmp_path)
    port = p.prepare(cfg())
    key = p.keys()["api_key"]
    q = cloud_proxy.AccountProxy(p.home)
    assert q.prepare(cfg()) == port
    assert q.keys()["api_key"] == key


def test_a_port_that_is_taken_is_replaced(tmp_path, monkeypatch):
    p = make(tmp_path)
    port = p.prepare(cfg())
    monkeypatch.setattr(cloud_proxy, "_free", lambda n: False)
    monkeypatch.setattr(cloud_proxy, "_new_port", lambda: port + 1)
    assert p.prepare(cfg()) == port + 1
    assert re.search(rf"(?m)^port: {port + 1}$", p.config_path.read_text(encoding="utf-8"))


def test_the_accounts_cliproxy_providers_point_at_its_port(tmp_path):
    p = make(tmp_path)
    c = cfg()
    c.data["providers"]["cliproxy-claude"] = {"base_url": "http://localhost:8317/v1", "kind": "anthropic"}
    c.data["providers"]["mine"] = {"base_url": "http://127.0.0.1:8317/v1"}
    c.data["providers"]["cliproxy-far"] = {"base_url": "https://proxy.example.com/v1"}
    port = p.prepare(c)
    prov = c.providers()
    assert prov["cliproxy"].base_url == f"http://127.0.0.1:{port}/v1"
    assert prov["cliproxy-claude"].base_url == f"http://127.0.0.1:{port}/v1"
    assert prov["mine"].base_url == "http://127.0.0.1:8317/v1"  # not a cliproxy provider
    assert prov["cliproxy-far"].base_url == "https://proxy.example.com/v1"


def test_check_installs_once_and_starts_the_proxy(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "secret-of-the-account")
    p = make(tmp_path)
    p.prepare(cfg())
    p.check()
    assert len(p.installs) == 1 and p.running()
    version, dest = p.installs[0]
    assert version == cliproxy_setup.PINNED_VERSION
    assert dest.parent == p.bin_root and not dest.exists()  # installed beside, then moved in place
    assert p.binary().exists()
    cmd = p.spawned[0].cmd
    assert cmd[0] == str(p.binary()) and cmd[1:] == ["-config", str(p.config_path)]
    assert p.spawned[0].env["MANAGEMENT_PASSWORD"] == p.keys()["management_key"]
    assert "GEMINI_API_KEY" not in p.spawned[0].env  # the proxy never gets the account's other keys
    p.check()
    assert len(p.spawned) == 1  # running: left alone
    p2 = make(tmp_path / "other", bin_root=p.bin_root)
    p2.prepare(cfg())
    p2.check()
    assert p2.installs == [] and p2.running()  # the program is shared


def test_a_crashed_proxy_is_started_again_after_a_growing_wait(tmp_path):
    p = make(tmp_path)
    p.prepare(cfg())
    p.check()
    clock = p.clock_
    for wait in (2.0, 4.0, 8.0):
        p.spawned[-1].code = 1
        clock.t += 1
        p.check()
        assert not p.running()
        clock.t += wait - 0.5
        p.check()
        assert not p.running()  # not yet
        clock.t += 0.5
        p.check()
        assert p.running()
    assert len(p.spawned) == 4


def test_the_wait_resets_after_a_healthy_run_and_never_passes_five_minutes(tmp_path):
    p = make(tmp_path)
    p.prepare(cfg())
    p.check()
    p.fails = 20
    p.spawned[-1].code = 1
    p.clock_.t += 10
    p.check()
    assert p.next_try - p.clock_.t <= cloud_proxy.MAX_WAIT
    p.clock_.t = p.next_try
    p.check()
    p.clock_.t += cloud_proxy.HEALTHY + 1
    p.spawned[-1].code = 1
    p.check()
    assert p.fails == 1


def test_no_program_means_no_proxy_and_one_message(tmp_path):
    said = []
    p = make(tmp_path, auto_install=False)
    p.log = said.append
    p.prepare(cfg())
    for _i in range(3):
        p.clock_.t += 400
        p.check()
    assert not p.running() and p.spawned == []
    assert len(said) == 1 and "auto_install" in said[0]


def test_a_failing_download_is_tried_again_later(tmp_path):
    p = make(tmp_path)
    p.install = lambda v, d: {"ok": False, "error": "checksum mismatch"}
    p.prepare(cfg())
    p.check()
    assert not p.running() and p.fails == 1 and p.next_try > p.clock_.t
    assert not p.binary().exists() and not list(p.bin_root.glob(".*"))


def test_a_replaced_auth_folder_restarts_the_proxy(tmp_path):
    p = make(tmp_path)
    p.prepare(cfg())
    p.check()
    first = p.spawned[0]
    (p.auths / "codex-a@b.c.json").write_text("{}", encoding="utf-8")
    p.check()
    assert len(p.spawned) == 1  # new files are loaded by the proxy itself
    if sys.platform == "win32":
        pytest.skip("the folder inode of a replaced folder")
    old = p.dir / "auths.old"
    os.rename(p.auths, old)
    p.auths.mkdir()
    (p.auths / "codex-a@b.c.json").write_text("{}", encoding="utf-8")
    p.clock_.t += 1
    p.check()
    assert first.terminated
    p.clock_.t += 3
    p.check()
    assert len(p.spawned) == 2 and p.running()


def test_stop_ends_the_proxy(tmp_path):
    p = make(tmp_path)
    p.prepare(cfg())
    p.check()
    proc = p.spawned[0]
    p.stop()
    assert proc.terminated and not p.running()
    p.stop()


def test_a_big_log_is_rotated(tmp_path, monkeypatch):
    p = make(tmp_path)
    p.prepare(cfg())
    monkeypatch.setattr(cloud_proxy, "LOG_MAX", 100)
    p.log_path.write_bytes(b"x" * 500)
    p.check()
    assert p.log_path.with_suffix(".log.1").read_bytes() == b"x" * 500
    assert p.log_path.stat().st_size == 0


def test_auto_start_off_means_no_proxy(tmp_path):
    c = cfg()
    c.data["cliproxy"]["auto_start"] = False
    assert cloud_proxy.for_account(c, tmp_path) is None
    assert not (tmp_path / "cliproxy").exists()


def test_the_account_core_runs_the_proxy_and_stops_it_with_the_core(tmp_path, monkeypatch):
    home = cloud.add_account("ayse", tmp_path)
    for k, v in hosts.account_env("ayse", tmp_path, base={}).items():
        monkeypatch.setenv(k, v)
    events = []

    class FakeProxy:
        def start(self):
            events.append("start")
            return self

        def stop(self):
            events.append("stop")

    class FakeCore:
        def __init__(self, cfg, **kw):
            pass

        def tick(self):
            events.append("tick")

        def run_forever(self):
            events.append("run")

        def stop(self):
            pass

    monkeypatch.setattr(cloud_proxy, "for_account", lambda c, h: (events.append(("for", h)) or FakeProxy()))
    monkeypatch.setattr(cloud, "_make_core", lambda c: FakeCore(c))
    assert cloud.run_account("ayse") == 0
    assert events == [("for", home), "start", "run", "stop"]
    events.clear()
    assert cloud.run_account("ayse", once=True) == 0
    assert events == ["tick"]  # one tick: no proxy
    assert not (home / "core.pid").exists()


def test_install_into_a_folder_makes_no_config_or_keys(tmp_path, monkeypatch):
    pc = tmp_path / "pc-cliproxy"
    monkeypatch.setattr(cliproxy, "home", lambda: pc)
    name = cliproxy_setup.asset_name("v1.0.0")
    buf = io.BytesIO()
    if name.endswith(".zip"):
        import zipfile

        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(cliproxy.binary_name(), b"BIN")
    else:
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            info = tarfile.TarInfo(cliproxy.binary_name())
            info.size = 3
            t.addfile(info, io.BytesIO(b"BIN"))
    blob = buf.getvalue()
    monkeypatch.setattr(cliproxy_setup, "_release_json", lambda v: {"assets": [{"name": name, "browser_download_url": "x"}]})
    monkeypatch.setattr(cliproxy_setup, "_find_checksums", lambda r: f"{hashlib.sha256(blob).hexdigest()}  {name}\n")
    monkeypatch.setattr(cliproxy_setup, "_download", lambda url, dest: (dest.write_bytes(blob), dest)[1])
    dest = tmp_path / "bin" / "x"
    res = cliproxy_setup.install("v1.0.0", dest=dest)
    assert res["ok"] and (dest / cliproxy.binary_name()).exists()
    assert sorted(p.name for p in dest.iterdir()) == [cliproxy.binary_name()]
    assert not pc.exists()  # nothing of the PC's setup was made
    assert cliproxy_setup.install("v1.0.0", dest=dest)["already"]
    assert not pc.exists()


FAKE = """#!{python}
import http.server, re, sys
text = open(sys.argv[2]).read()
port = int(re.search(r"(?m)^port:\\s*(\\d+)\\s*$", text).group(1))
key = re.search(r'api-keys:\\s*-\\s*"([^"]+)"', text).group(1)
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        ok = self.headers.get("Authorization") == "Bearer " + key
        self.send_response(200 if ok else 401)
        self.end_headers()
        self.wfile.write(b'{{"object":"list","data":[]}}' if ok else b"{{}}")
    def log_message(self, *a):
        print("request", self.path, flush=True)
http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
"""


def fake_program(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(FAKE).format(python=sys.executable), encoding="utf-8")
    path.chmod(0o755)


def wait_for(fn, seconds=10.0):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if fn():
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.1)
    return False


@linux
def test_a_real_child_answers_models_with_the_accounts_key_and_ends_with_it(tmp_path, monkeypatch):
    home = tmp_path / "accounts" / "ayse"
    home.mkdir(parents=True)
    (home / "cliproxy" / "auths").mkdir(parents=True)
    (home / "cliproxy" / "auths" / "gemini-a@b.c.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("ALICE_HOME", str(home))
    p = cloud_proxy.AccountProxy(home, bin_root=tmp_path / "bin")
    fake_program(p.binary())
    c = cfg()
    port = p.prepare(c)
    p.start()
    try:
        url = f"http://127.0.0.1:{port}/v1/models"
        key = p.keys()["api_key"]
        assert wait_for(lambda: httpx.get(url, headers={"Authorization": f"Bearer {key}"}).status_code == 200)
        assert httpx.get(url).status_code == 401
        assert (p.dir / "cliproxy.log").exists() and stat.S_IMODE(p.log_path.stat().st_mode) == 0o600
        # the router's own reader finds it through the account's home
        assert cliproxy.settings()["port"] == port
        assert c.providers()["cliproxy"].api_keys == [key]
        assert wait_for(lambda: p._answers, 10)
        pid = p.proc.pid
    finally:
        p.stop()
    got = wait_for(lambda: not os.path.exists(f"/proc/{pid}") or Path(f"/proc/{pid}/stat").read_text().split()[2] == "Z", 5)
    assert got
    assert not (p.dir / "cliproxy.pid").exists()


@linux
def test_a_proxy_left_by_a_killed_core_is_ended_at_the_next_start(tmp_path, monkeypatch):
    home = tmp_path / "accounts" / "ayse"
    home.mkdir(parents=True)
    (home / "cliproxy" / "auths").mkdir(parents=True)
    (home / "cliproxy" / "auths" / "gemini-a@b.c.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("ALICE_HOME", str(home))
    first = cloud_proxy.AccountProxy(home, bin_root=tmp_path / "bin")
    fake_program(first.binary())
    port = first.prepare(cfg())
    first.check()  # started, then its core "dies" without stop()
    old = first.proc
    assert wait_for(lambda: httpx.get(f"http://127.0.0.1:{port}/v1/models").status_code == 401)
    second = cloud_proxy.AccountProxy(home, bin_root=tmp_path / "bin")
    assert second.prepare(cfg()) == port  # the old one let go of it
    assert wait_for(lambda: old.poll() is not None, 5)


def test_an_account_with_no_login_runs_no_proxy_until_one_comes(tmp_path):
    """#1271: every account got a CLIProxyAPI (about 55 MB) even with no login to answer with."""
    p = make(tmp_path, login=False)
    p.prepare(cfg())
    (p.auths / ".tmp-codex.json").write_text("{}", encoding="utf-8")  # a write still going on isn't a login
    (p.auths / "notes.txt").write_text("x", encoding="utf-8")
    p.check()
    assert not p.spawned and not p.installs and not p.running() and not p.has_logins()
    (p.auths / "codex-a@b.c.json").write_text("{}", encoding="utf-8")
    p.check()
    assert len(p.spawned) == 1 and p.running()


def test_the_proxy_ends_when_the_last_login_is_gone(tmp_path):
    p = make(tmp_path)
    p.prepare(cfg())
    p.check()
    proc = p.spawned[0]
    (p.auths / "gemini-a@b.c.json").unlink()
    p.check()
    assert proc.terminated and not p.running()
    p.check()
    assert len(p.spawned) == 1
