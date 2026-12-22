"""What the user says to ALICE Live reaches the one live model as it was said, in every mode of the bar and after "Hey Alice",
and no speech-to-text ever runs in between.

A recorded Turkish sentence goes through all of it: the page's own code and its audio worklet (in node), the server's
actions, the session, and out to a scripted Gemini Live, which writes down every byte it gets."""

from __future__ import annotations

import base64
import json
import queue
import shutil
import subprocess
import threading
import time
import wave
from pathlib import Path

import pytest

from alice import feature_flags
from alice.app import live
from alice.voice import one_model
from alice.voice.one_model_bar import Ear
from alice.voice.audio import Audio
from tests.test_live_mic_page import JS, STATIC
from tests.test_one_model import Service, app, heard, here, picture, says, until  # noqa: F401
from tests.test_voice_assistant_paths import make

VOICES = Path(__file__).parent / "fixtures" / "voice"
WORDS = {"alisveris": "alışveriş listesini aç", "aksam-mac": "akşam maçı kaçta"}
MODES = ["drive", "guide", "dry_run", "background"]


def recorded(name="alisveris") -> bytes:
    with wave.open(str(VOICES / f"{name}.wav")) as w:
        assert w.getparams()[:3] == (1, 2, 16000)
        return w.readframes(w.getnframes())


def through_the_page(tmp_path, pcm: bytes) -> list[bytes]:
    """The bodies the page posts for this sound: mic-worklet.js, fed as the audio thread does it, and live.js `sender`."""
    script = tmp_path / "page.js"
    sender = JS[JS.index("function sender(lost)"):JS.index("let one = null, early1")]
    script.write_text("""
const fs = require("fs"), sent = [];
const raw = fs.readFileSync(process.argv[2]), pcm = new Int16Array(raw.buffer, raw.byteOffset, raw.length / 2);
async function api(path, body) { await new Promise((r) => setTimeout(r, 1)); sent.push(body.pcm); return { ok: true }; }
""" + sender + """
const out = sender(() => { throw new Error("lost"); });
let Made = null;
const registerProcessor = (name, c) => { Made = c; };
class AudioWorkletProcessor { constructor() { this.port = { postMessage: (d) => { if (d.pcm) out.push(d.pcm); } }; } }
""" + (STATIC / "mic-worklet.js").read_text(encoding="utf-8") + """
(async () => {
  const node = new Made();
  for (let i = 0; i < pcm.length; i += 128) {  // 128 samples at a time, as floats: how a browser hands sound over
    node.process([[Float32Array.from(pcm.subarray(i, i + 128), (v) => v / 32768)]]);
    if (i === 12800) { out.id = "x"; await new Promise((r) => setTimeout(r, 5)); }  // the server answered only now
  }
  node.port.onmessage();
  await out.all();
  console.log(JSON.stringify(sent));
})();
""", encoding="utf-8")
    wav = tmp_path / "in.pcm"
    wav.write_bytes(pcm)
    res = subprocess.run(["node", str(script), str(wav)], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def same(got: bytes, said: bytes) -> bool:
    """The same sample for sample; going through floats may move one by 1 of 32768."""
    import array

    a, b = array.array("h", got), array.array("h", said)
    return len(a) == len(b) and all(abs(x - y) <= 1 for x, y in zip(a, b))


def sound_of(ws: Service) -> bytes:
    rows = [r["audio"] for r in ws.of("realtimeInput") if "audio" in r]
    assert all(r["mimeType"] == "audio/pcm;rate=16000" for r in rows)
    return b"".join(base64.b64decode(r["data"]) for r in rows)


@pytest.fixture
def no_stt(monkeypatch):
    """Every way to turn sound into text on the side is a failure."""
    from alice.voice import stt

    def asked(*a, **k):
        raise AssertionError("speech-to-text was asked")

    monkeypatch.setattr(stt, "make_stt", asked)
    monkeypatch.setattr(live, "_stt", asked)


@pytest.fixture
def gemini(monkeypatch):
    """The one connection; it answers once the whole sentence is there."""
    box = {}

    def connect(words, total, held):
        def on(m, w):
            inp = m.get("realtimeInput", {})
            box["n"] = box.get("n", 0) + len(inp.get("audio", {}).get("data", "")) * 3 // 4
            if not box.get("said") and ("activityEnd" in inp if held else "audio" in inp and box["n"] >= total):
                box["said"] = True
                w.say(heard(words), says("Tamam."))
        ws = box["ws"] = Service(on)
        monkeypatch.setattr(one_model.ScreenSession, "_open", lambda s: (setattr(s, "model", "one-model m"), ws)[1])
        monkeypatch.setattr("alice.voice.live.screen_frame", picture)
        return ws

    return connect


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("held", [False, True], ids=["pressed", "held"])
@pytest.mark.parametrize("mode", MODES)
def test_the_recorded_sentence_reaches_gemini_as_it_was_said(app, monkeypatch, tmp_path, no_stt, gemini, mode, held):  # noqa: F811
    st, _ = app
    real = feature_flags.enabled
    monkeypatch.setattr(feature_flags, "enabled", lambda name, *a, **k: name == "background_mode" or real(name, *a, **k))
    live.set_live_mode(st, mode)
    assert live.live_state(st)["mode"] == mode and live.live_state(st)["one"]
    said = recorded()
    pieces = through_the_page(tmp_path, said)
    ws, chat = gemini(WORDS["alisveris"], len(said) // 3200 * 3200, held), st.live_chat()
    assert len(chat.agent.messages) == 1  # nothing but the instructions: no chat of an earlier test (#1721)
    got = st.live_voice_action("start", {"one": True, "open": not held, "mic": "Kulaklık", "rate": 16000})
    assert got["live"] and got.get("open", False) is not held
    for p in pieces:
        assert st.live_voice_action("mic", {"id": got["id"], "pcm": p})["ok"]
    if held:
        end = st.live_voice_action("end", {"id": got["id"]})
        assert end["text"] == WORDS["alisveris"], end
        st.send(end["text"], sid=chat.sid, first=end["first"])
    else:  # a microphone never stops sending: the end of the sentence goes out with the quiet after it
        until(lambda: (st.live_voice_action("mic", {"id": got["id"], "pcm": base64.b64encode(bytes(3200)).decode()}),
                       time.sleep(0.02), len(sound_of(ws)) >= len(said))[2])
    until(lambda: chat.agent.messages[-1].get("content") == "Tamam.", 10)
    assert same(sound_of(ws)[:len(said)], said)
    asked, answer = chat.agent.messages[1:]  # one request, and one answer to it: the chat's own model said nothing
    assert asked["role"] == "user" and WORDS["alisveris"] in str(asked["content"]) and answer["role"] == "assistant"
    if not held:
        st.live_voice_action("end", {"id": got["id"]})
        assert st.live_voice.ear is None


def test_the_mode_is_told_to_the_model(app, monkeypatch, gemini):  # noqa: F811
    st, _ = app
    live.set_live_mode(st, "guide")
    ws = gemini("x", 1, True)
    s = st.live_voice._bar_session()
    names = [d["name"] for t in s._setup("m")["setup"]["tools"] for d in t["functionDeclarations"]]
    assert {"draw", "reflex", "hand_over"} <= set(names)
    s.connect()
    notes = [p.get("text", "") for m in ws.of("clientContent") for t in m["turns"] for p in t["parts"]]
    assert any("in Guide mode now" in n for n in notes)
    s.close()


def test_long_speech_with_pauses_arrives_whole(app, monkeypatch, no_stt, gemini):  # noqa: F811
    """Half a minute with silence in it, as somebody thinks aloud: nothing is cut out, not even the silence."""
    st, _ = app
    one, two = recorded(), recorded("aksam-mac")
    said = (one + bytes(2 * 32000) + two + bytes(3 * 32000)) * 3
    said += bytes(-len(said) % Ear.PIECE)
    ws = gemini("uzun söz", len(said), False)
    got = st.live_voice.start(open_mic=True, one=True, mic="m", rate=16000)
    until(lambda: st.live_voice.ear.session)  # what is said before that is kept for 20 s only
    for i in range(0, len(said), 4096):
        while st.live_voice.ear._q.qsize() > 300:
            time.sleep(0.01)
        assert st.live_voice.mic(got["id"], said[i:i + 4096])["ok"]
    # not "nothing waits any more": the last piece is in neither place while it is on its way from one to the other
    until(lambda: len(sound_of(ws)) >= len(said), 20)
    assert sound_of(ws) == said
    st.live_voice.end(got["id"])


def test_a_microphone_at_its_own_rate_is_brought_to_the_services(app, monkeypatch, no_stt, gemini):  # noqa: F811
    """The second try, when the browser gives nothing but zeros at 16 kHz. The connection is there only after the last word."""
    st, _ = app
    said = Audio(recorded(), 16000)
    ws, there = gemini("x", 10 ** 9, False), threading.Event()
    monkeypatch.setattr(one_model.ScreenSession, "_open", lambda s: (there.wait(5), setattr(s, "model", "one-model m"), ws)[2])
    got = st.live_voice.start(open_mic=True, one=True, mic="m", rate=48000)
    high = said.resample(48000).pcm
    for i in range(0, len(high), 9600):
        st.live_voice.mic(got["id"], high[i:i + 9600])
    until(lambda: st.live_voice.ear._q.empty())
    there.set()
    until(lambda: len(sound_of(ws)) >= len(said.pcm) - 3200)
    st.live_voice.end(got["id"])
    import array

    a, b = array.array("h", sound_of(ws)), array.array("h", said.pcm)
    off = sum(abs(x - y) for x, y in zip(a, b)) / len(a)
    assert off < 40  # of 32768


def test_hey_alice_gives_the_sentence_to_the_live_model_and_never_to_speech_to_text(monkeypatch):
    """Her name is still found on this computer; the sentence after it is heard by the live model alone, also when that
    can't answer."""
    va, _agent, _sp = make()
    said = Audio(recorded("alice-saat"), 16000)
    got, told = [], []

    class One:
        available, prefers_audio, hushed, last_active, declined = True, True, False, 0.0, False

        def uses_one(self):
            return True

        def converse(self, text, frames, stop, **kw):
            got.append((text, kw["first_audio"]))

    va.live, va._announce = One(), told.append
    monkeypatch.setattr(va, "_words_of", lambda audio: pytest.fail("speech-to-text was asked"))
    va._handle_job(said)
    assert got == [("", said.pcm)]
    va.live.available = False
    va._handle_job(said)
    assert len(got) == 1 and len(told) == 1 and "Gemini Live" in told[0]
    # Without a model that finds her name here, a transcript finds it; the job is the sound all the same
    va._jobs = queue.Queue()
    va._spoken = said
    va.handle_text("Hey Alice, saat kaç", False)
    assert va._jobs.get_nowait() is said
