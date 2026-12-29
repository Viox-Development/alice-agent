"""The deploy scripts, checked as text: what a real run on a machine showed must hold stays so."""

import http.client
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tarfile
import threading
import time
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SH = (ROOT / "scripts" / "deploy_oracle.sh").read_text(encoding="utf-8")
SERVER = ROOT / "scripts" / "server"
SETUP = (SERVER / "workspace-setup.sh").read_text(encoding="utf-8")
SITE_SETUP = (SERVER / "site-setup.sh").read_text(encoding="utf-8")
PS1 = (ROOT / "scripts" / "deploy_oracle.ps1").read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="needs bash")
@pytest.mark.parametrize("name", ["deploy_oracle.sh", "server/alice-backup", "server/alice-mail", "server/site-setup.sh", "server/workspace-setup.sh"])
def test_bash_reads_the_scripts(name):
    subprocess.run(["bash", "-n", str(ROOT / "scripts" / name)], check=True)


@pytest.mark.parametrize("name", ["deploy_oracle.sh", "server/alice-backup", "server/alice-mail", "server/site-setup.sh", "server/workspace-setup.sh"])
def test_an_older_bash_reads_the_scripts_too(name):
    """bash 3.2 (macOS) counts the quotes of a here-document inside $( ): one apostrophe there breaks the rest of the file."""
    text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
    for m in re.finditer(r"\$\([^\n]*<<'(\w+)'[^\n]*\n(.*?)\n\1\n", text, re.S):
        odd = [line for line in m[2].splitlines() if line.count("'") % 2]
        assert not odd, f"an apostrophe alone, in {name}: {odd}"


def test_the_backup_comes_before_anything_changes():
    backup = SH.index('step "backup"')
    for later in ('step "packages"', "apt-get update", "useradd", 'point_to "$NEW"'):
        assert backup < SH.rindex(later), later


def test_the_switch_can_go_back():
    switch = SH.index('step "switch"')
    assert SH.index("trap ", switch) < SH.index('point_to "$NEW"')


def test_nothing_is_removed_through_a_variable_that_may_be_empty():
    for args in re.findall(r"\brm -\S+ (?:-- )?([^;|&\n]*)", SH + SITE_SETUP):
        assert not re.search(r"\$(?!\{\w+:\?\})", args), args


def test_the_pc_script_suits_windows_powershell():
    """5.1 reads a file without a BOM in the PC's old code page, and loses double quotes inside an argument."""
    assert PS1.isascii()
    for line in PS1.splitlines():
        if 'Remote "' in line:
            assert '`"' not in line, line
    assert "/tmp/" not in PS1
    assert "[switch]$Web," in PS1 and '" --web"' in PS1 and "WebHost" not in PS1
    assert "/root/alice-site-" in SH and "alice-site-$stamp.tar.gz" in PS1  # the deploy deletes what was sent under this name


LIVE = "/var/lib/alice-site/live"


def new_config(tmp_path, text, want="", most="", web="", site=""):
    """config.toml after the deploy's own program has been over it."""
    program = SH.split("<<'PY'\n")[1].split("\nPY\n")[0]
    assert "public_host" in program
    (tmp_path / "now.toml").write_text(text, encoding="utf-8")
    env = {**os.environ, "NOW": str(tmp_path / "now.toml"), "OUT": str(tmp_path / "out.toml"), "WANT": want, "MOST": most, "WEB": web, "SITE": site}
    said = subprocess.run([sys.executable, "-c", program], env=env, capture_output=True, text=True, check=True).stdout
    return said.strip(), tomllib.loads((tmp_path / "out.toml").read_text(encoding="utf-8"))


def test_a_new_name_keeps_the_old_one_answering(tmp_path):
    first = '[server]\npublic_host = "1-2-3-4.sslip.io"\nmax_accounts = 50\n\n[server.mail]\nhost = "smtp.example.com"\n'
    host, got = new_config(tmp_path, first, want="account.example.com")
    assert host == "account.example.com"
    assert got["server"] == {"public_host": "account.example.com", "former_hosts": ["1-2-3-4.sslip.io"], "max_accounts": 50,
                             "mail": {"host": "smtp.example.com"}}
    text = (tmp_path / "out.toml").read_text(encoding="utf-8")
    assert new_config(tmp_path, text)[1] == got  # the next deploy, without a name
    host, back = new_config(tmp_path, text, want="1-2-3-4.sslip.io")
    assert back["server"]["former_hosts"] == ["account.example.com"]
    assert "former_hosts" not in new_config(tmp_path, "", want="account.example.com", most="5")[1]["server"]


def test_the_browser_version_is_off_until_it_is_asked_for(tmp_path):
    first = '[server]\npublic_host = "example.com"\n\n[server.mail]\nhost = "smtp.example.com"\n'
    assert "web" not in new_config(tmp_path, first, site=LIVE)[1]["server"]
    _host, got = new_config(tmp_path, first, web="1", site=LIVE)
    assert got["server"] == {"public_host": "example.com", "workspace_app_slots": 1000, "web": {"on": True, "site": LIVE},
                             "mail": {"host": "smtp.example.com"}}
    text = (tmp_path / "out.toml").read_text(encoding="utf-8").replace("= 1000", "= 300").replace("[server.web]\n", "[server.web]\nmax_running = 4\n")
    for web in ("", "1"):
        again = new_config(tmp_path, text, web=web)[1]["server"]  # kept
        assert again["web"] == {"on": True, "site": LIVE, "max_running": 4} and again["workspace_app_slots"] == 300
    off = text.replace("on = true", "on = false")
    assert new_config(tmp_path, off)[1]["server"]["web"]["on"] is False
    assert new_config(tmp_path, off, web="1")[1]["server"]["web"]["on"] is True
    assert "site" not in new_config(tmp_path, first, web="1")[1]["server"]["web"]  # no site here


@pytest.mark.parametrize(("before", "former"), [
    ('[server]\npublic_host = "1-2-3-4.sslip.io"\n', ["1-2-3-4.sslip.io"]),
    ('[server]\nformer_hosts = ["1-2-3-4.sslip.io"]\npublic_host = "account.example.com"\nmax_accounts = 1\n',
     ["1-2-3-4.sslip.io", "account.example.com"]),
    ('[server]\nworkspace_app_slots = 1000\nformer_hosts = ["1-2-3-4.sslip.io"]\npublic_host = "account.example.com"\n\n'
     '[server.web]\nhost = "app.example.com"   # a name of its own\nmax_running = 8\n\n[server.mail]\nhost = "smtp.example.com"\n',
     ["1-2-3-4.sslip.io", "account.example.com", "app.example.com"])])
def test_one_run_brings_every_older_layout_to_one_address(tmp_path, before, former):
    host, got = new_config(tmp_path, before, want="example.com", most="50", web="1")
    server = got["server"]
    assert host == server["public_host"] == "example.com" and server["former_hosts"] == former
    assert server["max_accounts"] == 50 and server["workspace_app_slots"] == 1000
    assert server["web"] == {"on": True, **({"max_running": 8} if "max_running" in before else {})}
    assert server.get("mail", {}).get("host") == ("smtp.example.com" if "mail" in before else None)
    text = (tmp_path / "out.toml").read_text(encoding="utf-8")
    assert new_config(tmp_path, text)[1] == got == new_config(tmp_path, text, want="example.com", most="50", web="1")[1]


def test_a_browser_version_with_a_name_of_its_own_moves_without_being_asked(tmp_path):
    text = '[server]\npublic_host = "account.example.com"\nworkspace_app_slots = 9\n[server.web]\nhost = "app.example.com"\n'
    server = new_config(tmp_path, text)[1]["server"]
    assert server["web"] == {"on": True} and server["former_hosts"] == ["app.example.com"]


def in_bash(*parts, args=(), **env):
    return subprocess.run(["bash", "-euo", "pipefail", "-c", "\n".join(parts), "deploy", *args], env={**os.environ, **env}, capture_output=True, text=True)


needs_bash = pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="needs bash")


@needs_bash
def test_the_options(tmp_path):
    read = 'REF=main HOST="" EMAIL="" MAX_ACCOUNTS="" WEB="" SITE=""\nwhile [ $# -gt 0 ]' + SH.split("while [ $# -gt 0 ]")[1].split('\n[ "$(id -u)"')[0]
    show = 'echo "$REF|$HOST|$MAX_ACCOUNTS|$WEB|$SITE"'
    for args, got in [(["--host", "example.com", "--web", "--max-accounts", "50"], "main|example.com|50|1|"), (["--web"], "main|||1|"),
                      (["--site", "/x", "--ref", "a/b"], "a/b||||/x"), ([], "main||||")]:
        assert in_bash(read, show, args=args).stdout.strip() == got
    for args in (["--web-host", "a.example.com"], ["--host"], ["--host", "a b"], ["--max-accounts", "0"]):
        assert in_bash(read, show, args=args).returncode == 2, args


@needs_bash
@pytest.mark.parametrize(("status", "policy", "right"), [
    ("HTTP/2 200", "script-src https://example.com/static/;", True), ("HTTP/2 200", "script-src *;", False), ("HTTP/2 404", "", False), ("", "", False)])
def test_the_last_check_looks_at_what_people_see(status, policy, right):
    part = "answers() {" + SH.split("\nanswers() {")[1].split("\n}\n")[0] + "\n}"
    fake = 'problems=()\nsleep() { :; }\ncurl() { [ -n "$STATUS" ] || return 7; printf \'%s\\r\\ncontent-security-policy: %s\\r\\n\' "$STATUS" "$POLICY"; }'
    done = in_bash(fake, part, 'answers / "script-src https://$HOST/static/;"\necho "${#problems[@]}"', HOST="example.com", STATUS=status, POLICY=policy)
    assert done.stdout.splitlines()[-1] == ("0" if right else "1") and ("/: ok" in done.stdout) == right, done.stderr


# ---------------------------------------------------------------------------------------------------- Caddy
def caddyfile(web, site="", former="", leads=None):
    """What the deploy writes for Caddy. leads: name -> address, for names that lead elsewhere than to this server."""
    part = "SITE_AT=" + SH.split("\nSITE_AT=")[1].split("\ncaddyfile > /etc/caddy")[0]
    part = part.replace('if [ -e "$LIVE/index.html" ]; then SITE_AT=$LIVE; fi', "SITE_AT=$LIVE")
    part = "here=$(address" + SH.split("\nhere=$(address")[1].split("\nSITE_AT=")[0] + "\n" + part
    known = "".join(f"{name}) echo {to};;\n" for name, to in (leads or {}).items())
    start = f'address() {{ case "$1" in {known} *) echo 192.0.2.1;; esac; }}\nsleep() {{ :; }}\n'
    env = {**os.environ, "HOST": "example.com", "FORMER": former, "EMAIL": "", "API_PORT": "8445", "WEB": web, "LIVE": str(site)}
    done = subprocess.run(["bash", "-euo", "pipefail", "-c", start + part + "\necho =====\ncaddyfile"], env=env, capture_output=True,
                          text=True, check=True)
    said, text = done.stdout.split("=====\n")
    return said, text


@needs_bash
def test_one_block_for_the_name_and_one_for_those_from_before():
    said, text = caddyfile("1", LIVE, "old.example.com gone.example.com moved.example.com",
                           {"gone.example.com": "", "moved.example.com": "192.0.2.9"})
    assert "\nexample.com {" in text and "\nold.example.com {" in text and text.count("{") == text.count("}")
    assert "gone.example.com" not in text and "moved.example.com" not in text  # no certificate would come for them
    assert "gone.example.com leads nowhere" in said and "moved.example.com leads to 192.0.2.9" in said
    assert text.count("log {") == 3 == text.count("/preview/")
    assert "old.example.com" not in caddyfile("1", LIVE)[1]
    assert "NoNewPrivileges=yes" in SH.split('"$READY"/alice-api.service <<EOF')[1].split("\nEOF")[0]


CADDY = os.environ.get("CADDY") or shutil.which("caddy")
needs_caddy = pytest.mark.skipif(sys.platform == "win32" or not CADDY, reason="needs caddy")


class Echo(BaseHTTPRequestHandler):
    """alice-api's place: says what reached it."""

    def do_GET(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        out = json.dumps({"path": self.path, "host": self.headers["Host"], "from": self.headers["X-Forwarded-For"], "size": len(body)}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.send_header("Content-Security-Policy", "default-src 'none'; frame-src 'self'")
        self.end_headers()
        self.wfile.write(out)

    do_POST = do_GET

    def log_message(self, *a):
        pass


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Front:
    """Caddy with the deploy's own settings, on other ports and with certificates of its own."""

    def __init__(self, tmp, web, site="", former=""):
        self.api = ThreadingHTTPServer(("127.0.0.1", 0), Echo)
        threading.Thread(target=self.api.serve_forever, daemon=True).start()
        self.port = free_port()
        text = caddyfile(web, site, former)[1].replace("127.0.0.1:8445", f"127.0.0.1:{self.api.server_port}")
        text = text.replace("{\n", f"{{\n\thttp_port {free_port()}\n\thttps_port {self.port}\n\tlocal_certs\n\tskip_install_trust\n"
                                   f"\tstorage file_system {tmp}/store\n", 1)
        (tmp / "Caddyfile").write_text(text, encoding="utf-8")
        self.log = tmp / "log"
        env = {**os.environ, "HOME": str(tmp), "XDG_DATA_HOME": str(tmp), "XDG_CONFIG_HOME": str(tmp)}
        with open(self.log, "wb") as log:
            self.caddy = subprocess.Popen([CADDY, "run", "--config", str(tmp / "Caddyfile"), "--adapter", "caddyfile"], stdout=log, stderr=log, env=env)
        for _ in range(100):
            try:
                self.ask("/v1/server")
                return
            except OSError:
                time.sleep(0.1)
        self.close()
        raise AssertionError(self.log.read_text(encoding="utf-8"))

    def close(self):
        self.caddy.terminate()
        self.caddy.wait(20)
        self.api.shutdown()
        self.api.server_close()

    def ask(self, path, host="example.com", method="GET", body=None, headers=None):
        """(status, headers, body), the path exactly as given."""
        tls = ssl.create_default_context()
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.check_hostname, tls.verify_mode = False, ssl.CERT_NONE
        with socket.create_connection(("127.0.0.1", self.port), 10) as raw, tls.wrap_socket(raw, server_hostname=host) as s:
            lines = [f"{method} {path} HTTP/1.1", f"Host: {host}", "Connection: close", *(f"{k}: {v}" for k, v in (headers or {}).items())]
            if body is not None:
                lines.append(f"Content-Length: {len(body)}")
            s.sendall("\r\n".join(lines).encode() + b"\r\n\r\n")
            try:
                s.sendall(body or b"")
            except OSError:
                pass  # refused before all of it was sent
            got = http.client.HTTPResponse(s, method=method)
            got.begin()
            return got.status, got.headers, got.read()

    def goes(self, path, **more):
        """Who answers: "alice", or the site's text, or where it leads, or the status."""
        status, headers, body = self.ask(path, **more)
        if status in (301, 302, 308):
            return f"{status} {headers['Location']}"
        if headers.get("Content-Security-Policy", "").endswith("frame-src 'self'"):
            assert json.loads(body)["path"] == path
            return "alice"
        return body.decode() if status == 200 else status


def small_site(folder):
    for path, text in {"index.html": "home", "404.html": "nothing here", "lumiere/index.html": "intro", "lumiere/jobs/index.html": "jobs",
                       "lumiere/releases/1.0.0/index.html": "one", "models/index.html": "models", "static/site.css": "css " * 400,
                       ".well-known/security.txt": "contact", ".hidden": "no", "v1/index.html": "never", "account/index.html": "never"}.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text, encoding="utf-8")
    return folder


@needs_caddy
def test_who_answers_what_with_a_site_and_the_browser_version(tmp_path):
    front = Front(tmp_path, "1", small_site(tmp_path / "live"), "old.example.com")
    try:
        for path in ("/lumiere", "/lumiere/", "/lumiere?x=1", "/lumiere/chat/a1", "/lumiere/api/state", "/lumiere/static/app.js", "/lumiere/jobsx",
                     "/lumiere/preview/abcdefgh12/a%2Fb/c", "/account", "/account/", "/account?next=1", "/account/v1/devices", "/account/page/x.css",
                     "/v1", "/v1/server", "/v1/vaults/a%2Fb", "/.well-known/assetlinks.json"):
            assert front.goes(path) == "alice", path
        for path, text in {"/": "home", "/?a=1": "home", "/models": "models", "/lumiere/jobs": "jobs", "/lumiere/jobs?x": "jobs",
                           "/lumiere/releases/1.0.0": "one", "/.well-known/security.txt": "contact"}.items():
            assert front.goes(path) == text, path
        for path, to in {"/models/": "/models", "/models/?a=//evil.example": "/models", "/lumiere/jobs/": "/lumiere/jobs",
                         "/lumiere/releases/1.0.0/": "/lumiere/releases/1.0.0"}.items():
            assert front.goes(path) == f"301 {to}", path
        # Written in another way it isn't alice-api's, and nothing leads to another host or out of the folder.
        for path in ("//evil.example/", "//evil.example/%2e%2e/", "/\\evil.example/", "/%5cevil.example/", "/%2fevil.example/", "/models//", "/nothing",
                     "/LUMIERE/api/state", "/Account", "/accounts", "/v1x", "/V1/server", "/%76%31/server", "/passkeys", "/privacy", "/lumiere/jobs/../api/state",
                     "/lumiere/jobs/%2e%2e/api/state", "/x/../v1/index.htm", "/.hidden", "/%2ehidden", "/x/../.hidden", "/static/../.hidden",
                     "/../../../../etc/passwd", "/%2e%2e/%2e%2e/%2e%2e/%2e%2e/etc/passwd", "/..%2f..%2f..%2fetc/passwd", "/static/", "/static",
                     "/.well-known/", "/.well-known/other", "/.well-known/security.txt/", "/stat*/site.css", "/index.htm%00l"):
            got = front.goes(path)
            assert got in ("301 /static",) if path == "/static/" else got in (404, 400), (path, got)
        # What alice-api would not know either: it reads the address as it was sent.
        for path in ("/lumiere/../account/x", "/lumiere//api/state", "/lumiere/%2e%2e/", "/lumiere/jobs%2f..%2fapi/state", "/v1/../lumiere/jobs"):
            assert front.goes(path) == "alice", path

        status, headers, body = front.ask("/nothing", headers={"If-None-Match": "*", "Range": "bytes=0-1"})
        assert (status, body) == (404, b"nothing here") and headers["Cache-Control"] == "no-cache" and "Etag" not in headers
        for path, keep in {"/": "no-cache", "/models": "no-cache", "/nothing": "no-cache", "/static/none.css": "no-cache",
                           "/static/site.css": "public, max-age=300, must-revalidate"}.items():
            headers = front.ask(path)[1]
            assert headers.get_all("Cache-Control") == [keep], path
            policy = headers["Content-Security-Policy"]
            assert "script-src https://example.com/static/;" in policy and "script-src https://example.com/static/ 'unsafe" not in policy
            assert headers["Strict-Transport-Security"] == "max-age=31536000" and headers["X-Content-Type-Options"] == "nosniff"
            assert headers["Cross-Origin-Opener-Policy"] == headers["Cross-Origin-Resource-Policy"] == "same-origin"
            assert headers["Referrer-Policy"] == "strict-origin-when-cross-origin" and "camera=()" in headers["Permissions-Policy"]
            assert "Server" not in headers
        packed = front.ask("/static/site.css", headers={"Accept-Encoding": "gzip"})[1]
        assert packed["Content-Encoding"] == "gzip"
        tag = front.ask("/static/site.css")[1]["Etag"]
        assert front.ask("/static/site.css", headers={"If-None-Match": tag})[0] == 304
        assert front.ask("/models", method="HEAD")[0] == 200 and front.ask("/models", method="POST", body=b"x")[0] in (404, 405)

        for path, size, status in [("/lumiere/api/file", 32 << 20, 200), ("/lumiere/api/file", 34 << 20, 413), ("/account/v1/x", 4 << 20, 200),
                                   ("/account/v1/x", 6 << 20, 413), ("/lumiere/connect/x", 6 << 20, 413), ("/v1/x", 6 << 20, 413)]:
            got, _headers, body = front.ask(path, method="POST", body=b"0" * size)
            assert got == status or (status == 413 and got in (400, 502)), (path, size, got)
            assert status == 413 or json.loads(body)["size"] == size
        told = json.loads(front.ask("/v1/x", headers={"X-Forwarded-For": "203.0.113.9"})[2])
        assert told["from"] == "127.0.0.1" and told["host"] == "example.com"
        headers = front.ask("/lumiere")[1]
        assert headers["Strict-Transport-Security"] and "Referrer-Policy" not in headers  # alice-api's own business
        assert front.ask("/account")[1]["Referrer-Policy"] == "no-referrer"

        for path in ("/", "/privacy", "/account", "/account/v1/x", "/passkeys", "/v1/server"):
            assert front.goes(path, host="old.example.com") == "alice", path
        for path in ("/lumiere", "/models", "/static/site.css", "/accounts", "/.hidden"):
            assert front.goes(path, host="old.example.com") == 404, path

        front.api.shutdown()
        front.api.server_close()
        assert front.ask("/lumiere/preview/secretkey123/p/i.html?token=hidden42", headers={"Cookie": "a=cookie77"})[0] == 502
        for path in ("/lumiere/memory/Health/note77.md", "/lumiere/chat/chat77", "/lumiere/focus/w:chat77", "/lumiere/scenes/chat77?x=1"):
            assert front.ask(path)[0] == 502
        assert front.goes("/models") == "models"
        time.sleep(0.5)
        log = front.log.read_text(encoding="utf-8")
        assert "/lumiere/preview/" in log and "/account" in log
        assert "/lumiere/memory/" in log and "/lumiere/chat/" in log  # which page, not what it showed
        assert not re.search("note77|chat77|secretkey123|abcdefgh12|hidden42|cookie77|evil[.]example/%2e%2e/[?]", log)
    finally:
        front.close()


@needs_caddy
def test_who_answers_what_while_the_browser_version_is_off(tmp_path):
    front = Front(tmp_path, "", small_site(tmp_path / "live"))
    try:
        for path, who in {"/": "home", "/lumiere": "intro", "/lumiere/": "301 /lumiere", "/lumiere/jobs": "jobs", "/lumiere/api/state": 404,
                          "/passkeys": 404, "/passkeys/x.js": 404, "/passkeysx": 404, "/account": "alice", "/v1/x": "alice"}.items():
            assert front.goes(path) == who, path
    finally:
        front.close()


@needs_caddy
@pytest.mark.parametrize("web", ["1", ""])
def test_who_answers_what_without_a_site(tmp_path, web):
    front = Front(tmp_path, web)
    try:
        for path, who in {"/": "302 /lumiere" if web else "302 /account", "/lumiere": "alice" if web else 404, "/lumiere/jobs": 404,
                          "/models": 404, "/models/": 404, "/privacy": 404, "/static/site.css": 404, "//evil.example/": 404,
                          "/passkeys": 404 if web else "alice", "/account": "alice"}.items():
            assert front.goes(path) == who, path
    finally:
        front.close()


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="needs bash")
@pytest.mark.parametrize(("leads_to", "config", "goes_on"), [
    ("192.0.2.1", True, True), ("192.0.2.9", True, False), ("", True, False), ("192.0.2.1", False, True)])
def test_a_new_name_must_lead_to_this_server_first(tmp_path, leads_to, config, goes_on):
    check = "# A new name" + SH.split("# A new name")[1].split("\nfind /root")[0]
    if config:
        (tmp_path / "config.toml").write_text('[server]\npublic_host = "old.example.com"\n', encoding="utf-8")
    names = tmp_path / "getent"
    names.write_text(f"""#!/bin/sh
case "$2" in old.example.com) echo "192.0.2.1 STREAM";; *) [ -n "{leads_to}" ] && echo "{leads_to} STREAM";; esac
""", encoding="utf-8")
    names.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "CFG": str(tmp_path / "config.toml"),
           "HOST": "account.example.com"}
    done = subprocess.run(["bash", "-euo", "pipefail", "-c", check + "\necho went on"], env=env, capture_output=True, text=True)
    assert ("went on" in done.stdout) == goes_on and (done.returncode == 0) == goes_on
    assert goes_on or "Nothing was changed." in done.stderr


# ------------------------------------------------------------------------------------------------- the public site
posix = pytest.mark.skipif(sys.platform == "win32", reason="runs on the server")


@pytest.fixture
def site(tmp_path):
    """scripts/server/alice-site, with its three folders in a temporary one and a tiny site to build."""
    loader = importlib.machinery.SourceFileLoader("alice_site", str(SERVER / "alice-site"))
    tool = importlib.util.module_from_spec(importlib.util.spec_from_loader("alice_site", loader))
    loader.exec_module(tool)
    tool.sources, tool.work, tool.live = tmp_path / "opt", tmp_path / "work", tmp_path / "site"
    for d in (tool.sources, tool.work, tool.live):
        d.mkdir()
    return tool


FETCH = "import pathlib\npathlib.Path('data').mkdir(exist_ok=True)\npathlib.Path('data/n').write_text('new')\n"
BUILD = """import pathlib, sys
out = pathlib.Path(sys.argv[1])
pages = {"index.html": "<p>" + pathlib.Path("data/n").read_text(), "404.html": "no", "lumiere/index.html": "hello", "static/a.js": "1",
         ".well-known/security.txt": "s", ".notes": "x"}
for name, text in pages.items():
    (out / name).parent.mkdir(parents=True, exist_ok=True)
    (out / name).write_text(text)
"""


def packed(where, **files):
    """A .tar.gz of a source. A value that is a TarInfo goes in as it is."""
    with tarfile.open(where, "w:gz") as tar:
        for name, text in {"./build.py": BUILD, "./fetch.py": FETCH, "./site.toml": "", "./data/n": "sent", **files}.items():
            if isinstance(text, tarfile.TarInfo):
                tar.addfile(text)
            else:
                info = tarfile.TarInfo(name)
                info.size = len(text.encode())
                tar.addfile(info, io.BytesIO(text.encode()))
    return where


def use(tool, archive):
    new = tool.unpack(archive, tool.sources)
    link = tool.sources / "current"
    link.unlink(missing_ok=True)
    link.symlink_to(new.name)
    return new


def rebuilt(tool):
    fetched = tool.fetch(tool.sources, tool.work)
    assert tool.build(tool.sources, tool.work)
    tool.publish(tool.work, tool.live)
    return fetched, (tool.live / "live" / "index.html").read_text(encoding="utf-8")


@posix
def test_the_site_goes_up_and_a_failure_keeps_what_was_there(site, tmp_path, capfd):
    source = use(site, packed(tmp_path / "a.tgz", **{"./.git/config": "x"}))
    assert not (source / ".git").exists()
    assert rebuilt(site) == (True, "<p>new")
    up = site.live / "live"
    first = up.resolve()
    assert sorted(str(f.relative_to(first)) for f in first.rglob("*") if f.is_file()) == [
        ".well-known/security.txt", "404.html", "index.html", "lumiere/index.html", "static/a.js"]
    assert all(f.stat().st_mode & 0o777 == (0o755 if f.is_dir() else 0o644) for f in first.rglob("*"))

    # Nothing to fetch with: the data that came last, also when fetch.py stopped half way.
    (source / "fetch.py").write_text("import pathlib, sys\npathlib.Path('data/n').write_text('half')\nsys.exit(1)", encoding="utf-8")
    old = (first / "index.html").stat().st_mtime_ns
    assert rebuilt(site) == (False, "<p>new")
    second = up.resolve()
    assert second != first and (second / "index.html").stat().st_mtime_ns == old  # the same file: a browser keeps its copy
    # Another source starts with the data that came with it, and a build that ends with an error changes nothing.
    other = use(site, packed(tmp_path / "b.tgz", **{"./fetch.py": "raise SystemExit(1)"}))
    assert rebuilt(site) == (False, "<p>sent")
    assert set(site.live.joinpath("versions").iterdir()) == {second, up.resolve()}  # one older version
    (other / "build.py").write_text("raise SystemExit(1)", encoding="utf-8")
    site.fetch(site.sources, site.work)
    assert not site.build(site.sources, site.work)
    assert (up / "index.html").read_text(encoding="utf-8") == "<p>sent"


@posix
@pytest.mark.parametrize(("page", "says"), [
    ("<script>go()</script>", "a script inside the page"), ('<script type="module">go()</script>', "a script inside"),
    ('<a href="/x" onclick="go()">x</a>', "onclick="), ('<img src="https://evil.example/a.png">', "src= to another address"),
    ('<script src="//evil.example/a.js"></script>', "src= to another address"), ('<img srcset="/a.png 1x, https://evil.example/b 2x">', "srcset="),
    ('<link rel="stylesheet" href="https://evil.example/a.css">', "href= to another"), ('<a href=" java\nscript:go()">x</a>', "href= with code"),
    ("<style>p{}</style>", "<style>"), ('<base href="/x/">', "<base>"), ('<iframe src="/x"></iframe>', "<iframe>"),
    ('<SCRIPT\nTYPE="application/ld+json" SRC="\\\\evil.example/a"></SCRIPT>', "src= to another")])
def test_a_page_with_foreign_or_inline_code_does_not_go_up(site, tmp_path, page, says):
    use(site, packed(tmp_path / "a.tgz"))
    rebuilt(site)
    before = (site.live / "live").resolve()
    (site.work / "src" / "out" / "lumiere" / "index.html").write_text(page, encoding="utf-8")
    with pytest.raises(site.Bad, match=re.escape(says)):
        site.publish(site.work, site.live)
    assert (site.live / "live").resolve() == before and list((site.live / "versions").iterdir()) == [before]


@posix
def test_what_a_page_may_have(site, tmp_path):
    use(site, packed(tmp_path / "a.tgz"))
    rebuilt(site)
    (site.work / "src" / "out" / "index.html").write_text(
        '<link rel="canonical" href="https://example.com/"><script type="application/ld+json">{"a": "<b onclick=x>"}</script>'
        '<script src="/static/a.js" defer></script><p style="color:red">x<a href="https://github.com/">y</a><img src="/static/a.png">', encoding="utf-8")
    site.publish(site.work, site.live)


@posix
def test_only_plain_files_of_the_build_are_taken(site, tmp_path):
    use(site, packed(tmp_path / "a.tgz"))
    rebuilt(site)
    before, out = (site.live / "live").resolve(), site.work / "src" / "out"
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "key").write_text("k", encoding="utf-8")
    for make in (lambda p: p.symlink_to(secret / "key"), lambda p: p.symlink_to(secret), lambda p: os.link(secret / "key", p), os.mkfifo):
        make(out / "extra")
        with pytest.raises(site.Bad):
            site.publish(site.work, site.live)
        (out / "extra").unlink()
    (out / "a b.png").write_text("x", encoding="utf-8")  # Caddy would not find it
    with pytest.raises(site.Bad, match="only letters"):
        site.publish(site.work, site.live)
    (out / "a b.png").unlink()
    (out / "404.html").unlink()
    with pytest.raises(site.Bad, match="404.html is missing"):
        site.publish(site.work, site.live)
    out.rename(site.work / "moved")
    out.symlink_to(site.work / "moved")
    with pytest.raises(site.Bad):
        site.publish(site.work, site.live)
    assert (site.live / "live").resolve() == before


@posix
def test_a_source_stays_in_its_folder(site, tmp_path):
    link, hard = tarfile.TarInfo("./static/x"), tarfile.TarInfo("./static/y")
    link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
    hard.type, hard.linkname = tarfile.LNKTYPE, "./build.py"
    for name, what in {"../out.py": "x", "/abs.py": "x", "./a/../../b": "x", "./a\\b": "x", "C:/x": "x", "./static/x": link, "./static/y": hard,
                       "./new\nline": "x"}.items():
        with pytest.raises(site.Bad):
            site.unpack(packed(tmp_path / "bad.tgz", **{name: what}), site.sources)
    with pytest.raises(site.Bad, match="unpacked"):
        (tmp_path / "no.tgz").write_bytes(b"no archive")
        site.unpack(tmp_path / "no.tgz", site.sources)
    site.MAX_BYTES = 10
    with pytest.raises(site.Bad, match="too large"):
        site.unpack(packed(tmp_path / "big.tgz"), site.sources)
    assert not list(site.sources.iterdir()) and not (tmp_path / "out.py").exists()


def test_the_site_is_built_out_of_sight_of_the_server():
    fetch, build = SITE_SETUP.split('>"$units/alice-site-fetch.service"')[0], SITE_SETUP.split('>"$units/alice-site.service"')[0]
    build = build.split('>"$units/alice-site-fetch.service"')[1]
    for line in ("User=alice-site", "ProtectSystem=strict", "NoNewPrivileges=yes", "MemoryMax=512M", "CapabilityBoundingSet=\n"):
        assert line in fetch  # hardened(), which both have
    assert re.search(r"InaccessiblePaths=.*-/var/lib/alice .*-/etc/alice ", fetch) and build.count("hardened") == 1
    assert "PrivateNetwork=yes" in build and "IPAddressDeny=localhost link-local" in fetch
    # Before Caddy, whose settings depend on it.
    assert SH.index("site-setup.sh\" ${SITE") < SH.index('step "caddy (HTTPS)"')


# ------------------------------------------------------------------------------------------- folders that a service owns
ALICE_BACKUP = (SERVER / "alice-backup").read_text(encoding="utf-8")


def test_root_writes_nothing_into_a_services_own_folder():
    """What is made in there is made by its user; root's settings replace a name there instead of writing to it."""
    for text, home in ((SH, "$HOME_DIR/"), (SETUP, "/var/lib/alice-ws/")):
        text = re.sub(r"\\\n\s*", " ", re.sub(r"^\s*#.*$", "", text, flags=re.M))
        for line in text.splitlines():
            if home in line and not re.search(r"\b(as_alice|runuser -u alice(-ws)?) ", line):
                assert not re.search(r"\b(install|chown|chmod|mkdir|touch|tee|cp)\b[^;]*" + re.escape(home), line), line
                assert not re.search(r">\s*\"?" + re.escape(home), line), line
    mail = (SERVER / "alice-mail").read_text(encoding="utf-8")
    writes = re.findall(r"^.*\bcp\b.* \"\$CFG(?:\.new)?\"(?: *[;&|].*)?$", SH + mail, re.M)
    assert len(writes) == 2 and all("--remove-destination" in w and "mv -T" in w for w in writes)


@needs_bash
def test_the_workspace_users_settings_are_written_by_that_user_twice_alike(tmp_path):
    part = SETUP[SETUP.index("runuser -u alice-ws -- bash"):SETUP.index("\nAS_WS\n") + 7].replace("/var/lib/alice-ws", tmp_path.as_posix())
    old = tmp_path / ".config" / "systemd" / "user" / "alice-ws.slice"  # from an older version
    old.parent.mkdir(parents=True)
    old.write_text("x", encoding="utf-8")
    run = f"cd '{tmp_path.as_posix()}'; runuser() {{ [[ $1 == -u && $2 == alice-ws ]] && shift 3 && \"$@\"; }}\n"
    for _ in range(2):
        subprocess.run(["bash", "-euo", "pipefail", "-c", run + part], check=True)
        assert not old.exists() and "CPUWeight=100" in old.with_name("workspaces.slice").read_text(encoding="utf-8")
        assert (tmp_path / ".config" / "containers" / "containers.conf").read_text(encoding="utf-8").startswith("[containers]\n")


@needs_bash
@pytest.mark.parametrize(("setpriv", "good"), [
    ("echo 400", True), ("echo", False), ("echo 3fffffffff", False), ("return 127", False)])
def test_a_backup_starts_only_when_its_helper_runs_as_it_must(setpriv, good):
    """Without setpriv, or where the capability can't be given, there is no backup and it says so (exit 2)."""
    part = ALICE_BACKUP[ALICE_BACKUP.index("as_alice() {"):ALICE_BACKUP.index("as_person() {")]
    start = f'TEST=0; die() {{ echo "$*" >&2; exit 2; }}; setpriv() {{ {setpriv}; }}\n'
    done = subprocess.run(["bash", "-euo", "pipefail", "-c", start + part + "\nneed_alice; echo on"], capture_output=True, text=True)
    assert (done.returncode, done.stdout) == ((0, "on\n") if good else (2, "")), done.stderr
    assert good or "NO BACKUP WAS MADE" in done.stderr


def test_every_way_to_the_databases_asks_for_the_helper_first():
    for name in ("cmd_backup", "cmd_verify", "cmd_unpack"):
        body = ALICE_BACKUP.split(f"\n{name}() {{\n")[1].split("\n}\n")[0]
        work = min(body.find(x) % 10**6 for x in ("check_archive", "SQLITE_COPY", "work_folder"))
        assert 0 < body.index("need_alice") < work, name


def test_a_night_without_a_backup_is_told_to_whoever_signs_in():
    unit = SH.split('"$UNITS"/alice-backup.service <<\'EOF\'\n')[1].split("\nEOF\n")[0]
    assert 'if [ "$$SERVICE_RESULT" = success ]; then rm -f /etc/motd.d/alice-backup; else echo ' in unit
    after = SH[SH.rindex("\n/usr/local/sbin/alice-backup"):]
    assert after.index("problems+=(") < after.index("${#problems[@]} -gt 0")


# ------------------------------------------------------------------------------------------- podman and new user ids
@needs_bash
@pytest.mark.parametrize(("known", "after", "asked", "ends"), [
    ("both", "both", 0, 0),        # nothing to do: running workspaces stay
    ("first", "both", 1, 0),       # ids added since podman made its namespace
    ("first", "first", 1, 1),      # it stays that way: a clear stop
    ("shifted", "both", 1, 0)])    # there, but not where alice-ws looks for them
def test_podman_learns_of_new_user_ids_only_when_it_must(tmp_path, known, after, asked, ends):
    part = SETUP.split("# podman keeps one user namespace")[1].split("\n# ----")[0]
    maps = {"first": "0 990 1\n1 100000 65536", "both": "0 990 1\n1 100000 65536\n65537 1000000 2048000",
            "shifted": "0 990 1\n1 1000000 2048000\n2048001 100000 65536"}
    for kind in ("uid", "gid"):
        (tmp_path / f"sub{kind}").write_text("someone:900000:65536\nalice-ws:100000:65536\nalice-ws:1000000:2048000\n", encoding="utf-8")
    (tmp_path / "map").write_text(maps[known] + "\n", encoding="utf-8")
    (tmp_path / "next").write_text(maps[after] + "\n", encoding="utf-8")
    start = f"""cd '{tmp_path}'; SUBIDS='{tmp_path}'
app_ids_inner=65537 app_ids_host=1000000 app_slots=1000
log() {{ :; }}
pm() {{ case "$*" in "unshare cat /proc/self/"?id_map) cat map;; "system migrate") echo x >>asked; cp next map;; *) exit 9;; esac; }}
#"""
    done = subprocess.run(["bash", "-euo", "pipefail", "-c", start + part], capture_output=True, text=True)
    assert done.returncode == ends, done.stderr
    assert (len((tmp_path / "asked").read_text().split()) if (tmp_path / "asked").exists() else 0) == asked
    assert ("podman system migrate" in done.stderr) == bool(ends)


def test_a_failed_deploy_takes_the_cloud_workspaces_back_too():
    kept = SH.index("\nkeep_workspaces\n")
    assert kept < SH.index("trap 'set +e; restore_workspaces' EXIT") < SH.index('bash "$NEW/scripts/server/workspace-setup.sh"')
    assert "\n  restore_workspaces" in SH.split("\ngo_back() {")[1].split("\n}\n")[0]
    assert SH.index("\ndrop_workspaces  #") > SH.index('echo "account cores: ok"')
    assert '"$images/$was"' in SETUP  # the image folder to go back to isn't removed


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("bash"), reason="the server is Linux: mv -T is GNU's")
def test_the_workspace_helper_and_images_come_back(tmp_path):
    part = "WSKEEP=" + SH.split("\nWSKEEP=")[1].split("\n# Back to what ran")[0]
    at = tmp_path.as_posix()
    start = f"""
podman() {{ echo "root $*" >> {at}/asked; }}
runuser() {{ shift 3; while [ "$1" != podman ]; do shift; done; shift; case "$1" in ps) echo c1 ;; *) echo "ws $*" >> {at}/asked ;; esac; }}
id() {{ echo 999; }}
systemctl() {{ echo "systemctl $*" >> {at}/asked; }}
RELEASES={at}; UNITS={at}/units
"""
    paths = f"""
WS_HELPER={at}/alice-ws; APP_IMAGES={at}/images
WS_FILES=("$WS_HELPER" "$UNITS/alice-app.socket")
"""
    run = """
echo old > "$WS_HELPER"; chmod +x "$WS_HELPER"
mkdir -p "$APP_IMAGES/aaa" "$APP_IMAGES/bbb" "$UNITS"; ln -s aaa "$APP_IMAGES/current"
keep_workspaces
echo new > "$WS_HELPER"; echo new > "$UNITS/alice-app.socket"; ln -sfn bbb "$APP_IMAGES/next"; mv -T "$APP_IMAGES/next" "$APP_IMAGES/current"
restore_workspaces
cat "$WS_HELPER"; readlink "$APP_IMAGES/current"
[ ! -e "$UNITS/alice-app.socket" ] && [ ! -e "$WSKEEP" ] && echo clean
"""
    done = in_bash(start, part, paths, run)
    assert done.stdout.split() == ["old", "aaa", "clean"], done.stderr
    asked = (tmp_path / "asked").read_text(encoding="utf-8")
    assert "ws tag localhost/alice-ws:previous localhost/alice-ws:latest" in asked and "ws rm -f c1" in asked
