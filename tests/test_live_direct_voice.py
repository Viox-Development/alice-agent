"""ALICE Live's microphone straight to the live voice model: the session that listens and decides, the talk the bar
drives, and the turn that starts with the decided step. The server is scripted; nothing connects or clicks."""

from __future__ import annotations

import base64
import json
import queue
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

import httpx
import pytest

from alice.app import live, live_voice
from alice.app.server import AppServer, AppState
from alice.config import default_config_dict
from alice.tools.base import ToolResult
from alice.tools.meta import Reflex
from alice.voice.live import LiveError
from alice.voice.live_command import CommandSession, Decision, NothingHeard
from tests.conftest import FakeProvider, make_config

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
PCM = b"\1\0" * 2400


class Server:
    """A realtime server: speech is any sound that isn't zeros; the silence at the end commits it."""

    def __init__(self, *answer, words="", late_words=0.0, speech=True, error=""):
        self.answer, self.words, self.speech, self.error = list(answer), words, speech, error
        self.late, self.sent, self.events, self.closed = late_words, [], [{"type": "session.created"}], False
        self.at: list[tuple[float, dict]] = []

    def send(self, raw):
        m = json.loads(raw)
        self.sent.append(m)
        if m["type"] == "session.update" and self.error:
            self.events.append({"type": "error", "error": {"message": self.error}})
        if m["type"] == "input_audio_buffer.append" and self.speech:
            pcm = base64.b64decode(m["audio"])
            if any(pcm) and not getattr(self, "talking", False):
                self.talking = True
                self.events.append({"type": "input_audio_buffer.speech_started", "item_id": "u1"})
            elif not any(pcm) and getattr(self, "talking", False):
                self.talking = False
                self.events += [{"type": "input_audio_buffer.speech_stopped"},
                                {"type": "input_audio_buffer.committed", "item_id": "u1"}]
                if self.words:
                    self.at.append((time.monotonic() + self.late, {
                        "type": "conversation.item.input_audio_transcription.completed", "item_id": "u1", "transcript": self.words}))
        if m["type"] == "response.create":
            self.events += self.answer

    def recv(self, timeout=None):
        for row in [r for r in self.at if r[0] <= time.monotonic()]:
            self.at.remove(row)
            return json.dumps(row[1])
        if self.events:
            return json.dumps(self.events.pop(0))
        time.sleep(0.002)
        raise TimeoutError

    def close(self):
        self.closed = True

    @property
    def config(self):
        return next(m["session"] for m in self.sent if m["type"] == "session.update")

    def kinds(self):
        return [m["type"] for m in self.sent]


def call(name, **args):
    return {"type": "response.function_call_arguments.done", "name": name, "call_id": "c", "arguments": json.dumps(args)}


def said(text):
    return [{"type": "response.output_text.delta", "delta": text}, {"type": "response.done", "response": {"status": "completed"}}]


def session(server, agent=None):
    agent = agent or NS(tools={"reflex": Reflex(), "youtube": NS(spec=lambda: {"function": {"name": "youtube", "description": "d"}})},
                        messages=[{"role": "system", "content": "s"}, {"role": "user", "content": "Spotify'ı aç"},
                                  {"role": "assistant", "content": "Açtım."}], ctx=NS(state={}), ui=NS())
    s = CommandSession(NS(data={"voice": {}, "providers": {}}), agent, connect=lambda *a: server)
    s._proxy = {"base": "http://127.0.0.1:1", "key": "k"}
    return s


def ask(server, agent=None):
    q, ended = queue.Queue(), threading.Event()
    for _ in range(3):
        q.put(PCM)
    ended.set()
    return session(server, agent).decide(q, ended, threading.Event())


def step(d):
    return (d.call["function"]["name"], json.loads(d.call["function"]["arguments"])) if d.call else None


# ------------------------------------------------------------------------------------------------- the session
def test_it_answers_in_writing_with_one_step_and_never_on_its_own():
    s = Server(call("youtube", action="play", query="lofi"), words="YouTube'dan lofi aç")
    d = ask(s)
    assert step(d) == ("youtube", {"action": "play", "query": "lofi"}) and d.words == "YouTube'dan lofi aç"
    cfg = s.config
    assert cfg["output_modalities"] == ["text"] and "output" not in cfg["audio"]
    assert cfg["audio"]["input"]["turn_detection"]["create_response"] is False
    names = [t["name"] for t in cfg["tools"]]
    assert "hand_over" in names and "on_screen" in names and "think" not in names and "press_key" not in names
    assert "Spotify'ı aç" in cfg["instructions"] and "`think`" not in cfg["instructions"]  # what "it" is about
    assert s.kinds().count("response.create") == 1 and s.closed


def test_a_pause_while_talking_does_not_start_an_answer():
    s = Server(call("hand_over", request="x"), words="şey, bana")
    q, ended, box = queue.Queue(), threading.Event(), {}
    t = threading.Thread(target=lambda: box.update(d=session(s).decide(q, ended, threading.Event())))
    t.start()
    for pcm in (PCM, b"\0\0" * 2400):  # the server hears the end of a sentence; the user still holds the key
        q.put(pcm)
    time.sleep(0.1)
    assert "response.create" not in s.kinds()
    q.put(PCM)
    ended.set()
    t.join(5)
    assert box["d"].call is None and s.kinds().count("response.create") == 1


def test_words_that_say_the_click_do_not_wait_for_the_model():
    s = Server(words="ekrandaki ikinci videoya tıkla")  # the model never answers
    d = ask(s)
    assert step(d) == ("reflex", {"goal": "ekrandaki ikinci videoya tıkla", "target": "desktop", "max_steps": 8})
    assert set(d.times) == {"decided_ms", "ready_ms"}


def test_the_models_wrong_choice_is_corrected_when_the_words_come_late():
    d = ask(Server(call("youtube", action="play", query="video"), words="ekrandaki videoya tıkla", late_words=0.15))
    assert step(d)[0] == "reflex" and step(d)[1]["goal"] == "ekrandaki videoya tıkla"


def test_its_own_words_do_when_the_transcript_never_comes():
    d = ask(Server(call("on_screen", goal="şuradaki mavi kutuya git")))
    assert d.words == "şuradaki mavi kutuya git" and step(d)[0] == "reflex"
    d = ask(Server(call("hand_over", request="yarınki toplantıyı özetle")))
    assert d.words == "yarınki toplantıyı özetle" and d.call is None and not d.text
    with pytest.raises(LiveError):  # a tool call with no words at all: transcribed the old way
        ask(Server(call("youtube", action="play", query="x")))


def test_small_talk_is_answered_in_writing():
    d = ask(Server(*said("Selam, ne yapalım?"), words="selam"))
    assert d.text == "Selam, ne yapalım?" and d.call is None


@pytest.mark.parametrize("server, error", [(Server(speech=False), NothingHeard), (Server(error="insufficient_quota"), LiveError),
                                           (Server({"type": "response.done", "response": {"status": "failed"}}, words="a"), LiveError)])
def test_a_failure_is_an_error_not_a_guess(server, error):
    with pytest.raises(error):
        ask(server)
    assert server.closed


def test_a_server_without_written_answers_is_asked_for_spoken_ones_next_time(monkeypatch):
    monkeypatch.setattr(CommandSession, "text_only", True)
    with pytest.raises(LiveError):
        ask(Server(error="Unsupported output_modalities: text"))
    s = Server({"type": "response.output_audio_transcript.delta", "delta": "Selam!"}, {"type": "response.done", "response": {}}, words="selam")
    assert ask(s).text == "Selam!" and s.config["output_modalities"] == ["audio"]


# ------------------------------------------------------------------------------------------------- the talk
class Ear:
    DECIDE_WAIT = 1.0

    def __init__(self, result):
        self.result, self.heard = result, b""

    def decide(self, frames, ended, stop):
        ended.wait(2)
        while not frames.empty():
            self.heard += frames.get()
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def click(name="reflex", **args):
    return {"id": "live_1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def voice(result, busy=False, **conf):
    chat = NS(agent=NS(tools={}), busy=busy)
    ear = Ear(result)
    v = live_voice.LiveVoice(NS(cfg=NS(data={"live": conf}), live_chat=lambda: chat), factory=lambda cfg, agent: ear)
    return v, ear


def test_a_talk_ends_with_the_words_and_a_key_for_the_step():
    v, ear = voice(Decision("Spotify'ı aç", click("windows", action="open", target="Spotify"), times={"ready_ms": 5}))
    tid = v.start()["id"]
    assert v.mic(tid, b"ab")["ok"] and v.mic(tid, b"cde")["ok"] and not v.mic("other", b"ab")["ok"]
    got = v.end(tid)
    assert got["text"] == "Spotify'ı aç" and got["ready_ms"] == 5 and ear.heard == b"abcd"
    assert v.take_first(got["first"], "something else") is None  # only for these words, and once
    got = v._keep(Decision("Spotify'ı aç", click("windows")))
    assert v.take_first(got, " Spotify'ı aç ")["tool_calls"] and v.take_first(got, "Spotify'ı aç") is None
    assert not v.end(tid)["ok"]


def test_a_failed_talk_is_transcribed_and_the_next_ones_skip_the_model_for_a_while():
    v, _ = voice(LiveError("realtime quota exceeded"))
    assert not v.end(v.start()["id"])["ok"]
    assert v.start() == {"ok": True, "live": False} and v._rest_until - time.monotonic() > 3000
    v, _ = voice(NothingHeard("no speech"))
    assert not v.end(v.start()["id"])["ok"] and v.start()["live"]  # silence is no fault of the service


def test_off_busy_or_not_set_up_means_the_recording_is_transcribed():
    assert not voice(None, direct_voice=False)[0].start()["live"]
    assert not voice(None, busy=True)[0].start()["live"]
    assert not live_voice.LiveVoice(NS(cfg=NS(data={"voice": {}, "providers": {}}))).available()
    assert default_config_dict()["live"]["direct_voice"] is True
    assert AppState.ASSISTANT_SETTINGS[("live", "direct_voice")] == (True, False)


# ------------------------------------------------------------------------------------------------- the turn
@pytest.fixture
def app(workdir):
    provider = FakeProvider("a", [])
    st = AppState(make_config({"brain": ["a:m"], "fast": ["a:m"]}), workdir, "yolo", provider_factory=lambda pc: provider)
    srv = AppServer(st).start()
    http = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": st.token}, timeout=15)
    yield http, st, provider
    srv.stop()


def wait_idle(chat, timeout=10):
    end = time.monotonic() + timeout
    while chat.busy and time.monotonic() < end:
        time.sleep(0.02)
    assert not chat.busy


def test_the_bars_message_starts_with_the_step_and_a_made_click_needs_no_model(app, monkeypatch):
    http, st, provider = app
    turns = []  # the chat model's own calls; the suggestion after a turn is another job

    def model(_model, messages, tools, **_kw):
        if tools:
            turns.append(messages)
        return "Açtım."

    provider.script = model
    chat = st.live_chat()
    ran = []

    def reflex(ctx, **kw):
        ran.append(kw)
        return ToolResult("done\nRESULT: goal done." if len(ran) == 1 else "x\nRESULT: the goal was NOT done")

    monkeypatch.setattr(chat.agent.tools["reflex"], "run", reflex)
    st._live_voice, _ = voice(Decision("ekrandaki videoya tıkla", click(goal="ekrandaki videoya tıkla", target="desktop")))
    st._live_voice.state = st
    tid = http.post("/api/live/voice/start", json={}).json()["id"]
    assert http.post("/api/live/voice/mic", json={"id": tid, "pcm": base64.b64encode(PCM).decode()}).json()["ok"]
    assert not http.post("/api/live/voice/mic", json={"id": tid, "pcm": "%%"}).json()["ok"]
    got = http.post("/api/live/voice/end", json={"id": tid}).json()
    assert http.post("/api/send", json={"text": got["text"], "sid": chat.sid, "first": got["first"]}).json()["ok"]
    wait_idle(chat)
    assert ran == [{"goal": "ekrandaki videoya tıkla", "target": "desktop"}] and turns == []
    roles = [m["role"] for m in chat.agent.messages[1:]]
    assert roles == ["user", "assistant", "tool", "assistant"] and chat.agent.messages[-1]["content"] == "Done."
    # typed: the same click, still no model for the step; it was not made, so the model takes over with the result
    http.post("/api/send", json={"text": "şu düğmeye bas", "sid": chat.sid})
    wait_idle(chat)
    assert ran[1]["goal"] == "şu düğmeye bas" and len(turns) == 1
    assert chat.agent.messages[-1]["content"] == "Açtım."


def test_first_step_rules():
    from alice.modes.policy import set_mode

    chat = NS(agent=NS(tools={"reflex": 1, "windows": 1}), ctx=NS(state={}, config=None))
    assert live_voice.first_step(chat, "Spotify'ı aç") is None  # the chat model's first step, as before
    seeded = {"content": "", "tool_calls": [click("windows")]}
    assert "_close" not in live_voice.first_step(chat, "Spotify'ı aç", seeded)
    assert live_voice.first_step(chat, "x", {"content": "", "tool_calls": [click("gone")]}) is None
    assert live_voice.first_step(chat, "selam", {"content": "Selam!"}) == {"role": "assistant", "content": "Selam!"}
    assert live_voice.first_step(chat, "şu videoya tıkla")["_close"]
    set_mode(chat.ctx, "dry_run")  # a Preview plans everything first
    assert live_voice.first_step(chat, "şu videoya tıkla") is None and live_voice.first_step(chat, "x", seeded) is None


def test_plain_commands_run_with_no_model_call_at_all(app, monkeypatch, tmp_path):
    """#1594: typed or spoken, "aşağı kaydır" is done before any model hears of it, and its end needs none either."""
    from alice.modes import drive
    from alice.modes.policy import set_mode
    from alice.reflex import instant
    from alice.safety import readiness
    from alice.voice import latency

    http, st, provider = app
    turns, did = [], []

    def model(_model, messages, tools, **_kw):
        if tools:
            turns.append(messages)
        return "Peki."

    provider.script = model
    chat = st.live_chat()
    monkeypatch.setattr(readiness, "preflight", lambda *a, **k: "")
    monkeypatch.setattr(instant, "_last", None)
    monkeypatch.setattr(instant, "front_window", lambda *a: None)
    monkeypatch.setattr(instant, "_default_actions", lambda: {"scroll": lambda d, n: did.append((d, n))})

    def say(text):
        assert http.post("/api/send", json={"text": text, "sid": chat.sid}).json()["ok"]
        wait_idle(chat)

    say("sayfayı aşağı kaydırır mısın")
    say("biraz daha")
    assert did == [("down", 5), ("down", 2)] and turns == []
    assert chat.agent.messages[-1]["content"] == "Done." and not drive.monitor.armed
    rows = [r for r in latency.load() if r["kind"] == "instant"]
    assert len(rows) == 2 and "instant: 2 turns" in latency.summary() and "0 model calls" in latency.summary()
    asked = [r for r in latency.load() if r["kind"] == "bar"]
    assert len(asked) == 2 and all("input_at" in r and "model_at" not in r for r in asked)  # one record each (#1584)
    say("bugün nasılsın")  # not a command: the model answers, and "tekrar" is no longer about the scroll
    say("tekrar")
    assert len(did) == 2 and len(turns) == 2
    set_mode(chat.ctx, "guide")  # Guide shows how: the chat model's work, as before
    say("aşağı kaydır")
    assert len(did) == 2 and len(turns) == 3


def test_spoken_plain_commands_do_not_wait_for_the_model():
    assert step(ask(Server(words="Aşağı kaydırır mısın?"))) == (
        "reflex", {"goal": "Aşağı kaydırır mısın?", "target": "desktop", "max_steps": 8})  # the model never answers
    d = ask(Server(call("hand_over", request="x"), words="aşağı kaydır ve ilk videoyu aç"))
    assert d.call is None  # a second job


def test_what_live_sends_names_the_live_voice_model(app):
    _, st, _ = app
    assert live.privacy(st)["voice"] == ""  # no proxy here
    st._live_voice, _ = voice(None)
    assert live.privacy(st)["voice"] == "ChatGPT"
    for name in ("live-view.js", "settings-alice.js"):
        assert "live voice model; when it doesn't answer, to speech-to-text" in (STATIC / name).read_text(encoding="utf-8")


# ------------------------------------------------------------------------------------------------- the page
HARNESS = """
const calls = [];
const replies = JSON.parse(process.argv[2]);
const btoa = (s) => Buffer.from(s, "latin1").toString("base64");
async function api(path, body) { await null; calls.push([path, body]); const k = path.split("/").pop(); return replies[k]; }
%s
(async () => {
  const proc = { connect() {} };
  const ctx = { sampleRate: 48000, destination: {}, createScriptProcessor: () => proc };
  const v = openVoice(ctx, { connect() {} });
  for (let i = 0; i < 10; i++) proc.onaudioprocess({ inputBuffer: { getChannelData: () => new Float32Array(1024).fill(0.5) } });
  const got = await v.end();
  const mic = calls.filter((c) => c[0].endsWith("/mic")).map((c) => Buffer.from(c[1].pcm, "base64"));
  const pcm = Buffer.concat(mic);
  console.log(JSON.stringify({ got, order: calls.map((c) => c[0].split("/").pop()), bytes: pcm.length, mid: pcm.length ? pcm.readInt16LE(5000) : 0 }));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("start, order, got", [
    ({"ok": True, "live": True, "id": "t"}, ["start", "mic", "mic", "mic", "end"], "selam"),
    ({"ok": True, "live": False}, ["start"], None)])
def test_the_page_streams_24_khz_in_order(tmp_path, start, order, got):
    js = (STATIC / "live.js").read_text(encoding="utf-8")
    part = js[js.index("const VOICE_RATE"):js.index("async function startRec")]
    f = tmp_path / "h.js"
    f.write_text(HARNESS % part, encoding="utf-8")
    replies = {"start": start, "mic": {"ok": True}, "end": {"ok": True, "text": "selam", "first": "k"}, "cancel": {}}
    out = json.loads(subprocess.run(["node", str(f), json.dumps(replies)], capture_output=True, text=True, timeout=30,
                                    check=True).stdout)
    assert out["order"] == order and (out["got"] or {}).get("text") == got
    if got:
        assert 10 * 1024 - 60 < out["bytes"] <= 10 * 1024 and abs(out["mid"] - 16383) < 100  # 48 kHz to 24 kHz, two bytes a sample


TONES = """
%s
const out = [];
for (const [from, to, hz] of JSON.parse(process.argv[2])) {
  const bring = resampler(from, to), got = [];
  // a second of a tone, in pieces of a changing length as they come from a microphone
  for (let i = 0, k = 0; i < from; k++) {
    const n = Math.min(from - i, [128, 1024, 333][k %% 3]);
    got.push(...bring(Float32Array.from({ length: n }, (_, j) => 0.5 * Math.sin(2 * Math.PI * hz * (i + j) / from))));
    i += n;
  }
  const mid = got.slice(to / 10, to * 0.9);
  let ups = 0;
  for (let i = 1; i < mid.length; i++) if (mid[i - 1] < 0 && mid[i] >= 0) ups += 1;
  out.push({ n: got.length, hz: ups / 0.8, loud: Math.max(...mid.map(Math.abs)), step: Math.max(...mid.slice(1).map((v, i) => Math.abs(v - mid[i]))) });
}
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_sound_from_any_microphone_keeps_its_speed_and_nothing_folds_into_the_speech(tmp_path):
    """#1714: a headset at 16 kHz was sent to a 24 kHz model as it was, 1.5 times too fast; what lies above the new rate's half
    came back as a tone in the middle of the speech."""
    js = (STATIC / "live.js").read_text(encoding="utf-8")
    f = tmp_path / "t.js"
    f.write_text(TONES % js[js.index("function resampler"):js.index("function openVoice")], encoding="utf-8")
    speech = [(8000, 24000, 440), (16000, 24000, 440), (24000, 24000, 440), (44100, 24000, 3000), (48000, 24000, 440), (48000, 16000, 5000), (44100, 16000, 440)]
    above = [(48000, 16000, 11000), (48000, 24000, 15000), (44100, 16000, 9000)]
    out = json.loads(subprocess.run(["node", str(f), json.dumps(speech + above)], capture_output=True, text=True, timeout=30, check=True).stdout)
    for (_from, to, hz), r in zip(speech, out):
        assert to - 60 < r["n"] <= to and abs(r["hz"] - hz) < 3 and 0.47 < r["loud"] < 0.52, (to, hz, r)
        assert r["step"] < 0.5 * 2 * 3.1416 * hz / to * 1.03, (to, hz, r)  # no seam between two pieces
    for r in out[len(speech):]:
        assert r["loud"] < 0.01, r
