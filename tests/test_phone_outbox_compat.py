"""An app the hello tells to update sends nothing from its outbox and keeps the queue on the phone (#1293).
backend.js runs in a Node VM with a fake IndexedDB, fetch and DOM; every delivery trigger is fired."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")

_HARNESS = r"""
const fs = require("fs"), vm = require("vm");
const HELLO = JSON.parse(process.argv[2]), SRC = process.argv[3];
const stores = { kv: new Map(), outbox: new Map([["cloud-a1", [{ id: "m1", sid: "s1", text: "queued", at: 1 }]]]) };
const later = (f) => setTimeout(f, 0);
const db = {
  objectStoreNames: { contains: () => true },
  createObjectStore() {},
  transaction(name) {
    const tx = {};
    const os = {
      get(k) { return { result: stores[name].get(k) }; },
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
const posts = [];
async function fakeFetch(url, init) {
  url = String(url);
  if (url.includes("/hello")) return new Response(JSON.stringify(HELLO), { status: 200 });
  if (init && init.method === "POST") { posts.push(url); return new Response(JSON.stringify({ ok: true, sid: "s1" }), { status: 200 }); }
  return new Response("[]", { status: 200 });
}
const handlers = [];
const node = () => ({ style: {}, setAttribute() {}, appendChild() {}, replaceChildren() {}, addEventListener() {} });
const overlays = [];
const ctx = {
  console: { info() {}, log() {}, error: console.error, warn() {} }, setTimeout, clearTimeout, setImmediate, Response,
  Headers, AbortController, TextEncoder, btoa, crypto, URL, indexedDB, fetch: fakeFetch, _: (s) => s,
  localStorage: { getItem: () => null, setItem() {} }, sessionStorage: { getItem: () => null, setItem() {} },
  document: { readyState: "complete", hidden: false, getElementById: () => null, createElement: node,
              body: { appendChild: (o) => overlays.push(o) },
              addEventListener: (t, f) => handlers.push(f) },
  addEventListener: (t, f) => handlers.push(f), location: { origin: "https://appassets.androidplatform.net", reload() {} },
  EventSource: function () {},
};
ctx.window = ctx;
ctx.ALICE_BACKEND = { kind: "cloud", account: "a1", base: "https://appassets.androidplatform.net/cloud", app_version: "0.7.1" };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(SRC, "utf8"), ctx);
const B = ctx.AliceBackend;
const wait = () => new Promise((r) => setTimeout(r, 30));
(async () => {
  await B.ready; await wait();
  for (const f of handlers) { try { f(); } catch (e) { /* DOMContentLoaded-only ones */ } }  // online, page in front
  await wait();
  await B.outbox.kick(); await wait();  // the event stream opening (m.js connect)
  console.log(JSON.stringify({ overlays: overlays.length, posts: posts.length, left: (await B.outbox.list()).length,
                                stored: (stores.outbox.get("cloud-a1") || []).length }));
  process.exit(0);  // the outbox retry timer would keep node running
})().catch((e) => { console.error(e); process.exit(1); });
"""


def _run(tmp_path: Path, hello: dict) -> dict:
    js = tmp_path / "boot.js"
    js.write_text(_HARNESS, encoding="utf-8")
    p = subprocess.run(["node", str(js), json.dumps(hello), str(STATIC / "backend.js")], capture_output=True,
                       text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr[-1500:]
    return json.loads(p.stdout.strip().splitlines()[-1])


@needs_node
@pytest.mark.parametrize("hello", [{"api_versions": [1], "min_app_version": "0.7.2"}, {"api_versions": [2]},
                                   {"api_versions": [0]}])
def test_an_app_that_must_update_keeps_its_outbox(tmp_path, hello):
    out = _run(tmp_path, hello)
    assert out == {"overlays": 1, "posts": 0, "left": 1, "stored": 1}


@needs_node
def test_a_compatible_hello_still_sends_the_outbox(tmp_path):
    out = _run(tmp_path, {"api_versions": [1], "min_app_version": "0.7.1"})
    assert out["overlays"] == 0 and out["posts"] == 1 and out["left"] == 0 and out["stored"] == 0
