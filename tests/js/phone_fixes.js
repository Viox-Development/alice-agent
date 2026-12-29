"use strict";
// One case per run on the phone page (tests/phone_page.js), run by tests/test_phone_fixes.py.
const assert = require("node:assert/strict");
const { phone } = require("../phone_page.js");

let history = [];
const answer = (method, url) => {
  if (url.startsWith("/api/history")) return history;
  if (url.startsWith("/api/state")) return { session: "A", busy: false };
  return { ok: true };
};
const chat = async (more, native) => {
  const p = await phone({ place: "web", account: "ada", own: true, answer: more || answer, more: native ? { AliceNative: native } : {} });
  p.eval('setSid("A"); S.chatBuilt = true');
  await p.wait(200);
  return p;
};
const queue = (p, items) => { p.win.testQueued = items; p.eval("AliceBackend.outbox.list = async () => window.testQueued"); };

async function microphone(p) {
  const mic = { stopped: 0, started: 0, sent: [] };
  p.win.isSecureContext = true;
  p.win.MediaRecorder = class {
    start() { mic.started++; }
    stop() { setImmediate(() => { this.ondataavailable({ data: "last piece" }); this.onstop(); }); }
  };
  const stream = { getTracks: () => [{ stop: () => mic.stopped++ }] };
  p.win.navigator.mediaDevices = { getUserMedia: () => new Promise((ok) => { mic.allow = () => ok(stream); }) };
  p.win.Blob = class { constructor(parts) { this.parts = parts; } };
  p.win.transcribeAndSend = (blob) => mic.sent.push(...blob.parts);
  p.eval("voiceSheet()");
  return mic;
}

// A live call that hears through the phone's speech recognition; ears.on says whether it is listening now.
async function call(state) {
  const ears = { on: false, listen() { this.on = true; }, cancelListening() { this.on = false; } };
  const p = await chat(null, ears);
  p.win.AudioContext = class {
    constructor() { this.currentTime = 0; }
    createBuffer(_c, n) { return { duration: n / 24000, getChannelData: () => new Float32Array(n) }; }
    createBufferSource() { return { connect() {}, start() {}, stop() {} }; }
    close() {}
  };
  p.win.testState = state;
  p.eval('newCall("c1", window.testState)');
  return { p, ears };
}

const cases = {
  async "mute-with-speech-recognition"() {
    const { p, ears } = await call({ live: true, nativeMic: true });
    p.eval("startCallListening()");
    p.eval("toggleMute()");
    assert.equal(ears.on, false, "muted");
    p.eval("toggleMute()");
    assert.equal(ears.on, true, "heard again");
  },
  async "her-voice-is-not-recognised-as-yours"() {
    const { p, ears } = await call({ live: true, nativeMic: true });
    p.eval("startCallListening()");
    p.eval('callPcm({ id: "c1", pcm: btoa("abcd") })');
    assert.equal(ears.on, false);
  },
  async "microphone-refused"() {
    const { p, ears } = await call({ live: true });
    p.win.navigator.mediaDevices = { getUserMedia: async () => { throw new Error("refused"); } };
    await p.eval("startLiveMic(CALL)");
    assert.equal(ears.on, true);
    assert.equal(p.eval("CALL.nativeMic"), true, "listens again after each answer, and mute works");
  },
  async "first-task-approval"() {
    let approvals = [];
    const said = [];
    const p = await chat((method, url) => (url.startsWith("/api/tasks/approvals") ? { approvals } : answer(method, url)),
      { notify: (...a) => said.push(a) });
    await p.eval("loadTaskAsks()");
    p.doc.hidden = true;
    approvals = [{ id: "1", title: "Send the report?", task: "Report" }];
    await p.eval("loadTaskAsks()");
    assert.equal(said.length, 1);
  },
  async "cancel-before-permission"() {
    const p = await chat(), mic = await microphone(p);
    await p.eval("stopVoice(false)");
    mic.allow();
    await p.settle();
    assert.deepEqual([mic.started, mic.stopped], [0, 1]);
  },
  async "last-piece-of-a-recording"() {
    const p = await chat(), mic = await microphone(p);
    mic.allow();
    await p.settle();
    await p.eval("stopVoice(true)");
    assert.deepEqual(mic.sent, ["last piece"]);
  },
  async "earlier-messages"() {
    history = Array.from({ length: 100 }, (_, i) => ({ type: "assistant", text: "old " + i }));
    const p = await chat();
    queue(p, [{ id: "q", text: "still waiting", sid: "A" }]);
    await p.eval("loadHistory()");
    p.eval('echoSend("m1", "A", "just sent", [], [])');
    p.eval('addNode(el("div", "a")).textContent = "came by the stream"');
    await p.tap("Load earlier messages");
    const shown = p.$("#msgs").textContent;
    for (const words of ["old 0", "old 99", "just sent", "still waiting", "came by the stream"]) assert.ok(shown.includes(words), words);
    assert.ok(shown.indexOf("old 99") < shown.indexOf("came by the stream"));
  },
  async "history-unreachable"() {
    let up = true;
    history = [{ type: "assistant", text: "words of chat A" }];
    const p = await chat((method, url) => (!up && url.startsWith("/api/history") ? "down" : answer(method, url)));
    await p.eval("loadHistory()");
    up = false;
    await p.eval("loadHistory()");
    assert.ok(p.$("#msgs").textContent.includes("words of chat A"), "the chat on screen stays");
    p.eval('setSid("B")');
    await p.eval("loadHistory()");
    assert.ok(!p.$("#msgs").textContent.includes("words of chat A"));
    assert.ok(p.$("#msgs .note"), "says it could not be read");
  },
  async "queued-first-message"() {
    const p = await chat();
    queue(p, [{ id: "q", text: "my first words", sid: "" }, { id: "f", text: "refused words", sid: "", failed: "no" }]);
    await p.eval("drawQueued()");
    assert.ok(!p.$("#msgs").textContent.includes("my first words"), "not in another chat");
    assert.ok(p.$("#msgs").textContent.includes("refused words"), "a refused one stays within reach");
    p.eval('setSid("")');
    await p.eval("drawQueued()");
    assert.ok(p.$("#msgs").textContent.includes("my first words"));
  },
  async "late-state-of-another-chat"() {
    let release;
    const p = await chat((method, url) => (url === "/api/state?sid=C"
      ? new Promise((ok) => { release = () => ok({ session: "C", model: "model-of-C" }); }) : answer(method, url)));
    p.eval('setSid("C")');
    await p.wait(200);
    p.eval('S.sid = "B"');
    release();
    await p.settle();
    assert.notEqual(p.eval("S.status.model"), "model-of-C");
  },
};

cases[process.argv[2]]().then(() => process.exit(0), (e) => { process.stderr.write(String((e && e.stack) || e)); process.exit(1); });
