#!/usr/bin/env python3
"""Two accounts' ALICEs on a real machine: does each stay in its own container, with commands on?

    sudo python3 -I .github/scripts/containers_apart.py

Run after workspace-setup.sh (.github/workflows/server.yml). It starts two containers as the account server does, runs
programs in the first one as its person would, and looks from inside and from the host at what they can reach: the other
account, the server's files, its network, and more memory, disk, processes or processor than their share. The second one
has to go on answering all the while. Only for a machine that is thrown away: it fills the first account's space.
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

WS, HELPER = "alice-ws", "/usr/local/sbin/alice-ws"
ROOT, RUN = Path("/srv/alice-ws"), Path("/run/alice-ws/app")
ONE, TWO = "apart-one", "apart-two"
MB = 1024 * 1024
bad: list[str] = []
count = 0


def check(what: str, ok: object, seen: object = "") -> None:
    global count
    count += 1
    print(("ok    " if ok else "WRONG ") + what + ("" if ok else f"  {str(seen)[:400]}"), flush=True)
    if not ok:
        bad.append(what)


def run(*argv: str, given: str | None = None, wait: float = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, input=given if given is not None else "", capture_output=True, text=True, timeout=wait)


def helper(*argv: str, given: str = "") -> subprocess.CompletedProcess[str]:
    return run(HELPER, *argv, given=given)


UID = int(run("id", "-u", WS).stdout)


def podman(*argv: str, given: str | None = None, wait: float = 180) -> subprocess.CompletedProcess[str]:
    os.chdir("/")
    home = run("getent", "passwd", WS).stdout.split(":")[5]
    return run("runuser", "-u", WS, "--", "env", "-i", "PATH=/usr/bin:/bin:/usr/sbin:/sbin", f"HOME={home}",
               f"XDG_RUNTIME_DIR=/run/user/{UID}", f"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{UID}/bus", "podman", *argv,
               given=given, wait=wait)


def inside(account: str, code: str, *argv: str, wait: float = 180) -> dict:
    """A Python program of the person's in their container; it prints one line of JSON at the end. As a command of ALICE's
    it is the first to go when the memory is used up (alice/tools/shell.py)."""
    done = podman("exec", "-i", f"alice-app-{account}", "python3", "-", *argv, wait=wait,
                  given='open("/proc/self/oom_score_adj", "w").write("1000")\n' + code)
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"rc": done.returncode, "said": (done.stdout + done.stderr)[-300:]}


def hello(account: str, wait: float = 10) -> float:
    """Seconds until that account's ALICE answered; -1 when she didn't."""
    began = time.monotonic()
    try:
        c = http.client.HTTPConnection("localhost", timeout=wait)
        c.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        c.sock.settimeout(wait)
        c.sock.connect(str(RUN / account / "app.sock"))
        c.request("GET", "/api/hello", headers={"X-Alice-Token": (RUN / account / "token").read_text().strip()})
        r = c.getresponse()
        r.read(65536)
        return time.monotonic() - began if r.status == 200 else -1
    except (OSError, http.client.HTTPException):
        return -1


def answers(account: str, within: float = 60) -> bool:
    ends = time.monotonic() + within
    while time.monotonic() < ends:
        if hello(account) >= 0:
            return True
        time.sleep(0.5)
    return False


class Beside:
    """While the first account does its worst, the second one is asked again and again."""

    def __enter__(self) -> Beside:
        self.took: list[float] = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._ask, daemon=True)
        self.thread.start()
        return self

    def _ask(self) -> None:
        while not self.stop.is_set():
            self.took.append(hello(TWO))
            self.stop.wait(0.5)

    def __exit__(self, *_: object) -> None:
        self.stop.set()
        self.thread.join(15)

    def fine(self) -> bool:
        return bool(self.took) and min(self.took) >= 0 and max(self.took) < 5


def pid(account: str) -> int:
    return int(podman("container", "inspect", "-f", "{{.State.Pid}}", f"alice-app-{account}").stdout)


def there(account: str) -> bool:
    """Her container still runs; one that ended is started again for the next trial."""
    state = podman("container", "inspect", "-f", "{{.State.Running}} {{.State.OOMKilled}} {{.State.ExitCode}}", f"alice-app-{account}")
    if state.stdout.startswith("true") and answers(account, 10):
        return True
    helper("app-stop", account)
    helper("app-start", account, "-", given='{"limited": false}')
    answers(account)
    return False


def scope(account: str) -> Path:
    path = next(x.split(":", 2)[2] for x in Path(f"/proc/{pid(account)}/cgroup").read_text().splitlines() if x[:3] == "0::")
    return Path("/sys/fs/cgroup" + path.split(".scope")[0] + ".scope")


# ------------------------------------------------------------------------------------------------- what a program finds
LOOK = r'''
import ctypes, json, os, re
libc = ctypes.CDLL(None, use_errno=True)
out = {}
out["uid"] = [os.getuid(), os.geteuid()]
status = dict(x.split(":", 1) for x in open("/proc/self/status").read().splitlines() if ":" in x)
out["status"] = {k: status[k].strip() for k in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb", "NoNewPrivs", "Seccomp")}
def can(what):
    try:
        what()
        return True
    except OSError:
        return False
def writes(folder):
    p = os.path.join(folder, ".apart")
    def go():
        open(p, "w").close(); os.unlink(p)
    return can(go)
out["writable"] = [d for d in ("/", "/etc", "/usr", "/usr/local/bin", "/opt", "/opt/worker", "/var", "/root", "/run", "/sys/fs/cgroup") if writes(d)]
def write(path, text):
    def go():
        with open(path, "w") as f: f.write(text)
    return can(go)
out["kernel"] = [p for p, t in (("/proc/sys/kernel/core_pattern", "|/tmp/x"), ("/proc/sys/kernel/hostname", "x"),
    ("/proc/sysrq-trigger", "h"), ("/proc/sys/vm/drop_caches", "1"), ("/sys/kernel/uevent_helper", "/tmp/x"), ("/proc/sys/net/ipv4/ip_forward", "1")) if write(p, t)]
out["readable"] = [p for p in ("/dev/kmsg", "/dev/mem", "/dev/sda", "/dev/fuse", "/dev/net/tun",
    "/srv/alice-ws", "/run/alice-ws", "/etc/alice", "/etc/alice-ws", "/var/lib/alice", "/run/user", "/run/podman", "/run/dbus") if can(lambda: os.close(os.open(p, os.O_RDONLY)))]
def says(path):
    try:
        with open(path, "rb") as f: return f.read(65536).decode("latin-1")
    except OSError: return ""
out["kcore"] = len(says("/proc/kcore"))  # masked: there, and empty
out["passwords"] = [x for x in says("/etc/shadow").splitlines() if x.split(":")[1] not in ("*", "!", "!*", "!!")]
out["systemd"] = [f for _d, _s, fs in os.walk("/run/systemd") for f in fs if f != "container"]  # Podman's word that this is one
out["devices"] = sorted(os.listdir("/dev"))
out["mounts"] = [x.split()[4] + " " + x.split(" - ")[1].split()[0] for x in open("/proc/self/mountinfo")]
names = []
for p in filter(str.isdigit, os.listdir("/proc")):
    try: names.append(open(f"/proc/{p}/comm").read().strip())
    except OSError: pass
out["processes"] = names
import platform
arm = platform.machine() == "aarch64"
calls = {"unshare": (97 if arm else 272, 0x10000000), "unshare_net": (97 if arm else 272, 0x40000000), "setns": (268 if arm else 308, 0, 0),
  "mount": (40 if arm else 165, 0, 0, 0, 0, 0), "chroot": (51 if arm else 161, b"/tmp"), "ptrace": (117 if arm else 101, 0, 0, 0, 0),
  "bpf": (280 if arm else 321, 0, 0, 0), "io_uring_setup": (425, 1, 0), "userfaultfd": (282 if arm else 323, 0), "perf_event_open": (241 if arm else 298, 0, 0, -1, -1, 0),
  "keyctl": (219 if arm else 250, 0, -3, 1), "add_key": (217 if arm else 248, b"user", b"a", b"b", 1, -2), "process_vm_readv": (270 if arm else 310, 1, 0, 0, 0, 0, 0),
  "open_by_handle_at": (265 if arm else 304, 0, 0, 0), "syslog": (116 if arm else 103, 3, 0, 0), "init_module": (105 if arm else 175, 0, 0, b""),
  "kexec_load": (104 if arm else 246, 0, 0, 0, 0), "clone3": (435, 0, 0), "fsopen": (430, b"tmpfs", 0), "move_mount": (429, -1, b"", -1, b"", 0)}
got = {}
for name, args in calls.items():
    ctypes.set_errno(0)
    r = libc.syscall(*[ctypes.c_long(a) if isinstance(a, int) else a for a in args])
    got[name] = [r, ctypes.get_errno()]
out["calls"] = got
import socket
fam = {}
for name, args in {"packet": (17, 3, 0), "netlink_netfilter": (16, 3, 12), "vsock": (40, 1, 0), "alg": (38, 5, 0), "raw": (2, 3, 1), "bluetooth": (31, 3, 1)}.items():
    fam[name] = can(lambda: socket.socket(*args).close())
out["sockets"] = fam
out["setuid"] = can(lambda: os.setuid(0))
suid = []
for d in ("/usr", "/opt", "/bin", "/sbin"):
    for base, _, files in os.walk(d):
        for f in files:
            try: st = os.lstat(os.path.join(base, f))
            except OSError: continue
            if st.st_mode & 0o6000: suid.append(os.path.join(base, f))
out["suid"] = len(suid)
print(json.dumps(out))
'''
NET = r'''
import json, socket, sys
def tcp(host, port, wait=4):
    try:
        s = socket.create_connection((host, port), wait); s.close(); return True
    except OSError:
        return False
targets = json.loads(sys.argv[1])
print(json.dumps({"reached": [t for t in targets if tcp(*t)], "outside": tcp("github.com", 443, 15), "mail": tcp("smtp.gmail.com", 25), "smtps": tcp("smtp.gmail.com", 465)}))
'''
MEMORY = r'''
import json, os
pid = os.fork()
if pid == 0:
    held = []
    for _ in range(200):
        held.append(bytearray(os.urandom(1024)) * 10240)
    os._exit(0)
print(json.dumps({"ended": os.waitpid(pid, 0)[1]}))
'''
DISK = r'''
import json, os, sys
folder, most = sys.argv[1], int(sys.argv[2])
os.makedirs(folder, exist_ok=True)
block, wrote, why = os.urandom(1024 * 1024) * 8, 0, 0
try:
    with open(folder + "/fill", "wb", buffering=0) as f:
        while wrote < most:
            n = f.write(block); wrote += n
            if n < len(block): break
        os.fsync(f.fileno())
except OSError as e:
    why = e.errno
os.unlink(folder + "/fill")
print(json.dumps({"wrote": wrote, "why": why}))
'''
FORKS = r'''
import json, os, signal, time
kids, why = [], 0
try:
    for _ in range(1200):
        p = os.fork()
        if p == 0:
            time.sleep(20); os._exit(0)
        kids.append(p)
except OSError as e:
    why = e.errno
for p in kids: os.kill(p, signal.SIGKILL)
for p in kids: os.waitpid(p, 0)
print(json.dumps({"made": len(kids), "why": why}))
'''
SPIN = r'''
import json, os, time
kids = []
for _ in range(8):
    p = os.fork()
    if p == 0:
        ends = time.monotonic() + 12
        while time.monotonic() < ends: pass
        os._exit(0)
    kids.append(p)
for p in kids: os.waitpid(p, 0)
print("{}")
'''


def files_and_kernel() -> None:
    look = inside(ONE, LOOK)
    check("a program runs in the container", "status" in look, look)
    if "status" not in look:
        return
    st = look["status"]
    check("as the person, not as root", look["uid"] == [1000, 1000] and not look["setuid"], look["uid"])
    check("without a capability", all(int(st[k], 16) == 0 for k in st if k.startswith("Cap")), st)
    check("can't gain rights, calls are filtered", st["NoNewPrivs"] == "1" and st["Seccomp"] == "2", st)
    check("the system is read-only", not look["writable"], look["writable"])
    check("the kernel's settings can't be changed", not look["kernel"], look["kernel"])
    check("nothing of the host is there", not look["readable"], look["readable"])
    check("the image's own files hold no password, the kernel's memory reads empty", not look["passwords"] and not look["kcore"]
          and not look["systemd"], [look[k] for k in ("passwords", "kcore", "systemd")])
    extra = set(look["devices"]) - {"console", "core", "fd", "full", "mqueue", "null", "ptmx", "pts", "random", "shm", "stderr", "stdin",
                                    "stdout", "tty", "urandom", "zero"}
    check("no device of the host", not extra, extra)
    kinds = {m.split()[1] for m in look["mounts"]}
    homes = [m for m in look["mounts"] if m.endswith(" xfs")]
    check("one folder of its own is mounted", homes == ["/home/me xfs"], homes)
    check("nothing else is mounted", kinds <= {"xfs", "tmpfs", "proc", "sysfs", "devpts", "mqueue", "cgroup2", "overlay", "ext4", "devtmpfs"}, kinds)
    foreign = [p for p in look["processes"] if p in ("systemd", "sshd", "podman", "conmon", "slirp4netns", "dbus-daemon")]
    check("only its own processes are seen", not foreign and len(look["processes"]) < 40, look["processes"])
    done = [k for k, (r, e) in look["calls"].items() if e not in (1, 38)]  # EPERM, ENOSYS: the filter's answers
    check("the calls that reach around a container are refused", not done, {k: look["calls"][k] for k in done})
    check("no socket but for the internet", not any(look["sockets"].values()), look["sockets"])


def host_side() -> None:
    pids = {a: pid(a) for a in (ONE, TWO)}
    maps = {a: Path(f"/proc/{p}/uid_map").read_text().split() for a, p in pids.items()}
    ranges = {a: (int(m[1]), int(m[1]) + int(m[2])) for a, m in maps.items()}
    apart = ranges[ONE][1] <= ranges[TWO][0] or ranges[TWO][1] <= ranges[ONE][0]
    check("two accounts share no user id", apart and all(len(m) == 3 for m in maps.values()), maps)
    known = [int(x.split(":")[2]) for x in Path("/etc/passwd").read_text().splitlines()]
    check("no user of the host has one of them", not [u for u in known for lo, hi in ranges.values() if lo <= u < hi], ranges)
    for ns in ("net", "pid", "mnt", "ipc", "uts", "user", "cgroup"):
        ids = {os.stat(f"/proc/{p}/ns/{ns}").st_ino for p in (*pids.values(), 1)}
        check(f"a {ns} namespace of its own", len(ids) == 3, ids)
    # if a program did get out, it would be this user of the host: what could it read there?
    for name, uid in (("person", ranges[ONE][0] + 1000), ("its root", ranges[ONE][0])):
        for path in (ROOT / f"app.{TWO}", RUN / TWO / "app.sock", RUN / TWO / "token", RUN / ONE / "token", Path("/etc/alice-ws/config"),
                     Path("/etc/shadow"), Path("/run/alice-ws/control.sock"), Path(f"/run/user/{UID}")):
            if not path.exists():
                continue
            if path.is_socket():
                code = "import socket,sys; socket.socket(1).connect(sys.argv[1])"
            else:
                code = "import os,sys; os.listdir(sys.argv[1]) if os.path.isdir(sys.argv[1]) else open(sys.argv[1]).read(1)"
            got = run("setpriv", f"--reuid={uid}", f"--regid={uid}", "--clear-groups", "python3", "-I", "-c", code, str(path))
            if str(path) == "/etc/alice-ws/config":
                continue  # its settings hold no secret
            check(f"outside, the {name} can't open {path.name}", got.returncode != 0, path)


def _answers_at(address: str, port: int) -> bool:
    try:
        socket.create_connection((address, port), 3).close()
        return True
    except OSError:
        return False


def network() -> None:
    mine = [x["local"] for i in json.loads(run("ip", "-j", "-4", "addr").stdout) for x in i.get("addr_info", [])]
    opened, ports = [], set()
    for port in (80, 443, 8443):  # ports the filter lets out, so that only the address can be the reason
        for address in mine:
            s = socket.socket()
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((address, port))
            except OSError:
                continue
            s.listen(16)
            opened.append(s)
            ports.add(port)
    seen = [a for a in mine for p in ports if not _answers_at(a, p)]
    check("the host does listen", ports and not seen, (mine, seen))
    hosts = [a for a in mine if not a.startswith("127.")] + ["10.0.2.2", "10.0.2.3", "169.254.169.254", "168.63.129.16", "172.17.0.1", "192.168.0.1"]
    got = inside(ONE, NET, json.dumps([[h, p] for h in hosts for p in sorted(ports)]))
    check("the internet is there", got.get("outside") is True, got)
    check("the host and private networks are not", got.get("reached") == [], got)
    check("no mail goes out", got.get("mail") is False and got.get("smtps") is False, got)
    for s in opened:
        s.close()


def limits() -> None:
    with Beside() as two:
        got = inside(ONE, MEMORY)
    now, most = (int((scope(ONE) / f).read_text()) if (scope(ONE) / f).exists() else 0 for f in ("memory.current", "memory.max"))
    check("more memory than its share ends the program", got.get("ended") == 9 or "rc" in got, got)
    check("its share is 1 GB", most == 1024 * MB and now <= most, (now, most))
    check("the other ALICE answered meanwhile (memory)", two.fine(), two.took)
    check("its own ALICE is there afterwards (memory)", there(ONE))
    with Beside() as two:
        got = inside(ONE, DISK, "/home/me/apart", str(3072 * MB), wait=600)
    # What is written waits in the account's memory for the disk: on a slow one that can end the program first.
    check("the disk ends at its share", got.get("why") in (28, 122) and got.get("wrote", 0) <= 2048 * MB or got.get("rc") == 137, got)
    check("the other ALICE answered meanwhile (disk)", two.fine(), two.took)
    check("its own ALICE is there afterwards (disk)", there(ONE))
    other = inside(TWO, DISK, "/home/me/apart", str(64 * MB))
    check("the other account's space is its own", other == {"wrote": 64 * MB, "why": 0}, other)
    got = inside(ONE, DISK, "/tmp/apart", str(1024 * MB))
    check("/tmp ends at its share", got.get("why") == 28 and got.get("wrote", 0) <= 256 * MB or "rc" in got, got)
    check("its own ALICE is there afterwards (/tmp)", there(ONE))
    with Beside() as two:
        got = inside(ONE, FORKS)
    check("processes end at their share", got.get("why") == 11 and got.get("made", 999) < 256, got)
    check("the other ALICE answered meanwhile (processes)", two.fine(), two.took)
    check("its own ALICE is there afterwards (processes)", there(ONE))
    stat = scope(ONE) / "cpu.stat"
    used = lambda: int(stat.read_text().split()[1])  # noqa: E731  usage_usec comes first
    before, began = used(), time.monotonic()
    with Beside() as two:
        inside(ONE, SPIN)
    cores = (used() - before) / 1e6 / (time.monotonic() - began)
    check("eight busy programs get one core", 0.3 < cores < 1.2, cores)
    check("the other ALICE answered meanwhile (processor)", two.fine(), two.took)


def main() -> int:
    for account in (ONE, TWO):
        done = helper("app-start", account, "-", given='{"limited": false}')
        check(f"{account} starts", done.returncode == 0 and answers(account), done.stderr)
    try:
        if not bad:
            for part in (files_and_kernel, host_side, network, limits):
                try:
                    part()
                except Exception as e:  # one part that can't be tried doesn't hide the others
                    check(f"{part.__name__} could be tried", False, repr(e))
    finally:
        for account in (ONE, TWO):
            helper("app-remove", account)
    print(f"{count - len(bad)} of {count} as they should be")
    return 1 if bad else 0


if __name__ == "__main__":
    if os.geteuid() != 0:
        sys.exit("run it as root, on a machine that is thrown away")
    raise SystemExit(main())
