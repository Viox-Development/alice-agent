"""The desktop page as a browser has it at ALICE's web address (<html data-place="web">): the whole page runs in node
(web_page.js) against a real app server. What needs a computer of the person's stays in its place, off, and says why;
links and files go to the browser; the account is the one the gateway names; and nothing of it shows on a computer."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from alice.app.server import AppServer, AppState
from alice.tools import placement
from tests.conftest import FakeProvider, make_config

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="needs node")
HARNESS = Path(__file__).with_name("web_page.js")
STATIC = Path(__file__).parents[1] / "alice" / "app" / "static"

# Answers the gateway gives by itself (alice/account/web.py); the rest comes from the app server.
GATEWAY = """
const DEVICES = [
  { id: "web:1", name: "Firefox on Linux", kind: "web", state: "approved", this: true, own: true, last_seen: 1790000000 },
  { id: "web:2", name: "Chrome on Windows", kind: "web", state: "approved", this: false, last_seen: 1790000000 },
  { id: "dev_a", name: "Desk PC", kind: "pc", state: "approved", this: false, last_seen: 1790000000 },
];
const INFO = { state: "approved", ways: { identities: [{ kind: "email", id: "x", hint: "a…@example.com" }], passkeys: [], password: false, name: "" },
  usage: { bytes: 1000000, most_bytes: 50000000 }, limited: false, notice: "", reset: null };
const answers = {
  "/api/account": () => ({ ok: true, signed_in: true, state: "approved", web: true }),
  "/api/account/action": (b) => (b.action === "devices" ? { ok: true, devices: DEVICES } : b.action === "about" ? { ok: true, info: INFO } : { ok: true }),
  "/api/cloud/status": () => ({ ok: true, signed_in: true, state: "approved" }),
  "/api/cloud/state": () => ({ ok: false, error: "no cloud", code: "no_account" }),
  "/api/cloud/sessions": () => ({ ok: true, sessions: [] }),
  "/api/here": () => ({ ok: true }),
};
"""


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    state = AppState(cfg, tmp_path_factory.mktemp("web-page"), "auto", provider_factory=lambda pc: FakeProvider("a", lambda *a, **k: "ok"))
    srv = AppServer(state).start()
    yield srv
    srv.stop()
    state.shutdown()


def page(server, script: str, **options) -> dict:
    """Runs script in an open page (p); what it puts on `out` comes back. options: openPage()'s; before: what runs before it."""
    before = options.pop("before", "")
    base, token = server.url.split("/?t=")
    code = f"""
const {{ openPage }} = require({json.dumps(str(HARNESS))});
{GATEWAY}
const out = {{}}, base = {json.dumps(base)}, token = {json.dumps(token)};
const answer = async (url, body) => {{
  const own = answers[url.split("?")[0]];
  if (own) return own(body, url);
  if (body !== undefined) return {{ ok: true }};
  const r = await fetch(base + url, {{ headers: {{ "X-Alice-Token": token }} }});
  return r.ok ? r.json() : {{ status: r.status, body: await r.json() }};
}};
(async () => {{
  {before}
  const p = await openPage({{ answer, token, ...{json.dumps(options)} }});
  const press = (n) => n.click();
  const button = (label, root) => (root || p.doc.body).querySelectorAll("button").find((b) => p.text(b) === label || b.getAttribute("aria-label") === label);
  await p.started();
  {script}
  out.errors = p.errors.map((e) => String((e && e.stack) || e));
  p.close();
  process.stdout.write(JSON.stringify(out), () => process.exit(0));
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
    r = subprocess.run([str(NODE), "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=110)
    assert r.returncode == 0, r.stderr[-3000:]
    out = json.loads(r.stdout)
    got = out.pop("errors")
    assert got == []
    return out


SETTINGS = """
  out.pages = {};
  for (const [tab] of p.get("SETTINGS_TABS")) {
    const rows = await p.settings(tab, 120);
    out.pages[tab] = { rows: rows.map((r) => [r.title, r.off]), why: p.$$("#setRows .needs-pc").map((n) => n.dataset.needsPc), text: p.text("#setRows"),
      labels: p.$$("#setRows button").map((b) => p.text(b)) };
  }
"""


@pytest.fixture(scope="module")
def web(server):
    return page(server, SETTINGS)["pages"]


@pytest.fixture(scope="module")
def pc(server):
    return page(server, SETTINGS, place="pc")["pages"]


OFF = {
    "voice": {'Talk with "Hey Alice"', "Push-to-talk key", "Speech volume", "Welcome back"},
    "keys": {"Open the quick bar", "Ask about part of the screen", "Explain the copied text"},
    "system": {"Start when I log in", "Optional features", "Desktop and Start menu", "Hide or bring back", "Keep a timeline"},
    "tools": {"computer", "windows", "timeline", "game", "ChatGPT", "Antigravity", "Flight data and kneeboard"},
    "auto": {"Weekly report"},
    "account": {"Lost every device and the code?", "Delete the account"},
}


@pytest.mark.parametrize("tab", OFF)
def test_what_needs_a_computer_stays_in_its_place_and_is_off(web, tab):
    rows = dict(web[tab]["rows"])
    assert {t for t in OFF[tab] if rows.get(t) is not True} == set()
    assert web[tab]["why"], "no line says why"


def test_the_computer_control_page_is_whole_and_off(web, pc):
    titles = [t for t, _off in web["computer"]["rows"]]
    assert titles == [t for t, _off in pc["computer"]["rows"]] and len(titles) > 20
    assert all(off for _t, off in web["computer"]["rows"]) and web["computer"]["why"] == ["screen"]


def test_what_works_on_the_web_is_on(web):
    on = lambda tab: {t for t, off in web[tab]["rows"] if not off}  # noqa: E731
    assert {"Theme", "Working folder"} <= on("general")
    assert {"read_file", "web_search", "Gemini", "Cloudflare"} <= on("tools")
    assert {"Morning summary", "Night review"} <= on("auto")
    assert {"Focus"} <= on("system")


def test_a_computer_shows_none_of_it(pc):
    for tab, page_ in pc.items():
        assert page_["why"] == [] and not any(off for _t, off in page_["rows"]), tab


def test_nothing_says_that_it_is_on_this_computer(web):
    for tab, page_ in web.items():
        if tab in ("computer", "voice", "notify"):  # off as a whole, or in parts that the words are about
            continue
        for words in ("stay on this computer", "deleted from this computer", "runs this program on this computer", "sudo ", "apt install", "pip install", ".alice/.env"):
            assert words not in page_["text"], (tab, words)


def test_the_core_and_updates_have_no_buttons_of_the_machine(web):
    assert not {"Restart", "Stop", "Start"} & set(web["system"]["labels"])
    assert not {"Check now", "Check for updates"} & set(web["general"]["labels"])
    assert "kept up to date on the server" in web["general"]["text"]


def test_the_tools_listed_as_the_computers_are_the_ones_that_are():
    js = (STATIC / "settings-alice.js").read_text(encoding="utf-8")
    names = set()
    for const in ("SX_GAME_TOOLS", "SX_PC_TOOLS"):
        part = js[js.index(f"const {const} = [") :]
        names |= set(json.loads("[" + part[part.index("[") + 1 : part.index("]")].replace("...SX_GAME_TOOLS", "").rstrip(", \n") + "]"))
    assert names and names <= placement.PC_TOOLS


def test_the_reasons_the_server_gives_all_have_words():
    """alice/places.py names why something isn't there; a page that has no words for it would show another's."""
    places = pytest.importorskip("alice.places")
    js = (STATIC / "place.js").read_text(encoding="utf-8")
    words = js[js.index("const NEEDS_PC = {") : js.index("};")]
    assert {r for r in places.MISSING_ON_WEB.values() if f"\n  {r}: _(" not in words} == set()


def test_an_account_that_may_not_run_programs_sees_what_that_turns_off(server):
    out = page(server, """
      p.get("S").status.missing = { commands: "commands", memory: "commands", browser: "browser" };
      const rows = await p.settings("tools", 200);
      out.off = rows.filter((r) => r.off).map((r) => r.title);
      out.why = [...new Set(p.$$("#setRows .needs-pc").map((n) => n.dataset.needsPc))];
      p.get("KASA").error = "Memory is off"; p.get("KASA").loaded = true;
      p.win.kasaDrawSide && p.get("goSection")("kasa"); await p.settle(200);
      p.get("KASA").error = "Memory is off"; p.win.kasaDrawTree();
      out.memory = p.$$("#kasaTree .needs-pc").map((n) => n.dataset.needsPc);
    """)
    assert {"run_command", "browser", "git"} <= set(out["off"]) and {"commands", "browser", "screen"} <= set(out["why"])
    assert out["memory"] == ["commands"]


# ------------------------------------------------------------------------------------------------ links and files
def test_a_link_opens_beside_the_page_in_the_click_itself(server):
    out = page(server, """
      const a = p.doc.createElement("a"); a.setAttribute("href", "https://example.com/x"); p.get("list").append(a);
      const b = p.doc.createElement("a"); b.setAttribute("href", "https://example.org/"); p.doc.body.append(b);
      const c = p.doc.createElement("a"); c.setAttribute("href", "notes.md"); p.get("list").append(c);
      a.click(); out.first = p.opened.length;  // nothing was waited for
      b.click(); c.click();
      out.opened = p.opened.map((x) => x.slice(0, 2)); out.asked = p.calls.filter(([u]) => u === "/api/open").length;
    """)
    assert out == {"first": 1, "opened": [["https://example.com/x", "_blank"], ["https://example.org/", "_blank"]], "asked": 0}


FILES = """
  const f = { path: "/home/a/plan.html", name: "plan.html", size: 10 }, z = { path: "/home/a/all.zip", name: "all.zip", size: 10 };
  const got = [];
  const make = p.doc.createElement;
  p.doc.createElement = (t) => { const n = make(t); if (t === "a") { const was = n.click; n.click = () => { if (n.hasAttribute("download")) got.push(n.getAttribute("href")); else was.call(n); }; } return n; };
  const card = p.win.fileCards([f, z]);
  out.words = card.querySelectorAll("button").map((b) => b.title || p.text(b));
  card.querySelectorAll("button").filter((b) => b.title)[0].click();
  await p.settle(50);
  await p.get("openInApp")(f); await p.get("openInApp")(z);
  out.got = got; out.opened = p.opened.map((x) => x[0]); out.reveal = p.calls.filter(([u]) => u === "/api/reveal").length;
"""


def test_a_file_is_downloaded_or_opened_in_a_tab(server):
    out = page(server, FILES)
    assert "Download" in out["words"] and "Show in folder" not in out["words"]
    assert out["got"] == ["/lumiere/api/file_get?path=%2Fhome%2Fa%2Fplan.html", "/lumiere/api/file_get?path=%2Fhome%2Fa%2Fall.zip"]
    assert out["opened"] == ["/lumiere/api/file_get?path=%2Fhome%2Fa%2Fplan.html&inline=1"] and out["reveal"] == 0


def test_a_computer_still_shows_it_in_its_folder(server):
    out = page(server, FILES, place="pc")
    assert "Show in folder" in out["words"] and "Download" not in out["words"]
    assert (out["got"], out["opened"], out["reveal"]) == ([], [], 3)


# ------------------------------------------------------------------------------------------------ the account
def test_the_account_page_is_the_gateways(server):
    out = page(server, """
      await p.settings("account", 200);
      out.first = p.text("#setRows"); await p.settle(1500);
      p.win.fire("pointerdown"); press(button("Show", p.$("#setRows"))); await p.settle(1500);
      out.address = p.win.location.pathname; out.step = p.steps.pop();
      const rows = await p.settings("account", 200);
      out.rows = rows.map((r) => [r.title, r.off]); out.text = p.text("#setRows");
      const other = rows.find((r) => r.title.startsWith("Chrome on Windows")).row, own = rows.find((r) => r.title.startsWith("Firefox")).row, desk = rows.find((r) => r.title === "Desk PC").row;
      out.buttons = [own, other, desk].map((r) => r.querySelectorAll("button").length);
      press(button("Sign out", other)); await p.settle(100);
      press(button("Sign out", p.$("#dialog"))); await p.settle(200);
      out.sent = p.calls.filter(([u, b]) => u === "/api/account/action" && !["devices", "about"].includes(b.action)).map((c) => c[1]);
    """)
    assert out["address"] == out["step"] == "/account/devices"
    assert "Browsers and devices" in out["first"] and "Firefox on Linux" not in out["first"]
    assert "a…@example.com" in out["first"] and "Firefox on Linux (this browser)" in dict(out["rows"])
    assert {"Use this PC from my other devices", "ALICE on your phone"} <= {t for t, off in out["rows"] if off}
    assert out["buttons"] == [0, 1, 0]  # a computer or phone is removed on another one of them, with a key a browser hasn't got
    assert out["sent"] == [{"action": "revoke", "device": "web:2"}]


def test_a_restart_that_breaks_something_off_is_asked_twice(server):
    out = page(server, """
      INFO.space = { bytes: 5000000, most_bytes: 0 };
      answers["/api/account/action"] = ((was) => (b) => (b.action === "restart" && !b.sure ? { ok: false, code: "working", error: "ALICE is working" } : was(b)))(answers["/api/account/action"]);
      await p.settings("account", 200);
      out.space = p.text("#setRows").includes("Your ALICE here: 4.8 MB · From your phone and computers: 977 KB");
      press(button("Restart", p.$("#setRows"))); await p.settle(100);
      press(button("Restart", p.$("#dialog"))); await p.settle(200);
      out.said = p.text("#dialog").includes("ALICE is working");
      press(button("Restart anyway", p.$("#dialog"))); await p.settle(200);
      out.sent = p.calls.filter(([u, b]) => u === "/api/account/action" && b.action === "restart").map((c) => c[1]);
    """)
    assert out == {"space": True, "said": True, "sent": [{"action": "restart"}, {"action": "restart", "sure": True}]}


def test_another_way_to_sign_in_is_added_on_the_accounts_page_and_removed_here(server):
    out = page(server, """
      answers["/api/account/action"] = ((was) => (b) => (b.action === "add_way" ? { ok: false, code: "again", error: "Sign in again first" } : was(b)))(answers["/api/account/action"]);
      await p.settings("account", 200);
      press(button("Add another way", p.$("#setRows"))); await p.settle(200);
      out.toast = p.text("#toast");
      press(button("Remove", p.$("#setRows"))); await p.settle(100);
      press(button("Remove", p.$("#dialog"))); await p.settle(200);
      out.sent = p.calls.filter(([u, b]) => u === "/api/account/action" && !["devices", "about"].includes(b.action)).map((c) => c[1]);
    """)
    assert out["sent"] == [{"action": "add_way"}, {"action": "remove_way", "kind": "email", "id": "x"}] and "Sign in again" in out["toast"]


@pytest.mark.parametrize("place", ["web", "pc"])
def test_a_model_key_by_signing_in(server, place):
    out = page(server, """
      const row = { key: "OPENROUTER_API_KEY", part_of: "OPENROUTER_API_KEY", label: "OpenRouter", field: "Key", provider: "openrouter", url: "https://openrouter.ai/keys", set: false };
      answers["/api/keys"] = () => ({ keys: [row], path: "x" });
      answers["/api/features"] = () => ({ wizard: { pending: false, lang: "en" }, features: [], keys: [row], has_model: false });
      await p.settings("apikeys", 200);
      press(button("Sign in with OpenRouter", p.$("#setRows"))); await p.settle(200);
      out.byHand = button("Get a key", p.$("#setRows")).closest(".sx-sub").hidden;
      await p.get("wzLoad")(); p.get("openWizard")(1); await p.settle(200);
      out.wizard = !!button("Sign in with OpenRouter", p.$("#wizard"));
      out.sent = p.calls.filter(([u]) => u === "/api/connect/auth").map((c) => c[1]);
    """, place=place)
    assert out == {"byHand": True, "wizard": True, "sent": [{"name": "openrouter"}]}


@pytest.mark.parametrize(("label", "action"), [("Sign out", "sign_out"), ("Sign out of every browser", "sign_out_everywhere")])
def test_signing_out_leads_to_the_sign_in(server, label, action):
    out = page(server, f"""
      await p.settings("account", 200);
      if ({json.dumps("everywhere" in action)}) {{ press(button("Show", p.$("#setRows"))); await p.settle(200); }}
      press([...p.$$("#setRows button")].filter((b) => p.text(b) === {json.dumps(label)}).pop()); await p.settle(100);
      press(button("Sign out", p.$("#dialog"))); await p.settle(400);
      out.sent = p.calls.filter(([u, b]) => u === "/api/account/action").map((c) => c[1].action).pop(); out.went = p.went;
    """)
    assert out == {"sent": action, "went": ["/lumiere"]}


def test_the_account_menu_signs_out_and_a_computers_does_not(server):
    script = """
      p.$("#accountBtn").click(); const b = p.$$("#menu button").find((x) => p.text(x).startsWith("Sign out"));
      out.there = !!b; if (b) { b.click(); await p.settle(400); } out.went = p.went;
    """
    assert page(server, script) == {"there": True, "went": ["/lumiere"]}
    assert page(server, script, place="pc") == {"there": False, "went": []}


def test_backup_codes_and_deleting_where_the_server_can(server):
    out = page(server, """
      INFO.codes = 3;
      answers["/api/account/action"] = ((was) => (b) => (b.action === "new_codes" ? { ok: true, codes: ["AAAAA-BBBBB", "CCCCC-DDDDD"] } : was(b)))(answers["/api/account/action"]);
      let rows = await p.settings("account", 200);
      out.left = rows.some((r) => r.title === "3 left");
      press(button("Make new ones", p.$("#setRows"))); await p.settle(100);
      press(button("Make new ones", p.$("#dialog"))); await p.settle(200);
      out.shown = p.text("#dialog").includes("AAAAA-BBBBB");
      press(button("Copy", p.$("#dialog"))); await p.settle(50); press(button("Continue", p.$("#dialog"))); await p.settle(300);
      const del = p.$$("#setRows button").filter((b) => p.text(b) === "Delete").pop();
      press(del); await p.settle(100); press(button("Delete for good", p.$("#dialog"))); await p.settle(400);
      out.sent = p.calls.filter(([u, b]) => u === "/api/account/action" && !["devices", "about"].includes(b.action)).map((c) => c[1]); out.went = p.went;
    """)
    assert out == {"left": True, "shown": True, "sent": [{"action": "new_codes"}, {"action": "delete_account", "sure": True}], "went": ["/lumiere"]}


# ------------------------------------------------------------------------------------------------ an address for each page
@pytest.mark.parametrize(("at", "shows"), [
    ("/lumiere/scenes", 'p.get("app").dataset.sec === "scenes"'),
    ("/lumiere/focus", 'p.get("app").dataset.sec === "tasks"'),
    ("/lumiere/prism", 'p.get("app").dataset.sec === "projects"'),
    ("/lumiere/memory", 'p.get("app").dataset.sec === "kasa"'),
    ("/lumiere/settings/voice", 'p.get("SX").tab === "voice"'),
    ("/lumiere/settings/keys", 'p.get("SX").tab === "apikeys"'),
    ("/account", 'p.get("SX").tab === "account" && !p.get("WEB_AT").devices'),
    ("/account/devices", 'p.get("SX").tab === "account" && p.get("WEB_AT").devices'),
])
def test_an_address_opens_its_page_and_stays(server, at, shows):
    out = page(server, f"""
      await p.settle(1500); out.there = {shows}; out.address = p.win.location.pathname; out.steps = p.steps.length;
    """, at=at)
    assert out == {"there": True, "address": at, "steps": 0}


def test_a_press_is_a_step_and_back_leads_there_again(server):
    out = page(server, """
      await p.settle(1500);
      const at = () => p.win.location.pathname, go = async (sec) => { p.win.fire("pointerdown"); p.get("goSection")(sec); await p.settle(1500); };
      await go("projects"); await go("kasa"); out.steps = p.steps; out.at = at();
      p.win.location.pathname = "/lumiere/prism"; p.win.fire("popstate"); await p.settle(1200);
      out.back = [at(), p.get("app").dataset.sec, p.steps.length];
      p.win.location.pathname = "/lumiere/chat/gone"; p.win.fire("popstate"); await p.settle(1500);
      out.gone = at() !== "/lumiere/chat/gone";
    """)
    assert out == {"steps": ["/lumiere/prism", "/lumiere/memory"], "at": "/lumiere/memory", "back": ["/lumiere/prism", "projects", 2], "gone": True}


def test_her_names_never_lead_the_address_to_another_page(server):
    out = page(server, """
      await p.settle(1500);
      p.get("S").status.session = "../../account/signin"; await p.settle(1500); out.up = p.win.location.pathname;
      for (let i = 0; i < 100 && p.win.location.pathname === "/lumiere"; i++) {  // the page's own look at the state may put the chat back
        p.get("S").status.session = "https://evil.example/x"; await p.settle(200); }
      out.out = p.win.location.pathname;
    """)
    assert out == {"up": "/lumiere", "out": "/lumiere/chat/https:%2F%2Fevil.example%2Fx"} or out["out"].startswith("/lumiere/chat/https:")


def test_on_a_shared_browser_a_note_s_name_stays_out_of_the_address(server):
    script = """
      await p.settle(1500); 
      p.get("goSection")("kasa"); await p.settle(300);
      Object.assign(p.get("KASA"), { tabs: [{ path: "Health/x.md" }], active: 0 }); await p.settle(1500); out.at = p.win.location.pathname;
    """
    assert page(server, script, own=True) == {"at": "/lumiere/memory/Health/x.md"}
    assert page(server, script, own=False) == {"at": "/lumiere/memory"}


def test_on_a_computer_no_address_changes(server):
    out = page(server, """
      p.win.fire("pointerdown"); p.get("goSection")("projects"); await p.settle(1500); out.at = [p.win.location.pathname, p.steps.length, p.get("aliceAddress")];
    """, place="pc")
    assert out == {"at": ["/", 0, None]}


def test_every_request_of_a_page_goes_through_its_own_part_of_the_address():
    """On the web all of ALICE lies under /lumiere (mode.js aliceAt); an address written out would leave it."""
    bare = re.compile(r"""(?:(?<!AliceBackend\.)fetch|EventSource|open|register|importScripts)\(\s*[`"']/(?!/)|\b(?:src|href|action)\s*=\s*[`"']/(?:api|static|preview|m)\b""")
    found = []
    for file in sorted(STATIC.glob("*.js")):
        if file.name.endswith(".min.js") or file.name in ("account-page.js", "account.js", "passkeys.js", "passkey-page.js", "live.js", "quick.js"):
            continue  # libraries, and pages that aren't ALICE's on the web
        for n, line in enumerate(file.read_text(encoding="utf-8").split("\n"), 1):
            if bare.search(line.split("//")[0] if "://" not in line else line):
                found.append(f"{file.name}:{n}: {line.strip()[:120]}")
    assert found == []


# ------------------------------------------------------------------------------------------------ first run, keys, Live
def test_live_says_what_it_needs_instead_of_starting(server):
    out = page(server, """
      p.$("#liveBtn").click(); await p.settle(50);
      out.why = p.$$("#menu .needs-pc").map((n) => n.dataset.needsPc); out.asked = p.calls.filter(([u]) => u === "/api/live/open").length;
    """)
    assert out == {"why": ["screen"], "asked": 0}


def test_the_first_visit_leads_to_a_model_and_installs_nothing(server):
    out = page(server, """
      out.open = !!p.$("#wizard") && !p.$("#wizard").hidden; const seen = [];
      for (let i = 0; i < 6 && p.$("#wizard") && !p.$("#wizard").hidden; i++) {
        seen.push(p.text("#wizard"));
        const next = p.$$("#wizard button").filter((b) => /^(Get started|Next|Continue|Skip|Skip for now|Start chatting|Done|Finish)$/.test(p.text(b))).pop();
        if (!next) break;
        next.click(); await p.settle(300);
      }
      out.text = seen.join("\\n"); out.installed = p.calls.filter(([u, b]) => /features\\/(install|apply)/.test(u)).length;
    """, before='answers["/api/features"] = () => ({ ok: true, features: [], packages: [], wizard: "pending", has_model: false, lang: "en" });')
    assert out["open"] and "OpenRouter" in out["text"] and "in the browser" in out["text"]
    assert out["installed"] == 0 and "Claude Pro" not in out["text"] and "install" not in out["text"].lower()


def test_memory_has_other_keys_where_the_browser_keeps_its_own(server):
    script = """
      p.get("goSection")("kasa"); await p.settle(200);
      let made = 0; p.win.kasaNewNote = () => { made += 1; };
      p.get("KASA");
      const key = (k) => p.doc.body.fire("keydown", { key: "n", code: "KeyN", altKey: false, ctrlKey: false, metaKey: false, shiftKey: false, ...k });
      key({ altKey: true }); out.alt = made; key({ ctrlKey: true }); out.ctrl = made;
      out.shown = [p.get('kasaKey("Ctrl+N")'), p.get('kasaKey("Ctrl+O")')];
    """
    assert page(server, script) == {"alt": 1, "ctrl": 2, "shown": ["Alt+N", "Ctrl+O"]}
    assert page(server, script, place="pc") == {"alt": 0, "ctrl": 1, "shown": ["Ctrl+N", "Ctrl+O"]}


# ------------------------------------------------------------------------------------------------ the way to the server
def test_a_session_that_ended_leads_to_the_sign_in(server):
    out = page(server, 'await p.get("api")("/api/notes"); await p.settle(200); out.went = [...new Set(p.went)];',
               before='answers["/api/notes"] = () => ({ status: 401, body: { ok: false, code: "signed_out", error: "Sign in again." } });')
    assert out == {"went": ["/lumiere/signin?to=%2Flumiere"]}


def test_a_full_server_says_so_and_the_page_goes_on_when_there_is_room(server):
    out = page(server, """
      out.bar = [p.$("#conn").hidden, p.text("#conn")]; full = false;
      await p.settle(7000); out.then = p.$("#conn").hidden; out.streams = p.streams.length;
    """, before="""let full = true;
      const state = () => (full ? { status: 503, body: { ok: false, code: "full", error: "The server is full right now. Try again in a few minutes." } } : undefined);
      answers["/api/state"] = async (b, url) => state() || (await fetch(base + url, { headers: { "X-Alice-Token": token } })).json();""")
    assert out == {"bar": [False, "The server is full right now. Try again in a few minutes."], "then": True, "streams": 1}


def test_a_start_that_takes_a_moment_is_said_and_then_gone(server):
    out = page(server, """
      for (let i = 0; i < 100 && p.$("#conn").hidden; i++) await p.settle(100);
      out.during = p.text("#conn"); out.shown = !p.$("#conn").hidden; go();
      for (let i = 0; i < 100 && !p.$("#conn").hidden; i++) await p.settle(100);
      out.after = p.$("#conn").hidden;
    """, before="""let first = true, go;
      const ready = new Promise((ok) => { go = ok; });
      answers["/api/state"] = async (b, url) => { if (first) { first = false; await ready; }
        return (await fetch(base + url, { headers: { "X-Alice-Token": token } })).json(); };""")
    assert out == {"during": "Your ALICE is starting…", "shown": True, "after": True}


def test_a_page_that_gets_an_error_page_shows_one_quiet_line(server):
    out = page(server, 'out.r = await p.get("api")("/api/notes");', before='answers["/api/notes"] = () => ({ status: 502, body: "html" });')
    assert out["r"]["ok"] is False and "SyntaxError" not in out["r"]["error"] and "can't be reached" in out["r"]["error"]


def test_the_page_names_the_chat_it_shows(server):
    out = page(server, """
      const sid = p.get("S").status.session; p.calls.length = 0;
      await p.get("api")("/api/changes"); await p.get("api")("/api/mode", { mode: "ask" }); await p.get("api")("/api/tools");
      const mine = p.calls.filter(([u]) => ["/api/changes", "/api/mode", "/api/tools"].some((a) => u.startsWith(a)));  // the page's own timers may ask for something in between
      out.calls = mine.map(([u, b]) => [u.replace(sid, "SID"), b && { ...b, sid: b.sid === sid }]); out.stream = p.streams[0].url.endsWith("/lumiere/api/events?sid=" + sid);
    """)
    assert out == {"calls": [["/api/changes?sid=SID", None], ["/api/mode", {"mode": "ask", "sid": True}], ["/api/tools", None]], "stream": True}


def test_the_page_in_turkish(server):
    out = page(server, 'await p.settings("computer", 200); out.why = p.text("#setRows .needs-pc"); await p.settings("account", 200); out.text = p.text("#setRows");', lang="tr")
    assert out["why"].endswith("Bilgisayarın için ALICE'i indir") or "ALICE" in out["why"] and "needs ALICE" not in out["why"]
    assert "Sign out" not in out["text"] and "Your devices" not in out["text"]


def test_the_computer_s_keys_are_named_and_the_way_to_them_is_said(server):
    out = page(server, """
      const row = (source) => ({ key: "GEMINI_API_KEY", part_of: "GEMINI_API_KEY", label: "Gemini", field: "Key", provider: "gemini", set: !!source, source, preview: "••••1234", extra: [], pool: [] });
      answers["/api/keys"] = () => ({ keys: [row("")], pc_hint: "Turn them on there." });
      await p.settings("apikeys", 100); out.before = p.text("#setRows");
      answers["/api/keys"] = () => ({ keys: [row("pc")], pc_hint: "" });
      await p.settings("apikeys", 100); out.after = p.text("#setRows"); out.buttons = p.$$("#setRows button").map((b) => p.text(b));
    """)
    assert "Turn them on there." in out["before"] and "Turn them on there." not in out["after"]
    assert "••••1234 · from your computer" in out["after"] and "Delete" not in out["buttons"]  # its mark is on the computer


def test_memory_takes_the_place_of_an_open_project(server):
    out = page(server, """
      p.get("S").proj = { id: "20261201-120000-demo" }; p.$("#projectView").hidden = false;
      p.get("goSection")("kasa"); await p.settle(200);
      out.after = [!!p.get("S").proj, p.$("#projectView").hidden, !!p.$("#kasaPage")];
    """)
    assert out["after"] == [False, True, True]


def test_the_tasks_may_arrive_before_the_script_that_draws_them():
    """pane.js asks for them while the page still loads its last scripts; lumiere.js brings drawPane()."""
    source = (STATIC / "pane.js").read_text(encoding="utf-8")
    code = """
let ready, drawn = 0;
globalThis.document = { addEventListener: (name, f) => { if (name === "DOMContentLoaded") ready = f; } };
(0, eval)(SOURCE);
paneDraw();
const early = drawn;
globalThis.drawPane = () => { drawn += 1; };
ready(); paneDraw();
console.log(JSON.stringify([early, drawn]));
""".replace("SOURCE", json.dumps(source[source.index("function paneDraw()"):source.index("function paneOpen(")]))
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0 and json.loads(out.stdout) == [0, 2], out.stderr


def test_a_model_from_the_computer_leaves_nothing_to_set_up(server):
    out = page(server, """
      out.open = !!p.$("#wizard") && !p.$("#wizard").hidden;
      out.sent = p.calls.filter(([u, b]) => u === "/api/features/action").map((c) => c[1]);
    """, before='answers["/api/features"] = (b) => (b ? { ok: true } : { ok: true, features: [], keys: [], wizard: { pending: true, lang: "en" }, has_model: true });')
    assert out == {"open": False, "sent": [{"action": "done"}]}


@pytest.mark.parametrize("ready", [False, True])
def test_a_google_client_of_the_computer_says_what_google_wants_here(server, ready):
    out = page(server, f"""
      answers["/api/setup"] = () => ({{ google: {{ client: true, steps: [], found_json: "" }}, plugins: {{ items: [], errors: [], dir: "" }}, dcs: {{ dirs: [] }}, chatgpt: {{}}, phone: {{}} }});
      answers["/api/connect"] = () => ({{ connectors: [{{ name: "google_calendar", title: "Google Calendar", kind: "oauth2", ready: {str(ready).lower()}, status: "", env: "GOOGLE_CLIENT_ID", actions: [] }}], errors: [] }});
      await p.settings("connect", 200); out.text = p.text("#setRows");
      out.address = p.$$("#setRows input").some((n) => /\\/connect\\/return$/.test(n.value));
    """)
    assert ("Web application" in out["text"]) is not ready and out["address"] is not ready


def test_a_chat_with_answers_in_it_is_drawn_as_in_a_browser(server):
    """The page opens on the chat the server has: an answer of ALICE's is Markdown read through a <template>, and its
    code gets a box with a copy button. The macOS runner once had an answer there and the stand-in DOM failed (#1811)."""
    out = page(server, """
      out.text = p.text("#messages"); out.boxes = p.$$("#messages .codeblock").length;
      out.copy = p.$$("#messages .codeblock button").map((b) => b.dataset.copy);
    """, before="""answers["/api/history"] = () => [{ type: "user", text: "show me" },
      { type: "assistant", text: "Here it is:<pre><code class=\\"language-python\\">print(1)</code></pre>" }];""")
    assert "show me" in out["text"] and "Here it is:" in out["text"] and "print(1)" in out["text"]
    assert out["boxes"] == 1 and out["copy"] == ["code"]


def test_no_choice_that_would_make_every_command_fail(server):
    """The computer's own sandbox isn't in the container: "Always" would refuse each command."""
    look = 'await p.settings("permissions", 200); out.always = !!button("Always", p.$("#setRows")); out.text = p.text("#setRows");'
    out = page(server, look)
    assert not out["always"] and "small computer of your own" in out["text"]
    assert page(server, look, place="pc")["always"]


def test_a_setup_in_another_language_isn_t_asked_twice(server):
    """The page was sent in the browser's language and loads again at the end of the setup, in the person's own."""
    out = page(server, """
      const choose = async (words) => { p.$$("#wizard button").find((b) => p.text(b) === words).click(); await p.settle(200); };
      for (const words of ["Get started", "Skip for now", "Start using ALICE"]) await choose(words);
      out.went = p.went; out.kept = p.win.localStorage.getItem("alice.wizard");
    """, before='answers["/api/features"] = () => ({ ok: true, features: [], keys: [], wizard: { pending: true, lang: "tr" }, has_model: false });')
    assert out["went"] == ["reload"] and out["kept"] == "1"
