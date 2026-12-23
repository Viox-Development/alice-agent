"use strict";
/* The browser's own microphone and voice, where ALICE runs on a server (place "web"): what the computer's voice module and
   the Android app do elsewhere. Both pages load it.
     webMicLine(), webMicTest()   Settings, Voice
     webEars                      hears a call's sentences: the same listen, stop and cancel as the Android app's, with the
                                  same events (window.aliceVoice), written down by /api/transcribe
     webSpeak, webRing, webAwake  a sentence that came without sound, an incoming call, a screen that stays on */

const micWhy = (e) => (e && e.name === "NotAllowedError" ? _("The browser didn't allow the microphone. Allow it in its settings for this site.")
  : e && e.name === "NotFoundError" ? _("This device has no microphone.") : _("The microphone can't be used: {error}", { error: (e && (e.message || e.name)) || e }));

function micOpen() {
  if (!(navigator.mediaDevices && window.MediaRecorder)) return Promise.reject(new Error(_("This browser can't record.")));
  return navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
}
/* Records a stream and says how loud it is (0 to 1), 20 times a second. stop() gives the recording: webm or ogg, and mp4 in
   Safari; the server goes by its type. */
function micRecord(stream, onLevel) {
  const rec = new MediaRecorder(stream), parts = [];
  rec.ondataavailable = (e) => { if (e.data.size) parts.push(e.data); };
  rec.start();
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  if (ctx.state === "suspended") ctx.resume().catch(() => {});
  const an = ctx.createAnalyser(), buf = new Uint8Array(an.fftSize);
  ctx.createMediaStreamSource(stream).connect(an);
  const timer = setInterval(() => {
    an.getByteTimeDomainData(buf);
    let sum = 0;
    for (const x of buf) sum += (x - 128) * (x - 128);
    onLevel(Math.min(1, Math.sqrt(sum / buf.length) / 40));
  }, 50);
  return {
    async stop() {
      clearInterval(timer);
      ctx.close().catch(() => {});
      if (rec.state !== "inactive") {
        const done = new Promise((res) => { rec.onstop = res; });
        rec.stop();
        await done;
      }
      return new Blob(parts, { type: rec.mimeType || (parts[0] && parts[0].type) || "audio/webm" });
    },
  };
}
async function micWords(blob) {
  const audio = await new Promise((res) => { const r = new FileReader(); r.onload = () => res(String(r.result).split(",")[1] || ""); r.readAsDataURL(blob); });
  return (await api("/api/transcribe", { audio, mime: blob.type })) || { ok: false, error: _("didn't work") };
}

/* ------------------------------------------------------------------ Settings, Voice */
function webMicLine(engines) {
  const has = (engines || []).length > 0;
  return sxLine(_("Microphone"), has ? _("this browser's; written down by {engines}", { engines: engines.join(", ") })
    : _("To write down what you say, ALICE needs a Groq, Gemini or ElevenLabs key. Add one in Settings, under Model keys and accounts."), sxDot(has ? "ok" : "bad"));
}
function webMicTest() {
  const box = el("div", "sx-mic");
  const draw = (label, more) => {
    const b = sxBtn(label || _("Test"), run);
    b.disabled = !!label;
    box.replaceChildren(sxLine(_("Microphone test"), _("Speak for 5 seconds; it shows the level and what ALICE hears."), b), ...(more || []));
  };
  async function run() {
    let stream;
    try { stream = await micOpen(); } catch (e) { return draw("", [sxNote(micWhy(e), "bad")]); }
    let peak = 0;
    const began = Date.now(), rec = micRecord(stream, (level) => {
      peak = Math.max(peak, level);
      draw(_("listening… {n}", { n: Math.max(1, Math.ceil(5 - (Date.now() - began) / 1000)) }), [sxMeter(level)]);
    });
    await new Promise((res) => setTimeout(res, 5000));
    const blob = await rec.stop();
    stream.getTracks().forEach((t) => t.stop());
    draw(_("transcribing…"));
    const r = await micWords(blob);
    if (r.ok && r.text) draw("", [sxText("p", "sx-quote", "“" + r.text + "”")]);
    else draw("", [sxNote(!r.ok ? r.error : peak < 0.02 ? _("The microphone gave no sound. Is it the right one, and is it on?") : _("Couldn't make out the audio"), "bad")]);
  }
  draw();
  return box;
}

/* ------------------------------------------------------------------ a call */
const webEars = {
  QUIET: 1100,  // ms without a voice that end a sentence
  NOBODY: 8000,  // ms with nobody speaking at all
  LONGEST: 60000,
  now: null,  // the listening that goes on
  stream: null,  // kept for the whole call: some browsers ask again each time
  async listen() {
    this.cancelListening();
    const me = this.now = { over: false };
    const tell = (ev) => { if (window.aliceVoice) window.aliceVoice(ev); };
    if (!this.stream) {
      try { this.stream = await micOpen(); } catch (e) { return tell({ type: "deaf", text: micWhy(e) }); }
      if (this.now !== me) { if (!this.now) this.close(); return; }
    }
    this.stream.getTracks().forEach((t) => { t.enabled = true; });
    let floor = 0.02, spoke = 0, last = 0;
    const began = Date.now();
    me.rec = micRecord(this.stream, (level) => {
      if (me.over) return;
      const now = Date.now();
      if (level < floor) floor = level; else floor += (level - floor) * 0.01;  // the room's own noise
      const voice = level > Math.max(0.03, floor * 3);
      if (voice) { spoke = spoke || now; last = now; }
      tell({ type: "level", level });
      if (spoke ? now - last > this.QUIET || now - spoke > this.LONGEST : now - began > this.NOBODY) this.finish(me, !!spoke, tell);
    });
  },
  async finish(me, spoke, tell) {
    me.over = true;
    const blob = await me.rec.stop();
    if (this.now !== me) return;
    this.rest();
    const r = spoke ? await micWords(blob) : { ok: true, text: "" };
    if (this.now !== me) return;
    this.now = null;
    if (r.code === "no_key") return tell({ type: "deaf", text: r.error });
    if (r.ok && r.text) tell({ type: "final", text: r.text });
    tell({ type: r.ok ? "end" : "error", text: r.error || "" });
  },
  rest() { if (this.stream) this.stream.getTracks().forEach((t) => { t.enabled = false; }); },
  stopListening() { this.cancelListening(); },
  cancelListening() {
    const me = this.now;
    this.now = null;
    if (me && me.rec && !me.over) { me.over = true; me.rec.stop(); }
    this.rest();
  },
  close() {
    this.cancelListening();
    if (this.stream) this.stream.getTracks().forEach((t) => t.stop());
    this.stream = null;
  },
};

// The browser's own voice. done runs once, also in a browser that forgets to say that it has finished.
function webSpeak(text, done) {
  const say = window.speechSynthesis;
  if (!say) return false;
  const u = new SpeechSynthesisUtterance(text);
  u.lang = ALICE_LOCALE;
  let over = false;
  const end = () => { if (!over) { over = true; clearTimeout(late); done(); } };
  const late = setTimeout(end, 4000 + text.length * 120);
  u.onend = u.onerror = end;
  say.cancel();
  say.speak(u);
  return true;
}
function webHush() { if (window.speechSynthesis) window.speechSynthesis.cancel(); }

// An incoming call on the open page. A browser that hasn't been touched yet plays nothing; the call is on the screen anyway.
let webRinging = null;
function webRing(on) {
  if (webRinging) { clearInterval(webRinging.timer); webRinging.ctx.close().catch(() => {}); webRinging = null; }
  if (navigator.vibrate) navigator.vibrate(on ? [400, 200, 400] : 0);
  if (!on) return;
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const ring = () => {
    for (const [at, hz] of [[0, 660], [0.22, 880]]) {
      const o = ctx.createOscillator(), g = ctx.createGain(), t = ctx.currentTime + at;
      o.frequency.value = hz;
      g.gain.setValueAtTime(0, t);
      g.gain.linearRampToValueAtTime(0.12, t + 0.02);
      g.gain.linearRampToValueAtTime(0, t + 0.2);
      o.connect(g).connect(ctx.destination);
      o.start(t);
      o.stop(t + 0.21);
    }
  };
  ring();
  webRinging = { ctx, timer: setInterval(ring, 2200) };
}

let webLock = null;
async function webAwake(on) {
  try {
    if (webLock) { await webLock.release(); webLock = null; }
    if (on && navigator.wakeLock) webLock = await navigator.wakeLock.request("screen");
  } catch { /* the screen may go dark: the call goes on */ }
}
