/* Dedicated browser device. Keep non-extractable CryptoKeys and the server/log pins in IndexedDB;
   a reload requires a new sign-in, not a new device. No bearer tokens in persistent browser storage. */
(async () => {
  "use strict";
  const el = id => document.getElementById(id);
  el("host").textContent = location.host;
  const request = r => new Promise((resolve, reject) => {
    r.onsuccess = () => resolve(r.result);
    r.onerror = () => reject(r.error);
  });
  const open = indexedDB.open("alice-passkey-device", 1);
  open.onupgradeneeded = () => open.result.createObjectStore("local");
  const db = await request(open);
  const read = key => request(db.transaction("local").objectStore("local").get(key));
  const write = (key, value) => new Promise((resolve, reject) => {
    const tx = db.transaction("local", "readwrite");
    if (key === "keys") tx.objectStore("local").add(value, key);
    else tx.objectStore("local").put(value, key);
    tx.oncomplete = resolve;
    tx.onabort = () => reject(tx.error);
  });
  const saved = await read("keys");
  const keys = saved ? AliceAccount.DeviceKeys.fromStored(saved) : await AliceAccount.DeviceKeys.generate();
  if (!saved) await write("keys", keys.toStored());
  const store = { load: () => read("pins"), save: state => write("pins", { ...state, tokens: "" }) };
  const client = await new AliceAccount.AccountClient({ url: location.origin, kind: "desktop", name: "Browser", keys, store }).load();
  const passkeys = new AlicePasskeys(client);
  let busy = false;
  async function run(action) {
    if (busy) return;
    busy = true;
    el("status").textContent = "";
    try { await action(); }
    catch (e) {
      const gone = e && (e.name === "NotAllowedError" || e.name === "AbortError");
      el("status").textContent = gone || !(e && e.message) ? _("Passkey request failed or cancelled. Try again.") : e.message;
    } finally {
      busy = false;
      el("out").hidden = !client.signedIn;
      el("login").hidden = client.signedIn;
      if (!client.signedIn) el("pending").hidden = el("manage").hidden = true;
    }
  }
  async function approval() { el("approval").textContent = (await client.approvalCode()).join("\n"); }
  async function render() {
    el("keys").replaceChildren();
    el("approval").textContent = "";
    el("pending").hidden = el("manage").hidden = true;
    if (!client.signedIn) return;
    if (client.state === "pending") {
      el("pending").hidden = false;
      return approval();
    }
    const log = await client.logState();
    const self = log.approved.get(keys.deviceId);
    if (!self || self.kind !== client.kind || AliceAccount.canonical(self.keys.toDict()) !== AliceAccount.canonical(keys.public.toDict())) {
      throw new Error("Device not in signed log");
    }
    el("manage").hidden = false;
    for (const key of await passkeys.list()) {
      const row = document.createElement("div");
      row.className = "at-row";
      const name = new Date(key.created * 1000).toLocaleString() + " · " + key.id.slice(0, 8);
      const label = document.createElement("span");
      label.className = "at-row-t";
      label.textContent = name;
      const remove = document.createElement("button");
      remove.className = "at-btn is-d";
      remove.textContent = _("Remove");
      remove.onclick = () => run(async () => {
        if (confirm(_("Remove {name}?", { name }))) { await passkeys.remove(key.id); await render(); }
      });
      row.append(label, remove);
      el("keys").append(row);
    }
  }
  el("use").onclick = () => run(async () => { await passkeys.signIn(); await render(); });
  el("fallback").onsubmit = event => {
    event.preventDefault();
    run(async () => {
      const attempt = client.signIn(el("user").value, el("password").value, el("otp").value);
      el("fallback").reset();
      await attempt;
      await render();
    });
  };
  el("check").onclick = () => run(async () => { if (await client.refreshState() === "approved") await render(); });
  el("code").onclick = () => run(approval);
  el("add").onclick = () => run(async () => { await passkeys.register(); await render(); });
  el("out").onclick = () => run(async () => { await client.signOut(); await render(); });
  await run(render);
})().catch(() => { document.getElementById("status").textContent = _("Passkey request failed or cancelled. Try again."); });
