"""The phone page in a browser, without a computer (place "web"): m.html with its real scripts over a stand-in browser
(phone_page.js). What it asks for, what it says, and what it leaves behind."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")

SERVER = r"""
const { phone, Event, PC_ONLY } = require(process.argv[2]);
const STATE = { session: "s1", main: "s1", mode: "ask", model: "groq:big", thinking: "high", busy: false, running: [], pending: [], ctx_tokens: 500, ctx_window: 1000 };
const WAYS = { identities: [{ kind: "email", id: "x", hint: "a…@example.com" }], passkeys: [], password: false, name: "" };
let reset = null;
let more = () => null;  // a case's own answers
const answer = (m, u, b) => {
  const own = more(m, u, b);
  if (own) return own;
  if (u.startsWith("/api/state")) return { ...STATE };
  if (u === "/api/sessions") return [{ id: "s1", title: "One", updated: 1e9 }, { id: "s2", title: "Two", updated: 1e9 }];
  if (u.startsWith("/api/history")) return [{ type: "user", text: "hi" }, { type: "assistant", text: "see [this](https://a.invalid/x), [top](#top)" }];
  if (u === "/api/kasa/tree") return { ok: true, notes: [] };
  if (["/api/projects", "/api/tasks/approvals"].includes(u) || u.startsWith("/api/changes?")) return [];
  if (u === "/api/account/action" && b.action === "about") return { ok: true, info: { ways: WAYS, usage: { bytes: 5e6, most_bytes: 1e9 }, space: { bytes: 3e9, most_bytes: 1e10 }, reset } };
  if (u === "/api/account/action" && b.action === "devices") return { ok: true, devices: [{ id: "web:1", name: "Safari, iPhone", kind: "web", state: "approved", this: true },
    { id: "web:2", name: "Chrome, Windows", kind: "web", state: "approved", last_seen: 1e9 }, { id: "d1", name: "Pixel", kind: "phone", state: "approved" }] };
  return { ok: true };
};
const says = (p, s) => { const n = p.$(s); return n && !n.hidden ? n.textContent : ""; };
const posts = (p, u) => p.asked.filter((a) => a[0] === "POST" && a[1] === u).map((a) => a[2]);
const write = async (p, text) => { p.$("#q").value = text; p.eval("send()"); await p.wait(50); };
const out = {};
"""


def _run(tmp_path: Path, code: str) -> dict:
    js = tmp_path / "case.js"
    js.write_text(SERVER + "\n(async () => {\n" + code + "\nconsole.log('\\n' + JSON.stringify(out));\nprocess.exit(0);\n})()"
                  ".catch((e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
    p = subprocess.run(["node", str(js), str(HERE / "phone_page.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr[-2500:]
    return json.loads(p.stdout.strip().splitlines()[-1])


# ------------------------------------------------------------------------------------------------- what needs a computer
def test_the_computer_tab_opens_its_sessions_and_says_what_the_other_part_needs(tmp_path):
    out = _run(tmp_path, """
    const p = await phone({ answer });
    await p.wait(100);
    await p.tap("Computer", p.$("#dmTabs"));
    out.first = [p.$("#dmPaneSess").hidden, p.$("#dmPanePc").hidden];
    await p.tap("Computer", p.$("#dmPcSeg"));
    await p.wait(20000);
    const pane = p.$("#dmPanePc");
    out.line = says(p, "#dmPanePc > .needs-pc");
    out.parts = pane.children.length;
    out.on = pane.children.filter((c) => !c.inert).map((c) => c.className);
    out.there = ["#dmLive", "#hero", ".dm-pc-quick", "#tele", "#cmdIn"].filter((s) => !p.$("#dmPanePc " + s));
    out.numbers = p.$$("#tele b").map((b) => b.textContent);
    out.name = says(p, "#pcName");
    out.asked = p.asked.map((a) => a[1]).filter((u) => PC_ONLY.some((x) => u.startsWith(x)));
    """)
    assert out["first"] == [False, True]
    assert out["line"].startswith("Seeing and using a screen") and "Get ALICE for your computer" in out["line"]
    assert out["on"] == ["needs-pc"] and out["parts"] > 8 and out["there"] == []
    assert set(out["numbers"]) == {"–"} and out["name"] == "Computer"
    assert out["asked"] == []  # nothing is asked of a computer that isn't there


def test_a_page_the_computer_served_is_as_it_was(tmp_path):
    out = _run(tmp_path, """
    const p = await phone({ answer, place: "" });
    await p.wait(100);
    await p.tap("Computer", p.$("#dmTabs"));
    await p.wait(3000);
    out.pc = [p.$("#dmPanePc").hidden, p.$$(".needs-pc").length, p.$$("[inert]").map((n) => n.id)];
    out.asked = PC_ONLY.filter((x) => p.asked.some((a) => a[1].startsWith(x)));
    p.eval('show("more")');
    await p.wait(100);
    out.more = p.$("#moreBody").textContent;
    out.kept = [p.eval("AliceBackend.kind"), p.eval("AliceBackend.sidKey"), p.eval("AliceBackend.outbox")];
    await write(p, "/usage");
    out.toast = says(p, "#toast");
    """)
    assert out["pc"] == [False, 0, ["drawer"]] and "/api/live/" in out["asked"] and "/api/remote/screen" in out["asked"]
    assert "Android" not in out["more"] and "Account" not in out["more"]
    assert out["kept"] == ["served", "alice.sid", None] and out["toast"] == "/usage works in ALICE on the computer"


def test_more_keeps_every_line_and_says_what_is_missing(tmp_path):
    out = _run(tmp_path, """
    for (const [who, agent] of [["iphone", undefined], ["android", "Mozilla/5.0 (Linux; Android 16; Pixel 10) Chrome/140.0 Mobile Safari/537.36"]]) {
      const p = await phone({ answer, agent });
      await p.wait(100);
      p.eval('show("more")');
      await p.wait(100);
      const hey = p.$$("#moreBody .mx-line").find((n) => n.textContent.includes("Hey Alice"));
      out[who] = { hey: [hey.querySelector("[role=switch]").disabled, says(p, "[data-needs-pc=hey]")], app: says(p, "[data-needs-app=update]"),
        links: p.$$("[data-needs-app] a").map((a) => [a.href, a.target]), who: says(p, ".mx-who"), all: p.$("#moreBody").textContent };
    }
    """)
    for who in ("iphone", "android"):
        assert out[who]["hey"][0] is True and "microphone" in out[who]["hey"][1]
        assert "newest version" in out[who]["app"] and "ring your phone" in out[who]["all"]
        assert out[who]["who"].startswith("a…@example.com · connected")
        for name in ("Do not disturb", "Automations", "Notes", "Health", "Settings", "Chat history", "Model", "Appearance",
                     "Account and cloud", "Connection", "App"):
            assert name in out[who]["all"], name
    assert out["iphone"]["links"] == []  # there is no app for it
    assert out["android"]["links"] == [["https://github.com/Viox-Development/alice-agent/releases/latest/download/ALICE.apk", "_blank"]]


@pytest.mark.parametrize("cmd,tab,title", [
    ("compact", "pc", "Context"), ("cwd", "pc", "Context"), ("diff", "pc", "Changes"), ("usage", "more", "Usage"), ("tools", "more", "Tools"),
    ("mcp", "more", "Tools"), ("permissions", "more", "Permissions and safety"), ("config", "more", "Settings"), ("doctor", "more", "Health"),
    ("memory", "mem", "Memory"), ("tasks", "bell", "Focus"), ("theme", "chat", "Appearance"), ("update", "chat", ""), ("rewind", "chat", "")])
def test_a_command_of_the_wide_page_leads_to_the_page_here(tmp_path, cmd, tab, title):
    out = _run(tmp_path, f"""
    const p = await phone({{ answer }});
    await p.wait(100);
    await write(p, "/{cmd}");
    await p.wait(200);
    out.tab = p.eval("S.tab");
    out.seen = [...p.$$("#v-" + out.tab + " h1"), ...p.$$("#v-" + out.tab + " h2"), ...p.$$("#sheet h3")].map((n) => n.textContent);
    out.toast = says(p, "#toast");
    out.left = p.$("#q").value;
    out.sent = posts(p, "/api/send").length + posts(p, "/api/rewind").length + posts(p, "/api/compact").length;
    """)
    assert out["tab"] == tab and out["left"] == "" and out["sent"] == 0
    assert not title or title in out["seen"], out["seen"]
    assert "computer" not in out["toast"]
    if cmd == "update":
        assert "keeps ALICE up to date" in out["toast"]
    if cmd == "rewind":
        assert out["toast"] == "No message to rewind to"  # the chat's only message has no place to go back to


def test_going_back_in_a_chat(tmp_path):
    out = _run(tmp_path, """
    const said = [{ type: "user", text: "old", mi: undefined }, { type: "user", text: "first", mi: 1 }, { type: "assistant", text: "a" }, { type: "user", text: "second", mi: 3 },
      { type: "user", text: "in between", mi: null }];
    more = (m, u) => (u.startsWith("/api/history") ? said : u === "/api/rewind" ? { ok: true, text: "first", restored: ["a.txt"], history: [], ...STATE } : null);
    const p = await phone({ answer });
    await p.wait(100);
    await write(p, "/undo");
    await p.wait(100);
    out.offered = p.$$("#sheet .opt b").map((b) => b.textContent);
    await p.tap("first", p.$("#sheet"));
    out.asks = says(p, "#sheet .sub");
    out.before = posts(p, "/api/rewind").length;
    said.splice(1);
    await p.tap("Rewind", p.$("#sheet .btns"));
    await p.wait(100);
    out.sent = posts(p, "/api/rewind");
    out.toast = says(p, "#toast");
    out.chat = p.$("#msgs").textContent.includes("second");
    """)
    assert out["offered"] == ["second", "first"]  # the newest first, and only those that have a place to go back to
    assert "undone" in out["asks"] and out["before"] == 0
    assert out["sent"] == [{"mi": 1, "sid": "s1"}] and out["toast"] == "Rewound, 1 file restored" and out["chat"] is False


def test_the_first_visit_asks_for_a_model_once(tmp_path):
    out = _run(tmp_path, """
    more = (m, u) => (u === "/api/features" ? { ok: true, has_model: false } : u === "/api/connect/auth" ? { ok: true, url: "https://openrouter.ai/auth?x=1" } : null);
    const p = await phone({ answer });
    await p.wait(100);
    p.win.location.assign = (u) => p.went.push(u);  // the stand-in opens no tab, as an app on a Home Screen
    p.eval("webFirstVisit()");
    await p.wait(50);
    out.offered = p.$$("#sheet .opt b").map((b) => b.textContent);
    await p.tap("Sign in with OpenRouter", p.$("#sheet"));
    await p.wait(50);
    out.sent = posts(p, "/api/connect/auth");
    out.went = p.went;
    p.$("#sheet").hidden = true;
    p.eval("webFirstVisit()");
    await p.wait(50);
    out.again = !p.$("#sheet").hidden;
    """)
    assert out == {"offered": ["Sign in with OpenRouter", "Paste an API key", "Skip for now"], "sent": [{"name": "openrouter"}],
                   "went": ["https://openrouter.ai/auth?x=1"], "again": False}


def test_what_a_chat_changed_is_asked_for_that_chat(tmp_path):
    out = _run(tmp_path, """
    more = (m, u) => (u.startsWith("/api/subagents?") ? { subs: [{ id: "a1", status: "running", label: "x" }, { id: "a2", status: "done", label: "y" }], defs: [] } : null);
    const p = await phone({ answer, at: "/lumiere/chat/s2", kept: { "alice.sid.web-ada": "s2" } });
    await p.wait(1000);
    p.eval('DMWP.changes = [{ path: "a.txt", status: "modified" }]; show("pc"); dmwChangesPage()');
    await p.tap("Undo a.txt");
    await p.tap("Undo", p.$("#sheet"));
    p.eval("dmwContextPage()");
    await p.tap("Summarize now");
    p.eval("dmwAgentsPage(); STACK.pc[STACK.pc.length - 1].refresh()");
    await p.wait(50);
    await p.tap("Stop it");
    p.$$(".dmw-follow input").pop().value = "go on";
    await p.tap("Send", p.$$(".dmw-follow").pop());
    p.eval('S.status.missing = { browser: "browser" }; dmwBrowserPage()');
    out.browser = [p.find("Start the browser").disabled, p.$$(".page .needs-pc").length];
    out.posts = Object.fromEntries(["changes/revert", "compact", "subagents/stop", "subagents/send"].map((x) => [x, posts(p, "/api/" + x)[0]]));
    out.gets = [...new Set(p.asked.map((a) => a[1]).filter((u) => /^\\/api\\/(changes|subagents)(\\?|$)/.test(u)))].sort();
    """)
    assert out["posts"] == {"changes/revert": {"path": "a.txt", "sid": "s2"}, "compact": {"sid": "s2"},
                            "subagents/stop": {"id": "a1", "sid": "s2"}, "subagents/send": {"id": "a2", "text": "go on", "sid": "s2"}}
    assert out["browser"] == [True, 1]  # there is no browser where ALICE runs
    assert out["gets"] == ["/api/changes?sid=s2", "/api/subagents?sid=s2"]


# ----------------------------------------------------------------------------------------------------- links, Back, calls
def test_a_link_opens_beside_alice_and_back_closes_what_is_on_top(tmp_path):
    out = _run(tmp_path, """
    const p = await phone({ answer });
    await p.wait(100);
    for (const a of p.$$("#msgs a")) a.click();
    out.clicked = p.clicked;
    p.eval('show("pc"); dmwContextPage(); dmFileViewer({ name: "a.html", path: "a.html" }, "about:blank")');
    await p.wait(300);
    const back = async () => { p.win.dispatchEvent(new Event("popstate")); await p.wait(500); return [p.$$(".dmc-viewer").length, p.eval("STACK.pc.length")]; };
    out.before = [p.$$(".dmc-viewer").length, p.eval("STACK.pc.length")];
    out.after = [await back(), await back()];
    """)
    assert out["clicked"] == [["https://a.invalid/x", "_blank"]]  # "#top" leads nowhere, and is no step back either
    assert out["before"] == [1, 1] and out["after"] == [[0, 1], [0, 0]]


def test_a_file_opens_in_a_tab_and_a_pdf_is_handed_to_the_phone(tmp_path):
    out = _run(tmp_path, """
    more = (m, u) => (u.startsWith("/api/file_link") ? { ok: true, url: "/api/file_get?" + u.split("?")[1] + "&k=1" } : null);
    const p = await phone({ answer });
    await p.wait(100);
    p.eval('dmFileOpen({ name: "a.pdf", path: "a.pdf" })');
    await p.wait(100);
    out.pdf = [p.opened.length, p.clicked];
    p.eval('dmFileOpen({ name: "a.docx", path: "a.docx" })');
    out.other = p.opened.length;
    """)
    assert out == {"pdf": [0, [["https://app.example/lumiere/api/file_get?path=a.pdf&k=1", ""]]], "other": 1}


def test_the_tap_that_opens_a_call_lets_her_voice_play_later(tmp_path):
    out = _run(tmp_path, """
    const played = [], said = [];
    const p = await phone({ answer, more: { Audio: class { play() { played.push(String(this.src).slice(0, 15)); return Promise.resolve(); } pause() {} },
      speechSynthesis: { speak: (u) => said.push(u.text), cancel() {} }, SpeechSynthesisUtterance: class { constructor(t) { this.text = t; } },
      AudioContext: class { createOscillator() { return {}; } close() {} } } });
    p.win.navigator.mediaDevices = { getUserMedia: async () => ({}) };
    await p.wait(100);
    p.$("#faceBtn").click();  // Safari plays later sounds only from a player that a tap has started
    out.played = played; out.said = said;
    """)
    assert out == {"played": ["data:audio/wav;"], "said": [""]}


def test_safari_s_keyboard_leaves_the_page_the_height_that_is_left(tmp_path):
    out = _run(tmp_path, """
    let fit;
    const vv = { height: 800, scale: 1, addEventListener: (_t, f) => { fit = f; } };
    const p = await phone({ answer, more: { visualViewport: vv, CSS: { supports: (k) => k === "-webkit-touch-callout" } } });
    const root = p.doc.documentElement.style;
    vv.height = 460.4; fit(); out.open = root.getPropertyValue("--dm-vh");
    vv.height = 790; fit(); out.shut = root.getPropertyValue("--dm-vh");
    const q = await phone({ answer, more: { visualViewport: { height: 800, scale: 1, addEventListener: (_t, f) => { fit = f; } }, CSS: { supports: () => false } } });
    q.win.visualViewport.height = 400; fit(); out.other = q.doc.documentElement.style.getPropertyValue("--dm-vh");
    """)
    assert out == {"open": "460px", "shut": "", "other": ""}  # other browsers make the page shorter themselves


# ----------------------------------------------------------------------------------------------- the session and the way
def test_the_line_at_the_top_says_what_is_going_on(tmp_path):
    out = _run(tmp_path, """
    let up;
    const started = new Promise((r) => { up = r; });
    let p = await phone({ answer: async (...a) => { await started; return answer(...a); } });
    await p.wait(1000);
    out.soon = says(p, "#offline");
    await p.wait(1500);
    out.starting = says(p, "#offline");
    up();
    await p.wait(100);
    out.there = says(p, "#offline");
    more = (m, u) => (u.startsWith("/api/") ? { _status: 503, ok: false, code: "full", error: "Every place is taken." } : null);
    p.eval("loadProjects()");
    await p.wait(2000);
    out.full = says(p, "#offline");
    more = () => "down";
    p.eval("loadProjects()");
    await p.wait(100);
    p.eval("showOffline(true)");
    out.gone = says(p, "#offline");
    // what was read stays readable while the page is open, and only there
    p.eval("loadHistory()");
    await p.wait(100);
    out.read = p.$("#msgs").textContent.includes("see this");
    """)
    assert out["soon"] == "" and out["starting"] == "Starting your ALICE…" and out["there"] == ""
    assert out["full"] == "Every place is taken." and out["gone"] == "Can't reach ALICE, retrying…" and out["read"] is True


def test_a_message_waits_and_goes_out_and_only_an_own_browser_keeps_it(tmp_path):
    out = _run(tmp_path, """
    for (const own of [true, false]) {
      const disk = {}, o = out[own] = {};
      more = (m, u) => (u === "/api/send" ? "down" : null);
      let p = await phone({ answer, own, disk });
      await p.wait(100);
      await write(p, "later");
      o.queued = p.$$("[data-queued]").length;
      o.disk = JSON.stringify(Object.values(disk).map((s) => Object.fromEntries(Object.entries(s).map(([k, m]) => [k, [...m]])))).includes("later");
      let stopped = false;
      p.win.dispatchEvent(new Event("beforeunload", { preventDefault() { stopped = true; } }));
      o.asks = stopped;
      more = () => null;
      if (own) p = await phone({ answer, own, disk });  // the page opened again
      p.win.dispatchEvent(new Event("online"));
      await p.wait(5000);
      o.sent = posts(p, "/api/send").filter((b) => b.text === "later").length;
      o.left = JSON.stringify([...((disk["alice-backend"] || {}).outbox || new Map())]);
    }
    """)
    assert out["true"] == {"queued": 1, "disk": True, "asks": False, "sent": 1, "left": "[]"}
    assert out["false"] == {"queued": 1, "disk": False, "asks": True, "sent": 2, "left": "[]"}  # the first try, then the one that went


def test_nothing_of_the_account_stays_after_its_session(tmp_path):
    out = _run(tmp_path, """
    for (const how of ["ended", "signed out"]) {
      const disk = { other: {} }, o = out[how] = {};
      more = (m, u) => (u === "/api/send" ? "down" : null);
      const p = await phone({ answer, disk });
      await p.wait(100);
      await write(p, "a secret");
      p.win.sessionStorage.setItem("x", "1");
      if (how === "ended") { more = () => ({ _status: 401, ok: false, code: "signed_out" }); p.eval("loadProjects(); loadSessions()"); } else {
        p.eval("dmAccount()");
        await p.tap("Sign out", p.$("#sheet"));
        o.warned = says(p, "#sheet").includes("One message hasn't gone out yet");
        await p.tap("Sign out", p.$("#sheet .btns"));
        o.asked = posts(p, "/api/account/action").map((b) => b.action).filter((a) => a !== "about");
      }
      await p.wait(3000);
      Object.assign(o, { went: p.went, disk: Object.keys(disk), local: p.win.localStorage.length, session: p.win.sessionStorage.length, seen: p.doc.documentElement.style.visibility });
    }
    """)
    gone = {"went": ["/lumiere/signin?to=%2Flumiere"], "disk": [], "local": 0, "session": 0, "seen": "hidden"}
    assert out["ended"] == gone
    assert out["signed out"] == {**gone, "went": ["/lumiere"], "warned": True, "asked": ["sign_out"]}


def test_another_account_s_things_are_never_shown(tmp_path):
    out = _run(tmp_path, """
    const disk = {};
    const kept = { "alice.who": "bo", "alice.sid.web-bo": "bo-chat", "alice.sid": "old" };
    const p = await phone({ answer, account: "ada", kept, disk });
    await p.wait(100);
    out.kept = Object.fromEntries(p.win.localStorage.all);
    // someone else signed in here while this page stayed open: it loads again, as theirs, and not in a circle
    more = () => ({ _status: 403, ok: false, code: "foreign" });
    p.eval("loadProjects(); loadSessions()");
    await p.wait(100);
    out.went = p.went;
    const q = await phone({ answer, before: (x) => x.win.sessionStorage.setItem("alice.again", String(x.clock.now - 5000)) });
    await q.wait(2000);
    out.again = q.went;
    """)
    assert out["kept"]["alice.who"] == "ada" and out["kept"]["alice.sid.web-ada"] == "s1"
    assert "alice.sid.web-bo" not in out["kept"] and "alice.sid" not in out["kept"]
    assert out["went"] == ["reload"] and out["again"] == []


# ------------------------------------------------------------------------------------------------------------ the account
def test_the_account_page(tmp_path):
    out = _run(tmp_path, """
    const p = await phone({ answer });
    await p.wait(100);
    p.eval("dmAccount()");
    out.menu = p.$("#sheet .dm-acct-who").textContent;
    await p.tap("Account and cloud", p.$("#sheet"));
    await p.wait(100);
    const page = p.$("#v-more .page");
    out.text = page.textContent;
    out.addresses = [p.eval("aliceAddress.where()")];
    out.off = page.querySelectorAll("button").filter((b) => b.disabled).map((b) => b.textContent);
    out.line = says(p, "[data-needs-app=keys]");
    out.outs = page.querySelectorAll(".mx-act").map((b) => b.textContent);
    await p.tap("Remove", page);
    await p.tap("Remove", p.$("#sheet .btns"));
    await p.tap("Browsers and devices", page);
    await p.wait(100);
    const devs = p.$$("#v-more .page").pop();
    out.text += devs.textContent; out.addresses.push(p.eval("aliceAddress.where()"));
    out.outs.push(...devs.querySelectorAll(".mx-act").map((b) => b.textContent));
    await p.tap("Sign out", devs.querySelectorAll(".mx-act").find((b) => b.textContent === "Sign out").up);
    await p.tap("Sign out", p.$("#sheet .btns"));
    await p.tap("Sign out of every browser", page);
    await p.tap("Sign out", p.$("#sheet .btns"));
    await p.wait(2000);
    out.asked = posts(p, "/api/account/action").filter((b) => !["about", "devices"].includes(b.action));
    out.went = p.went;
    reset = { at: 1790000000 };
    // Settings leads to the same page; the computer's own one is about its cloud and its phone bridge
    const q = await phone({ answer });
    await q.wait(100);
    q.eval('show("more"); sxPhoneOpen("account")');
    await q.wait(100);
    out.settings = q.$("#v-more .page").textContent.includes("Browsers and devices");
    out.reset = says(q, "#v-more .page .mx-note");
    """)
    assert out["addresses"] == ["/account", "/account/devices"]
    assert out["menu"] == "ALICE · a…@example.com · connected"
    for part in ("You are signed in as a…@example.com.", "Safari, iPhone", "browser · this browser", "Chrome, Windows", "Pixel", "phone",
                 "Code by e-mail", "Space used", "Your ALICE here: 2.8 GB of 9.3 GB", "From your phone and computers: 4.8 MB of"):
        assert part in out["text"], part
    assert len(out["off"]) == 6 and {"Recovery code", "Lost every device and the code?", "Delete the account"} <= set(out["off"])
    assert "asked to empty it" in out["reset"] and "Stop it" in out["reset"]
    assert "never in a browser" in out["line"] and out["outs"] == ["Remove", "Sign out"]  # this browser signs out below, a device not from here
    assert out["asked"] == [{"action": "remove_way", "kind": "email", "id": "x"}, {"action": "revoke", "device": "web:2"}, {"action": "sign_out_everywhere"}] and out["went"] == ["/lumiere"]
    assert out["settings"] is True
