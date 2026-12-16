// Driven by tests/test_account_js.py: reads one JSON job on stdin, does what the phone would, prints JSON.
"use strict";
const A = require("../../alice/app/static/account.js");

const bytes = (s) => A.unb64(s);
const text = (b) => new TextDecoder().decode(b);

async function main() {
  const job = JSON.parse(require("fs").readFileSync(0, "utf8"));
  const out = {};
  const phone = await A.DeviceKeys.fromBytes(bytes(job.phone_keys));
  const pc = A.PublicKeys.fromDict(job.pc_public);
  out.phone_id = phone.deviceId;
  out.pc_id = await pc.deviceId();
  out.canonical = job.canonical.map(A.canonical);

  await A.verify(pc, "request", bytes(job.signed.message), bytes(job.signed.signature));
  out.verified = true;
  try {
    await A.verify(pc, "other-context", bytes(job.signed.message), bytes(job.signed.signature));
    out.wrong_context = "accepted";
  } catch (e) {
    out.wrong_context = e.message;
  }

  const state = await A.replayLog(job.account, job.log, null);
  out.fingerprint = state.fingerprint;
  out.approved = [...state.approved.keys()].sort();
  out.seq = state.seq;
  out.head = state.head;
  out.bad_logs = [];
  for (const bad of job.bad_logs) {
    try {
      await A.replayLog(job.account, bad.log, bad.pinned);
      out.bad_logs.push("accepted");
    } catch (e) {
      out.bad_logs.push(e instanceof A.AccountError ? "refused" : "crashed: " + e);
    }
  }

  const seen = new A.Seen();
  const opened = await A.openEnvelope(job.envelope, phone, job.account, (id) => state.lookup(id), seen, job.now);
  out.opened = { sender: opened.sender, kind: opened.kind, payload: text(opened.payload) };
  out.bad_envelopes = [];
  for (const env of [job.envelope, ...job.bad_envelopes]) {
    try {
      await A.openEnvelope(env, phone, job.account, (id) => state.lookup(id), seen, job.now);
      out.bad_envelopes.push("accepted");
    } catch (e) {
      out.bad_envelopes.push(e instanceof A.AccountError ? "refused" : "crashed: " + e);
    }
  }

  out.reply = await A.sealEnvelope(phone, pc, job.account, "message", new TextEncoder().encode("from the phone"), job.now);
  out.request_headers = await A.signRequest(phone, "POST", "/v1/gateway/send", new TextEncoder().encode("{}"), job.now);
  const fresh = A.DeviceKeys.fromStored((await A.DeviceKeys.generate()).toStored());  // as IndexedDB keeps it
  out.fresh = { keys: fresh.public.toDict(), id: fresh.deviceId, signature: A.b64(await fresh.sign("request", new TextEncoder().encode("hi"))) };
  process.stdout.write(JSON.stringify(out));
}

main().catch((e) => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
