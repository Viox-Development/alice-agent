"use strict";
// AccountClient._refresh (alice/app/static/account.js), run by tests/test_account_js.py: which answers end a sign-in.
const A = require("../../alice/app/static/account.js");

async function main() {
  const out = [];
  for (const [status, answer] of JSON.parse(require("fs").readFileSync(0, "utf8"))) {
    const store = { load: async () => null, save: async () => {} };
    const keys = { deviceId: "d", public: (await A.DeviceKeys.generate()).public, sign: async () => new Uint8Array(1) };
    const fetchFn = async (url) => (url.endsWith("/v1/refresh") ? { status, json: async () => answer }
      : { status: 401, json: async () => ({ error: "Sign in again." }) });
    const c = new A.AccountClient({ url: "https://example.org", keys, store, fetchFn });
    c._tokens = { access: "a", refresh: "r" };
    let error = null;
    try { await c._request("GET", "/v1/x", undefined, { sign: false }); } catch (e) { error = e.status || 0; }
    out.push({ signedIn: c.signedIn, error });
  }
  process.stdout.write(JSON.stringify(out));
}

main().catch((e) => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
