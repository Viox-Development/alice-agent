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
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import web_app

REPO = Path(__file__).resolve().parents[1]
HELPER = REPO / "scripts" / "server" / "alice-ws"
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux") or getattr(os, "geteuid", lambda: 1)() == 0,
                                reason="the helper's test mode: Linux, not root")
unix_only = pytest.mark.skipif(sys.platform == "win32", reason="Unix sockets handed over as descriptors")

# Containers are files. An app's `run` answers the helper's first connection on descriptor 3, as inside.py does.
FAKE_PODMAN = r"""#!/bin/bash
st=$FAKE_STATE
echo "$*" >>"$st/log"
if [[ $1 == --runtime ]]; then echo "$2" >"$st/runtime"; shift 4; fi
case $1 in
  container) [[ -e $st/c-${@: -1} ]] || exit 125
             case $* in *Rootfs*) echo "$FAKE_IMAGE" ;; *OCIRuntime*) cat "$st/runtime" 2>/dev/null || echo runc ;; *CgroupPath*) echo "/libpod-${@: -1}.scope/container" ;; *) echo true ;; esac ;;
  ps) [[ $* != *label=alice-ws* ]] || exit 0
      for f in "$st"/c-*; do [[ -e $f ]] && echo "${f##*/c-alice-app-}"; done; exit 0 ;;
  run) [[ -e $st/broken ]] && { echo "Error: no such runtime" >&2; exit 125; }
       while (($#)); do [[ $1 == --name ]] && { touch "$st/c-$2"; break; }; shift; done
       [[ -e $st/silent ]] && exit 0
       python3 -I -c 'import json, socket, sys
s = socket.socket(fileno=3); c, _ = s.accept(); go = c.recv(4096); open(sys.argv[1], "wb").write(go); c.sendall(b"ok\n"); c.close()
if len(sys.argv) > 2:  # and then she answers, but only who has the key
    s.settimeout(20); c, _ = s.accept(); asked = c.recv(4096).decode()
    good = asked.startswith("GET /api/hello ") and "X-Alice-Token: " + json.loads(go)["token"] in asked
    c.sendall(b"HTTP/1.0 %s\r\n\r\n{}" % (b"200 OK" if good else b"403 No"))' \
         "$st/go" $([[ ! -e $st/hello ]] || echo hello) >/dev/null 2>&1 & ;;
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

    env = {**os.environ, "ALICE_WS_TEST": "1", "ALICE_WS_CONF": str(conf), "FAKE_STATE": str(st), "FAKE_IMAGE": str(tmp_path / "image")}

    def run(*args):
        return subprocess.run(["bash", str(HELPER), *args], env=env, capture_output=True, text=True, timeout=60)

    run.tmp, run.state, run.conf, run.mem, run.env = tmp_path, st, write_conf, mem, env  # type: ignore[attr-defined]
    run.runs = lambda: [ln for ln in (st / "log").read_text().splitlines() if ln.startswith("run ")]  # type: ignore[attr-defined]
    return run


def test_only_a_few_operations_and_only_for_an_account(monkeypatch, tmp_path):
    monkeypatch.setattr(web_app, "CONTROL", tmp_path / "nobody")
    with pytest.raises(web_app.HelperError):
        web_app.ask("app-start", "acc1")
    for bad in ("../x", "a b", "local", "", "a;id", "A"):
        with pytest.raises(ValueError):
            web_app.ask("app-start", bad)
        with pytest.raises(ValueError):
            web_app.place(bad)
    with pytest.raises(ValueError):
        web_app.ask("gc", "acc1")


@pytest.fixture
def control(helper, monkeypatch, tmp_path):
    """alice-app.socket: each connection is one `alice-ws app-serve`. What podman played is in helper.state."""
    path = Path(tempfile.mkdtemp(prefix="ws")) / "c.sock"
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(path))
    listener.listen()

    def serve():
        while True:
            try:
                conn, _addr = listener.accept()
            except OSError:
                return
            with conn:
                subprocess.run(["bash", str(HELPER), "app-serve"], env=helper.env, stdin=conn, stdout=conn, timeout=60)

    threading.Thread(target=serve, daemon=True).start()
    monkeypatch.setattr(web_app, "CONTROL", path)
    monkeypatch.setattr(web_app, "RUN_DIR", tmp_path / "run" / "app")
    yield helper
    listener.shutdown(socket.SHUT_RDWR)
    listener.close()


@linux_only
def test_the_account_server_asks_over_the_socket(control):
    assert web_app.ask("app-start", "a", {"lang": "tr", "name": "Ada $(id)", "limited": False, "token": "mine", "x": 1})[0] == 0
    path, token = web_app.place("a")
    assert path.is_socket() and json.loads((control.state / "go").read_text()) == {
        "token": token, "lang": "tr", "name": "Ada $(id)", "limited": False}  # nobody else picks the key
    (row,) = web_app.known()
    assert row["account"] == "a" and row["running"] and row["current"] and not row["limited"]
    (control.tmp / "ws" / "app.a" / "file").write_bytes(b"x" * 5000)
    used, most = web_app.space("a")
    assert 5000 <= used < most
    with pytest.raises(web_app.HelperError):
        web_app.space("nobody")
    assert web_app.ask("app-stop", "a")[0] == 0 and not web_app.known()[0]["running"]
    control.conf(app_max_running=1)
    assert web_app.ask("app-start", "a")[0] == 0 and web_app.known()[0]["limited"]
    assert web_app.ask("app-start", "b")[0] == web_app.FULL
    assert web_app.ask("app-remove", "a")[0] == 0 and web_app.known() == []
    for line in (b"", b"{}\n", b'{"op": "gc", "account": ""}\n', b'{"op": "app-stop", "account": "../x"}\n', b'{"op": "exec", "account": "a"}\n'):
        with socket.socket(socket.AF_UNIX) as sock:
            sock.connect(str(web_app.CONTROL))
            sock.sendall(line)
            sock.shutdown(socket.SHUT_WR)
            assert not sock.recv(100).startswith(b"exit 0"), line


@linux_only
def test_the_gateway_s_side_of_a_container(control):
    from alice.account import webapps

    run = webapps.Contained()
    given = {"lang": "en", "name": "", "limited": True}
    path, token = run.start("a", given)
    assert run.alive("a") and run.start("a", given) == (path, token)  # she runs already
    assert run.start("a", {**given, "limited": False})[1] != token  # other rights: begun anew
    assert len(control.runs()) == 2 and json.loads((control.state / "go").read_text())["limited"] is False
    control.conf(app_max_running=1)
    with pytest.raises(webapps.Full):
        run.start("b", given)
    run.stop("a")
    assert not run.alive("a") and [r["account"] for r in run.found()] == ["a"]
    run.remove("a")
    assert run.found() == []
    (control.state / "broken").touch()
    with pytest.raises(webapps.Down):
        run.start("a", given)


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
    assert token not in line and json.loads((helper.state / "go").read_text()) == {"token": token, "limited": True}  # nobody said otherwise
    assert helper("app-start", "acc1").returncode == 0 and len(helper.runs()) == 1  # already up: nothing to do


@linux_only
def test_gvisor_when_asked_for_and_never_without_it(helper):
    runsc = helper.tmp / "runsc"
    helper.conf(runtime="runsc", runsc=runsc)
    r = helper("app-start", "a")
    assert r.returncode == 2 and "there is no" in r.stderr and not (helper.state / "c-alice-app-a").exists()
    runsc.write_text("#!/bin/sh\n")
    runsc.chmod(0o755)
    assert helper("app-start", "a").returncode == 0
    (line,) = [ln for ln in (helper.state / "log").read_text().splitlines() if " run -d " in ln]
    assert line.startswith(f"--runtime {runsc} --runtime-flag network=host run -d ")
    helper.conf()
    assert helper("app-start", "b").returncode == 0 and helper.runs()[-1].startswith("run -d ")
    helper.conf(runtime="kata")
    assert "bad value for runtime" in helper("app-start", "c").stderr


@linux_only
def test_every_account_keeps_its_own_ids(helper):
    for acc in ("a", "b"):
        assert helper("app-start", acc).returncode == 0
    assert helper("app-remove", "a").stdout == "removed the app of a\n"
    assert not (helper.tmp / "ws" / "app.a").exists()
    assert helper("app-start", "c").returncode == 0  # not a's old ids: a file of a's left anywhere stays closed to c
    assert [ln.split("--uidmap ")[1].split()[0] for ln in helper.runs()] == ["0:65537:2048", "0:67585:2048", "0:69633:2048"]
    assert helper("app-start", "a").returncode == 0  # it came back, and to its own
    r = helper("app-start", "d")
    assert r.returncode == 2 and "no user ids left" in r.stderr and len(helper.runs()) == 4


@linux_only
def test_the_ids_of_a_removed_account_serve_another_one_when_all_have_been_used(helper):
    def ids(acc):
        r = helper("app-start", acc)
        return helper.runs()[-1].split("--uidmap ")[1].split()[0] if r.returncode == 0 else r.stderr

    first = [ids(acc) for acc in ("a", "b", "c")]
    for acc in ("a", "a", "b"):  # a second time does no harm
        assert helper("app-remove", acc).returncode == 0
    (helper.tmp / "ws" / "app.a").mkdir()  # something of a's is there again: its ids stay its own
    assert ids("d") == first[1]
    assert "no user ids left" in ids("e")
    (helper.tmp / "ws" / "app.a").rmdir()
    assert ids("e") == first[0]
    assert (helper.tmp / "ws" / ".state" / "app-slots").read_text().split() == ["e:0", "d:1", "c:2"]
    assert "no user ids left" in ids("a")
    assert helper("app-remove", "nobody").returncode == 0 and "no user ids left" in ids("f")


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
def test_the_check_at_the_end_of_a_deploy_starts_one_for_nobody(helper):
    helper.conf(app_check_wait=2, app_max_running=1)
    (helper.state / "hello").touch()
    r = helper("app-check")
    assert (r.returncode, r.stdout) == (0, "an ALICE starts and answers\n"), r.stderr
    left = [helper.state / "c-alice-app-setup-check", helper.tmp / "ws" / "app.setup-check", helper.tmp / "run" / "app" / "setup-check"]
    assert "--name alice-app-setup-check " in helper.runs()[0] and not any(p.exists() for p in left)

    (helper.state / "hello").unlink()  # she starts, and then nothing
    r = helper("app-check")
    assert r.returncode == 2 and "does not answer: " in r.stderr and not any(p.exists() for p in left)

    (helper.state / "broken").touch()
    r = helper("app-check")
    assert r.returncode == 2 and "Error: no such runtime" in r.stderr and not any(p.exists() for p in left)
    (helper.state / "broken").unlink()

    assert helper("app-start", "a").returncode == 0  # the last place is a person's: it stays theirs
    assert helper("app-check").returncode == web_app.FULL and (helper.state / "c-alice-app-a").exists()
    helper.env["SUDO_USER"] = "alice"
    assert helper("app-check").returncode == 2


@linux_only
def test_nothing_of_the_image_is_copied_into_the_folders_in_memory(helper):
    """The image's files belong to no user id of the container, so copying one fails and nothing starts."""
    assert helper("app-start", "a").returncode == 0
    mounts = [a for a in helper.runs()[0].split() if a.startswith(("/tmp:", "/dev/shm:"))]
    assert len(mounts) == 2 and all(m.endswith(",notmpcopyup") for m in mounts)


@linux_only
def test_a_start_that_fails_leaves_nothing_running(helper):
    (helper.state / "broken").touch()
    r = helper("app-start", "a")
    assert r.returncode == 2 and "alice-ws: the container did not start: Error: no such runtime" in r.stderr  # podman's own words, in one line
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
    assert rows[0]["cpu_today"] == 0 and rows[0]["cpu_day"] == 14400 and rows[0]["slowed"] is False


@linux_only
def test_the_owner_s_list_says_who_uses_what(control, monkeypatch, capsys, tmp_path):
    from alice import cloud, hosts

    monkeypatch.setattr(cloud, "alice_home", lambda: tmp_path / "server")
    for acc in ("a", "b"):
        (tmp_path / "server" / "accounts" / acc).mkdir(parents=True)
    assert set(hosts.accounts(tmp_path / "server")) == {"a", "b"}
    assert web_app.ask("app-start", "a")[0] == 0
    assert cloud.server_cmd(["list"]) == 0
    a, b = capsys.readouterr().out.splitlines()
    assert a.startswith("a  0 MB") and a.endswith("in the browser: 0 MB, memory 0 MB, CPU today 0 min") and "browser" not in b


@linux_only
def test_an_account_that_used_up_its_day_of_cpu_goes_on_slowly(helper):
    noon = 1_800_000_000 // 86400 * 86400 + 43200
    cgroups, conf = helper.tmp / "cg", {"cgroup_fs": helper.tmp / "cg", "cpu_day": 600, "cpu_slow": "0.2"}
    helper.conf(**conf)
    helper.env.update(TZ="UTC", ALICE_WS_NOW=str(noon))

    def used(acc, seconds):
        scope = cgroups / f"libpod-alice-app-{acc}.scope"
        scope.mkdir(parents=True, exist_ok=True)
        (scope / "cpu.stat").write_text(f"usage_usec {seconds * 1_000_000}\nuser_usec 1\n")
        return scope / "cpu.max"

    def row(acc):
        return json.loads(helper("app-status", acc).stdout.splitlines()[0])

    for acc in ("a", "b"):
        used(acc, 0).write_text("100000 100000\n")
        assert helper("app-start", acc).returncode == 0
    a, b = used("a", 400), used("b", 10)
    assert helper("gc").stderr == "" and a.read_text() == "100000 100000\n" and row("a")["cpu_today"] == 400
    used("a", 700)
    r = helper("gc")
    assert "alice-app-a has 0.2 of a core until tomorrow: the account used 11 minutes" in r.stderr
    assert a.read_text() == "20000 100000\n" and b.read_text() == "100000 100000\n"
    assert row("a")["slowed"] and row("a")["running"] and not row("b")["slowed"]
    assert helper("gc").stderr == ""  # said once
    # stopping and starting again gives no new day; what ran since the last look counts
    used("a", 730)
    assert helper("app-stop", "a").returncode == 0 and row("a")["cpu_today"] == 730
    used("a", 0).write_text("100000 100000\n")
    assert helper("app-start", "a").returncode == 0 and a.read_text() == "20000 100000\n"
    helper.env["ALICE_WS_NOW"] = str(noon + 86400)
    used("a", 5)
    assert helper("gc").stderr == "" and a.read_text() == "100000 100000\n"
    assert not row("a")["slowed"] and row("a")["cpu_today"] < 60
    used("a", 9000)
    helper.conf(**{**conf, "cpu_day": 0})
    assert helper("gc").stderr == "" and a.read_text() == "100000 100000\n"  # no limit


def test_the_system_calls_that_stay_out():
    spec = importlib.util.spec_from_file_location("app_seccomp", REPO / "scripts" / "server" / "app-seccomp.py")
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    allow = "SCMP_ACT_ALLOW"
    out = mod.tighten({"defaultAction": "SCMP_ACT_ERRNO", "defaultErrnoRet": 38, "archMap": [], "syscalls": [
        {"names": ["read", "clone", "clone3", "socket", "ptrace", "socketcall", "io_uring_setup", "keyctl"], "action": allow},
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
def test_nothing_starts_before_the_helpers_word():
    from alice.app import inside

    there = Path(tempfile.mkdtemp(prefix="ws"))  # short: macOS takes no socket path past 104 characters

    def said(data: bytes):
        path = str(there / f"s{len(data)}")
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
def test_the_app_server_answers_on_the_socket_it_was_given(monkeypatch):
    from http.server import BaseHTTPRequestHandler

    from alice.account.webapps import connect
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
    there = Path(tempfile.mkdtemp(prefix="ws"))
    monkeypatch.setattr(web_app, "RUN_DIR", there)
    with pytest.raises(OSError):  # not running: the gateway starts it
        web_app.place("a")
    (there / "a").mkdir()
    (there / "a" / "token").write_text("t" * 64 + "\n")
    path, token = web_app.place("a")
    assert token == "t" * 64
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(path))
    listener.listen()
    app = inside.app_server(SimpleNamespace(shutdown=lambda: None), listener).start()
    try:
        c = http.client.HTTPConnection("localhost")
        c.sock = connect(path)
        c.request("GET", "/")
        assert c.getresponse().read() == b"127.0.0.1"
        c.close()
    finally:
        app.stop()
    assert not [t for t in threading.enumerate() if t.name == "alice-http"]
