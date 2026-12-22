"""ALICE in the browser, the isolation part: the command (alice/web_app.py), the root helper's app-* operations with a
stand-in for podman, the system call list, and the process inside the container (alice/app/inside.py)."""
from __future__ import annotations

import http.client
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import web_app, workspace

REPO = Path(__file__).resolve().parents[1]
HELPER = REPO / "scripts" / "server" / "alice-ws"
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux") or getattr(os, "geteuid", lambda: 1)() == 0,
                                reason="the helper's test mode: Linux, not root")
unix_only = pytest.mark.skipif(sys.platform == "win32", reason="Unix sockets handed over as descriptors")

# Containers are files. An app's `run` answers the helper's first connection on descriptor 3, as inside.py does.
FAKE_PODMAN = r"""#!/bin/bash
st=$FAKE_STATE
echo "$*" >>"$st/log"
case $1 in
  container) [[ -e $st/c-${@: -1} ]] && echo true || exit 125 ;;
  ps) for f in "$st"/c-*; do [[ -e $f ]] && echo "${f##*/}"; done; exit 0 ;;
  run) [[ -e $st/broken ]] && exit 125
       while (($#)); do [[ $1 == --name ]] && { touch "$st/c-$2"; break; }; shift; done
       [[ -e $st/silent ]] && exit 0
       python3 -I -c 'import json, socket, sys
s = socket.socket(fileno=3); c, _ = s.accept(); open(sys.argv[1], "wb").write(c.recv(4096)); c.sendall(b"ok\n")' \
         "$st/go" >/dev/null 2>&1 & ;;
  stop|rm) rm -f "$st/c-${@: -1}" ;;
esac
"""


@pytest.fixture
def helper(tmp_path):
    st = tmp_path / "state"
    st.mkdir()
    fake = tmp_path / "podman"
    fake.write_text(FAKE_PODMAN)
    fake.chmod(0o755)
    mem = tmp_path / "memory.current"
    mem.write_text("0\n")
    conf = tmp_path / "alice-ws.conf"

    def write_conf(**over):
        values = {"root": tmp_path / "ws", "run_dir": tmp_path / "run", "podman": fake, "mem_file": mem, "quota": "none",
                  "app_slots": 3, "app_ids_host": 2000000, "app_ids_inner": 65537, "app_rootfs": tmp_path / "image",
                  "app_seccomp": tmp_path / "none.json", **over}
        conf.write_text("".join(f"{k}={v}\n" for k, v in values.items()))

    write_conf()

    def run(*args):
        env = {**os.environ, "ALICE_WS_TEST": "1", "ALICE_WS_CONF": str(conf), "FAKE_STATE": str(st)}
        return subprocess.run(["bash", str(HELPER), *args], env=env, capture_output=True, text=True, timeout=60)

    run.tmp, run.state, run.conf, run.mem = tmp_path, st, write_conf, mem  # type: ignore[attr-defined]
    run.runs = lambda: [ln for ln in (st / "log").read_text().splitlines() if ln.startswith("run ")]  # type: ignore[attr-defined]
    return run


def test_the_command_goes_through_the_root_helper_and_takes_only_an_account():
    argv, env = web_app.web_app_command("acc1")
    assert argv == ["/usr/bin/sudo", "-n", workspace.settings().workspace_helper, "app-start", "acc1"]
    assert env == workspace.HELPER_ENV and web_app.web_app_stop_command("acc1")[0][-2:] == ["app-stop", "acc1"]
    for bad in ("../x", "a b", "local", "", "a;id", "A"):
        with pytest.raises(ValueError):
            web_app.web_app_command(bad)
        with pytest.raises(ValueError):
            web_app.web_app_socket(bad)


@linux_only
def test_app_start_locks_the_container_down(helper):
    r = helper("app-start", "acc1")
    assert r.returncode == 0, r.stderr
    (line,) = helper.runs()
    for flag in ("--name alice-app-acc1", "--uidmap 0:65537:2048", "--gidmap 0:65537:2048", "--user 1000:1000", "--read-only",
                 "--cap-drop=ALL", "--security-opt=no-new-privileges", "--memory 1g", "--memory-swap 1073741824", "--cpus 1",
                 "--pids-limit 256", "allow_host_loopback=false,enable_ipv6=false", "--ulimit core=0:0", "--http-proxy=false",
                 f"--volume {helper.tmp / 'ws' / 'app.acc1'}:/home/me:rw,nosuid,nodev", "--log-driver=none",
                 f"--rootfs {helper.tmp / 'image'} /opt/worker/bin/python -I -m alice.app.inside"):
        assert flag in line, flag
    assert line.count("--volume") == 1  # no other host folder, not even the socket's
    sock = helper.tmp / "run" / "app" / "acc1" / "app.sock"
    token = (sock.parent / "token").read_text()
    assert sock.is_socket() and sock.stat().st_mode & 0o777 == 0o600 and len(token) == 64
    assert token not in line and json.loads((helper.state / "go").read_text()) == {"token": token}
    assert helper("app-start", "acc1").returncode == 0 and len(helper.runs()) == 1  # already up: nothing to do


@linux_only
def test_every_account_keeps_its_own_ids_for_good(helper):
    for acc in ("a", "b"):
        assert helper("app-start", acc).returncode == 0
    assert helper("app-remove", "a").stdout == "removed the app of a\n"
    assert not (helper.tmp / "ws" / "app.a").exists()
    assert helper("app-start", "c").returncode == 0  # not a's old ids: a file of a's left anywhere stays closed to c
    assert [ln.split("--uidmap ")[1].split()[0] for ln in helper.runs()] == ["0:65537:2048", "0:67585:2048", "0:69633:2048"]
    r = helper("app-start", "d")
    assert r.returncode == 2 and "no user ids left" in r.stderr and len(helper.runs()) == 3


@linux_only
def test_app_start_says_full_and_starts_nothing(helper):
    helper.conf(app_max_running=1)
    assert helper("app-start", "a").returncode == 0
    r = helper("app-start", "b")
    assert r.returncode == web_app.FULL and "full: 1 accounts running" in r.stderr and len(helper.runs()) == 1
    assert helper("app-stop", "a").returncode == 0 and helper("app-start", "b").returncode == 0
    helper.conf(pool_memory="1g")
    helper.mem.write_text(str(2 * 1024 ** 3))
    r = helper("app-start", "c")
    assert r.returncode == web_app.FULL and "2048 MB in use" in r.stderr


@linux_only
def test_a_start_that_fails_leaves_nothing_running(helper):
    (helper.state / "broken").touch()
    r = helper("app-start", "a")
    assert r.returncode == 2 and "did not start" in r.stderr
    (helper.state / "broken").unlink()
    (helper.state / "silent").touch()  # the container is there, but nobody has the socket
    r = helper("app-start", "a")
    assert r.returncode == 2 and not (helper.state / "c-alice-app-a").exists()
    assert not (helper.tmp / "run" / "app" / "a" / "token").exists()


@linux_only
def test_app_is_off_until_the_server_is_set_up_for_it(helper):
    helper.conf(app_slots=0)
    r = helper("app-start", "a")
    assert r.returncode == 2 and "not set up" in r.stderr
    helper.conf(app_tcp_ports="80 accept; tcp dport 25")
    assert "bad value for app_tcp_ports" in helper("app-start", "a").stderr
    for bad in ("../x", "local", "$(id)"):
        assert helper("app-start", bad).returncode == 2 and helper("app-remove", bad).returncode == 2


@linux_only
def test_remove_follows_no_link(helper):
    outside = helper.tmp / "outside"
    outside.mkdir()
    (outside / "keep").write_text("keep")
    assert helper("app-start", "a").returncode == 0
    (helper.tmp / "ws" / "app.a" / "link").symlink_to(outside)
    assert helper("app-remove", "a").returncode == 0 and (outside / "keep").read_text() == "keep"


@linux_only
def test_the_filter_of_each_container(helper):
    rules = helper("app-rules").stdout
    assert "policy drop" in rules and "169.254.0.0/16" in rules and "10.0.0.0/8" in rules and "192.168.0.0/16" in rules
    ports = rules.split("tcp dport { ")[1].split(" }")[0].split(", ")
    assert "443" in ports and not {"25", "465", "587", "23"} & set(ports)  # nobody sends mail from the server's address
    # what is refused comes before what is let through
    assert rules.index("169.254.0.0/16") < rules.index("ct state established,related accept") < rules.index("tcp dport {")


@linux_only
def test_workspace_cleanup_leaves_the_apps_alone(helper):
    assert helper("app-start", "a").returncode == 0
    assert helper("gc", "0", "0").stdout == "" and (helper.state / "c-alice-app-a").exists()
    rows = [json.loads(ln) for ln in helper("app-status").stdout.splitlines()]
    assert rows[0]["account"] == "a" and rows[0]["running"] is True and rows[-1] == {
        "all": True, "running": 1, "max_running": 20, "slots": 3}


def test_the_system_calls_that_stay_out():
    spec = importlib.util.spec_from_file_location("app_seccomp", REPO / "scripts" / "server" / "app-seccomp.py")
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    allow = "SCMP_ACT_ALLOW"
    out = mod.tighten({"defaultAction": "SCMP_ACT_ERRNO", "defaultErrnoRet": 38, "archMap": [], "syscalls": [
        {"names": ["read", "clone", "clone3", "socket", "ptrace", "io_uring_setup", "keyctl"], "action": allow},
        {"names": ["mount", "read2"], "action": allow, "includes": {"caps": ["CAP_SYS_ADMIN"]}},
        {"names": ["unshare"], "action": "SCMP_ACT_ERRNO", "excludes": {"caps": ["CAP_SYS_ADMIN"]}}]})
    assert out["defaultAction"] == "SCMP_ACT_ERRNO" and out["defaultErrnoRet"] == 38 and out["archMap"] == []
    open_calls = {n for r in out["syscalls"] if r["action"] == allow and not r.get("args") for n in r["names"]}
    assert open_calls == {"read"}
    families = {r["args"][0]["value"] for r in out["syscalls"] if r["names"] == ["socket"]}
    assert families == {1, 2, 10, 16}
    (clone,) = [r for r in out["syscalls"] if r["names"] == ["clone"]]
    assert clone["args"][0]["value"] & 0x10000000 and clone["args"][0]["valueTwo"] == 0  # no new user namespace


@unix_only
def test_nothing_starts_before_the_helpers_word(tmp_path):
    from alice.app import inside

    def said(data: bytes):
        path = str(tmp_path / f"s{len(data)}")
        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind(path)
            listener.listen()
            with socket.socket(socket.AF_UNIX) as c:
                c.connect(path)
                c.sendall(data)
                c.shutdown(socket.SHUT_WR)
                return inside.wait_for_go(listener, 5), c.recv(8)

    assert said(json.dumps({"token": "t" * 64}).encode() + b"\n") == ({"token": "t" * 64}, b"ok\n")
    for bad in (b"", b"GET / HTTP/1.1\r\n\r\n", b'{"token": "short"}\n', b"[]\n"):
        with pytest.raises(ValueError):
            said(bad)


@unix_only
def test_the_app_server_answers_on_the_socket_it_was_given(tmp_path, monkeypatch):
    from http.server import BaseHTTPRequestHandler

    from alice.app import inside, server

    class Echo(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = str(self.client_address[0]).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    monkeypatch.setattr(server, "make_handler", lambda state: Echo)
    monkeypatch.setattr(web_app, "RUN_DIR", tmp_path)
    with pytest.raises(OSError):  # not running: the gateway starts it
        web_app.web_app_connect("a")
    (tmp_path / "a").mkdir()
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(web_app.web_app_socket("a")))
    listener.listen()
    app = inside.app_server(SimpleNamespace(shutdown=lambda: None), listener).start()
    try:
        c = http.client.HTTPConnection("localhost")
        c.sock = web_app.web_app_connect("a")
        c.request("GET", "/")
        assert c.getresponse().read() == b"127.0.0.1"
        c.close()
    finally:
        app.stop()
    assert not [t for t in threading.enumerate() if t.name == "alice-http"]
