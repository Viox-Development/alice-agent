"""The home address: the computer shows that it has the phone's key before the phone sends anything, and what the phone sends
then is a pass for that address, not the key (alice/app/phone.py, static/backend.js; android/.../LanProofTest.java checks
the app with the same example)."""

from __future__ import annotations

import http.client
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice.app import phone, relay
from alice.app.server import APP_ORIGIN, QuietHTTPServer, make_handler

ROOT = Path(__file__).resolve().parents[1]
KEY, AT, NONCE = "test-phone-key-000000000000", "192.168.1.24:8765", "0123456789abcdef" * 4
UNTIL = 1790000000
PROOF = "f43db635a981919a8e65415834ce68fc6f909f38774946505d76d2c6a90d5509"
PASS = "lan1.1790000000.b1c7a0cb726eb6ccaed87a1bb6ddd5622ada780cd86b3707a53b0c2718e42193"
ASK = "/api/v1/lan/proof?n="


def test_the_example_the_app_and_the_page_share():
    assert phone.lan_proof(KEY, AT, NONCE, UNTIL) == PROOF
    assert phone.lan_pass(KEY, AT, UNTIL) == PASS


def test_a_pass_is_for_one_key_address_and_time():
    assert phone.lan_pass_ok(KEY, AT, PASS, UNTIL - 1)
    assert not phone.lan_pass_ok(KEY, AT, PASS, UNTIL + 1)
    assert not phone.lan_pass_ok("k" * 27, AT, PASS, UNTIL - 1)
    assert not phone.lan_pass_ok(KEY, "127.0.0.1:8765", PASS, UNTIL - 1)
    assert not phone.lan_pass_ok(KEY, "", PASS, UNTIL - 1)
    assert not phone.lan_pass_ok(KEY, AT, PASS.replace("1790000000", "1890000000"), UNTIL - 1)
    assert not phone.lan_pass_ok(KEY, AT, f"lan1.{UNTIL}.{PROOF}", UNTIL - 1)  # an answer is no pass
    for junk in ("", "lan1", "lan1..", PASS + "0", PASS.replace("1790000000", "١٧٩"), "ş"):
        assert not phone.lan_pass_ok(KEY, AT, junk, 0)


@pytest.mark.parametrize("own, peer, address", [
    (("192.168.1.24", 8765), ("192.168.1.7", 50000), AT),
    (("100.100.1.2", 8765), ("100.100.3.4", 50000), "100.100.1.2:8765"),  # a private network between one's own devices
    (("127.0.0.1", 8765), ("127.0.0.1", 50000), ""),  # handed over by the relay or the account
    (("192.168.1.24", 8765), ("8.8.8.8", 50000), ""),  # from the internet through a forwarded port
    (("8.8.4.4", 8765), ("8.8.8.8", 50000), "8.8.4.4:8765"),  # a network with public addresses
    (("", 0), ("unix", 0), ""),
])
def test_only_a_connection_over_the_local_network_has_an_address(own, peer, address):
    assert phone.lan_address(own, peer) == address


@pytest.fixture
def server(monkeypatch):
    """The phone server on 127.0.0.1. home(True): its connections count as coming over the local network."""
    monkeypatch.setattr(relay, "host", lambda: "")
    st = SimpleNamespace(token=KEY, allowed_hosts={"127.0.0.1"})
    st.setup = SimpleNamespace(view=lambda: {"phone": {"enabled": True, "url": f"http://x/m?t={KEY}", "qr": f"<svg>{KEY}"}})
    httpd = QuietHTTPServer(("127.0.0.1", 0), phone.phone_handler(make_handler(st), st))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]

    def home(on):
        monkeypatch.setattr(phone, "lan_address", (lambda own, peer: f"{own[0]}:{own[1]}") if on else (lambda own, peer: ""))

    def req(method, path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request(method, path, body=b"{}" if method == "POST" else None, headers=headers or {})
        r = c.getresponse()
        r.text = r.read().decode("utf-8", "replace")
        c.close()
        return r

    home(True)
    yield SimpleNamespace(req=req, home=home, at=f"127.0.0.1:{port}")
    httpd.shutdown()
    httpd.server_close()


def test_the_question_needs_no_key_and_proves_the_address_that_was_asked(server):
    r = server.req("GET", ASK + NONCE, {"Origin": APP_ORIGIN})
    assert r.status == 200 and r.getheader("Access-Control-Allow-Origin") == APP_ORIGIN
    d = json.loads(r.text)
    assert set(d) == {"until", "proof"} and KEY not in r.text
    assert 0 < d["until"] - time.time() <= phone.LAN_PASS_TTL
    assert d["proof"] == phone.lan_proof(KEY, server.at, NONCE, d["until"])


def test_the_question_is_refused_when_it_was_passed_on_or_malformed(server):
    for bad in ("", "x", NONCE.upper(), NONCE + "0", NONCE[:-1] + "%0a"):
        assert server.req("GET", ASK + bad).status == 403
    assert server.req("GET", ASK + NONCE, {"Origin": "https://evil.example"}).status == 403
    assert server.req("GET", ASK + NONCE, {"Host": "evil.example"}).status == 403
    assert server.req("POST", ASK + NONCE).status == 403
    server.home(False)
    assert server.req("GET", ASK + NONCE).status == 403


def test_a_pass_opens_what_the_key_opens_but_only_at_home(server):
    good = phone.lan_pass(KEY, server.at, int(time.time()) + 60)
    old = phone.lan_pass(KEY, server.at, int(time.time()) - 5)
    for head in ({"X-Alice-Token": good}, {"Authorization": f"Bearer {good}"}):
        assert server.req("GET", "/api/v1/hello", head).status == 200
        assert server.req("POST", "/api/nothing", head).status == 404
    assert server.req("GET", f"/api/hello?t={good}").status == 200
    assert server.req("POST", "/api/nothing", {"Cookie": f"{phone.COOKIE}={good}"}).status == 403
    assert server.req("GET", "/api/v1/hello", {"X-Alice-Token": old}).status == 403
    server.home(False)
    assert server.req("GET", "/api/v1/hello", {"X-Alice-Token": good}).status == 403
    assert server.req("GET", "/api/v1/hello", {"X-Alice-Token": KEY}).status == 200


def test_a_browser_at_home_keeps_a_pass_and_never_sees_the_key_again(server):
    r = server.req("GET", f"/m?t={KEY}")
    cookie = r.getheader("Set-Cookie")
    assert r.status == 303 and KEY not in cookie and f"{phone.COOKIE}=lan1." in cookie
    kept = {"Cookie": cookie.split(";")[0]}
    page = server.req("GET", "/m", kept)
    assert page.status == 200 and KEY not in page.text
    token = re.search(r'content="(lan1\.[^"]+)"', page.text)[1]
    assert server.req("POST", "/api/nothing", {"X-Alice-Token": token}).status == 404
    assert KEY not in server.req("GET", "/m.webmanifest", kept).text
    again = server.req("GET", "/m", {"Cookie": f"{phone.COOKIE}={KEY}"})  # from before there were passes
    assert again.status == 303 and again.getheader("Location") == "/m" and KEY not in again.getheader("Set-Cookie")


def test_a_short_pass_does_not_turn_into_a_longer_one(server):
    short = phone.lan_pass(KEY, server.at, int(time.time()) + 60)
    r = server.req("GET", f"/m?t={short}")
    assert r.status == 303 and f"{phone.COOKIE}={short};" in r.getheader("Set-Cookie")


def test_the_phone_is_not_given_the_pairing_address(server):
    r = server.req("GET", "/api/setup", {"X-Alice-Token": KEY})
    assert json.loads(r.text)["phone"] == {"enabled": True, "url": "", "qr": ""}


# The page in the app (backend.js), in node ---------------------------------------------------------------------------

_PAGE = r"""
const fs = require("fs"), vm = require("vm"), nodeCrypto = require("crypto");
const [SRC, KEY, WHO, CFG] = process.argv.slice(2);
const LAN = "http://192.168.1.24:8765", RELAY = "https://relay.example";
const mac = (key, ...p) => nodeCrypto.createHmac("sha256", key).update(["alice-lan/1", ...p].join("\n")).digest("hex");
const seen = [], streams = [];
let who = WHO, proofs = 0;
async function fakeFetch(url, init) {
  const u = new URL(url), key = new Headers((init && init.headers) || {}).get("X-Alice-Token") || "";
  seen.push([u.origin, u.pathname, key || u.searchParams.get("t") || ""]);
  if (u.origin === LAN) {
    if (who === "nobody") throw new TypeError("Failed to fetch");
    if (u.pathname === "/api/v1/lan/proof") {
      proofs++;
      if (who === "old") return new Response("forbidden", { status: 403 });
      const until = 1790000000, at = who === "elsewhere" ? "127.0.0.1:8765" : "192.168.1.24:8765";
      return new Response(JSON.stringify({ until, proof: mac(who === "stranger" ? "another key" : KEY, "proof", at, u.searchParams.get("n"), until) }));
    }
  }
  return new Response(JSON.stringify(u.pathname.endsWith("/hello") ? { api_versions: [1] } : { ok: true }));
}
const ctx = {
  console: { info() {} }, setTimeout, clearTimeout, Response, Headers, AbortController, TextEncoder, crypto, URL, Event, fetch: fakeFetch,
  _: (s) => s, localStorage: { getItem: () => null, setItem() {} }, sessionStorage: { getItem: () => null, setItem() {} },
  document: { readyState: "complete", hidden: false, body: null, getElementById: () => null, addEventListener() {} },
  addEventListener() {}, location: { origin: "https://appassets.androidplatform.net", reload() {} },
  EventSource: class { constructor(url) { this.url = url; streams.push(this); } close() { this.closed = true; } },
};
ctx.window = ctx;
ctx.ALICE_BACKEND = Object.assign({ kind: "pc", token: KEY, active: LAN, lan: LAN, app_version: "0.11.0" }, JSON.parse(CFG));
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(SRC, "utf8"), ctx);
const B = ctx.AliceBackend, tick = () => new Promise((r) => setTimeout(r, 20));
(async () => {
  await B.ready;
  const out = {};
  out.sent = await B.fetch("/api/send", { method: "POST", body: "{}" }).then((r) => r.status, () => "threw");
  await B.fetch("/api/sessions").catch(() => {});
  const es = B.events(), said = [];
  es.onopen = () => said.push("open");
  es.onerror = () => said.push("error " + es.readyState);
  await tick();
  if (streams[0]) { streams[0].onopen({ type: "open" }); streams[0].onerror({ type: "error" }); }
  Object.assign(out, { said, stream: streams[0] ? [streams[0].url, !!streams[0].closed] : null, proofs, seen, audio: B.url("/api/call/audio?n=1", { key: true }) });
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stderr.write(String(e && e.stack)); process.exit(1); });
"""


def _page(tmp_path: Path, who: str, **cfg) -> dict:
    js = tmp_path / "page.js"
    js.write_text(_PAGE, encoding="utf-8")
    src = ROOT / "alice" / "app" / "static" / "backend.js"
    p = subprocess.run(["node", str(js), str(src), KEY, who, json.dumps(cfg)], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr[-1500:]
    return json.loads(p.stdout)


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
LAN, RELAY = "http://192.168.1.24:8765", "https://relay.example"


@needs_node
def test_the_page_sends_a_pass_to_the_paired_computer_and_never_the_key(tmp_path):
    out = _page(tmp_path, "mine")
    assert out["sent"] == 200 and out["proofs"] == 1  # one answer counts for a minute
    assert {k for o, p, k in out["seen"] if not p.endswith("/proof")} == {PASS}
    assert out["stream"] == [f"{LAN}/api/v1/events?beat=1&t={PASS}", True] and out["said"] == ["open", "error 2"]
    assert out["audio"].endswith("&t=" + PASS)
    assert KEY not in json.dumps(out)


@needs_node
@pytest.mark.parametrize("who", ["stranger", "elsewhere", "old", "nobody"])
def test_an_address_that_did_not_prove_itself_gets_only_the_question(tmp_path, who):
    out = _page(tmp_path, who)
    assert out["sent"] == "threw" and out["stream"] is None and out["said"] == ["error 2"]
    assert {(p, k) for o, p, k in out["seen"]} == {("/api/v1/lan/proof", "")}
    assert out["audio"].endswith("?n=1")


@needs_node
def test_the_relay_takes_over_from_a_stranger(tmp_path):
    out = _page(tmp_path, "stranger", relay=RELAY)
    assert out["sent"] == 200
    assert {k for o, p, k in out["seen"] if o == LAN} == {""}
    assert {k for o, p, k in out["seen"] if o == RELAY} == {KEY}


@needs_node
def test_an_older_alice_gets_the_key_once_the_user_said_it_is_theirs(tmp_path):
    out = _page(tmp_path, "old", trusted=True)
    assert out["sent"] == 200 and out["stream"][0].endswith("?beat=1&t=" + KEY)


def test_the_app_puts_the_key_into_a_request_in_one_place_only():
    """Prefs.open decides what an address may get; the page's own requests pass MainActivity.lanGate."""
    java = ROOT / "android/app/src/main/java/com/hayatexe/alice"
    src = {p.name: p.read_text(encoding="utf-8") for p in java.glob("*.java")}
    assert [n for n, s in src.items() if '"X-Alice-Token"' in s] == ["Prefs.java"]
    used = {n for n, s in src.items() if re.search(r"(?<![\w.])(Prefs\.)?token\((c|this)\)", s)}
    assert used == {"Prefs.java", "Lan.java", "PhoneUi.java", "EventService.java"}
    events = src["EventService.java"]  # it only remembers which key its place in the stream belongs to
    assert events.count("token(this)") == events.count("token(this).hashCode()") == 1
    main = src["MainActivity.java"]
    hook = main[main.index("shouldInterceptRequest(WebView v"):main.index("shouldOverrideUrlLoading")]
    assert hook.index("Origins.innerPage(") < hook.index("lanGate(r)") < hook.index("tunnelWeb.intercept(")
