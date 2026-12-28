"""The phone page on a cloud chat shows no control whose operation the cloud doesn't have (#1050): a tap on Call ended
in "Not available in the cloud yet". The real page over the stand-in browser of phone_page.js, as the app bundles it."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from alice.account import cloud_app

HERE = Path(__file__).parent
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")

CASE = r"""
const { phone } = require(process.argv[2]);
const STATE = { host: "cloud", session: "20261227-100000-ab12", main: "", mode: "ask", model: "groq:big", model_menu: true, model_ready: true,
  busy: false, running: [], pending: [] };
const asked = [];
// the app's own origin passes /cloud/api/v1/<op> on; anything else would be a request the cloud doesn't answer
const fetch = async (url, init) => {
  asked.push([(init && init.method) || "GET", String(url), init && init.body]);
  const op = String(url).split("/api/v1/")[1].split("?")[0];
  const body = op === "sessions" ? [{ id: STATE.session, title: "One", updated: 1e9 }] : op === "history"
    ? [{ type: "tool", name: "send_file", summary: "", files: [{ name: "report.pdf", path: "C:/report.pdf", size: 10 }] }]
    : op === "models" ? { ok: true, providers: [], picked: "", default: "" } : { ok: true, ...STATE };
  return new Response(JSON.stringify(body), { status: 200 });
};
(async () => {
  const p = await phone({ place: "", fetch, more: {}, before: (p) => { p.win.ALICE_BACKEND = { kind: "cloud", account: "ada", base: "/cloud" }; },
    kept: { "alice-tab": "bell" } });
  await p.wait(100);
  const out = {};
  const shown = (s) => { let n = p.$(s); if (!n) return false; for (; n && n.hidden !== undefined; n = n.parentNode) if (n.hidden) return false; return true; };
  const words = (within) => p.$$(within).map((n) => n.textContent.trim());
  out.controls = ["#faceBtn", "#dmTabs [data-tab=\"chat\"]", "#dmTabs [data-tab=\"bell\"]", "#dmTabs [data-tab=\"proj\"]", "#pcBtn", "#chMemory", "#chNew", "#chArchived"].filter(shown);
  out.face = p.$("#faceBtn").disabled;
  out.tab = p.eval("S.tab");
  out.fileButtons = p.$$("#msgs .lu-file button").map((b) => !b.disabled);
  p.$("#acctBtn").click(); await p.settle();
  out.account = words("#sheet .dm-mi");
  p.eval("closeSheet()"); await p.wait(500);
  await p.tap("Sessions", p.$("#dmTabs"));
  out.pc = [!!p.$("#dmPaneSess"), !!p.$("#dmPanePc"), !!p.$("#dmPcSeg"), !!p.$("#dmwChat"), p.$$("#dmChips button").length];
  p.eval("show('more')"); await p.wait(100);
  out.more = words("#moreBody .mx-line-t, #moreBody .mx-go-t, #moreBody button, #moreBody h2, #moreBody h3").join("|");
  p.eval("sessionMenu(S.sessions[0])"); await p.settle();
  out.menu = words("#sheet .opt b");
  p.eval("closeSheet()"); await p.wait(500);
  p.eval("show('chat')");
  for (const c of ["/clear", "/mode plan", "/effort high", "/rewind", "/export", "/rename x", "/recap", "/help"]) { p.$("#q").value = c; p.eval("send()"); await p.wait(50); }
  out.toast = p.$("#toast").textContent;
  p.$("#q").value = "/model groq:big"; p.eval("send()"); await p.wait(50);
  out.sheet = words("#sheet h3");
  out.ops = [...new Set(asked.map((a) => a[0] + " " + a[1].split("/api/v1/")[1].split("?")[0]))];
  console.log("\n" + JSON.stringify(out));
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_a_cloud_chat_shows_only_what_the_cloud_answers(tmp_path):
    js = tmp_path / "case.js"
    js.write_text(CASE, encoding="utf-8")
    p = subprocess.run(["node", str(js), str(HERE / "phone_page.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr[-2500:]
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert out["controls"] == ["#faceBtn", '#dmTabs [data-tab="chat"]', "#pcBtn"] and out["face"] is True
    assert out["tab"] == "chat"  # the Focus tab saved from a computer doesn't open
    assert out["fileButtons"] == [False]  # a moved chat's file is named, with nothing to open or save
    assert not {"Call ALICE", "Activity", "Automations", "Health"} & set(out["account"]) and "New chat" in out["account"]
    assert out["pc"] == [True, False, False, False, 1]  # Sessions only, with the model as its one setting
    for gone in ("Do not disturb", "Automations", "Notes", "Health", "Settings", "Right now"):
        assert gone not in out["more"]
    assert "Chat history" in out["more"] and "Model" in out["more"]
    assert out["menu"][-1] == "Delete" and not {"Rename", "Pin"} & set(out["menu"])
    assert out["toast"] == "Not available in the cloud yet"
    assert out["sheet"] == ["This chat's model"]  # /model opens the cloud's list; its old form was refused
    # nothing was asked that the server doesn't have
    for line in out["ops"]:
        method, op = line.split()
        assert op in (cloud_app.GET_OPS if method == "GET" else cloud_app.POST_OPS), line
