"""Two waits at the end of speech (#1595): a whole command ends the request soon, half a sentence gets longer, and
everything else waits as before. The sentences with pauses in them are written down here, not recorded: what a
microphone and a speech service make of them is not tested."""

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

import pytest

from alice.app import live, live_voice
from alice.voice.complete import MORE, WHOLE, verdict
from alice.voice.live_command import CommandSession
from alice.voice.listen import SpeechGate
from tests.test_live_direct_voice import PCM, Server, app, session  # noqa: F401 - app is a fixture
from tests.test_live_paths import ScriptWS, sc
from tests.test_live_paths import session as gemini

JS = (Path(__file__).resolve().parents[1] / "alice" / "app" / "static" / "live.js").read_text(encoding="utf-8")


@pytest.mark.parametrize("words", ["aşağı kaydır", "Aşağı kaydırır mısın?", "biraz aşağı in", "sonraki sekme",
                                   "Spotify'ı aç", "sesi biraz kıs", "enter'a bas", "scroll down a bit", "next tab"])
def test_whole_commands(words):
    assert verdict(words) == "whole"


@pytest.mark.parametrize("words", ["Spotify'ı aç ve", "Chrome'da", "Spotify'ı", "click", "Open.", "tıkla", "aç", "bana bir",
                                   "aşağı kaydır,", "şey...", "ekrandaki ikinci videoya tıkla sonra", "open the"])
def test_half_sentences(words):
    assert verdict(words) == "open"


@pytest.mark.parametrize("words", ["", "biraz daha", "tekrar", "geri", "scroll", "yarınki toplantıyı özetle", "hava nasıl",
                                   "ekrandaki videoya tıkla", "click the video"])
def test_the_rest_waits_as_before(words):
    assert verdict(words) == ""


# ------------------------------------------------------------------------------------------------- the bar's clock
# (what is said, seconds of quiet after it), as people talk: with a pause to think in the middle.
PAUSES = [
    [("aşağı kaydır", 0)], [("Spotify'ı aç", 0)], [("sonraki sekmeye geç", 0)],
    [("Spotify'ı", 0.7), ("aç", 0)], [("Spotify'ı aç ve", 1.4), ("lofi çal", 0)],
    [("bana", 0.5), ("yarınki toplantıları", 0.7), ("özetle", 0)], [("Chrome'da", 1.2), ("yeni sekme aç", 0)],
    [("geri", 0.6), ("dönüşüm kutusunu aç", 0)], [("tekrar", 0.6), ("dene", 0)],
    [("biraz daha", 0.6), ("kısa yaz", 0)], [("ekrandaki", 0.7), ("ikinci videoya tıkla", 0)],
    [("şu", 0.9), ("düğmeye bas", 0)], [("hava", 1.0), ("yarın nasıl olacak", 0)],
    [("mesajı", 0.4), ("Ali'ye", 0.5), ("gönder", 0)], [("click", 1.0), ("the second video", 0)],
]
LATE = 0.5  # s from the last word until its transcript is known: 0.25 s of quiet, then the service
CLOCK = """
const live = { autoStop: 0.8, early: 0 };
%s
const talks = JSON.parse(process.argv[2]);
const out = talks.map(({ pieces, held }) => {
  Object.assign(voiceTimes, { heard: 1, last: 0, start: 0, held });
  let t = 1000;
  for (let i = 0; i < pieces.length; i++) {
    t += 600; voiceTimes.last = t; pauseSays = "";   // 0.6 s of speech
    const { quiet, says } = pieces[i], last = i === pieces.length - 1;
    for (let q = 0; last ? q < 5000 : q < quiet; q += 16) {
      if (q >= %d) pauseSays = says;
      if (endOfSpeech(t + q)) return { ended: i, last, wait: q };
    }
    t += quiet;
  }
  return { ended: -1, last: false, wait: 0 };
});
console.log(JSON.stringify(out));
"""


def clock(talks):
    code = JS[JS.index("const VOICE = "):JS.index("const b64Of")]
    res = subprocess.run([shutil.which("node"), "-e", CLOCK % (code, LATE * 1000), "x", json.dumps(talks)], capture_output=True,
                         text=True, encoding="utf-8", timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def talk(parts, decide=verdict, held=False):
    said, pieces = "", []
    for words, quiet in parts:
        said = f"{said} {words}".strip()
        pieces.append({"quiet": int(quiet * 1000), "says": decide(said)})
    return {"pieces": pieces, "held": held}


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_no_request_is_cut_off_that_was_not_before_and_whole_commands_end_sooner():
    before = clock([talk(p, lambda _w: "") for p in PAUSES])
    after = clock([talk(p) for p in PAUSES])
    cut_before = {i for i, r in enumerate(before) if not r["last"]}
    cut_after = {i for i, r in enumerate(after) if not r["last"]}
    assert cut_after < cut_before  # "Spotify'ı aç ve ... lofi çal" is heard to its end now
    assert all(r["wait"] > 800 for r in before[:3])
    assert all(WHOLE * 1000 < r["wait"] <= LATE * 1000 + 16 for r in after[:3])


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_while_a_key_is_held_only_the_user_ends_it():
    assert clock([talk([("aşağı kaydır", 0)], held=True)]) == [{"ended": -1, "last": False, "wait": 0}]


EARLY = """
const live = { autoStop: 0.8, early: 150 };
const asked = [];
let answer = null;
async function api(path, body) { asked.push([path, Buffer.from(body.audio, "base64").toString()]); await answer; return { ok: true, text: "aşağı kaydır", pause: "whole" }; }
class FileReader { readAsDataURL(b) { b.arrayBuffer().then((a) => { this.result = "data:x;base64," + Buffer.from(a).toString("base64"); this.onload(); }); } }
let chunks = ["head"];
const rec = new EventTarget();
rec.mimeType = "audio/webm";
rec.requestData = () => setTimeout(() => { chunks.push("+tail"); rec.dispatchEvent(new Event("dataavailable")); }, 1);
%s
(async () => {
  voiceTimes.last = 5;
  hearEarly();
  await early.done;
  const first = [early.text, pauseSays, earlyBusy];
  let go; answer = new Promise((r) => { go = r; });
  pauseSays = ""; voiceTimes.last = 9;
  hearEarly();
  voiceTimes.last = 12;  // the user went on talking before the answer came
  go();
  await early.done;
  console.log(JSON.stringify({ first, second: [early.text, pauseSays], asked }));
})();
"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_speech_to_text_starts_in_the_pause_and_counts_only_if_quiet_follows():
    code = JS[JS.index("const VOICE = "):JS.index("// wantRec: the user")]
    res = subprocess.run([shutil.which("node"), "-e", EARLY % code], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)
    assert got["first"] == ["aşağı kaydır", "whole", False] and got["second"] == ["", ""]
    assert got["asked"][0] == ["/api/live/pause", "head+tail"]
    # what was heard in the pause is what is sent: not transcribed a second time
    stop = JS[JS.index("rec.onstop = async"):]
    assert stop.index("send(early.text, ") < stop.index('api("/api/transcribe"')


# ------------------------------------------------------------------------------------------------- the server's side
def test_only_a_request_that_a_pause_ends_is_told_about_pauses():
    said = NS(so_far="aşağı kaydır", told=0)

    def make(auto):
        ear = NS(DECIDE_WAIT=0.1, so_far=said.so_far, decide=lambda f, e, s: s.wait(2),
                 tell_early=lambda: setattr(said, "told", said.told + 1))
        chat = NS(agent=NS(tools={}), busy=False)
        return live_voice.LiveVoice(NS(cfg=NS(data={"live": {"auto_stop": auto}}), live_chat=lambda: chat),
                                    factory=lambda cfg, agent: ear)

    v = make(0.8)
    tid = v.start(open_mic=True)["id"]  # the microphone was pressed
    assert v.mic(tid, PCM) == {"ok": True, "pause": "whole"} and said.told == 1
    tid = v.start()["id"]  # a key is held: the user decides
    assert v.mic(tid, PCM) == {"ok": True} and said.told == 1
    v = make(0)
    assert v.mic(v.start(open_mic=True)["id"], PCM) == {"ok": True} and said.told == 1
    v.cancel(tid)


def test_the_live_voice_model_transcribes_in_the_pause_and_does_not_answer_yet():
    server = Server(words="aşağı kaydır", late_words=0.05)
    s: CommandSession = session(server)
    s.tell_early()
    frames, ended, stop, box = queue.Queue(), threading.Event(), threading.Event(), {}
    t = threading.Thread(target=lambda: box.update(d=s.decide(frames, ended, stop)))
    t.start()
    frames.put(PCM)
    frames.put(b"\0\0" * 7200)
    end = time.monotonic() + 3
    while not s.so_far and time.monotonic() < end:
        time.sleep(0.01)
    assert s.so_far == "aşağı kaydır" and "response.create" not in server.kinds()
    assert server.config["audio"]["input"]["turn_detection"]["silence_duration_ms"] == s.EARLY_MS
    ended.set()
    t.join(5)
    assert box["d"].words == "aşağı kaydır" and box["d"].call is not None


def test_cloud_speech_to_text_is_not_asked_twice_unless_the_user_turned_it_on(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk-test-0000")
    groq = {"voice": {"stt": ["groq:whisper-large-v3-turbo", "local:large-v3-turbo"]}}
    assert live.early_ms(NS(data=groq)) == 0
    assert live.early_ms(NS(data={**groq, "live": {"stream": True}})) == 400
    assert live.early_ms(NS(data={"voice": {"stt": ["local:large-v3-turbo"]}})) == 150


def test_the_pause_route(app, monkeypatch):  # noqa: F811
    http, st, _provider = app
    monkeypatch.setattr(st, "_stt", NS(transcribe_file=lambda data, name: " Spotify'ı aç ve "), raising=False)
    body = {"audio": base64.b64encode(b"x" * 100).decode(), "mime": "audio/webm"}
    monkeypatch.setattr(live, "early_ms", lambda cfg: 0)
    assert http.post("/api/live/pause", json=body).status_code == 409
    monkeypatch.setattr(live, "early_ms", lambda cfg: 150)
    got = http.post("/api/live/pause", json=body).json()
    answer = got.pop("stt_ms")
    assert answer >= 0  # goes into the request's own record (#1584)
    assert got == {"ok": True, "text": "Spotify'ı aç ve", "pause": "open"}


# ------------------------------------------------------------------------------------------------- "Hey Alice"
def test_the_speech_filter_knows_how_long_it_has_been_quiet():
    says = iter([True] * 10 + [False] * 12)
    gate = SpeechGate(NS(is_speech=lambda f: next(says)))
    for _ in range(22):
        sent = gate.feed(b"\1\0" * 480)
    assert any(sent[0])  # the filter's tail still goes on
    assert gate.quiet == pytest.approx(0.36)


@pytest.mark.parametrize("words, quiet, early", [("aşağı kaydır", 0.3, True), ("aşağı kaydır", 0.1, False),
                                                 ("aşağı kaydır ve", 0.5, False), ("hava nasıl", 0.5, False)])
def test_a_whole_command_ends_the_sentence_at_once_for_gemini(words, quiet, early):
    ws = ScriptWS([sc(inputTranscription={"text": words})])
    s, _logs = gemini(ws, live_idle=1)
    s.gated, s.quiet_for, s.silence_ms = True, lambda: quiet, 600
    frames: queue.Queue = queue.Queue()
    stop = threading.Event()

    def talk_on():
        for _ in range(12):
            frames.put(b"\1\0" * 1600)
            time.sleep(0.03)
        stop.set()

    threading.Thread(target=talk_on, daemon=True).start()
    s.converse("selam", frames, stop)
    sizes = [len(base64.b64decode(m["realtimeInput"]["audio"]["data"])) for m in ws.sent
             if (m.get("realtimeInput") or {}).get("audio")]
    assert sum(n >= 3200 + 19200 for n in sizes) == (1 if early else 0)  # 0.6 s of silence, once


def test_the_waits():
    assert 0.2 <= WHOLE < 0.5 and MORE >= 0.5
    assert f"WHOLE = {round(WHOLE * 1000)}, MORE = {round(MORE * 1000)}" in JS
