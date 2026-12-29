"""The local voice server (alice/voice/tts_server.py) in this process: its HTTP endpoints with the synthesiser faked,
and model loading, release and synthesis with fake chatterbox / torch / whisper modules. No model is downloaded and
nothing is played. test_voice.py also starts the real server process end to end (when numpy is installed)."""

from __future__ import annotations

import http.client
import io
import json
import socket
import sys
import threading
import types
import wave
from http.server import ThreadingHTTPServer

import pytest

from alice.voice import tts_server


def wav_bytes(n: int = 10, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\0\0" * n)
    return buf.getvalue()


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch):
    monkeypatch.setattr(tts_server, "STATE", {"model": None, "device": None, "ref": None})
    monkeypatch.setattr(tts_server, "WHISPER", {"model": None, "key": None})
    monkeypatch.setattr(tts_server, "TOKENS", {"max": 1000})


@pytest.fixture()
def server(monkeypatch):
    """The real Handler on 127.0.0.1, port 0, with synth and release replaced by recorders."""
    calls: dict[str, list] = {"synth": [], "release": []}

    def fake_synth(d):
        calls["synth"].append(d)
        if d["text"] == "boom":
            raise RuntimeError("GPU on fire")
        return wav_bytes(), {"X-Alice-Verified": "0"}

    monkeypatch.setattr(tts_server, "synth", fake_synth)
    monkeypatch.setattr(tts_server, "release", lambda: calls["release"].append(True))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), tts_server.Handler)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    yield srv.server_address[1], calls
    srv.shutdown()
    srv.server_close()
    thread.join(5)
    assert not thread.is_alive()


def request(port, method, path, body=b"", headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        c.request(method, path, body=body or None, headers=headers or {})
        r = c.getresponse()
        return r.status, dict(r.getheaders()), r.read()
    finally:
        c.close()


# HTTP endpoints -------------------------------------------------------------------------------------------------

def test_health_reports_state(server):
    port, _ = server
    status, headers, body = request(port, "GET", "/health")
    assert status == 200 and headers["Content-Type"] == "application/json"
    assert json.loads(body) == {"ok": True, "device": None, "loaded": False}
    tts_server.STATE.update(model=object(), device="cpu")
    assert json.loads(request(port, "GET", "/health")[2]) == {"ok": True, "device": "cpu", "loaded": True}


def test_other_get_paths_are_404(server):
    port, _ = server
    for path in ("/", "/synth", "/release", "/health/x", "/health?x=1"):
        assert request(port, "GET", path)[0] == 404


def test_localhost_name_is_accepted(server):
    port, _ = server
    assert request(port, "GET", "/health", headers={"Host": f"localhost:{port}"})[0] == 200


@pytest.mark.parametrize("host", ["evil.example", "127.0.0.1.evil.example", "localhost.attacker", "0.0.0.0", ""])
def test_foreign_host_is_refused_on_every_endpoint(server, host):
    port, calls = server
    hdr = {"Host": host}
    assert request(port, "GET", "/health", headers=hdr)[0] == 404
    assert request(port, "POST", "/release", headers=hdr)[0] == 404
    status, _, _ = request(port, "POST", "/synth", json.dumps({"text": "Merhaba."}).encode(),
                           {**hdr, "Content-Type": "application/json"})
    assert status == 404
    assert calls == {"synth": [], "release": []}  # nothing ran for a page on another site


def test_release_frees_the_model(server):
    port, calls = server
    status, _, body = request(port, "POST", "/release")
    assert status == 200 and json.loads(body) == {"ok": True} and calls["release"] == [True]


def test_synth_returns_wav_with_headers(server):
    port, calls = server
    status, headers, body = request(port, "POST", "/synth", json.dumps({"text": "Merhaba.", "exaggeration": 1}).encode())
    assert status == 200 and headers["Content-Type"] == "audio/wav" and headers["X-Alice-Verified"] == "0"
    assert body.startswith(b"RIFF") and int(headers["Content-Length"]) == len(body)
    assert calls["synth"][0]["exaggeration"] == 1.0 and calls["synth"][0]["device"] == "cuda"


def test_synth_failure_is_a_500_with_the_error(server, capsys):
    port, _ = server
    status, _, body = request(port, "POST", "/synth", json.dumps({"text": "boom"}).encode())
    assert status == 500 and json.loads(body) == {"error": "RuntimeError: GPU on fire"}
    assert "GPU on fire" in capsys.readouterr().err  # the traceback goes to the server's log


def test_empty_body_is_a_bad_request(server):
    port, calls = server
    status, _, body = request(port, "POST", "/synth", headers={"Content-Length": "0"})
    assert status == 400 and json.loads(body)["error"] == "text is empty" and calls["synth"] == []


def raw(port, data: bytes, read_timeout: float = 5) -> bytes:
    """Send bytes on a plain socket and read the whole answer: a reset would raise or cut the reply short."""
    with socket.create_connection(("127.0.0.1", port), timeout=read_timeout) as sock:
        sock.sendall(data)
        out = b""
        while True:
            try:
                chunk = sock.recv(65536)
            except TimeoutError:
                break
            if not chunk:
                break
            out += chunk
            if b"\r\n\r\n" in out:
                head, _, rest = out.partition(b"\r\n\r\n")
                length = [int(h.split(b":")[1]) for h in head.split(b"\r\n") if h.lower().startswith(b"content-length")]
                if length and len(rest) >= length[0]:
                    break
        return out


def test_unknown_post_path_drains_the_body_before_404(server):
    port, calls = server
    body = b"x" * 100_000  # larger than a socket buffer: unread, it would reset the connection
    reply = raw(port, b"POST /nope HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
    assert reply.startswith(b"HTTP/1.0 404") and reply.endswith(b"{}")
    assert calls["synth"] == []


def test_foreign_host_post_drains_the_body_before_404(server):
    port, _ = server
    body = json.dumps({"text": "x" * 3000}).encode()
    reply = raw(port, b"POST /synth HTTP/1.1\r\nHost: evil.example\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
    assert reply.startswith(b"HTTP/1.0 404") and reply.endswith(b"{}")


def test_oversized_body_gets_413_and_a_full_reply(server):
    port, calls = server
    n = tts_server.MAX_BODY + 1
    body = b"y" * 70_000  # some of the claimed body really arrives
    reply = raw(port, b"POST /synth HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: %d\r\n\r\n" % n + body)
    assert reply.startswith(b"HTTP/1.0 413") and b"invalid Content-Length" in reply
    assert calls["synth"] == []


def test_non_numeric_content_length_is_a_400(server):
    port, _ = server
    reply = raw(port, b"POST /synth HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: abc\r\n\r\n")
    assert reply.startswith(b"HTTP/1.0 400")


def test_log_message_is_silent(server, capsys):
    port, _ = server
    request(port, "GET", "/health")
    assert capsys.readouterr().err == ""


# validate ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("data,error", [
    ({"text": "a", "top_p": float("nan")}, "must be finite"),
    ({"text": "a", "min_p": float("inf")}, "must be finite"),
    ({"text": "a", "cfg_weight": [1]}, "must be a number"),
    ({"text": "a", "language": 3}, "must be a string"),
    ({"text": "a", "whisper_model": {}}, "must be a string"),
])
def test_validate_rejects(data, error):
    with pytest.raises(tts_server.BadRequest, match=error):
        tts_server.validate(data)


def test_validate_normalises():
    out = tts_server.validate({"text": "a", "top_p": "0.9", "device": None, "ref": None})
    assert out["top_p"] == 0.9 and out["device"] == "cuda" and out["ref"] is None


# Model loading and release (fake torch / chatterbox / whisper) ---------------------------------------------------

class FakeCuda:
    def __init__(self, available):
        self.available = available
        self.emptied = 0

    def is_available(self):
        return self.available

    def empty_cache(self):
        self.emptied += 1


@pytest.fixture()
def fakes(monkeypatch):
    """Fake torch, chatterbox.mtl_tts and whisper modules; returns handles to inspect them."""
    cuda = FakeCuda(True)
    torch = types.ModuleType("torch")
    torch.cuda = cuda
    loaded: list[str] = []

    class FakeModel:
        sr = 24000

        def __init__(self, device):
            self.device = device
            self.conds = None
            self.calls: list[dict] = []
            self.t3 = types.SimpleNamespace(inference=lambda *a, **k: k)

        @classmethod
        def from_pretrained(cls, device):
            loaded.append(device)
            return cls(device)

    mtl = types.ModuleType("chatterbox.mtl_tts")
    mtl.ChatterboxMultilingualTTS = FakeModel
    pkg = types.ModuleType("chatterbox")
    pkg.mtl_tts = mtl
    whisper_loads: list[tuple] = []
    whisper = types.ModuleType("whisper")
    whisper.load_model = lambda name, device: whisper_loads.append((name, device)) or f"whisper-{name}-{device}"
    for name, mod in (("torch", torch), ("chatterbox", pkg), ("chatterbox.mtl_tts", mtl), ("whisper", whisper)):
        monkeypatch.setitem(sys.modules, name, mod)
    return types.SimpleNamespace(cuda=cuda, loaded=loaded, whisper_loads=whisper_loads, Model=FakeModel)


def test_load_reuses_the_model_and_falls_back_to_cpu(fakes):
    m = tts_server.load("cuda")
    assert m.device == "cuda" and tts_server.load("cuda") is m and fakes.loaded == ["cuda"]
    assert getattr(m.t3.inference, "_alice_capped", False)  # the token cap is installed on load
    fakes.cuda.available = False
    m2 = tts_server.load("cuda")  # GPU gone: loads on the CPU instead
    assert m2.device == "cpu" and tts_server.STATE["device"] == "cpu" and fakes.loaded == ["cuda", "cpu"]


def test_load_unloads_the_old_model_when_the_device_changes(fakes):
    tts_server.load("cuda")
    tts_server.STATE["ref"] = ("a.wav", 0.5)
    tts_server.load("cpu")
    assert fakes.cuda.emptied == 1 and fakes.loaded == ["cuda", "cpu"] and tts_server.STATE["ref"] is None


def test_release_clears_models_and_gpu_cache(fakes):
    tts_server.load("cuda")
    tts_server.load_whisper("small", "cuda")
    tts_server.release()
    assert tts_server.STATE == {"model": None, "device": None, "ref": None}
    assert tts_server.WHISPER == {"model": None, "key": None} and fakes.cuda.emptied == 1


def test_release_without_torch(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", None)
    tts_server.STATE["model"] = object()
    tts_server.release()
    assert tts_server.STATE["model"] is None


def test_load_whisper_caches_per_name_and_device(fakes, monkeypatch):
    assert tts_server.load_whisper("small", "cpu") == "whisper-small-cpu"
    assert tts_server.load_whisper("small", "cpu") == "whisper-small-cpu"
    assert tts_server.load_whisper("base", "cpu") == "whisper-base-cpu"
    assert fakes.whisper_loads == [("small", "cpu"), ("base", "cpu")]
    monkeypatch.setitem(sys.modules, "whisper", None)
    assert tts_server.load_whisper("small", "cpu") is None  # not installed: verification is skipped


def test_cap_tokens_limits_explicit_and_default_lengths():
    seen = []
    model = types.SimpleNamespace(t3=types.SimpleNamespace(inference=lambda *a, **k: seen.append(k)))
    tts_server.cap_tokens(model)
    first = model.t3.inference
    tts_server.cap_tokens(model)  # already capped: not wrapped twice
    assert model.t3.inference is first
    tts_server.TOKENS["max"] = 300
    model.t3.inference(max_new_tokens=5000)
    model.t3.inference(max_new_tokens=50)
    model.t3.inference()
    assert [k["max_new_tokens"] for k in seen] == [300, 50, 300]
    tts_server.cap_tokens(types.SimpleNamespace())  # a model without t3 is left alone


def test_chunks_splits_without_commas_and_keeps_unsplittable_words():
    parts = tts_server.chunks("kelime " * 60, limit=50)
    assert all(len(p) <= 50 for p in parts) and " ".join(parts).split() == ["kelime"] * 60
    word = "x" * 120
    assert tts_server.chunks(word, limit=50) == [word]  # no space to cut at: kept whole


# Synthesis (needs numpy, which CI installs only with the voice extras) -----------------------------------------

def tone_model(fakes, lengths=(1.0,), accepts_any=False):
    """A model whose generate() returns `length` seconds of a quiet tone per call."""
    np = pytest.importorskip("numpy")
    calls = []
    lengths = list(lengths)

    if accepts_any:
        def generate(text, **kw):
            calls.append((text, kw))
            return np.full(int(24000 * lengths.pop(0)), 0.1, dtype="float32")
    else:
        def generate(text, language_id="tr", audio_prompt_path=None, exaggeration=0.5, temperature=0.8):
            calls.append((text, {"language_id": language_id, "audio_prompt_path": audio_prompt_path,
                                 "exaggeration": exaggeration, "temperature": temperature}))
            return np.full(int(24000 * lengths.pop(0)), 0.1, dtype="float32")

    model = fakes.Model("cpu")
    model.generate = generate
    tts_server.STATE.update(model=model, device="cpu")
    return model, calls


def frames(wav: bytes) -> int:
    with wave.open(io.BytesIO(wav), "rb") as w:
        return w.getnframes()


def test_synth_one_without_verify_passes_only_supported_options(fakes):
    _, calls = tone_model(fakes)
    wav, headers = tts_server.synth_one({"text": "Merhaba", "device": "cpu", "verify": False, "exaggeration": 0.7,
                                         "cfg_weight": 0.3, "ref": "calm.wav"})
    assert headers == {"X-Alice-Verified": "0"} and frames(wav) == 24000
    text, kw = calls[0]
    assert text == "Merhaba."  # punctuation added
    assert kw["exaggeration"] == 0.7 and kw["audio_prompt_path"] == "calm.wav" and "cfg_weight" not in str(kw)
    assert tts_server.TOKENS["max"] == tts_server.max_tokens_for("Merhaba.")


def test_reference_audio_is_prepared_only_once(fakes):
    model, calls = tone_model(fakes, lengths=(0.2, 0.2, 0.2), accepts_any=True)
    d = {"text": "Bir.", "device": "cpu", "verify": False, "ref": "calm.wav", "exaggeration": 0.5}
    tts_server.synth_one(d)
    model.conds = "prepared"
    tts_server.synth_one(d)
    tts_server.synth_one({**d, "exaggeration": 0.9})  # another level: prepared again
    assert ["audio_prompt_path" in kw for _, kw in calls] == [True, False, True]


def test_synth_one_verifies_retries_more_carefully_and_trims(fakes, monkeypatch):
    _, calls = tone_model(fakes, lengths=(2.0, 2.0), accepts_any=True)
    heard = iter([[("tamamen", 0, 0.5), ("başka", 0.5, 1.0)],                      # first take: wrong words
                  [("Merhaba", 0.0, 0.4), ("dünya", 0.4, 0.9), ("bla", 1.2, 1.8)]])  # second: right, then noise
    monkeypatch.setattr(tts_server, "transcribe_words", lambda samples, rate, name, device, language="tr": next(heard))
    wav, headers = tts_server.synth_one({"text": "Merhaba dünya", "device": "cpu", "temperature": 0.8})
    assert len(calls) == 2 and calls[1][1]["temperature"] == pytest.approx(0.6)
    assert headers["X-Alice-Verified"] == "1" and headers["X-Alice-Trimmed"] == "1"
    assert float(headers["X-Alice-Quality"]) >= 0.85
    assert frames(wav) == int((0.9 + 0.15) * 24000)


def test_synth_one_keeps_the_better_take(fakes, monkeypatch):
    tone_model(fakes, lengths=(1.0, 1.0), accepts_any=True)
    heard = iter([[("Merhaba", 0.0, 0.4)], [("hiç", 0, 0.5)]])
    monkeypatch.setattr(tts_server, "transcribe_words", lambda *a: next(heard))
    _, headers = tts_server.synth_one({"text": "Merhaba dünya", "device": "cpu"})
    assert headers["X-Alice-Quality"] == "0.50" and "X-Alice-Trimmed" not in headers


def test_verification_errors_do_not_block_the_audio(fakes, monkeypatch, capsys):
    tone_model(fakes, accepts_any=True)

    def broken(*a):
        raise RuntimeError("whisper crashed")

    monkeypatch.setattr(tts_server, "transcribe_words", broken)
    wav, headers = tts_server.synth_one({"text": "Merhaba.", "device": "cpu"})
    assert headers == {"X-Alice-Verified": "0"} and frames(wav) == 24000
    assert "whisper crashed" in capsys.readouterr().err


def test_without_whisper_the_first_take_is_used(fakes, monkeypatch):
    _, calls = tone_model(fakes, accepts_any=True)
    monkeypatch.setitem(sys.modules, "whisper", None)
    _, headers = tts_server.synth_one({"text": "Merhaba.", "device": "cpu"})
    assert headers == {"X-Alice-Verified": "0"} and len(calls) == 1


def test_transcribe_words_resamples_to_16k_and_flattens_segments(fakes, monkeypatch):
    np = pytest.importorskip("numpy")
    seen = {}

    class Whisper:
        def transcribe(self, audio, **kw):
            seen.update(n=len(audio), dtype=str(audio.dtype), **kw)
            return {"segments": [{"words": [{"word": " Merhaba", "start": 0, "end": 0.4}]}, {"words": None},
                                 {"words": [{"word": " dünya", "start": 0.4, "end": 0.9}]}]}

    monkeypatch.setattr(tts_server, "load_whisper", lambda name, device: Whisper())
    words = tts_server.transcribe_words(np.zeros(24000, dtype="float32"), 24000, "small", "cuda")
    assert words == [(" Merhaba", 0.0, 0.4), (" dünya", 0.4, 0.9)]
    assert seen["n"] == 16000 and seen["dtype"] == "float32" and seen["fp16"] is True and seen["language"] == "tr"
    monkeypatch.setattr(tts_server, "load_whisper", lambda name, device: None)
    assert tts_server.transcribe_words(np.zeros(10, dtype="float32"), 24000, "small", "cpu") is None


def test_synth_joins_long_text_with_short_pauses(fakes):
    np = pytest.importorskip("numpy")
    seen = []

    def generate(text, **kw):
        seen.append(text)
        return np.full(2400, 0.1, dtype="float32")  # 0.1 s per piece

    model = fakes.Model("cpu")
    model.generate = generate
    tts_server.STATE.update(model=model, device="cpu")
    text = "Bu birinci uzun cümle ve epey uzun sürüyor. Bu da ikinci uzun cümle, o da epey uzun sürüyor."
    wav, headers = tts_server.synth({"text": text, "device": "cpu", "verify": False})
    assert len(seen) == 2 and headers == {"X-Alice-Verified": "0"}
    assert frames(wav) == 2400 * 2 + int(24000 * 0.12)  # two pieces and one breath, none after the last


def test_synth_single_piece_goes_straight_through(fakes):
    tone_model(fakes, lengths=(0.5,))
    wav, _ = tts_server.synth({"text": "Kısa.", "device": "cpu", "verify": False})
    assert frames(wav) == 12000


# Starting the server -------------------------------------------------------------------------------------------

def test_main_binds_localhost_and_preloads(monkeypatch, capsys):
    started = {}

    class FakeServer:
        def __init__(self, addr, handler):
            started.update(addr=addr, handler=handler)

        def serve_forever(self):
            raise KeyboardInterrupt  # Ctrl+C: returns quietly

    loads = []
    monkeypatch.setattr(tts_server, "Server", FakeServer)
    monkeypatch.setattr(tts_server, "load", lambda device: loads.append(device))
    threads = []
    real_thread = threading.Thread

    def thread(*a, **k):
        t = real_thread(*a, **k)
        threads.append(t)
        return t

    monkeypatch.setattr(tts_server.threading, "Thread", thread)
    monkeypatch.setattr(sys, "argv", ["tts_server.py", "--port", "8899", "--device", "cpu", "--preload"])
    assert tts_server.main() == 0
    for t in threads:
        t.join(5)
    assert started == {"addr": ("127.0.0.1", 8899), "handler": tts_server.Handler} and loads == ["cpu"]
    assert "127.0.0.1:8899" in capsys.readouterr().out
