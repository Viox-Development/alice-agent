// The phone in tests/test_account_js.py::test_a_phone_signs_in_and_reaches_the_pc: one JSON line in, one out, per step.
"use strict";
const A = require("../../alice/app/static/account.js");
const readline = require("readline");

async function main() {
  const lines = readline.createInterface({ input: process.stdin })[Symbol.asyncIterator]();
  const say = (x) => process.stdout.write(JSON.stringify(x) + "\n");
  const job = JSON.parse((await lines.next()).value);

  let saved = null;
  const store = { load: async () => saved, save: async (d) => { saved = JSON.parse(JSON.stringify(d)); } };
  const keys = await A.DeviceKeys.generate();
  const phone = new A.AccountClient({ url: job.url, keys, kind: "phone", name: "Test phone", store });
  const state = await phone.signIn(job.name, job.password, job.totp);
  const [code, fingerprint] = await phone.approvalCode();
  say({ state, device: keys.deviceId, code, fingerprint });

  const go = JSON.parse((await lines.next()).value);
  const again = await new A.AccountClient({ url: job.url, keys, kind: "phone", store }).load();  // from the saved session
  const out = { state: await again.refreshState(), session_has_plain_tokens: JSON.stringify(saved).includes(phone._tokens.access) };
  out.fingerprint = (await again.logState()).fingerprint;
  out.computers = await again.computers();

  const tunnel = new A.Tunnel(again, go.pc);
  const got = await tunnel.request("GET", "/api/state", { headers: { Accept: "application/json" } });
  out.state_answer = { status: got.status, type: got.headers["Content-Type"], body: await got.text() };
  const echo = await tunnel.request("POST", "/api/echo", { body: new TextEncoder().encode("ğüş ".repeat(1000)) });
  out.echo = { status: echo.status, body: await echo.text() };
  const [a, b] = await Promise.all([tunnel.request("GET", "/api/a"), tunnel.request("GET", "/api/b")]);
  out.both = [await a.text(), await b.text()];
  const events = await tunnel.request("GET", "/api/events");
  const first = [];
  for await (const c of events.chunks) {
    first.push(new TextDecoder().decode(c));
    if (first.length === 2) break;
  }
  await events.cancel();
  out.events = first;
  out.refused = tunnel.refused;
  say(out);
}

main().catch((e) => { process.stderr.write(String((e && e.stack) || e)); process.exit(1); });
