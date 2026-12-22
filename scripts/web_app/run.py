"""ALICE Lumière in the browser, whole and on this machine alone: the account server with its web address, one account
that is signed in, and that person's own ALICE behind it with the demo of scripts/ui_shots_server.py (a scripted model, a
small project). For looking at the page, for pictures of it beside the desktop app's, and for trying the way in.

    python scripts/web_app/run.py [--port N] [--real]

The first line it prints is JSON:

    {"url": ..., "cookie": {"name": ..., "value": ...}, "desktop_url": ..., "sign_in": {"address": ..., "codes": ...}}

url is the web page, for a browser that has the cookie; desktop_url the ordinary app with the same demo. Without the cookie
url leads through the sign-in: use the address, and read the code from the file `codes` names, because no mail is sent.
SHOTS_LANG picks the language. --real runs the ALICE that the server would run (no demo, no model). It runs until it is
stopped. Everything is plain http on 127.0.0.1, which only this script can set up (alice/account/settings.py Web)."""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
STATE = Path(tempfile.mkdtemp(prefix="alice-web-"))
os.environ["ALICE_HOME"] = str(STATE / "server")
LANG = os.environ.get("SHOTS_LANG", "en")
SHOTS = {"SHOTS_DEMO": "1", "SHOTS_KASA": os.environ.get("SHOTS_KASA", "1"), "SHOTS_LANG": LANG}
ADDRESS = "ada@example.com"

from alice import cloud  # noqa: E402
from alice.account import api, crypto, link, mailer, settings, store, web, webapps  # noqa: E402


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
    """webapps.web_app_command(), with the demo in place of an empty ALICE."""
    _command, env = webapps.web_app_command(account, root, path, token, lang)
    env.update(SHOTS, SHOTS_SOCKET=str(path), SHOTS_HOME=env["ALICE_HOME"], SHOTS_WORK=env["HOME"])
    Path(env["ALICE_HOME"]).mkdir(parents=True, exist_ok=True)
    return [sys.executable, str(ROOT / "scripts" / "ui_shots_server.py")], env


def account_server(port: int, launch: webapps.Launch) -> tuple[api.AccountAPI, object]:
    root = STATE / "server"
    accounts = store.AccountStore(root / "server" / "accounts.sqlite3", os.urandom(32))
    mail = settings.Mail("mail.invalid", 465, "", "", "alice@example.com")
    conf = settings.Settings(max_accounts=0, mail=mail)
    server = api.AccountAPI(accounts, crypto.DeviceKeys.generate().public, settings=conf,
                            on_signup=lambda account: cloud.add_account(account, root))
    httpd = api.make_server(server, port=port)
    port = httpd.server_address[1]
    # Two names for this machine stand for the two addresses: the app at 127.0.0.1, the account page at localhost.
    server.settings = settings.Settings(max_accounts=0, mail=mail, web=settings.Web(f"http://127.0.0.1:{port}"))
    server.links = link.Links(server, server.settings, mail=mailer.Mailer(mail, smtp=Mail(STATE / "code.txt")))
    server.app_root = root
    server.web = web.Web(server, server.settings.web, root, f"http://localhost:{port}",
                         webapps.WebApps(root, launch=launch))
    server.web.cloud = lambda browser, live: None  # no cloud cores here: the page shows none, as the demo's desktop
    server.web.apps.begin()
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return server, httpd


def signed_in(server: api.AccountAPI) -> dict[str, str]:
    """An account for ADDRESS, and a browser signed in to it."""
    who = store.Identity("email", server.store.subject("email", mailer.same(ADDRESS)), mailer.hint(ADDRESS))
    account, _tokens = server.make_account(None, "", "web", "127.0.0.1", identities=[who])
    _browser, secret = server.web.browsers.sign_in(account, "email", "Demo", True, LANG, "127.0.0.1", who)
    return {"name": server.web.cookie, "value": secret}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.partition("\n\n")[0])
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--real", action="store_true", help="the ALICE a server runs, without the demo and its model")
    options = ap.parse_args()
    signal.signal(signal.SIGTERM, lambda *_a: sys.exit(0))
    server, httpd = account_server(options.port, webapps.web_app_command if options.real else demo_command)
    desktop = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "ui_shots_server.py")], stdout=subprocess.PIPE,
                               text=True, env={**os.environ, **SHOTS, "SHOTS_HOME": str(STATE / "desktop"),
                                               "SHOTS_WORK": str(STATE / "desktop-work")})
    try:
        cookie = signed_in(server)
        print(json.dumps({"url": server.settings.web.origin + "/", "cookie": cookie,
                          "desktop_url": (desktop.stdout.readline() if desktop.stdout else "").strip(),
                          "sign_in": {"address": ADDRESS, "codes": str(STATE / "code.txt")}, "state": str(STATE)}), flush=True)
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.shutdown()
        server.web.apps.stop()
        desktop.terminate()
        server.store.close()


if __name__ == "__main__":
    main()
