"""alice.voice.tts: the paths the engine tests don't reach. Engines get fake HTTP clients and fake TTS/torch/av
modules; nothing loads a model, opens a socket or plays audio."""

from __future__ import annotations

import base64
import json
import os
import sys
import threading
import types

import httpx
import pytest

from alice.voice import tts
from alice.voice.audio import Audio
from tests.conftest import make_config


# ---------------------------------------------------------------------------------------------- fakes
class Resp:
    def __init__(self, status=200, payload=None, content=b"", headers=None, text=None):
        self.status_code = status
        self._payload = payload
        self.content = content
        self.headers = headers or {}
        if text is None:
            text = "" if payload is None or isinstance(payload, Exception) else json.dumps(payload)
        self.text = text

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class Client:
    """Replies in order; an exception in the script is raised. Records every call."""

    def __init__(self, *script, get=None):
        self.script = list(script)
        self.get_script = list(get or [])
        self.posts = []
        self.gets = []

    @staticmethod
    def _next(items):
        item = items.pop(0) if len(items) > 1 else items[0]
        if isinstance(item, Exception):
            raise item
        return item

    def post(self, url, **kw):
        if isinstance(kw.get("json"), dict):
            kw["json"] = dict(kw["json"])  # the engine changes its body after sending it
        self.posts.append((url, kw))
        return self._next(self.script)

    def get(self, url, **kw):
        self.gets.append((url, kw))
        return self._next(self.get_script)


def tone(seconds=0.2, rate=24000):
    return Audio(b"\x10\x00" * int(seconds * rate), rate)


def gemini_ok(seconds=0.2, mime="audio/L16;codec=pcm;rate=24000"):
    data = base64.b64encode(tone(seconds).pcm).decode()
    return Resp(200, {"candidates": [{"content": {"parts": [{"inlineData": {"mimeType": mime, "data": data}}]}}]})


def gemini_part(part):
    return Resp(200, {"candidates": [{"content": {"parts": [{"inlineData": part}]}}]})


def gemini(tmp_path, *script, **kw):
    kw.setdefault("formats_file", tmp_path / "formats.json")
    return tts.GeminiTTS("k-test-0000", "Aoede", kw.pop("models", ["m1"]), client=Client(*script), **kw)


# ---------------------------------------------------------------------------------------------- library
def test_library_source_is_empty_for_a_missing_broken_or_non_object_meta(tmp_path):
    lib = tts.EmotionLibrary(tmp_path)
    assert lib.source == ""
    (tmp_path / "meta.json").write_text("{broken", encoding="utf-8")
    assert lib.source == ""
    (tmp_path / "meta.json").write_text("[1, 2]", encoding="utf-8")
    assert lib.source == ""  # was AttributeError: 'list' object has no attribute 'get'
    (tmp_path / "meta.json").write_text(json.dumps({"source": "gemini:Aoede"}), encoding="utf-8")
    assert lib.source == "gemini:Aoede"


class LibEngine:
    name = "fake"

    def __init__(self, fail=()):
        self.fail = set(fail)
        self.calls = []

    def synth(self, text, emotion="calm"):
        self.calls.append(emotion)
        if emotion in self.fail:
            raise tts.TTSError("server said no")
        return tone()


def test_build_library_skips_an_emotion_that_fails_and_keeps_going(tmp_path):
    lines = []
    engine = LibEngine(fail={"happy"})
    out, missing = tts.build_library(engine, tmp_path, emit=lines.append)
    assert missing == ["happy"]
    assert engine.calls == list(tts.LIBRARY_TEXT)  # the emotions after the failed one were still made
    assert not (tmp_path / "happy.wav").exists() and (tmp_path / "urgent.wav").exists()
    assert any("server said no" in line for line in lines)


def test_build_library_survives_a_non_object_meta_file(tmp_path):
    (tmp_path / "meta.json").write_text('"gemini:Aoede"', encoding="utf-8")
    out, missing = tts.build_library(LibEngine(), tmp_path)  # was AttributeError: 'str' object has no attribute 'get'
    assert missing == []
    assert json.loads((tmp_path / "meta.json").read_text(encoding="utf-8"))["source"] == "fake"


# ---------------------------------------------------------------------------------------------- Gemini
@pytest.mark.parametrize("content, bad", [
    ("[\"notes\"]", {}),
    ("\"notes\"", {}),
    (json.dumps({"m1": "notes", "m2": ["tag", 3]}), {"m2": ["tag", "3"]}),
])
def test_gemini_ignores_a_formats_file_of_the_wrong_shape(tmp_path, content, bad):
    (tmp_path / "formats.json").write_text(content, encoding="utf-8")
    engine = gemini(tmp_path, gemini_ok())
    assert engine.bad == bad
    assert isinstance(engine.synth("Merhaba."), Audio)  # was AttributeError on every sentence


def test_gemini_mark_bad_keeps_the_format_in_memory_when_the_file_cannot_be_written(tmp_path):
    (tmp_path / "file").write_text("x", encoding="utf-8")
    engine = gemini(tmp_path, gemini_ok(), formats_file=tmp_path / "file" / "formats.json")
    engine._mark_bad("m1", "notes")
    engine._mark_bad("m1", "notes")
    assert engine.bad == {"m1": ["notes"]}
    assert engine.formats_for("m1") == ["tag", "plain"]


def test_gemini_connection_error_is_a_tts_error(tmp_path):
    engine = gemini(tmp_path, httpx.ConnectError("refused"))
    with pytest.raises(tts.TTSError, match="gemini connection error"):
        engine._request("m1", "hi")


def test_gemini_other_status_is_an_error_with_the_body(tmp_path):
    engine = gemini(tmp_path, Resp(500, text="internal"))
    assert engine._request("m1", "hi") == ("error", "m1: 500 internal")


@pytest.mark.parametrize("resp", [
    Resp(200, ValueError("not json")),
    Resp(200, {"candidates": []}),
    gemini_part({"mimeType": "audio/L16;rate=24000"}),  # no data
    gemini_part({"mimeType": "audio/L16;rate=24000", "data": "abc"}),  # broken base64
    gemini_part({"mimeType": "audio/L16;rate=24000", "data": 5}),
    gemini_part("not an object"),
])
def test_gemini_reply_without_usable_audio_is_an_error_not_a_crash(tmp_path, resp):
    engine = gemini(tmp_path, resp)
    assert engine._request("m1", "hi") == ("error", "m1: returned no audio")


def test_gemini_broken_audio_part_falls_to_a_tts_error_in_synth(tmp_path):
    engine = gemini(tmp_path, gemini_part({"data": "abc"}))
    with pytest.raises(tts.TTSError, match="returned no audio"):  # was binascii.Error past every handler
        engine.synth("Merhaba.")
    assert engine.reason["m1"] == "error"


def test_gemini_keeps_the_default_rate_for_a_malformed_mime(tmp_path):
    engine = gemini(tmp_path, gemini_ok(mime="audio/L16;rate=fast"))
    kind, audio = engine._request("m1", "hi")
    assert kind == "ok" and audio.rate == 24000


def test_gemini_stops_trying_models_after_the_total_time_limit(tmp_path):
    engine = gemini(tmp_path, gemini_ok(), models=["m1", "m2"])
    engine.TOTAL_SECONDS = -1.0
    with pytest.raises(tts.TTSError, match="no usable model"):
        engine.synth("Merhaba.")
    assert engine.client.posts == []


def test_gemini_server_error_holds_that_model_and_tries_the_next(tmp_path):
    engine = gemini(tmp_path, Resp(503, text="overloaded"), gemini_ok(), models=["m1", "m2"])
    audio = engine.synth("Merhaba.")
    assert isinstance(audio, Audio) and engine.last_model == "m2"
    assert engine.reason["m1"] == "error" and engine.down["m1"] > 0


def test_gemini_all_models_failing_with_server_errors_is_a_tts_error(tmp_path):
    engine = gemini(tmp_path, Resp(500, text="boom"))
    with pytest.raises(tts.TTSError, match="m1: 500 boom") as e:
        engine.synth("Merhaba.")
    assert not isinstance(e.value, tts.QuotaError)


def test_gemini_uses_the_last_audio_when_no_format_passes_verification(tmp_path):
    (tmp_path / "formats.json").write_text(json.dumps({"m1": ["plain"]}), encoding="utf-8")
    engine = gemini(tmp_path, gemini_ok(), verify=lambda audio, text: False)
    audio = engine.synth("Merhaba, bugün hava güzel.")
    assert isinstance(audio, Audio)
    assert (engine.last_model, engine.last_format) == ("m1", "?")
    assert engine.bad["m1"] == ["plain", "notes", "tag"]
    assert json.loads((tmp_path / "formats.json").read_text(encoding="utf-8"))["m1"] == ["plain", "notes", "tag"]


def test_make_verifier_flags_a_leak_and_accepts_when_stt_fails():
    class STT:
        def __init__(self, heard):
            self.heard = heard

        def transcribe(self, audio):
            if isinstance(self.heard, Exception):
                raise self.heard
            return self.heard

    assert tts.make_verifier(STT("merhaba dünya"))(tone(), "Merhaba dünya") is True
    assert tts.make_verifier(STT("style calm speak transcript merhaba"))(tone(), "Merhaba") is False
    assert tts.make_verifier(STT(RuntimeError("no model")))(tone(), "Merhaba") is True


# ---------------------------------------------------------------------------------------------- XTTS
def fake_torch(monkeypatch, cuda=True):
    emptied = []
    mod = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: cuda,
                                                           empty_cache=lambda: emptied.append(1)))
    monkeypatch.setitem(sys.modules, "torch", mod)
    return emptied


def test_device_follows_gpu_permission_and_torch(monkeypatch):
    assert tts._device(False) == "cpu"
    fake_torch(monkeypatch, cuda=True)
    assert tts._device(True) == "cuda"
    fake_torch(monkeypatch, cuda=False)
    assert tts._device(True) == "cpu"
    monkeypatch.setitem(sys.modules, "torch", None)
    assert tts._device(True) == "cpu"


@pytest.fixture
def coqui(monkeypatch):
    made = []

    class CoquiTTS:
        def __init__(self, name):
            self.name, self.device, self.calls = name, "", []
            made.append(self)

        def to(self, device):
            self.device = device
            return self

        def tts(self, text, speaker_wav, language):
            self.calls.append((text, speaker_wav, language))
            return [0.0, 0.5, -0.5] * 2400

    api = types.ModuleType("TTS.api")
    api.TTS = CoquiTTS
    pkg = types.ModuleType("TTS")
    pkg.api = api
    monkeypatch.setitem(sys.modules, "TTS", pkg)
    monkeypatch.setitem(sys.modules, "TTS.api", api)
    monkeypatch.delenv("COQUI_TOS_AGREED", raising=False)
    return made


def _library(tmp_path):
    tone().save(tmp_path / "calm.wav")
    return tts.EmotionLibrary(tmp_path)


def test_xtts_loads_once_per_device_and_clones_from_the_library(tmp_path, monkeypatch, coqui):
    fake_torch(monkeypatch, cuda=True)
    gpu = [True]
    engine = tts.XTTS(_library(tmp_path), allow_gpu=lambda: gpu[0], language="en")
    audio = engine.synth("Hello there.", "happy")
    assert isinstance(audio, Audio) and audio.rate == 24000
    assert os.environ["COQUI_TOS_AGREED"] == "1"
    assert len(coqui) == 1 and coqui[0].device == "cuda"
    assert coqui[0].calls == [("Hello there.", str(tmp_path / "calm.wav"), "en")]
    engine.synth("Again.")
    assert len(coqui) == 1  # same device: the model stays loaded
    gpu[0] = False
    engine.synth("On the CPU now.")
    assert len(coqui) == 2 and coqui[1].device == "cpu"


def test_xtts_without_a_library_or_the_package(tmp_path, monkeypatch):
    with pytest.raises(tts.TTSError, match="no emotion library"):
        tts.XTTS(tts.EmotionLibrary(tmp_path)).synth("Merhaba.")
    monkeypatch.setitem(sys.modules, "TTS.api", None)
    with pytest.raises(tts.TTSError, match="pip install coqui-tts"):
        tts.XTTS(_library(tmp_path), allow_gpu=lambda: False).synth("Merhaba.")


def test_xtts_release_gpu_unloads_only_a_cuda_model(tmp_path, monkeypatch, coqui):
    emptied = fake_torch(monkeypatch, cuda=True)
    engine = tts.XTTS(_library(tmp_path))
    engine.release_gpu()  # nothing loaded: nothing to do
    assert emptied == []
    engine.synth("Merhaba.")
    assert engine._device == "cuda"
    with engine._lock:  # a sentence is being spoken: don't pull the model from under it
        engine.release_gpu()
    assert engine._model is not None
    engine.release_gpu()
    assert engine._model is None and engine._device == "" and emptied == [1]
    assert not engine._lock.locked()


def test_xtts_release_gpu_without_torch(tmp_path, monkeypatch, coqui):
    fake_torch(monkeypatch, cuda=True)
    engine = tts.XTTS(_library(tmp_path))
    engine.synth("Merhaba.")
    monkeypatch.setitem(sys.modules, "torch", None)
    engine.release_gpu()
    assert engine._model is None and not engine._lock.locked()


# ---------------------------------------------------------------------------------------------- Chatterbox
def chatterbox(tmp_path, client, **kw):
    engine = tts.Chatterbox("", library=tts.EmotionLibrary(tmp_path), client=client, **kw)
    engine.ensure_server = lambda: None
    return engine


@pytest.mark.parametrize("health", [
    Resp(200, ["cuda"]),  # was AttributeError: 'list' object has no attribute 'get'
    Resp(200, {"device": "cpu"}),
    Resp(503, ValueError("not json")),
    Resp(200, ValueError("not json")),
    httpx.ConnectError("refused"),
])
def test_chatterbox_release_gpu_leaves_a_server_that_is_not_on_the_gpu(tmp_path, health):
    client = Client(Resp(200), get=[health])
    chatterbox(tmp_path, client).release_gpu()
    assert client.posts == []


def test_chatterbox_release_gpu_asks_a_cuda_server_to_release(tmp_path):
    client = Client(Resp(200), get=[Resp(200, {"device": "cuda"})])
    chatterbox(tmp_path, client).release_gpu()
    assert client.posts == [("http://127.0.0.1:8771/release", {"timeout": 10})]


def test_chatterbox_release_gpu_ignores_a_failed_release(tmp_path):
    client = Client(httpx.ReadTimeout("slow"), get=[Resp(200, {"device": "cuda"})])
    chatterbox(tmp_path, client).release_gpu()
    assert len(client.posts) == 1


def test_chatterbox_connection_error_is_a_tts_error(tmp_path):
    with pytest.raises(tts.TTSError, match="local voice server error"):
        chatterbox(tmp_path, Client(httpx.ConnectError("refused"))).synth("Merhaba.")


def test_chatterbox_error_with_a_non_object_body_shows_the_text(tmp_path):
    with pytest.raises(tts.TTSError, match=r'chatterbox: \["out of memory"\]'):
        chatterbox(tmp_path, Client(Resp(500, ["out of memory"]))).synth("Merhaba.")


def test_chatterbox_error_that_is_not_json_shows_the_text(tmp_path):
    with pytest.raises(tts.TTSError, match="chatterbox: Bad Gateway"):
        chatterbox(tmp_path, Client(Resp(502, ValueError("html"), text="Bad Gateway"))).synth("Merhaba.")


@pytest.mark.parametrize("body", [b"not a wav", b"", tone().to_wav()[:30]])
def test_chatterbox_body_that_is_not_a_wav_is_a_tts_error(tmp_path, body):
    engine = chatterbox(tmp_path, Client(Resp(200, content=body)))
    with pytest.raises(tts.TTSError, match="no valid WAV"):  # was wave.Error/EOFError: the router held the engine
        engine.synth("Merhaba.")
    assert engine._warm is False


def test_chatterbox_keeps_the_audio_when_trimming_fails(tmp_path):
    def trim(audio, text):
        raise RuntimeError("whisper died")

    engine = chatterbox(tmp_path, Client(Resp(200, content=tone().to_wav(), headers={"X-Alice-Quality": "ok"})),
                        trim=trim)
    audio = engine.synth("Merhaba.")
    assert isinstance(audio, Audio) and engine._warm and engine.last_quality == "ok"


# ---------------------------------------------------------------------------------------------- ElevenLabs
def eleven(*script, get=None, model="auto"):
    return tts.ElevenLabsTTS("sk-test-0000", "voice1", model, client=Client(*(script or [Resp(200)]), get=get))


@pytest.mark.parametrize("models, pick", [
    ([{"model_id": "eleven_multilingual_v2"}, {"model_id": "eleven_turbo_v2_5"}], "eleven_turbo_v2_5"),
    ([{"model_id": "eleven_v4_turbo_preview"}, {"model_id": "other"}], "eleven_v4_turbo_preview"),
    ([{"model_id": "eleven_v4_turbo", "can_do_text_to_speech": False}], "eleven_turbo_v2_5"),
    ({"detail": {"status": "invalid_api_key"}}, "eleven_turbo_v2_5"),  # was AttributeError: 'str' ... 'get'
    (["eleven_v4_turbo", None, {"model_id": "eleven_flash_v2_5"}], "eleven_flash_v2_5"),
])
def test_eleven_auto_model_picks_from_the_account_list(models, pick):
    engine = eleven(get=[Resp(200, models)])
    assert engine.model_id() == pick
    assert engine.model == pick and len(engine.client.gets) == 1
    assert engine.model_id() == pick and len(engine.client.gets) == 1  # remembered


def test_eleven_auto_model_falls_back_when_the_list_cannot_be_read():
    assert eleven(get=[httpx.ConnectError("offline")]).model_id() == "eleven_turbo_v2_5"
    assert eleven(get=[Resp(401, {"detail": "no"})]).model_id() == "eleven_turbo_v2_5"
    assert eleven(get=[Resp(200, ValueError("html"))]).model_id() == "eleven_turbo_v2_5"


def test_eleven_retries_without_the_language_code_once():
    engine = eleven(Resp(422, text="language_code is not supported by this model"), Resp(200, content=b"\x01\x00" * 10),
                    model="eleven_v2")
    audio = engine.synth("Merhaba.")
    assert audio.pcm == b"\x01\x00" * 10 and engine._lang_ok is False
    first, second = (kw["json"] for _url, kw in engine.client.posts)
    assert first["language_code"] == "tr" and "language_code" not in second
    engine.synth("Tekrar.")
    assert "language_code" not in engine.client.posts[-1][1]["json"]


def test_eleven_network_error_and_other_status_are_tts_errors():
    with pytest.raises(tts.TTSError, match="could not reach elevenlabs: ConnectError"):
        eleven(httpx.ConnectError("offline"), model="m").synth("Merhaba.")
    with pytest.raises(tts.TTSError, match="elevenlabs HTTP 500: busy") as e:
        eleven(Resp(500, text="busy"), model="m").synth("Merhaba.")
    assert not isinstance(e.value, tts.QuotaError)


# ---------------------------------------------------------------------------------------------- decode_mp3
def test_decode_mp3_resamples_every_frame_and_flushes(monkeypatch):
    frames_out = []

    class Frame:
        def __init__(self, data, samples):
            self.planes = [data]
            self.samples = samples

    class Resampler:
        def __init__(self, format, layout, rate):
            frames_out.append((format, layout, rate))

        def resample(self, frame):
            if frame is None:
                return [Frame(b"\x03\x00\xff\xff", 1)]  # the tail: only the first sample is real
            return [Frame(frame * 2, len(frame))]

    class Box:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def decode(self, audio):
            assert audio == 0
            yield b"\x01\x00"
            yield b"\x02\x00"

    seen = []
    av = types.SimpleNamespace(open=lambda f: seen.append(f.read()) or Box(), AudioResampler=Resampler)
    monkeypatch.setitem(sys.modules, "av", av)
    assert tts.decode_mp3(b"ID3...", 24000) == b"\x01\x00\x01\x00" + b"\x02\x00\x02\x00" + b"\x03\x00"
    assert seen == [b"ID3..."] and frames_out == [("s16", "mono", 24000)]


def test_decode_mp3_without_av(monkeypatch):
    monkeypatch.setitem(sys.modules, "av", None)
    with pytest.raises(tts.TTSError, match="pip install av"):
        tts.decode_mp3(b"x", 24000)


# ---------------------------------------------------------------------------------------------- SpeechCache
def test_cache_drops_a_corrupt_file_so_it_is_made_again(tmp_path):
    cache = tts.SpeechCache(tmp_path)
    f = cache._file("e", "calm", "Merhaba")
    f.write_bytes(b"half a wav")
    assert cache.get("e", "calm", "Merhaba") is None
    assert not f.exists()


def test_cache_get_survives_a_file_it_cannot_delete(tmp_path):
    cache = tts.SpeechCache(tmp_path)
    f = cache._file("e", "calm", "Merhaba")
    f.mkdir()  # can't be read as audio and can't be unlinked
    assert cache.get("e", "calm", "Merhaba") is None
    assert f.is_dir()


def test_cache_prunes_the_oldest_files_every_hundred_writes(tmp_path):
    cache = tts.SpeechCache(tmp_path, max_files=2)
    old = []
    for i in range(3):
        p = tmp_path / f"old{i}.wav"
        p.write_bytes(b"x")
        os.utime(p, (1000 + i, 1000 + i))
        old.append(p)
    cache._writes = 98
    cache.put("e", "calm", "bir", tone())  # write 99: no cleanup yet
    assert all(p.exists() for p in old)
    cache.put("e", "calm", "iki", tone())  # write 100: keep the newest two
    left = sorted(p.name for p in tmp_path.glob("*.wav"))
    assert len(left) == 2 and cache._file("e", "calm", "iki").name in left
    assert not any(p.exists() for p in old)


def test_cache_put_ignores_a_folder_it_cannot_create(tmp_path):
    (tmp_path / "file").write_text("x", encoding="utf-8")
    cache = tts.SpeechCache(tmp_path / "file" / "cache")
    cache.put("e", "calm", "Merhaba", tone())
    assert cache._writes == 0


# ---------------------------------------------------------------------------------------------- TTSRouter
class Engine:
    def __init__(self, name, fail=None):
        self.name = name
        self.fail = fail
        self.released = 0

    def synth(self, text, emotion="calm"):
        if self.fail:
            raise self.fail
        return tone()

    def release_gpu(self):
        self.released += 1


def router(*a, **kw):
    kw.setdefault("policy", lambda: {})
    return tts.TTSRouter(*a, **kw)


def test_router_name_without_engines_and_before_the_first_sentence():
    assert router(None, None).name == "none"
    r = router(Engine("cloud"), Engine("local"))
    assert r.name == "cloud"
    r.last = "local"
    assert r.name == "local"


def test_router_without_engines_raises_no_voice_engine():
    with pytest.raises(tts.TTSError, match="^no voice engine$"):
        router(None, None).synth("Merhaba.")


def test_router_wraps_an_unexpected_engine_error_and_holds_that_engine():
    r = router(Engine("cloud", fail=MemoryError("CUDA out of memory")), Engine("local"))
    assert isinstance(r.synth("Merhaba."), Audio) and r.last == "local"
    assert r.down["cloud"] > 0
    r2 = router(Engine("cloud", fail=KeyError("data")), None)
    with pytest.raises(tts.TTSError, match="cloud: KeyError: 'data'"):
        r2.synth("Merhaba.")


def test_router_release_gpu_reaches_only_a_local_engine_that_can():
    local = Engine("local")
    router(None, local).release_gpu()
    assert local.released == 1
    router(None, types.SimpleNamespace(name="x")).release_gpu()  # no release_gpu: nothing happens
    router(None, None).release_gpu()


def test_router_picks_up_a_premium_engine_added_later():
    r = router(Engine("cloud"), None)
    made = []
    r.premium_factory = lambda: made.append(1) or Engine("eleven:v")
    r._premium_checked = -100.0
    assert [e.name for e in r.order()] == ["eleven:v", "cloud"]
    r.order()
    assert made == [1]  # once found, the factory is not asked again


def test_router_premium_factory_is_asked_at_most_every_twenty_seconds():
    r = router(Engine("cloud"), None)
    made = []
    r.premium_factory = lambda: made.append(1)
    r._premium_checked = -100.0
    r.order()
    r.order()
    assert made == [1]


def _join_warm():
    for t in threading.enumerate():
        if t.name == "alice-tts-warm":
            t.join(5)


def test_router_warm_up_loads_the_local_model_in_the_background():
    loaded = []

    class Local:
        name = "xtts"
        _lock = threading.Lock()

        def _load(self):
            loaded.append(self._lock.locked())

    router(None, Local()).warm_up()
    _join_warm()
    assert loaded == [True]


def test_router_warm_up_skips_in_flight_and_without_a_loader_and_swallows_errors():
    calls = []

    class Local:
        name = "xtts"
        _lock = threading.Lock()

        def _load(self):
            calls.append(1)
            raise RuntimeError("CUDA out of memory")

    router(None, Local(), policy=lambda: {"local_gpu": False}).warm_up()
    router(None, Engine("chatterbox")).warm_up()
    router(None, Local()).warm_up()
    _join_warm()
    assert calls == [1]


def test_router_cached_looks_in_every_engine_cache(tmp_path):
    assert router(Engine("cloud"), None).cached("Merhaba.") is False  # no cache
    cache = tts.SpeechCache(tmp_path)
    r = router(Engine("cloud"), Engine("local"), cache=cache)
    assert r.cached("Merhaba.") is False
    from alice.voice.spoken_numbers import normalize

    cache.put("local", "calm", normalize("Merhaba."), tone())
    assert r.cached("Merhaba.") is True
    assert r.cached("Merhaba.", "happy") is False


# ---------------------------------------------------------------------------------------------- factories
def _cfg(**voice):
    cfg = make_config({"brain": ["a:m"]})
    cfg.data["voice"].update(voice)
    return cfg


def test_make_cloud_needs_gemini_and_a_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert tts.make_cloud(_cfg(tts_cloud="eleven:x")) is None
    assert tts.make_cloud(_cfg()) is None  # no key
    monkeypatch.setenv("GEMINI_API_KEY", "k-test-0000")
    engine = tts.make_cloud(_cfg(), voice="gemini:")
    assert engine.voice == "Aoede" and engine.models == tts.DEFAULT_GEMINI_MODELS


def test_make_cloud_moves_the_old_single_model_setting_to_the_front(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k-test-0000")
    engine = tts.make_cloud(_cfg(tts_cloud="gemini:Kore", gemini_tts_models=["a", "b", "c"], gemini_tts_model="b"))
    assert engine.voice == "Kore" and engine.models == ["b", "a", "c"]


def test_make_eleven_needs_a_voice_and_a_key(monkeypatch):
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    assert tts.make_eleven(_cfg(tts_eleven="v1")) is None
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk-test-0000")
    assert tts.make_eleven(_cfg(tts_eleven="")) is None
    engine = tts.make_eleven(_cfg(tts_eleven="v1", tts_eleven_model="", language="en"))
    assert (engine.voice, engine.model, engine.language, engine.name) == ("v1", "auto", "en", "eleven:v1")


def test_make_tts_builds_the_router_with_backup_cache_and_late_premium(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    cfg = _cfg(tts_edge="tr-TR-EmelNeural", tts_eleven="v1", prefer="local")
    r = tts.make_tts(cfg)
    assert r.cloud is None and r.local is None and r.premium is None and r.prefer == "local"
    assert isinstance(r.backup, tts.EdgeTTS) and r.backup.voice == "tr-TR-EmelNeural"
    assert isinstance(r.cache, tts.SpeechCache)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk-test-0000")
    assert r.premium_factory().name == "eleven:v1"  # the key entered later is picked up
