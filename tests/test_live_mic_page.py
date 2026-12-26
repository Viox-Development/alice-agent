"""The ALICE Live bar's microphone in the page: what counts as a voice, and that a microphone without sound is said and
given back."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
JS = (STATIC / "live.js").read_text(encoding="utf-8")
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

# A browser with one microphone whose loudness the test sets (`sound(t)`, t in ms), on a clock the test moves.
HEAD = """
let now = 0, sound = () => 0, frames = [], tracks = 0, opened = [], shown = [];
const sent = [];
globalThis.performance = { now: () => now };
// the look at the level, every 16 ms of the test's clock; every other timer is a real one. No frames: the page may not be drawn
const realTimeout = globalThis.setTimeout, realClear = globalThis.clearTimeout;
globalThis.setTimeout = (f, ms, ...a) => { if (ms !== 16) return realTimeout(f, ms, ...a); frames.push(f); return "look"; };
globalThis.clearTimeout = (id) => { if (id === "look") frames = []; else realClear(id); };
const root = { style: { setProperty() {}, removeProperty() {} } };
const live = { phase: "idle", listening: false, busy: false, autoStop: 1.2, early: 0, stream: false, one: false, ear: false, steps: [], reply: "", note: "",
  hears: { state: "", said: "" }, micNote: null, deaf: "", partial: "", files: [] };
const _ = (t, v) => (v ? t.replace(/\\{(\\w+)\\}/g, (m, k) => String(v[k])) : t);
const over = () => {}, draw = () => {}, giveBack = () => {}, showError = (t) => shown.push(t), note = (t) => { live.note = t; };
const send = (text) => sent.push(text);
let transcript = "aşağı kaydır", voiceStart = { ok: true, live: false }, voiceEnd = { ok: true, done: true }, posts = [];
async function api(path, body) {
  posts.push([path, body]);
  if (path === "/api/transcribe") return { ok: true, text: transcript };
  if (path === "/api/live/voice/start") return voiceStart;
  if (path === "/api/live/voice/end") return voiceEnd;
  return { ok: true };
}
const track = () => ({ addEventListener(type, f) { if (type === "ended") globalThis.unplug = f; }, label: "Headset (1532:0555)", stop: () => { tracks -= 1; } });
Object.defineProperty(globalThis, "navigator", { value: { mediaDevices: { getUserMedia: async (want) => {
  opened.push(want.audio); tracks += 1;
  if (globalThis.refuse) { tracks -= 1; const e = new Error("no"); e.name = "NotAllowedError"; throw e; }
  const t = track();
  return { getTracks: () => [t], getAudioTracks: () => [t] };
} } } });
class AudioContext {
  constructor(o) {
    this.sampleRate = (o && o.sampleRate) || 48000;
    this.audioWorklet = { addModule: async (url) => { if (globalThis.noWorklet) throw new Error("no " + url); } };
    this.state = "running"; this.destination = {};
  }
  createAnalyser() { return { fftSize: 0, getFloatTimeDomainData: (b) => b.fill(sound(now), -2048) }; }
  createMediaStreamSource(mediaStream) { return { mediaStream, connect() {} }; }
  createScriptProcessor() { return { connect() {} }; }
  close() { this.state = "closed"; }
  async resume() { this.state = "running"; woken += 1; }
}
let woken = 0;
class AudioWorkletNode {  // the test says when a piece comes: pieces(n, loudest)
  constructor(ctx) {
    nodes.push(this);
    this.port = { postMessage: () => setImmediate(() => this.port.onmessage({ data: { end: true } })) };
  }
}
const nodes = [], pieces = async (n, loudest) => {
  for (let i = 0; i < n; i++) { now += 64; nodes[nodes.length - 1].port.onmessage({ data: { pcm: new Int16Array(1024).fill(7).buffer, loudest } }); }
  await settle();
};
class MediaRecorder {
  constructor() { this.state = "inactive"; this.mimeType = "audio/webm"; }
  start() { this.state = "recording"; }
  stop() { this.state = "inactive"; if (this.ondataavailable) this.ondataavailable({ data: new Blob(["x".repeat(5000)]) }); if (this.onstop) return this.onstop(); }
}
class FileReader { readAsDataURL() { this.result = "data:x;base64,eA=="; setTimeout(() => this.onload(), 0); } }
const settle = async () => { for (let i = 0; i < 40; i++) await new Promise((r) => setImmediate(r)); await new Promise((r) => setTimeout(r, 5)); };
async function run(ms) { for (const end = now + ms; now < end;) { now += 16; const f = frames; frames = []; f.forEach((x) => x()); if (now % 160 < 16) await settle(); } await settle(); }
"""


def page(tmp_path, script):
    code = JS[JS.index("async function attachToVoice"):JS.index("const attachWindow =")] + JS[JS.index("let rec = null, chunks = []"):JS.index("/* ------------------------------------------------------------------ controls and keys")]
    f = tmp_path / "mic.js"
    f.write_text(HEAD + code + "\n(async () => {\n" + script + "\nprocess.exit(0);\n})();", encoding="utf-8")
    res = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_one_press_and_a_quiet_voice_are_enough(tmp_path):
    """The voice stays under the old fixed level (0.15) all the time."""
    got = page(tmp_path, """
      sound = (t) => (t > 1000 && t < 2500 ? 0.05 : 0.002);
      await startRec(true); await settle(); await run(2400);
      const during = [live.listening, tracks];
      await run(2500);
      console.log(JSON.stringify({ during, after: [live.listening, tracks], sent }));""")
    assert got == {"during": [True, 1], "after": [False, 0], "sent": ["aşağı kaydır"]}


def test_steady_noise_is_not_a_voice(tmp_path):
    got = page(tmp_path, """
      sound = (t) => (t > 3000 && t < 4000 ? 0.4 : 0.06);
      await startRec(true); await settle(); await run(2900);
      const before = voiceTimes.heard;
      await run(3500);
      console.log(JSON.stringify({ before, sent, listening: live.listening }));""")
    assert got == {"before": 0, "sent": ["aşağı kaydır"], "listening": False}


def test_a_microphone_without_sound_is_tried_plain_then_named_and_given_back(tmp_path):
    got = page(tmp_path, """
      await startRec(true); await settle(); await run(1700); await settle();
      const plain = opened.map((a) => a.echoCancellation);
      await run(4500);
      const said = live.micNote && live.micNote.title;
      await run(9000);
      console.log(JSON.stringify({ plain, said, tracks, listening: live.listening, sent,
        transcribed: posts.filter((p) => p[0] === "/api/transcribe").length }));""")
    assert got == {"plain": [True, False], "said": "No sound from Headset", "tracks": 0, "listening": False, "sent": [], "transcribed": 0}


def test_silence_that_whisper_makes_words_of_sends_nothing_and_is_said(tmp_path):
    got = page(tmp_path, """
      transcript = ""; sound = (t) => (t < 600 ? 0.3 : 0.01);
      await startRec(true); await settle(); await run(4000);
      console.log(JSON.stringify({ sent, said: live.micNote.title, phase: live.phase, tracks }));""")
    assert got == {"sent": [], "said": "I made out no words", "phase": "idle", "tracks": 0}


OPEN = """live.one = true; voiceStart = { ok: true, live: true, open: true, id: "e1" };
  const mics = () => posts.filter((p) => p[0].endsWith("/mic")).reduce((n, p) => n + Buffer.from(p[1].pcm, "base64").length, 0);
"""


def test_with_the_live_model_on_there_is_one_way_for_the_sound(tmp_path):
    """No recording on the side, no speech-to-text, the browser's own settings as in Google's example, and what is said while
    the server answers is not lost."""
    got = page(tmp_path, OPEN + """
      let go; const real = api; const first = new Promise((r) => { go = r; });
      const slow = voiceStart; voiceStart = first.then(() => slow);
      const opening1 = startRec(true); await settle();
      await pieces(5, 0.4);
      const early = [live.listening, live.ear, mics()];
      go(); await opening1; await settle();
      await pieces(5, 0.4);
      heardBy({ ear_id: "e1", hears: "hearing", said: "ayarları" });
      const during = [live.ear, live.listening, tracks, mics(), live.hears.said, opened];
      closeOne(); await settle();
      const start = posts.find((p) => p[0].endsWith("/start"))[1];
      console.log(JSON.stringify({ early, during, start, after: [live.ear, live.listening, tracks, live.phase],
        recorded: typeof rec === "object" && rec !== null, sent,
        paths: [...new Set(posts.map((p) => p[0]))].filter((p) => /transcribe|partial|pause/.test(p)) }));""")
    assert got["early"] == [True, False, 0] and got["during"] == [True, True, 1, 20480, "ayarları", [True]]
    assert got["start"] == {"one": True, "open": True, "mic": "Headset", "rate": 16000}
    assert got["after"] == [False, False, 0, "idle"] and not got["recorded"] and got["paths"] == [] and got["sent"] == []


@pytest.mark.parametrize("start, why", [
    ({"ok": True, "live": False, "why": "There is no Gemini API key."}, "There is no Gemini API key."),
    ({"ok": False, "error": "HTTP 500"}, "HTTP 500")])
def test_when_gemini_cannot_listen_the_microphone_is_given_back_and_the_bar_says_why(tmp_path, start, why):
    got = page(tmp_path, OPEN + f"voiceStart = {json.dumps(start)};" + """
      await startRec(true); await settle();
      console.log(JSON.stringify({ title: live.micNote.title, text: live.micNote.text, state: [live.ear, live.listening, tracks, sent.length],
        stt: posts.filter((p) => p[0] === "/api/transcribe").length }));""")
    assert got == {"title": "Gemini Live can't hear you now", "text": why, "state": [False, False, 0, 0], "stt": 0}


@pytest.mark.parametrize("first", [True, False], ids=["before the press", "while it listens"])
def test_what_is_attached_goes_with_what_is_said(tmp_path, first):
    got = page(tmp_path, OPEN + f"const first = {json.dumps(first)};" + """
      const att = { kind: "window", title: "Fatura.pdf", image: "UE5H", text: "120 TL" };
      if (first) live.attached = att;
      await startRec(true); await settle(); await pieces(3, 0.4);
      if (!first) { live.attached = att; await attachToVoice(one); }
      console.log(JSON.stringify([live.attached, live.ear, posts.filter((p) => p[0].endsWith("/attach")).map((p) => p[1])]));""")
    assert got == [None, True, [{"id": "e1", "attached": {"kind": "window", "title": "Fatura.pdf", "image": "UE5H", "text": "120 TL"}}]]


def test_the_bar_says_when_it_does_not_listen_and_when_it_does_again(tmp_path):
    """#1752: it went on saying "Listening…" while no sound arrived. The looks every 0.5 s are real time here, `now` is not."""
    got = page(tmp_path, OPEN + """
      const looks = () => new Promise((r) => setTimeout(r, 560));
      await startRec(true); await settle(); await pieces(5, 0.4); await looks();
      const fine = live.deaf;
      now += 2000; await looks();  // not a piece in 2 s
      const stopped = live.deaf;
      await pieces(1, 0.4); await looks();
      const back = live.deaf;
      const real = api; let go; const stuck = new Promise((r) => { go = r; });
      api = async (p, b) => { if (p.endsWith("/mic")) await stuck; return real(p, b); };  // ALICE takes none for a while
      const before = mics();
      for (let i = 0; i < 30; i++) await pieces(1, 0.4);
      await looks();
      const behind = [live.deaf, live.listening];
      go(); await settle(); await looks();
      const all = [live.deaf, mics() - before];
      now += 2000; await looks(); closeOne();
      console.log(JSON.stringify({ fine, stopped, back, behind, all, off: [live.deaf, live.listening] }));""")
    assert got == {"fine": "", "stopped": "stopped", "back": "", "behind": ["behind", True], "all": ["", 30 * 2048], "off": ["", False]}


def test_an_unplugged_microphone_is_said_and_not_left_on(tmp_path):
    got = page(tmp_path, OPEN + """
      await startRec(true); await settle(); await pieces(5, 0.4);
      globalThis.unplug(); await settle();
      console.log(JSON.stringify([live.ear, live.listening, tracks, live.micNote.title]));""")
    assert got == [False, False, 0, "Headset is gone"]


def test_a_held_key_sends_what_was_said_when_it_is_let_go(tmp_path):
    got = page(tmp_path, OPEN + """
      voiceStart = { ok: true, live: true, id: "t1" }; voiceEnd = { ok: true, live: true, text: "sesi kıs", first: "k" };
      await startRec(); await settle(); await pieces(12, 0.4);
      stopRec(); await settle(); await settle();
      console.log(JSON.stringify({ sent, after: [live.listening, tracks], bytes: mics() }));""")
    assert got == {"sent": ["sesi kıs"], "after": [False, 0], "bytes": 12 * 2048}


@pytest.mark.parametrize("end, phase, said", [
    ({"ok": True, "live": True, "done": True}, "thinking", None),
    ({"ok": False, "live": True, "done": True, "missed": "unanswered"}, "idle", "No answer came. Say it again")])
def test_pressed_again_before_the_answer_the_microphone_is_off_and_the_words_are_still_answered(tmp_path, end, phase, said):
    got = page(tmp_path, OPEN + f"voiceEnd = {json.dumps(end)};" + """
      await startRec(true); await settle(); await pieces(12, 0.4);
      heardBy({ ear_id: "e1", hears: "hearing", said: "merhaba" });
      pressMic(); await settle(); await settle();
      const right = [live.listening, tracks, live.phase, live.micNote && live.micNote.title];
      await new Promise((r) => setTimeout(r, 700));
      console.log(JSON.stringify({ right, later: live.phase, bytes: mics(), paths: posts.map((p) => p[0].split("/").pop()).filter((p) => /end|cancel/.test(p)) }));""")
    assert got == {"right": [False, 0, phase, said], "later": "idle", "bytes": 12 * 2048, "paths": ["end"]}


def test_a_silent_microphone_is_tried_plain_at_its_own_rate_and_then_named(tmp_path):
    got = page(tmp_path, OPEN + """
      await startRec(true); await settle(); await pieces(30, 0); await settle();
      const rates = posts.filter((p) => p[0].endsWith("/start")).map((p) => p[1].rate);
      const before = mics(); await pieces(80, 0);
      const sound = Math.round((mics() - before) / 2 / (80 * 1024 / 48000) / 100) * 100;  // samples a second: brought down here
      console.log(JSON.stringify({ rates, sound, plain: opened.map((a) => (a === true ? true : a.echoCancellation)), said: live.micNote.title, tracks }));""")
    assert got == {"rates": [16000, 16000], "sound": 16000, "plain": [True, False], "said": "No sound from Headset", "tracks": 1}


def test_an_error_never_leaves_the_microphone_open(tmp_path):
    got = page(tmp_path, """
      globalThis.refuse = true;
      await startRec(true); await settle();
      const refused = shown.length; globalThis.refuse = false;
      const Rec = MediaRecorder.prototype.start; MediaRecorder.prototype.start = () => { throw new Error("busy"); };
      await startRec(true); await settle();
      const left = tracks; MediaRecorder.prototype.start = Rec;
      await startRec(true); await settle();
      const again = live.listening; dropRec(); await settle();
      live.one = true; globalThis.noWorklet = true;  // the way of the one live model
      const before = shown.length;
      await startRec(true); await settle();
      console.log(JSON.stringify({ refused, left, again, one: [shown.length - before, tracks, live.listening] }));""")
    assert got == {"refused": 1, "left": 0, "again": True, "one": [1, 0, False]}


def test_somebody_who_goes_on_talking_is_not_cut_off(tmp_path):
    """#1714: a held key was cut after a minute in the middle of a word. A minute of quiet ends it, a key that got stuck."""
    got = page(tmp_path, """
      live.autoStop = 0; sound = (t) => (t < 90000 && t % 400 < 250 ? 0.4 : 0.01);
      await startRec(); await settle(); await run(89000);
      const talking = [live.listening, sent.length];
      await run(50000); const quiet = live.listening;
      await run(14000); await settle();
      console.log(JSON.stringify({ talking, quiet, after: [live.listening, tracks, sent.length] }));""")
    assert got == {"talking": [True, 0], "quiet": True, "after": [False, 0, 1]}


def test_a_tap_too_short_to_hold_a_word_is_said(tmp_path):
    got = page(tmp_path, """
      sound = () => 0.3;
      MediaRecorder.prototype.stop = function () { this.state = "inactive"; this.ondataavailable({ data: new Blob(["x".repeat(500)]) }); return this.onstop(); };
      await startRec(); await settle(); stopRec(); await settle();
      console.log(JSON.stringify([live.note, live.phase, sent, tracks]));""")
    assert got == ["That was too short to hear. Say it again", "idle", [], 0]


def test_a_page_that_is_not_drawn_still_hears_the_end(tmp_path):
    """#1714: no frames come to such a page and its timers come once a second: the voice between two looks counts."""
    got = page(tmp_path, """
      const said = (t) => t > 1300 && t < 3600;
      AudioContext.prototype.createAnalyser = function () {
        return { fftSize: 0, getFloatTimeDomainData: (b) => b.forEach((_, i) => { b[i] = said(now - (b.length - i) / 48) && Math.floor((now - (b.length - i) / 48) / 300) % 3 === 0 ? 0.4 : 0.002; }) }; };
      const look = async () => { now += 1000; const f = frames; frames = []; f.forEach((x) => x()); await settle(); };
      await startRec(true); await settle();
      const on = []; for (let i = 0; i < 7; i++) { await look(); on.push(live.listening); }
      console.log(JSON.stringify([on, sent, tracks]));""")
    assert got[0][:4] == [True] * 4 and got[0][-1] is False and got[1:] == [["aşağı kaydır"], 0]


# An input that also carries what the computer plays (alice/voice/mixed_in.py): the page keeps what it learned by the name.
STORE = """const kept = {}; globalThis.localStorage = { getItem: (k) => kept[k] || null, setItem: (k, v) => { kept[k] = v; } };
  const plains = () => posts.filter((p) => p[0].endsWith("/mic")).map((p) => p[1].plain);
"""


def test_a_mixed_input_is_opened_again_as_it_is_and_said_once(tmp_path):
    got = page(tmp_path, OPEN + STORE + """
      await startRec(true); await settle(); await pieces(3, 0.4);
      await micIs({ ear_id: "other", mic: "plain" });
      const before = opened.length;
      await micIs({ ear_id: "e1", mic: "plain" }); await settle(); await pieces(2, 0.4);
      const again = [opened.length - before, opened[opened.length - 1], tracks, live.ear, one.mic.name];
      micIs({ ear_id: "e1", mic: "mixed" });
      const said = live.micNote; live.micNote = null;
      micIs({ ear_id: "e1", mic: "mixed" });
      const twice = live.micNote;
      micIs({ ear_id: "e1", mic: "unsure", better: "BlackShark" });
      const unsure = live.micNote;
      closeOne(); await settle();
      const how = plains(), first = opened.length;
      await startRec(true); await settle(); await pieces(1, 0.4);  // the next press knows it
      const next = [opened.length - first, opened[opened.length - 1].autoGainControl, plains().pop(), tracks];
      await micIs({ ear_id: "e1", mic: "room" }); await settle(); await pieces(1, 0.4);  // it was a microphone in a room after all
      const room = [opened[opened.length - 1], plains().pop()], n = opened.length;
      await micIs({ ear_id: "e1", mic: "plain" }); await settle();
      console.log(JSON.stringify({ again, said, twice, unsure, how, next, room, stays: opened.length === n, bytes: mics() }));""")
    raw = {"echoCancellation": False, "noiseSuppression": False, "autoGainControl": False}
    assert got["again"] == [1, raw, 1, True, "Headset"]
    assert got["said"] == {"title": "Headset also carries what the computer plays", "text": "ALICE leaves that out and hears only you."}
    assert got["twice"] is None and "Choose BlackShark in the sound settings." in got["unsure"]["text"]
    assert got["how"][0] is False and got["how"][-1] is True and got["bytes"] == 7 * 2048  # not a piece is lost
    assert got["next"] == [1, False, True, 1] and got["room"] == [True, False] and got["stays"]


def test_another_microphone_than_the_mixed_one_is_opened_as_usual(tmp_path):
    got = page(tmp_path, OPEN + STORE + """
      mixedMics.of["Mix"] = "mixed"; mixedMics.last = "Mix";
      await startRec(true); await settle(); await pieces(1, 0.4);
      console.log(JSON.stringify([opened.map((a) => a === true), tracks, plains(), mixedMics.last]));""")
    assert got == [[False, True], 1, [False], "Headset"]


def test_with_chatgpts_live_voice_a_press_keeps_the_microphone_open_too(tmp_path):
    got = page(tmp_path, OPEN + """live.one = false; live.opens = true;
      await startRec(true); await settle(); await pieces(5, 0.3); await run(4000); await pieces(20, 0);
      const on = [live.listening, live.ear, tracks];
      pressMic(); await settle(); await run(400);
      console.log(JSON.stringify({ on, off: [live.listening, tracks], recorded: posts.filter((p) => p[0] === "/api/transcribe").length }));""")
    assert got == {"on": [True, True, 1], "off": [False, 0], "recorded": 0}


def test_without_the_live_voice_after_all_the_press_makes_a_recording(tmp_path):
    got = page(tmp_path, """live.opens = true; voiceStart = { ok: true, live: false, record: true };
      sound = (t) => (t > 1000 && t < 2500 ? 0.3 : 0.002);
      await startRec(true); await settle(); await run(5000);
      console.log(JSON.stringify([live.opens, live.listening, tracks, sent]));""")
    assert got == [False, False, 0, ["aşağı kaydır"]]
