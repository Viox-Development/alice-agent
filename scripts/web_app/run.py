"""ALICE Lumière in the browser, whole and on this machine alone: the account server with ALICE at /lumiere, one account
that is signed in, and that person's own ALICE behind it with the demo of scripts/ui_shots_server.py (a scripted model, a
small project). For looking at the page, for pictures of it beside the desktop app's, and for trying the way in. An account
that is made on the page gets the same scripted model and nothing else: it is as empty as a real new one.

    python scripts/web_app/run.py [--port N] [--real] [--https]

The first line it prints is JSON:

    {"url": ..., "cookie": {"name": ..., "value": ...}, "desktop_url": ..., "sign_in": {"address": ..., "codes": ..., "backup": [...]}}

url is the web page, for a browser that has the cookie; desktop_url the ordinary app with the same demo. Without the cookie
url leads through the sign-in: use the address, read the code from the file `codes` names, because no mail is sent, and
take one of the backup codes for the second step.
--https: at https://alicelabs.app on port 443, as the server has it, with the cookies it has there, with passkeys and with
a made-up site of three pages around it. The machine has to take that name for itself (/etc/hosts: 127.0.0.1) and let this
script have the port;
"ca" in the JSON is the certificate that a browser has to trust, made for this run.
SHOTS_LANG picks the language. --real runs the ALICE that the server would run (no demo, no model). It runs until it is
stopped. Without --https everything is plain http on 127.0.0.1, which only this script can set up (alice/account/settings.py Web)."""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.temp_folders import script_folder  # noqa: E402

STATE = script_folder("alice-web-")
os.environ["ALICE_HOME"] = str(STATE / "server")
LANG = os.environ.get("SHOTS_LANG", "en")
SHOTS = {"SHOTS_DEMO": "1", "SHOTS_KASA": os.environ.get("SHOTS_KASA", "1"), "SHOTS_LANG": LANG, "SHOTS_STREAM": "1"}
HOST = "alicelabs.app"  # --https
ADDRESS = "ada@example.com"
BACKUP = [f"DEMO{n}-CODES" for n in "ABCDEFGHJK"]  # the second step: without --https no passkey works
SEEDED: set[str] = set()  # whose ALICE has the made-up day of ui_compare_demo.py
WORK, NOW = STATE / "work", time.time()  # the same folder and the same day for both, so their pictures can be compared

from alice import cloud  # noqa: E402
from alice.account import api, crypto, link, mailer, passkeys, settings, store, web, webapps  # noqa: E402
from scripts import ui_compare_demo  # noqa: E402


class Mail:
    """Stands in for the mail server: the code goes into a file."""

    def __init__(self, file: Path):
        self.file = file

    def __call__(self) -> Mail:
        return self

    def send_message(self, message, from_addr="", to_addrs=()) -> None:
        self.file.write_text(message.get_content(), encoding="utf-8")

    def quit(self) -> None:
        pass


def demo_command(account: str, root: Path, path: Path, token: str, lang: str) -> tuple[list[str], dict[str, str]]:
    """webapps.process_command(), with the demo in place of an empty ALICE."""
    _command, env = webapps.process_command(account, root, path, token, lang)
    home, seeded = Path(env["ALICE_HOME"]), account in SEEDED
    work = WORK if seeded else home.parent / "work"
    env.update(SHOTS, SHOTS_SOCKET=str(path), SHOTS_HOME=str(home), SHOTS_WORK=str(work), **({} if seeded else {"SHOTS_NAME": ""}))
    if not (home / "config.toml").exists():
        if seeded:
            ui_compare_demo.seed(home, WORK, LANG, NOW)
        home.mkdir(parents=True, exist_ok=True)
        (home / "config.toml").write_text(f'[ui]\nlanguage = "{LANG if seeded else lang}"\n', encoding="utf-8")
        if not seeded:  # as web_host.build() leaves a new one: the setup opens
            (home / "setup.json").write_text(json.dumps({"wizard": "pending", "lang": lang}), encoding="utf-8")
    return [sys.executable, str(ROOT / "scripts" / "ui_shots_server.py")], env


def certificate(folder: Path) -> tuple[str, str, str]:
    """(authority, certificate, key) for that name, for this run alone: an authority of its own, whose key is
    forgotten at once, so that a browser that is told to trust it has a page without a certificate error."""
    from datetime import datetime, timedelta, timezone

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    def name(text: str) -> x509.Name:
        return x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, text)])

    def make(subject: str, public: Any, extensions: list[tuple[Any, bool]]) -> bytes:
        now = datetime.now(timezone.utc)
        made = (x509.CertificateBuilder().subject_name(name(subject)).issuer_name(name("ALICE demo")).public_key(public)
                .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(hours=1)).not_valid_after(now + timedelta(days=2)))
        for extension, critical in extensions:
            made = made.add_extension(extension, critical)
        return made.sign(authority, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)

    authority, own = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    files = folder / "ca.pem", folder / "cert.pem", folder / "key.pem"
    files[0].write_bytes(make("ALICE demo", authority.public_key(), [
        (x509.BasicConstraints(ca=True, path_length=0), True),
        (x509.SubjectKeyIdentifier.from_public_key(authority.public_key()), False)]))
    files[1].write_bytes(make(HOST, own.public_key(), [
        (x509.SubjectAlternativeName([x509.DNSName(HOST)]), False), (x509.BasicConstraints(ca=False, path_length=None), True),
        (x509.AuthorityKeyIdentifier.from_issuer_public_key(authority.public_key()), False),
        (x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), False)]))
    files[2].write_bytes(own.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return str(files[0]), str(files[1]), str(files[2])


def made_up_site(folder: Path) -> Path:
    """The public site's place, held by three plain pages."""
    page = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{t}</title><meta name="viewport" content="width=device-width">'
            '<link rel="stylesheet" href="/static/site.css"><script src="/static/site.js"></script></head><body><h1>{t}</h1><p>{p}</p></body></html>')
    pages = {"index.html": ("ALICE Labs", 'A made-up site. <a id="to-lumiere" href="/lumiere">ALICE Lumière</a>'),
             "lumiere/index.html": ("ALICE Lumière", '<a id="open" href="/lumiere/signin">Open in the browser</a> <a href="/lumiere/jobs">Jobs</a>'),
             "lumiere/jobs/index.html": ("Jobs", '<a href="/lumiere">Back</a>')}
    for name, (title, text) in pages.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(page.format(t=title, p=text), encoding="utf-8")
    (folder / "static").mkdir(exist_ok=True)
    (folder / "static" / "site.css").write_text("body { font: 18px/1.5 system-ui; max-width: 40rem; margin: 15vh auto; padding: 0 1rem }", encoding="utf-8")
    (folder / "static" / "site.js").write_text('document.documentElement.dataset.site = "1";', encoding="utf-8")
    return folder


def around(httpd: Any, site: web.Web) -> None:
    """What Caddy does on a server (scripts/deploy_oracle.sh): the site's files at every address that isn't ALICE's or the account's."""
    from alice.account import web_rules

    ours, folder = httpd.RequestHandlerClass._run, site.conf.site
    kinds = {".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript"}

    def run(h: Any) -> None:
        path = h.path.partition("?")[0]
        under = path == "/lumiere" or (path.startswith("/lumiere/") and path.split("/")[2] not in ("app", "download", "features", "jobs", "releases"))
        if under or path == "/account" or path.startswith(("/account/", "/v1/", "/.well-known/")):
            return ours(h)
        file = (folder / path.lstrip("/")).resolve()
        file = file / "index.html" if file.is_dir() else file
        found = file.is_file() and file.is_relative_to(folder.resolve())
        body = file.read_bytes() if found else b"not found"
        h.send_response(200 if found else 404)
        for name, value in {"Content-Type": kinds.get(file.suffix, "text/plain"), "Content-Length": str(len(body)), "Cache-Control": "no-cache",
                            "Content-Security-Policy": web_rules.site_policy(site.conf.origin), "Cross-Origin-Opener-Policy": "same-origin"}.items():
            h.send_header(name, value)
        h.end_headers()
        h.wfile.write(body)

    httpd.RequestHandlerClass.do_GET = run


def account_server(port: int, launch: webapps.Launch, pair: tuple[str, str] = ("", "")) -> tuple[web.Web, Any]:
    """pair: certificate and key, for https at that name."""
    root = STATE / "server"
    accounts = store.AccountStore(root / "server" / "accounts.sqlite3", os.urandom(32))
    mail = settings.Mail("mail.invalid", 465, "", "", "alice@example.com")
    conf = settings.Settings(max_accounts=0, mail=mail)
    server = api.AccountAPI(accounts, crypto.DeviceKeys.generate().public, settings=conf,
                            on_signup=lambda account: cloud.add_account(account, root))
    httpd = api.make_server(server, "127.0.0.1", 443 if pair[0] else port, *pair)
    port = httpd.server_address[1]
    own = settings.Web(f"https://{HOST}" if pair[0] else f"http://127.0.0.1:{port}", site=made_up_site(STATE / "site"))
    server.settings = settings.Settings(max_accounts=0, mail=mail, web=own)
    if pair[0]:
        server.passkeys = passkeys.Passkeys(server, HOST)
    server.links = link.Links(server, server.settings, HOST if pair[0] else "", mail=mailer.Mailer(mail, smtp=Mail(STATE / "code.txt")))
    server.app_root = root
    server.web = site = web.Web(server, own, root, webapps.WebApps(root, runner=webapps.Process(root, launch)))
    site.cloud = lambda browser, live: None  # no cloud cores here: the page shows none, as the demo's desktop
    site.apps.begin()
    site.push.begin()
    around(httpd, site)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return site, httpd


def signed_in(site: web.Web) -> dict[str, str]:
    """An account for ADDRESS, and a browser signed in to it."""
    server = site.api
    who = store.Identity("email", server.store.subject("email", mailer.same(ADDRESS)), mailer.hint(ADDRESS))
    account, _tokens = server.make_account(None, "", "web", "127.0.0.1", identities=[who])
    SEEDED.add(account)
    _browser, secret = site.browsers.sign_in(account, "email", "Demo", True, LANG, "127.0.0.1", who, first=True, codes=BACKUP)
    return {"name": site.cookie, "value": secret}


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").partition("\n\n")[0])
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--real", action="store_true", help="the ALICE a server runs, without the demo and its model")
    ap.add_argument("--https", action="store_true", help=f"at https://{HOST}")
    options = ap.parse_args()
    signal.signal(signal.SIGTERM, lambda *_a: sys.exit(0))
    ca, *pair = certificate(STATE) if options.https else ("", "", "")
    site, httpd = account_server(options.port, webapps.process_command if options.real else demo_command, (pair[0], pair[1]))
    ui_compare_demo.seed(STATE / "desktop", WORK, LANG, NOW)
    desktop = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "ui_shots_server.py")], stdout=subprocess.PIPE,
                               text=True, env={**os.environ, **SHOTS, "SHOTS_HOME": str(STATE / "desktop"),
                                               "SHOTS_WORK": str(WORK)})
    try:
        cookie = signed_in(site)
        print(json.dumps({"url": site.conf.origin + "/lumiere", "cookie": cookie,
                          "desktop_url": (desktop.stdout.readline() if desktop.stdout else "").strip(),
                          "sign_in": {"address": ADDRESS, "codes": str(STATE / "code.txt"), "backup": BACKUP}, "state": str(STATE), "ca": ca}), flush=True)
        threading.Event().wait()
    except KeyboardInterrupt:
        pass  # Ctrl+C is how it is stopped
    finally:
        httpd.shutdown()
        site.push.stop()
        site.apps.stop()
        desktop.terminate()
        site.api.store.close()


if __name__ == "__main__":
    main()
