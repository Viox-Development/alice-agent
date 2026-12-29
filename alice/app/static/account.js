/* The ALICE account on the phone (#1054, #1050 step 10): the same cryptography as alice/account/*.py, in WebCrypto.

Byte for byte what the Python side does, so a phone and a PC can check each other:
  * crypto.py: Ed25519 signatures and X25519 + HKDF-SHA256 + AES-256-GCM sealed boxes, each bound to a context;
  * api.py: the signature on every call to the account server;
  * envelope.py: signed, end-to-end encrypted messages between the account's devices;
  * devicelog.py: the signed, hash-chained list of the account's devices, replayed on every device.

Private keys are WebCrypto keys made non-extractable where they are stored (IndexedDB keeps CryptoKey objects as
they are), so page script can use them but never read them out. Every check that fails throws AccountError and never
says which part was wrong.

Works in a browser or Android WebView with Ed25519 and X25519 in WebCrypto, and in Node (the tests).
*/
(function (root) {
  "use strict";

  const subtle = root.crypto.subtle;
  const VERSION = 1;
  const NONCE_SIZE = 12;
  const enc = new TextEncoder();
  const PREFIX = enc.encode("ALICE-account-v1");

  class AccountError extends Error {}

  // ------------------------------------------------------------------------------------------------------- bytes
  function concat(...parts) {
    const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
    let at = 0;
    for (const p of parts) { out.set(p, at); at += p.length; }
    return out;
  }

  function u32(n) { return new Uint8Array([(n >>> 24) & 255, (n >>> 16) & 255, (n >>> 8) & 255, n & 255]); }

  /** Length-prefixed concatenation: no two different part lists give the same bytes (crypto._framed). */
  function framed(...parts) { return concat(...parts.flatMap((p) => [u32(p.length), p])); }

  function equal(a, b) {
    if (a.length !== b.length) return false;
    let d = 0;
    for (let i = 0; i < a.length; i++) d |= a[i] ^ b[i];
    return d === 0;
  }

  /** URL-safe base64 without padding, as crypto.b64. */
  function b64(bytes) {
    let s = "";
    for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  function unb64(text) {
    if (typeof text !== "string" || text.length > 1000000 || !/^[A-Za-z0-9_-]*$/.test(text) || text.length % 4 === 1) {
      throw new AccountError("not base64");
    }
    const s = atob(text.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (text.length % 4)) % 4));
    const out = new Uint8Array(s.length);
    for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
    return out;
  }

  function hex(bytes) { return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join(""); }

  async function sha256(bytes) { return new Uint8Array(await subtle.digest("SHA-256", bytes)); }

  /** json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=True), for the values the account uses
   * (no floats). One text per value, so a signature covers exactly one meaning. */
  function canonical(x) {
    if (x === null || typeof x === "boolean") return JSON.stringify(x);
    if (typeof x === "number") {
      if (!Number.isSafeInteger(x)) throw new AccountError("only whole numbers are signed");
      return String(x);
    }
    if (typeof x === "string") {
      return JSON.stringify(x).replace(/[\u007f-\uffff]/g, (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));  // ensure_ascii: DEL too
    }
    if (Array.isArray(x)) return "[" + x.map(canonical).join(",") + "]";
    if (typeof x === "object") {
      return "{" + Object.keys(x).sort(byCodePoint).map((k) => canonical(k) + ":" + canonical(x[k])).join(",") + "}";
    }
    throw new AccountError("can't sign this value");
  }

  function byCodePoint(a, b) {  // Python sorts str by code point; JS sort() compares UTF-16 units
    const x = Array.from(a), y = Array.from(b);
    for (let i = 0; i < Math.min(x.length, y.length); i++) {
      const d = x[i].codePointAt(0) - y[i].codePointAt(0);
      if (d) return d;
    }
    return x.length - y.length;
  }

  function context(name) {
    if (!name || name.length > 64 || !/^[\x01-\x7f]+$/.test(name)) throw new AccountError("invalid context");
    return enc.encode(name);
  }

  // ------------------------------------------------------------------------------------------------- device keys
  class PublicKeys {
    constructor(sign, box) {
      if (!(sign instanceof Uint8Array) || !(box instanceof Uint8Array) || sign.length !== 32 || box.length !== 32) {
        throw new AccountError("public keys are 32 bytes");
      }
      this.sign = sign;
      this.box = box;
    }

    async deviceId() { return "dev_" + hex(await sha256(concat(PREFIX, enc.encode("device-id"), this.sign))).slice(0, 32); }

    toDict() { return { sign: b64(this.sign), box: b64(this.box) }; }

    static fromDict(d) {
      if (!d || typeof d !== "object" || Array.isArray(d)) throw new AccountError("bad keys");
      return new PublicKeys(unb64(d.sign), unb64(d.box));
    }
  }

  /** A device's private keys: two WebCrypto key pairs. */
  class DeviceKeys {
    constructor(sign, box, pub, id) {
      this._sign = sign;  // Ed25519 private CryptoKey
      this._box = box;  // X25519 private CryptoKey
      this.public = pub;
      this.deviceId = id;
    }

    /** New keys. extractable: only for tests, which compare with the Python side. */
    static async generate(extractable = false) {
      const s = await subtle.generateKey({ name: "Ed25519" }, extractable, ["sign", "verify"]);
      const b = await subtle.generateKey({ name: "X25519" }, extractable, ["deriveBits"]);
      return DeviceKeys._from(s.privateKey, b.privateKey, s.publicKey, b.publicKey);
    }

    static async _from(signPriv, boxPriv, signPub, boxPub) {
      const pub = new PublicKeys(new Uint8Array(await subtle.exportKey("raw", signPub)),
        new Uint8Array(await subtle.exportKey("raw", boxPub)));
      return new DeviceKeys(signPriv, boxPriv, pub, await pub.deviceId());
    }

    /** From crypto.DeviceKeys.to_bytes() (version, 32-byte Ed25519 seed, 32-byte X25519 key): tests only. */
    static async fromBytes(data, extractable = false) {
      if (data.length !== 65 || data[0] !== VERSION) throw new AccountError("not device keys of this version");
      const [signPriv, signPub] = await importPrivate("Ed25519", data.subarray(1, 33), ["sign"], extractable);
      const [boxPriv, boxPub] = await importPrivate("X25519", data.subarray(33), ["deriveBits"], extractable);
      return DeviceKeys._from(signPriv, boxPriv, signPub, boxPub);
    }

    /** What IndexedDB stores: the CryptoKey objects, not their bytes. */
    toStored() { return { v: VERSION, sign: this._sign, box: this._box, pub: this.public.toDict(), id: this.deviceId }; }

    static fromStored(d) {
      if (!d || d.v !== VERSION) throw new AccountError("not device keys of this version");
      return new DeviceKeys(d.sign, d.box, PublicKeys.fromDict(d.pub), d.id);
    }

    async sign(ctx, message) {
      return new Uint8Array(await subtle.sign({ name: "Ed25519" }, this._sign, framed(PREFIX, enc.encode("sign"), context(ctx), message)));
    }

    /** Open a box sealed to this device (seal()). */
    async open(sealed, ctx, aad = new Uint8Array(0)) {
      if (sealed.length < 1 + 32 + NONCE_SIZE + 16 || sealed[0] !== VERSION) throw new AccountError("can't open");
      const eph = sealed.subarray(1, 33);
      let shared;
      try {
        const ephKey = await subtle.importKey("raw", eph, { name: "X25519" }, false, []);
        shared = new Uint8Array(await subtle.deriveBits({ name: "X25519", public: ephKey }, this._box, 256));
      } catch (e) {
        throw new AccountError("can't open");
      }
      const key = await sealKey(shared, eph, this.public.box, ctx);
      try {
        return new Uint8Array(await subtle.decrypt(
          { name: "AES-GCM", iv: sealed.subarray(33, 33 + NONCE_SIZE), additionalData: framed(sealed.subarray(0, 33), context(ctx), aad) },
          key, sealed.subarray(33 + NONCE_SIZE)));
      } catch (e) {
        throw new AccountError("can't open");
      }
    }
  }

  // PKCS#8 for a raw 32-byte Ed25519 or X25519 private key (RFC 8410): the same 16-byte prefix, one OID byte apart.
  const PKCS8 = { Ed25519: 0x70, X25519: 0x6e };

  async function importPrivate(alg, raw, usages, extractable) {
    const der = concat(new Uint8Array([0x30, 0x2e, 0x02, 0x01, 0x00, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, PKCS8[alg], 0x04, 0x22, 0x04, 0x20]), raw);
    const priv = await subtle.importKey("pkcs8", der, { name: alg }, true, usages);
    const jwk = await subtle.exportKey("jwk", priv);  // the public half, without a library for curve maths
    delete jwk.d;
    jwk.key_ops = alg === "Ed25519" ? ["verify"] : [];
    const pub = await subtle.importKey("jwk", jwk, { name: alg }, true, alg === "Ed25519" ? ["verify"] : []);
    const kept = extractable ? priv : await subtle.importKey("pkcs8", der, { name: alg }, false, usages);
    return [kept, pub];
  }

  async function verify(pub, ctx, message, signature) {
    let ok = false;
    try {
      const key = await subtle.importKey("raw", pub.sign, { name: "Ed25519" }, false, ["verify"]);
      ok = await subtle.verify({ name: "Ed25519" }, key, signature, framed(PREFIX, enc.encode("sign"), context(ctx), message));
    } catch (e) {
      ok = false;
    }
    if (!ok) throw new AccountError("bad signature");
  }

  async function sealKey(shared, eph, recipient, ctx) {
    if (shared.every((b) => b === 0)) throw new AccountError("can't open");
    const ikm = await subtle.importKey("raw", shared, "HKDF", false, ["deriveKey"]);
    return subtle.deriveKey({ name: "HKDF", hash: "SHA-256", salt: concat(eph, recipient), info: framed(PREFIX, enc.encode("seal"), context(ctx)) },
      ikm, { name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
  }

  /** Encrypt to a device: only it can open it, and only for this context (crypto.seal). */
  async function seal(recipient, plaintext, ctx, aad = new Uint8Array(0)) {
    const eph = await subtle.generateKey({ name: "X25519" }, false, ["deriveBits"]);
    const ephPub = new Uint8Array(await subtle.exportKey("raw", eph.publicKey));
    let shared;
    try {
      const to = await subtle.importKey("raw", recipient.box, { name: "X25519" }, false, []);
      shared = new Uint8Array(await subtle.deriveBits({ name: "X25519", public: to }, eph.privateKey, 256));
    } catch (e) {
      throw new AccountError("bad recipient key");
    }
    const key = await sealKey(shared, ephPub, recipient.box, ctx);
    const head = concat(new Uint8Array([VERSION]), ephPub);
    const nonce = root.crypto.getRandomValues(new Uint8Array(NONCE_SIZE));
    const ct = new Uint8Array(await subtle.encrypt({ name: "AES-GCM", iv: nonce, additionalData: framed(head, context(ctx), aad) }, key, plaintext));
    return concat(head, nonce, ct);
  }

  // -------------------------------------------------------------------------------------------- server requests
  function requestMessage(method, path, stamp, nonce, body) {
    return concat(enc.encode([method.toUpperCase(), path, stamp, nonce, String(body.length)].join("\n") + "\n"), body);
  }

  /** The headers a device adds to each call to the account server (api.sign_request), without Authorization. */
  async function signRequest(keys, method, path, body, now) {
    const stamp = String(Math.floor(now === undefined ? Date.now() / 1000 : now));
    const nonce = b64(root.crypto.getRandomValues(new Uint8Array(16)));
    const proof = await keys.sign("request", requestMessage(method, path, stamp, nonce, body));
    return { "X-Alice-Device": keys.deviceId, "X-Alice-Time": stamp, "X-Alice-Nonce": nonce, "X-Alice-Proof": b64(proof) };
  }

  // ------------------------------------------------------------------------------------------------- envelopes
  const ENVELOPE = "device-message";
  const KINDS = ["message", "stop", "answer", "event", "reply"];
  const WINDOW = 300;
  const MAX_BODY = 4 * 1024 * 1024;
  const HEADER_FIELDS = { v: "number", id: "string", account: "string", from: "string", to: "string", kind: "string", time: "number" };

  function signedPart(header, sealed) { return concat(u32(header.length), header, sealed); }

  /** An envelope from this device to another of the account (envelope.seal). */
  async function sealEnvelope(sender, recipient, account, kind, payload, now) {
    if (!KINDS.includes(kind)) throw new AccountError("unknown kind");
    if (payload.length > MAX_BODY) throw new AccountError("too large");
    const header = enc.encode(canonical({
      v: VERSION, id: b64(root.crypto.getRandomValues(new Uint8Array(16))), account, from: sender.deviceId,
      to: await recipient.deviceId(), kind, time: Math.floor(now === undefined ? Date.now() / 1000 : now),
    }));
    const sealed = await seal(recipient, payload, ENVELOPE, header);
    const signature = await sender.sign(ENVELOPE, signedPart(header, sealed));
    return { v: VERSION, h: b64(header), c: b64(sealed), s: b64(signature) };
  }

  function parseEnvelope(env) {
    if (!env || typeof env !== "object" || env.v !== VERSION) throw new AccountError("not an envelope of this version");
    let raw, sealed, signature, header;
    try {
      raw = unb64(env.h); sealed = unb64(env.c); signature = unb64(env.s);
      header = JSON.parse(new TextDecoder("ascii", { fatal: true }).decode(raw));
    } catch (e) {
      throw new AccountError("damaged envelope");
    }
    if (sealed.length > MAX_BODY + 1024) throw new AccountError("too large");
    if (!header || typeof header !== "object" || Array.isArray(header)) throw new AccountError("damaged envelope");
    const keys = Object.keys(header);
    if (keys.length !== 7 || keys.some((k) => !(k in HEADER_FIELDS))
        || keys.some((k) => typeof header[k] !== HEADER_FIELDS[k] || (HEADER_FIELDS[k] === "number" && !Number.isSafeInteger(header[k])))
        || header.v !== VERSION || !equal(raw, enc.encode(canonical(header)))) {
      throw new AccountError("damaged envelope");
    }
    return { header, raw, sealed, signature };
  }

  /** Ids already opened, kept while they could still pass the time check (envelope.Seen). */
  class Seen {
    constructor(window = WINDOW) { this._window = window; this._ids = new Map(); }

    add(id, sent, now) {
      for (const [k, t] of this._ids) if (t < now - 2 * this._window) this._ids.delete(k);
      if (this._ids.has(id)) return false;
      this._ids.set(id, Math.max(sent, now));
      return true;
    }
  }

  /** Check an envelope meant for this device and open it (envelope.open_). lookup(id) gives
   * {keys: PublicKeys, kind, state} for a device of the account, or null. */
  async function openEnvelope(env, me, account, lookup, seen, now) {
    const { header, raw, sealed, signature } = parseEnvelope(env);
    if (header.account !== account || header.to !== me.deviceId) throw new AccountError("not for this device");
    if (!KINDS.includes(header.kind)) throw new AccountError("unknown kind");
    const sender = lookup(header.from);
    if (!sender || sender.state !== "approved" || sender.kind === "server" || (await sender.keys.deviceId()) !== header.from) {
      throw new AccountError("not from an approved device of this account");
    }
    await verify(sender.keys, ENVELOPE, signedPart(raw, sealed), signature);
    const t = now === undefined ? Date.now() / 1000 : now;
    if (Math.abs(t - header.time) > WINDOW) throw new AccountError("too old or from the future (check the clock)");
    const payload = await me.open(sealed, ENVELOPE, raw);
    if (!seen.add(header.id, header.time, t)) throw new AccountError("already received");
    return { sender: header.from, kind: header.kind, payload, sent: header.time };
  }

  // ------------------------------------------------------------------------------------------------ device log
  const LOG = "device-log";
  const ACTIONS = ["root", "add", "revoke", "recovery"];
  const DEVICE_KINDS = ["phone", "desktop", "pc", "server"];
  const RECOVERY = "recovery";
  const MAX_ENTRY = 4096;
  const LOG_FIELDS = ["account", "action", "by", "device", "keys", "kind", "prev", "seq", "time", "v"];

  /** The account as the log says it is after its last entry (devicelog.State). approved: Map id -> {keys, kind}. */
  class LogState {
    constructor(account) {
      this.account = account;
      this.approved = new Map();
      this.revoked = new Set();
      this.recovery = null;
      this.seq = 0;
      this.head = "";
      this.root = "";
    }

    get fingerprint() {
      const text = this.root.slice(0, 20).toUpperCase();
      return text.match(/.{1,4}/g)?.join(" ") || "";
    }

    lookup(id) {
      const d = this.approved.get(id);
      return d ? { keys: d.keys, kind: d.kind, state: "approved" } : null;
    }
  }

  function logEntry(state, record) {
    if (!record || typeof record !== "object" || Array.isArray(record) || Object.keys(record).sort().join() !== "e,s"
        || typeof record.e !== "string" || typeof record.s !== "string") {
      throw new AccountError("Bad device log entry.");
    }
    if (record.e.length > MAX_ENTRY) throw new AccountError("Device log entry too long.");
    let entry;
    try { entry = JSON.parse(record.e); } catch (e) { throw new AccountError("Bad device log entry."); }
    if (!entry || typeof entry !== "object" || Array.isArray(entry) || Object.keys(entry).sort().join() !== LOG_FIELDS.join()
        || canonical(entry) !== record.e) {
      throw new AccountError("Bad device log entry.");
    }
    if (entry.v !== VERSION || entry.account !== state.account || entry.seq !== state.seq || entry.prev !== state.head
        || !ACTIONS.includes(entry.action)) {
      throw new AccountError("The device log entry doesn't follow the log.");
    }
    if (!["device", "kind", "by"].every((k) => typeof entry[k] === "string") || !Number.isSafeInteger(entry.time)) {
      throw new AccountError("Bad device log entry.");
    }
    return entry;
  }

  function logKeys(entry) {
    const k = entry.keys;
    if (!k || typeof k !== "object" || Array.isArray(k) || Object.keys(k).sort().join() !== "box,sign") {
      throw new AccountError("Bad keys in the device log.");
    }
    try { return PublicKeys.fromDict(k); } catch (e) { throw new AccountError("Bad keys in the device log."); }
  }

  /** The state after record, or AccountError when it isn't a valid next entry (devicelog.check). */
  async function checkLog(state, record) {
    const entry = logEntry(state, record);
    const { action, device, by } = entry;
    if ((action === "root") !== (state.seq === 0)) throw new AccountError("Only the first entry is the root.");
    const keys = action !== "revoke" ? logKeys(entry) : null;
    if (action === "revoke" && (entry.keys !== null || entry.kind)) throw new AccountError("Bad device log entry.");
    if (action === "root" || action === "add") {
      if (device !== (await keys.deviceId()) || !DEVICE_KINDS.includes(entry.kind)) throw new AccountError("Bad device in the device log.");
      if (state.approved.has(device) || state.revoked.has(device)) throw new AccountError("That device is already in the log.");
    }
    if (action === "recovery" && (device !== "" || entry.kind)) throw new AccountError("Bad device log entry.");
    if (action === "revoke" && !state.approved.has(device)) throw new AccountError("Only an approved device can be removed.");

    let signer;
    if (action === "root") {
      if (by !== device) throw new AccountError("The root signs itself.");
      signer = keys;
    } else if (by === RECOVERY) {
      if (action !== "add" || state.recovery === null) throw new AccountError("The recovery key can only add a device.");
      signer = state.recovery;
    } else if (state.approved.has(by)) {
      signer = state.approved.get(by).keys;
    } else {
      throw new AccountError("The device log entry isn't signed by an approved device.");
    }
    try {
      await verify(signer, LOG, enc.encode(record.e), unb64(record.s));
    } catch (e) {
      throw new AccountError("A device log signature is wrong.");
    }

    const next = new LogState(state.account);
    next.approved = new Map(state.approved);
    next.revoked = new Set(state.revoked);
    next.recovery = state.recovery;
    next.seq = state.seq + 1;
    next.head = hex(await sha256(concat(enc.encode("ALICE-device-log-v1\0"), enc.encode(record.e), enc.encode("\0"), enc.encode(record.s))));
    next.root = state.root;
    if (action === "root" || action === "add") next.approved.set(device, { keys, kind: entry.kind });
    else if (action === "revoke") { next.approved.delete(device); next.revoked.add(device); }
    else next.recovery = keys;
    if (action === "root") next.root = next.head;
    return next;
  }

  /** Check a whole log (devicelog.replay). pinned: {seq, head} from this device's last check, or null. */
  async function replayLog(account, records, pinned) {
    if (!Array.isArray(records) || !records.length) throw new AccountError("The account has no device log.");
    let state = new LogState(account);
    for (const record of records) {
      state = await checkLog(state, record);
      if (pinned && state.seq === pinned.seq && state.head !== pinned.head) {
        throw new AccountError("The device log changed since this device last read it. Don't trust this server.");
      }
    }
    if (pinned && state.seq < pinned.seq) {
      throw new AccountError("The device log is shorter than this device last saw. Don't trust this server.");
    }
    return state;
  }

  // ------------------------------------------------------------------------------------------- the phone's client
  const B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

  /** A device's keys as the user compares them on two screens (client.fingerprint): 16 letters in groups of four. */
  async function fingerprint(pub) {
    const d = (await sha256(concat(enc.encode("ALICE-account-v1 fingerprint\0"), pub.sign, pub.box))).subarray(0, 10);
    let bits = 0, value = 0, out = "";
    for (const b of d) {
      value = (value << 8) | b;
      bits += 8;
      while (bits >= 5) { out += B32[(value >>> (bits - 5)) & 31]; bits -= 5; }
    }
    return out.match(/.{4}/g).join("-");
  }

  /** The server's base URL: https, or http on this machine only (client.check_url). */
  function checkUrl(url) {
    let u;
    try { u = new URL(String(url).trim()); } catch (e) { throw new AccountError("The account server address must look like https://example.com."); }
    if (!["https:", "http:"].includes(u.protocol) || !u.hostname || u.search || u.hash || u.username || u.password) {
      throw new AccountError("The account server address must look like https://example.com.");
    }
    const local = ["localhost", "127.0.0.1", "[::1]"].includes(u.hostname);
    if (u.protocol === "http:" && !local) throw new AccountError("The account server must use https.");
    return u.origin + u.pathname.replace(/\/+$/, "");
  }

  const SESSION = 1;
  const POLL_WAIT = 20;

  /** One device's sign-in to the account server: the phone's side of client.AccountClient, for what the phone does
   * (sign in, be approved, talk to the account's PCs through the gateway). store: {load(): obj|null, save(obj)},
   * async; the browser keeps it in IndexedDB with the keys. */
  class AccountClient {
    constructor({ url, keys, kind = "phone", name = "Phone", store, fetchFn }) {
      this.url = checkUrl(url);
      this.keys = keys;
      this.kind = kind;
      this.name = name;
      this.account = "";
      this.state = "";
      this._store = store;
      this._fetch = fetchFn || ((...a) => root.fetch(...a));
      this._tokens = {};
      this._server = null;
      this._pin = null;
      this._log = null;
      this._seen = new Seen();
      this._refreshing = null;
    }

    get signedIn() { return Boolean(this._tokens.access); }

    _aad() { return enc.encode(this.url + "\0" + this.keys.deviceId); }

    async load() {
      const d = await this._store.load();
      if (!d || d.version !== SESSION || d.url !== this.url || d.device !== this.keys.deviceId) return this;
      try {
        this._server = d.server ? PublicKeys.fromDict(d.server) : null;
        this.account = String(d.account || "");
        this.state = String(d.state || "");
        if (d.log && Number.isSafeInteger(d.log.seq) && typeof d.log.head === "string") this._pin = { seq: d.log.seq, head: d.log.head };
        if (d.tokens) this._tokens = JSON.parse(new TextDecoder().decode(await this.keys.open(unb64(d.tokens), "account-session", this._aad())));
      } catch (e) {
        this._tokens = {};
      }
      return this;
    }

    async _save() {
      const tokens = Object.keys(this._tokens).length
        ? b64(await seal(this.keys.public, enc.encode(JSON.stringify(this._tokens)), "account-session", this._aad())) : "";
      await this._store.save({
        version: SESSION, url: this.url, device: this.keys.deviceId, account: this.account, state: this.state,
        server: this._server ? this._server.toDict() : null, log: this._pin, tokens,
      });
    }

    async _call(method, path, headers, body) {
      let r;
      try {
        r = await this._fetch(this.url + path, { method, headers: { ...headers, "Content-Type": "application/json" }, body: body.length ? body : undefined, redirect: "error", credentials: "omit" });
      } catch (e) {
        throw new AccountError("Can't reach the account server.");
      }
      let answer = {};
      try { answer = await r.json(); } catch (e) { answer = {}; }
      return [r.status, answer && typeof answer === "object" ? answer : {}];
    }

    async _request(method, path, data, { auth = true, sign = true } = {}) {
      const body = data === undefined ? new Uint8Array(0) : enc.encode(JSON.stringify(data));
      for (const attempt of [1, 2]) {
        const headers = sign ? await signRequest(this.keys, method, path, body) : {};
        let access = "";
        if (auth) {
          access = String(this._tokens.access || "");
          if (!access) throw new AccountError("This device isn't signed in.");
          headers.Authorization = "Bearer " + access;
        }
        const [status, answer] = await this._call(method, path, headers, body);
        if (status === 401 && auth && attempt === 1 && (await this._refresh(access))) continue;
        if (status !== 200) {
          const e = new AccountError(typeof answer.error === "string" && answer.error ? answer.error : `The account server answered ${status}.`);
          e.status = status;
          throw e;
        }
        return answer;
      }
      throw new AccountError("This device's sign-in ended; sign in again.");
    }

    /** New tokens. A refresh token works once, so concurrent callers share one refresh (client._refresh). */
    async _refresh(stale) {
      if (stale && this._tokens.access && this._tokens.access !== stale) return true;
      if (!this._refreshing) {
        this._refreshing = (async () => {
          const token = this._tokens.refresh;
          if (!token) return false;
          const proof = await this.keys.sign("token-refresh", await sha256(enc.encode(token)));
          const body = enc.encode(JSON.stringify({ refresh: token, device: this.keys.deviceId, proof: b64(proof) }));
          const [status, answer] = await this._call("POST", "/v1/refresh", {}, body);
          if ([400, 401, 403].includes(status) && answer.error) this._tokens = {};  // the server's own no: it is over
          else if (status === 200 && answer.tokens && typeof answer.tokens === "object") this._tokens = answer.tokens;
          else throw new AccountError(`Can't reach the account server: it answered ${status}.`);  // still signed in
          await this._save();
          return Boolean(this._tokens.access);
        })().finally(() => { this._refreshing = null; });
      }
      return this._refreshing;
    }

    /** The server's keys, pinned the first time (client.server_keys). */
    async serverKeys() {
      const answer = await this._request("GET", "/v1/server", undefined, { auth: false, sign: false });
      let keys;
      try { keys = PublicKeys.fromDict(answer.keys); } catch (e) { throw new AccountError("The account server sent no usable keys."); }
      if (this._server === null) {
        this._server = keys;
        await this._save();
      } else if (!equal(keys.sign, this._server.sign) || !equal(keys.box, this._server.box)) {
        throw new AccountError("The account server's keys changed since this device first met it. Don't sign in until you know why.");
      }
      return keys;
    }

    /** Sign in; "pending" until another device approves this one (approvalCode). */
    async signIn(name, password, totpCode) {
      await this.serverKeys();
      const answer = await this._request("POST", "/v1/signin", {
        name, password, totp_code: totpCode, device: this.keys.public.toDict(), device_name: this.name, kind: this.kind,
      }, { auth: false });
      return this._acceptSignIn(answer);
    }

    async _acceptSignIn(answer) {
      if (answer.account !== this.account) this._pin = null;
      this.account = answer.account;
      this.state = answer.device.state;
      this._tokens = answer.tokens;
      this._log = null;
      await this._save();
      return this.state;
    }

    async signOut() {
      try {
        if (this.signedIn) await this._request("POST", "/v1/signout", {});
      } finally {
        this._tokens = {};
        this._log = null;
        await this._save();
      }
    }

    /** On a pending device: [the code, this device's fingerprint], both to show for the other device to type. */
    async approvalCode() {
      return [(await this._request("POST", "/v1/devices/code", {})).code, await fingerprint(this.keys.public)];
    }

    async refreshState() {
      const mine = (await this._request("GET", "/v1/devices")).devices.find((d) => d.id === this.keys.deviceId);
      if (!mine) throw new AccountError("This device was removed from the account.");
      if (mine.state !== this.state) {
        this.state = mine.state;
        await this._save();
      }
      return this.state;
    }

    /** The account's devices as its signed device log says, checked here (client.log_state). */
    async logState() {
      const records = (await this._request("GET", "/v1/log")).log;
      const state = await replayLog(this.account, records, this._pin);
      if (!this._pin || this._pin.seq !== state.seq || this._pin.head !== state.head) {
        this._pin = { seq: state.seq, head: state.head };
        await this._save();
      }
      this._log = state;
      return state;
    }

    /** The account's PCs, from the signed log, with whether each is connected now. */
    async computers() {
      const state = await this.logState();
      const online = new Set((await this._request("GET", "/v1/gateway/online")).online);
      return [...state.approved].filter(([, d]) => d.kind === "pc").map(([id]) => ({ id, online: online.has(id) }));
    }

    async _peer(id, refresh) {
      if (refresh || !this._log) await this.logState();
      return this._log.lookup(id);
    }

    async send(deviceId, kind, payload) {
      const to = (await this._peer(deviceId, false)) || (await this._peer(deviceId, true));
      if (!to || to.kind === "server") throw new AccountError("That device isn't an approved device of this account.");
      const envelope = await sealEnvelope(this.keys, to.keys, this.account, kind, payload);
      await this._request("POST", "/v1/gateway/send", { envelope });
    }

    /** [opened envelopes, how many were refused] (client.receive). */
    async receive(wait = POLL_WAIT) {
      const envelopes = (await this._request("POST", "/v1/gateway/poll", { wait })).envelopes;
      const good = [];
      let refused = 0;
      for (const env of envelopes) {
        try {
          const from = parseEnvelope(env).header.from;
          if (!(await this._peer(from, false))) await this._peer(from, true);
          good.push(await openEnvelope(env, this.keys, this.account, (id) => this._log.lookup(id), this._seen));
        } catch (e) {
          if (!(e instanceof AccountError)) throw e;
          refused += 1;
        }
      }
      return [good, refused];
    }
  }

  // ---------------------------------------------------------------------------------------- HTTP to the PC, tunnelled
  /** Requests to one of the account's PCs, through the gateway: what gatewaybridge.py answers on the PC.
   * request() resolves with {status, headers, chunks}, where chunks is an async iterator of Uint8Array pieces of
   * the body (an event stream keeps giving them until cancel()). */
  class Tunnel {
    constructor(client, pc) {
      this.client = client;
      this.pc = pc;
      this._open = new Map();  // rid -> {push, fail, headers?}
      this._running = false;
      this.refused = 0;
    }

    _ensure() {
      if (this._running) return;
      this._running = true;
      (async () => {
        let wait = 1;
        while (this._open.size) {
          try {
            const [got, refused] = await this.client.receive(this._open.size ? 15 : 0);
            this.refused += refused;
            wait = 1;
            for (const o of got) {
              if (o.sender !== this.pc || o.kind !== "reply") continue;
              let r;
              try { r = JSON.parse(new TextDecoder().decode(o.payload)); } catch (e) { continue; }
              const req = r && this._open.get(r.rid);
              if (req) req.take(r);
            }
          } catch (e) {
            if (!(e instanceof AccountError) || e.status === 401) {
              for (const req of this._open.values()) req.fail(e);
              this._open.clear();
              break;
            }
            await new Promise((ok) => setTimeout(ok, wait * 1000));
            wait = Math.min(wait * 2, 30);
          }
        }
        this._running = false;
      })();
    }

    async request(method, path, { headers = {}, body = new Uint8Array(0) } = {}) {
      const rid = b64(root.crypto.getRandomValues(new Uint8Array(12)));
      const parts = new Map();  // n -> body bytes, until they can go out in order
      const queue = [];
      let next = 0, ended = false, wake = null, error = null, head;
      const headReady = new Promise((ok, no) => { head = { ok, no }; });
      const tunnel = this;
      const req = {
        take(r) {
          if (!Number.isSafeInteger(r.n) || r.n < next || parts.has(r.n)) return;
          if (r.n === 0) head.ok({ status: r.s, headers: r.h || {} });
          parts.set(r.n, r);
          while (parts.has(next)) {
            const p = parts.get(next);
            parts.delete(next);
            next += 1;
            const bytes = p.b ? Uint8Array.from(atob(p.b), (c) => c.charCodeAt(0)) : new Uint8Array(0);
            if (bytes.length) queue.push(bytes);
            if (p.end) { ended = true; tunnel._open.delete(rid); }
          }
          if (wake) { wake(); wake = null; }
        },
        fail(e) { error = e; ended = true; head.no(e); if (wake) { wake(); wake = null; } },
      };
      this._open.set(rid, req);
      let bodyText = "";
      for (let i = 0; i < body.length; i += 0x8000) bodyText += String.fromCharCode.apply(null, body.subarray(i, i + 0x8000));
      try {
        await this.client.send(this.pc, "message", enc.encode(JSON.stringify({ rid, m: method, p: path, h: headers, b: btoa(bodyText) })));
      } catch (e) {
        this._open.delete(rid);
        throw e;
      }
      this._ensure();
      const { status, headers: answerHeaders } = await headReady;
      const chunks = {
        [Symbol.asyncIterator]() { return this; },
        async next() {
          for (;;) {
            if (queue.length) return { value: queue.shift(), done: false };
            if (error) throw error;
            if (ended) return { value: undefined, done: true };
            await new Promise((ok) => { wake = ok; });
          }
        },
      };
      return {
        status, headers: answerHeaders, chunks,
        cancel: async () => {
          if (ended) return;
          ended = true;
          this._open.delete(rid);
          if (wake) { wake(); wake = null; }
          await this.client.send(this.pc, "stop", enc.encode(JSON.stringify({ rid })));
        },
        text: async () => {
          const all = [];
          for await (const c of chunks) all.push(c);
          return new TextDecoder().decode(concat(...all));
        },
      };
    }
  }

  /** True when this WebView can do the account's cryptography (Ed25519 and X25519 in WebCrypto). */
  async function supported() {
    try {
      await subtle.generateKey({ name: "Ed25519" }, false, ["sign", "verify"]);
      await subtle.generateKey({ name: "X25519" }, false, ["deriveBits"]);
      return true;
    } catch (e) {
      return false;
    }
  }

  const api = {
    AccountError, PublicKeys, DeviceKeys, LogState, Seen, b64, unb64, canonical, framed, seal, verify,
    signRequest, requestMessage, sealEnvelope, openEnvelope, checkLog, replayLog, supported, fingerprint, checkUrl,
    AccountClient, Tunnel,
    KINDS, WINDOW, VERSION,
  };
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.AliceAccount = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
