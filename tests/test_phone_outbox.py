"""The phone's offline send queue (alice/app/static/backend.js makeOutbox, #1214 step 2): order, no doubles, cancel,
backoff, refusals. The logic runs in node (tests/js/outbox_check.js) against a fake clock and a fake store."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_outbox_logic():
    r = subprocess.run([NODE, str(ROOT / "tests" / "js" / "outbox_check.js")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FAIL" not in r.stdout
    assert r.stdout.count("ok   ") >= 10


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_outbox_sequence_and_draft_binding_across_reload(tmp_path):
    script = tmp_path / "check_1289_1290.js"
    backend_js = (ROOT / "alice" / "app" / "static" / "backend.js").as_posix()
    script.write_text(f"""
const assert = require("assert");
const {{ makeOutbox }} = require({backend_js!r});

(async () => {{
  // #1289: reserve sequence at submission, out-of-order add, and reload from store
  let saved = [];
  const store = {{
    load: async () => saved.map((x) => ({{ ...x }})),
    save: async (items) => {{ saved = items.map((x) => ({{ ...x }})); }},
  }};
  const timers = {{ set: () => 1, clear: () => {{}} }};
  const ob1 = makeOutbox({{ store, timers, send: async () => ({{ down: true }}) }});
  const s1 = await ob1.reserve();
  const s2 = await ob1.reserve();
  await ob1.add({{ id: "m2", sid: "", text: "second", seq: s2 }});
  await ob1.add({{ id: "m1", sid: "", text: "first", seq: s1 }});
  assert.deepStrictEqual((await ob1.list()).map((x) => x.id), ["m1", "m2"]);

  const ob2 = makeOutbox({{ store, timers, send: async () => ({{ down: true }}) }});
  assert.deepStrictEqual((await ob2.list()).map((x) => x.id), ["m1", "m2"]);

  // #1290: bindDraft persists SID for siblings and retries across reload, keeps other drafts distinct
  let draftSaved = [];
  const draftStore = {{
    load: async () => draftSaved.map((x) => ({{ ...x }})),
    save: async (items) => {{ draftSaved = items.map((x) => ({{ ...x }})); }},
  }};
  let nextChat = 0;
  const sends = [];
  let failFirst = true;
  let obA = null;
  const makeSender = (obRef) => async (it) => {{
    let sid = it.sid || "";
    if (!sid) {{
      sid = "S" + (++nextChat);
      await obRef().bindDraft(it.draftId || "", sid);
    }}
    sends.push({{ id: it.id, sid }});
    if (failFirst && it.id === "a1") {{
      failFirst = false;
      return {{ down: true }};
    }}
    return {{ ok: true, sid }};
  }};
  obA = makeOutbox({{ store: draftStore, timers, send: (it) => makeSender(() => obA)(it) }});
  await obA.add({{ id: "a1", sid: "", draftId: "d1", text: "one" }});
  await obA.add({{ id: "a2", sid: "", draftId: "d1", text: "two" }});
  await obA.add({{ id: "b1", sid: "", draftId: "d2", text: "other" }});

  await obA.kick();  // a1 binds d1->S1, then fails (down: true)
  assert.strictEqual(draftSaved.find((x) => x.id === "a1").sid, "S1");
  assert.strictEqual(draftSaved.find((x) => x.id === "a2").sid, "S1");
  assert.strictEqual(draftSaved.find((x) => x.id === "b1").sid, "");

  // Reload outbox after restart and flush
  let obB = null;
  obB = makeOutbox({{ store: draftStore, timers, send: (it) => makeSender(() => obB)(it) }});
  await obB.kick();
  assert.deepStrictEqual(sends, [
    {{ id: "a1", sid: "S1" }},
    {{ id: "a1", sid: "S1" }},
    {{ id: "a2", sid: "S1" }},
    {{ id: "b1", sid: "S2" }},
  ]);
  assert.strictEqual(nextChat, 2);
}})().catch((e) => {{ console.error(e); process.exit(1); }});
""", encoding="utf-8")
    r = subprocess.run([NODE, str(script)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
