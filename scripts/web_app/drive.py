"""Goes through ALICE on the web as a browser would, over HTTP: signs in, loads both pages and every file they name, asks
everything their scripts ask without being told to, sends a message and reads the answer from the event stream, attaches
a file, opens the project's site, Memory and a file, and changes a setting.

    python scripts/web_app/run.py > /tmp/run.json &   # wait for its first line
    python scripts/web_app/drive.py /tmp/run.json

It prints what it asked and what came back, and ends with an error when something didn't work."""

from __future__ import annotations

import base64
import http.client
import json
import re
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/140.0.0.0 Safari/537.36"
PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1"
STATIC = Path(__file__).resolve().parents[2] / "alice" / "app" / "static"


class Browser:
    """Just enough of one: cookies for each host, the Sec-Fetch headers, no redirects by itself."""

    def __init__(self, url: str):
        self.url = urllib.parse.urlsplit(url)
        self.jar: dict[str, dict[str, str]] = {}
        self.token, self.bad = "", []

    def open(self, method: str, url: str, body: bytes | None = None, site: str = "same-origin", dest: str = "empty",
             agent: str = UA, **headers: Any) -> http.client.HTTPResponse:
        u = urllib.parse.urlsplit(urllib.parse.urljoin(self.url.geturl(), url))
        conn = http.client.HTTPConnection(u.hostname or "", u.port or 80, timeout=20)
        jar = self.jar.setdefault(u.hostname or "", {})
        sent = {"User-Agent": agent, "Accept": "*/*", "Accept-Language": "en", "Sec-Fetch-Site": site, "Sec-Fetch-Dest": dest,
                **({"Cookie": "; ".join(f"{k}={v}" for k, v in jar.items())} if jar and site != "cross-site" else {}),
                **({"Origin": f"{u.scheme}://{u.netloc}"} if method == "POST" else {}),
                **{k.replace("_", "-"): v for k, v in headers.items()}}
        conn.request(method, u.path + ("?" + u.query if u.query else ""), body, sent)
        answer = conn.getresponse()
        for cookie in answer.headers.get_all("Set-Cookie") or []:
            name, _sep, value = cookie.partition(";")[0].partition("=")
            jar[name] = value
        return answer

    def api(self, path: str, data: Any = None) -> tuple[int, Any]:
        headers: dict[str, Any] = {"X_Alice_Token": self.token}
        r = self.open("GET", path, **headers) if data is None else \
            self.open("POST", path, json.dumps(data).encode(), Content_Type="application/json", **headers)
        raw = r.read()
        return r.status, json.loads(raw) if "json" in (r.headers["Content-Type"] or "") else raw

    def say(self, what: str, ok: bool, more: Any = "") -> None:
        print(f"{'ok ' if ok else 'BAD'} {what}{'  ' + str(more) if more != '' else ''}", flush=True)
        if not ok:
            self.bad.append(what)


def sign_in(b: Browser, about: dict[str, Any]) -> None:
    r = b.open("GET", "/", dest="document", site="none")
    b.say("without a session / leads to the sign-in", r.status == 303 and r.headers["Location"] == "/signin")
    b.say("the way in", b.open("GET", "/signin", dest="document").status == 200)
    r = b.open("POST", "/signin/start", b"own=1", dest="document", Content_Type="application/x-www-form-urlencoded")
    account, _sep, link = r.headers["Location"].partition("#")
    b.say("it goes to the account page", r.status == 303 and account.endswith("/account"), account)
    base = account.removesuffix("/account")

    def page(action: str, **data: Any) -> dict[str, Any]:
        r = b.open("POST", f"{base}/v1/link/{action}", json.dumps({"link": link, **data}).encode(), Content_Type="application/json")
        answer = json.loads(r.read())
        if r.status != 200:
            raise SystemExit(f"the account page: {action}: {answer}")
        return answer

    page("open")
    codes = Path(about["sign_in"]["codes"])
    codes.unlink(missing_ok=True)
    page("email", email=about["sign_in"]["address"])
    for _n in range(100):
        if codes.exists() and (found := re.search(r"\b(\d{6})\b", codes.read_text(encoding="utf-8"))):
            break
        time.sleep(0.05)
    second = page("email/code", code=found.group(1))  # type: ignore[union-attr, possibly-undefined]
    b.say("the mailed code alone isn't enough", second["next"] == "second" and "back" not in second)
    page("backup", code=about["sign_in"]["backup"][0])
    back = page("later")["back"]
    r = b.open("GET", back, dest="document", site="same-site")
    b.say("and comes back with a session", r.status == 303 and b.url.hostname in b.jar, "; ".join(
        re.sub(r"=[^;]{20,}", "=…", c) for c in r.headers.get_all("Set-Cookie") or []))
    b.say("the code works once", b.open("GET", back, dest="document", site="same-site").status == 400)


def pages(b: Browser) -> None:
    for name, path, agent in (("index.html", "/", UA), ("m.html", "/m", PHONE)):
        r = b.open("GET", path, dest="document", agent=agent)
        html = r.read().decode()
        b.token = re.search(r'<meta (?:name="alice-token" )?content="([0-9a-f]{64})"', html).group(1)  # type: ignore[union-attr]
        files = sorted(set(re.findall(r'(?:src|href)="(/[^"]+)"|@import url\("([^"]+)"\)', html)))
        files = [x or y for x, y in files]
        for f in list(files):
            if f.endswith(".css"):
                css = b.open("GET", f, dest="style").read().decode()
                files += [urllib.parse.urljoin(f, u) for u in re.findall(r"url\([\"']?([^)\"']+)", css) if not u.startswith("data:")]
        failed = [f for f in set(files) if b.open("GET", f, dest="script").status != 200]
        b.say(f"{path} is {name}, and its {len(set(files))} files are there", r.status == 200 and not failed, failed or "")


def desktop(about: dict[str, Any], path: str) -> int:
    """What the ordinary app with the same demo says to the same question."""
    u = urllib.parse.urlsplit(about["desktop_url"])
    conn = http.client.HTTPConnection(u.hostname or "", u.port, timeout=60)
    conn.request("GET", path, headers={"X-Alice-Token": urllib.parse.parse_qs(u.query)["t"][0]})
    return conn.getresponse().status


def asked(b: Browser, about: dict[str, Any]) -> None:
    """Every GET that the pages' scripts name without an argument: answered as on the desktop, or refused with a reason."""
    scripts = {f for page in ("index.html", "m.html") for f in re.findall(r'src="/static/([^"]+\.js)"', (STATIC / page).read_text(encoding="utf-8"))}
    found: dict[str, set[str]] = {}
    for name in sorted(scripts):
        for m in re.finditer(r'\b(?:api|kasaApi|fetch|acctRead)\(\s*"(/api/[^"?]+(?:\?[^"]*[^="])?)"\s*\)', (STATIC / name).read_text(encoding="utf-8")):
            found.setdefault(m.group(1), set()).add(name)
    for path in sorted(found):
        status, answer = b.api(path)
        there, code = desktop(about, path), answer.get("code", "") if isinstance(answer, dict) and status >= 400 else ""
        b.say(f"GET {path}", status == there or code in ("needs_pc", "server") or path == "/api/push",  # a browser's alone
             
              f"{status} {code}{'' if status == there else f', desktop {there}'}  ({', '.join(sorted(found[path]))})")


def talk(b: Browser, _about: Any) -> None:
    status, state = b.api("/api/state")
    b.say("/api/state", status == 200 and state["place"] == "web", {k: state[k] for k in ("place", "session", "model", "mode")})
    events = b.open("GET", "/api/events")
    b.say("/api/events is open", events.status == 200, events.headers["Content-Type"])
    began = time.monotonic()
    status, answer = b.api("/api/send", {"text": "The date test fails. Can you fix it?"})
    b.say("a message is taken", status == 200 and answer.get("ok"), answer)
    seen: list[str] = []
    text = ""
    while time.monotonic() - began < 90:
        line = events.readline().decode()
        if not line.startswith("data: "):
            continue
        event = json.loads(line[6:])
        kind = str(event.get("type"))
        if kind == "user" and not seen:
            print(f"    the first event came after {time.monotonic() - began:.2f} s")
        seen.append(kind)
        if kind in ("stream_end", "assistant"):
            text = str(event.get("text") or text)
        if kind == "busy" and event.get("value") is False:
            break
    events.close()
    if "tool_end" not in seen:  # run.py --real: nobody gave this one a model
        return print(f"    no answer without a model: {sorted(set(seen))}")
    b.say("the answer came over it", bool(text), f"{len(seen)} events, {sorted(set(seen))}: {text[:60]!r}")
    items = b.api("/api/history")[1]
    b.say("the chat has it", any("days_between" in str(i.get("text")) for i in items if i.get("type") == "assistant"), f"{len(items)} items")


def files(b: Browser, _about: Any) -> None:
    data = bytes(range(256)) * 12_000  # 3 MB, twice through the pieces of attach.js
    half = len(data) // 2
    status, first = b.api("/api/upload", {"name": "sample.bin", "size": len(data), "data": base64.b64encode(data[:half]).decode()})
    status, last = b.api("/api/upload", {"id": first.get("id"), "offset": half, "data": base64.b64encode(data[half:]).decode()})
    b.say("a file of 3 MB goes up", status == 200 and last.get("done") is True, last)


def reach(b: Browser, about: dict[str, Any]) -> None:
    """Notifications, a service, the person's own files and the microphone: each works or says in one line what is missing."""
    status, push = b.api("/api/push")
    b.say("notifications: this server's key", status == 200 and len(push.get("key", "")) == 87 and push["own"], push)
    status, answer = b.api("/api/push", {"action": "on", "subscription": {"endpoint": "https://10.0.0.1/x", "keys": {"p256dh": "x", "auth": "x"}}})
    b.say("an address that is no push service is refused", status == 400, answer.get("error"))
    r = b.open("GET", "/static/push-worker.js", dest="serviceworker")
    b.say("the service worker", r.status == 200 and b'"fetch"' not in r.read(), r.headers["Content-Security-Policy"])
    status, answer = b.api("/api/connect/auth", {"name": "spotify"})
    b.say("Spotify without a client id says so", "SPOTIFY_CLIENT_ID" in answer.get("error", ""), answer)
    r = b.open("GET", "/connect/return?code=x&state=y", dest="document", site="none")
    b.say("a way back that nobody began", r.status == 400, r.status)
    for what, path, action in (("the feeds", "/api/automations/action", "feed_open"), ("the test set", "/api/logs/action", "eval_open"),
                               ("the plugins", "/api/setup/action", "plugin_folder"), ("the weekly report", "/api/notes/action", "report_show")):
        made = b.api(path, {"action": action, "open": True})[1]
        there = urllib.parse.quote(str(made.get("path")))
        status, found = b.api("/api/own/file?path=" + there)
        r = b.open("GET", "/api/own/get?path=" + there, dest="document")
        b.say(f"{what}: on the page, and to download", status == 200 and r.status == 200, (found.get("kind"), r.headers["Content-Disposition"]))
    env = str(Path(about["state"], "nothing"))
    b.say("no other file", b.api("/api/own/file?path=" + urllib.parse.quote(env))[0] == 404)
    status, answer = b.api("/api/transcribe", {"audio": "eA==", "mime": "audio/mp4"})
    b.say("a recording without a key says so", answer.get("code") == "no_key" or answer.get("ok"), answer)


def memory(b: Browser, _about: Any) -> None:
    for path in ("/api/kasa/tree", "/api/kasa/graph"):
        status, tree = b.api(path)
        b.say(path, status == 200, f"{len(tree.get('notes') or tree.get('nodes') or [])} notes")
    status, _answer = b.api("/api/kasa/save", {"path": "wiki/web.md", "content": "# From the browser\n", "sha256": None})
    status, note = b.api("/api/kasa/note?path=wiki/web.md")
    b.say("a note is written and read", status == 200 and "browser" in str(note), status)


def site(b: Browser, _about: Any) -> None:
    work = b.api("/api/state")[1]["cwd"]
    status, made = b.api("/api/project/create", {"name": "Site", "goal": "A page", "cwd": work, "members": [], "start": False})
    print("    project:", status, str(made)[:200])
    where = Path(work) / "index.html"  # on this machine, so the script can stand in for ALICE's hands
    where.write_text("<!doctype html><title>Hi</title><script src='a.js'></script><h1>Hi</h1>", encoding="utf-8")
    (Path(work) / "a.js").write_text("document.title = 'ran'", encoding="utf-8")
    base = b.api(f"/api/project?id={made.get('id')}")[1].get("preview") or {}
    r = b.open("GET", str(base.get("base")) + str(base.get("entry")), dest="iframe")
    b.say("the project's site is sent to an address of its own", r.status == 303, re.sub(r"/preview/[^/]+", "/preview/…", r.headers["Location"] or ""))
    there = r.headers["Location"]
    r = b.open("GET", there, dest="iframe")
    b.say("it runs without an origin", r.status == 200 and "allow-same-origin" not in r.headers["Content-Security-Policy"], r.headers["Content-Security-Policy"])
    r = b.open("GET", urllib.parse.urljoin(there, "a.js"), site="cross-site", dest="script", Origin="null")
    b.say("its own script loads without the cookie", r.status == 200 and b"ran" in r.read())


def settings(b: Browser, _about: Any) -> None:
    before = b.api("/api/settings/values")[1]["settings"]
    b.say("the settings are read", len(before) > 20, f"{len(before)} values")
    status, answer = b.api("/api/assistant/set", {"section": "drive", "key": "speed", "value": "fast"})
    b.say("one is written", status == 200 and b.api("/api/settings/values")[1]["settings"].get("drive.speed") == "fast", answer)
    status, _answer = b.api("/api/features/action", {"action": "lang", "lang": "tr"})
    html = b.open("GET", "/", dest="document").read().decode()
    if b.api("/api/state")[1]["language"] == "tr":  # the demo's own language is fixed (SHOTS_LANG)
        b.say("the page speaks the language set there", status == 200 and '<html data-place="web" lang="tr">' in html)
    b.api("/api/features/action", {"action": "lang", "lang": "en"})


def main() -> int:
    about = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()[0])
    b = Browser(about["url"])
    sign_in(b, about)
    pages(b)
    for part in (asked, talk, files, memory, site, settings, reach):
        print(f"-- {part.__name__}")
        part(b, about)
    status, _answer = b.api("/api/account/action", {"action": "sign_out"})
    b.say("signed out, and nothing answers any more", status == 200 and b.api("/api/state")[0] == 401)
    print(f"{len(b.bad)} failed: {b.bad}" if b.bad else "everything worked")
    return 1 if b.bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
