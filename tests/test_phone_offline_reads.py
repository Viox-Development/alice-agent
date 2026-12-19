"""With the PC off, the relay answers 503: the phone shows the chats it keeps a copy of, as it does when the network is
gone and as the cloud backend already did (#1292). backend.js runs in a Node VM with a fake IndexedDB and fetch."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")

_HARNESS = r"""
const fs = require("fs"), vm = require("vm");
const KIND = process.argv[2], SRC = process.argv[3];
const stores = { kv: new Map(), outbox: new Map() };
let reads = 0;
const later = (f) => setTimeout(f, 0);
const db = {
  objectStoreNames: { contains: () => true },
  createObjectStore() {},
  transaction(name) {
    const tx = {};
    const os = {
      get(k) { reads++; return { result: stores[name].get(k) }; },
      put(v, k) { stores[name].set(k, v); return {}; },
      delete(k) { stores[name].delete(k); return {}; },
      openCursor() { const c = {}; later(() => { c.result = null; if (c.onsuccess) c.onsuccess(); }); return c; },
    };
    tx.objectStore = () => os;
    later(() => tx.oncomplete && tx.oncomplete());
    return tx;
  },
};
const indexedDB = { open() { const r = { result: db }; later(() => { if (r.onupgradeneeded) r.onupgradeneeded(); r.onsuccess(); }); return r; } };
let mode = "up";  // "up": the backend answers; "503": the relay or proxy answers 503; "throw": no network
const SESSIONS = JSON.stringify([{ id: "s1", title: "kept" }]);
async function fakeFetch(url) {
  url = String(url);
  if (url.endsWith("/hello")) return new Response(JSON.stringify({ api_versions: [1] }), { status: 200 });
  if (mode === "throw") throw new TypeError("Failed to fetch");
  if (mode === "503") return new Response(JSON.stringify({ error: "the PC is offline" }), { status: 503 });
  return new Response(SESSIONS, { status: 200 });
}
const ctx = {
  console, setTimeout, clearTimeout, setImmediate, Response, Headers, AbortController, TextEncoder, btoa, crypto,
  URL, indexedDB, fetch: fakeFetch, _: (s) => s,
  localStorage: { getItem: () => null, setItem() {} }, sessionStorage: { getItem: () => null, setItem() {} },
  document: { readyState: "complete", hidden: false, body: null, getElementById: () => null, addEventListener() {} },
  addEventListener() {}, location: { origin: "https://appassets.androidplatform.net", reload() {} },
  EventSource: function () {},
};
ctx.window = ctx;
ctx.ALICE_BACKEND = KIND === "pc" ? { kind: "pc", token: "k", active: "https://pc.example", app_version: "0.7.1" }
  : { kind: "cloud", account: "a1", base: "https://appassets.androidplatform.net/cloud", app_version: "0.7.1" };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(SRC, "utf8"), ctx);
const B = ctx.AliceBackend;
const wait = () => new Promise((r) => setTimeout(r, 20));
(async () => {
  const out = {};
  await B.ready;
  let r = await B.fetch("/api/sessions");
  out.up = [r.status, await r.text()];
  await wait();
  for (const m of ["503", "throw"]) {
    mode = m;
    const before = reads;
    try {
      r = await B.fetch("/api/sessions");
      out[m] = [r.status, await r.text(), !!r.headers.get("X-Alice-Cached"), reads - before];
    } catch (e) { out[m] = ["threw", String(e), false, reads - before]; }
  }
  mode = "503";  // a send is never answered from the copy
  r = await B.fetch("/api/send", { method: "POST", body: "{}" });
  out.send = [r.status, !!r.headers.get("X-Alice-Cached")];
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def _run(tmp_path: Path, kind: str) -> dict:
    js = tmp_path / "boot.js"
    js.write_text(_HARNESS, encoding="utf-8")
    p = subprocess.run(["node", str(js), kind, str(STATIC / "backend.js")], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr[-1500:]
    return json.loads(p.stdout.strip().splitlines()[-1])


@needs_node
@pytest.mark.parametrize("kind", ["pc", "cloud"])
def test_a_503_from_the_relay_shows_the_kept_chat_list(tmp_path, kind):
    out = _run(tmp_path, kind)
    kept = json.dumps([{"id": "s1", "title": "kept"}]).replace(" ", "")
    assert out["up"][0] == 200
    status, body, cached, reads = out["503"]
    assert status == 200 and cached and reads >= 1
    assert json.loads(body) == json.loads(kept)
    assert out["throw"][0] == 200 and out["throw"][2]  # no network: the copy too, as before
    assert out["send"] == [503, False]  # a write is never answered from the copy


@needs_node
def test_loading_the_chat_list_keeps_the_known_list_on_an_error(tmp_path):
    src = (STATIC / "m.js").read_text(encoding="utf-8")
    m = re.search(r"^async function loadSessions\(\) \{\n.*?^\}\n", src, re.M | re.S)
    assert m
    js = tmp_path / "sessions.js"
    js.write_text("""
const S = { sessions: [{ id: "s1" }] };
let answer = { error: "the PC is offline" };
const api = async () => answer;
const drawChatHead = () => {};
""" + m.group(0) + """
(async () => {
  await loadSessions(); const kept = S.sessions.map((s) => s.id);
  answer = [{ id: "s2" }]; await loadSessions(); const fresh = S.sessions.map((s) => s.id);
  console.log(JSON.stringify([kept, fresh]));
})();
""", encoding="utf-8")
    p = subprocess.run(["node", str(js)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr[-1500:]
    assert json.loads(p.stdout) == [["s1"], ["s2"]]
