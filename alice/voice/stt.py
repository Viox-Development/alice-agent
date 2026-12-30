"""Speech-to-text transcription (Whisper).

Cloud: whisper-large-v3-turbo on Groq (fast, free tier, does not touch the GPU).
Local: faster-whisper (a fast, lightweight version of the same model). It kicks in when there is no internet
or quota; in flight it does not use the GPU and runs on the CPU with a small model.
"""

from __future__ import annotations

import io
import os
import re
import sys
import threading
import time
import types
from typing import Any, Callable, Protocol

import httpx

from alice import give_back, hosts
from alice.i18n import spoken
from alice.config import Config
from alice.voice.audio import Audio


class _Later(types.ModuleType):
    """A module that is imported when something in it is first asked for."""

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        import importlib

        if sys.modules.get(self.__name__) is self:
            del sys.modules[self.__name__]
        return getattr(importlib.import_module(self.__name__), name)


def whisper_model() -> Any:
    """faster-whisper's WhisperModel, without PyAV: it imports FFmpeg's libraries (70 MB in memory) to open sound files, and
    the microphone's sound needs no opening. A recording from the app still gets them, the first time one comes (#1175)."""
    if "faster_whisper" not in sys.modules and "av" not in sys.modules:
        later = sys.modules["av"] = _Later("av")
        try:
            import faster_whisper  # noqa: F401
        finally:
            if sys.modules.get("av") is later:
                del sys.modules["av"]
    from faster_whisper import WhisperModel

    return WhisperModel


def _samples(audio: Audio) -> Any:
    """What the microphone gave, as faster-whisper takes it: 16,000 numbers a second."""
    audio = audio.resample(16000)
    try:
        import numpy as np
    except ImportError:
        return io.BytesIO(audio.to_wav())
    return np.frombuffer(audio.pcm, dtype="<i2").astype(np.float32) / 32768.0


class STTError(Exception):
    def __init__(self, message: str = "", retry_after: float | None = None):
        super().__init__(message)
        # Seconds the service asked to wait (a 429): the router keeps the engine off that long, not just the default
        # five minutes, so a daily limit isn't asked again every few minutes (#1550).
        self.retry_after = retry_after


class NoKey(STTError):
    """Nothing here can write speech down until a key is added (place "web", where no model runs on the machine)."""


class STT(Protocol):
    name: str

    def transcribe(self, audio: Audio) -> str: ...


_DLLS_DONE = False


def add_cuda_dlls() -> None:
    """Windows: faster-whisper (ctranslate2) cannot find cublas64_12.dll/cudnn; add the ones inside the PyTorch
    and nvidia-* pip packages to the search path. On other systems it does nothing."""
    global _DLLS_DONE
    if _DLLS_DONE or os.name != "nt":
        return
    _DLLS_DONE = True
    import importlib.util
    from pathlib import Path

    dirs: list[Path] = []
    spec = importlib.util.find_spec("torch")
    if spec and spec.origin:
        dirs.append(Path(spec.origin).parent / "lib")
    spec = importlib.util.find_spec("nvidia")
    for root in (spec.submodule_search_locations or []) if spec else []:
        dirs += list(Path(root).glob("*/bin"))
    for d in dirs:
        if d.is_dir():
            try:
                os.add_dll_directory(str(d))  # type: ignore[attr-defined]
            except OSError:
                pass  # missing or unusable folder: CUDA DLLs are looked up elsewhere
            os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")


# Whisper weights on the graphics card are int8, computation is float16: memory halves (small ~0.5 -> ~0.25 GB),
# accuracy and speed are almost the same as with float16. [voice] gpu_compute = "float16" is the old behavior.
GPU_COMPUTE = "int8_float16"


def _free_cuda() -> None:
    """The memory of a deleted model (also on the graphics card) is released when its Python object is collected;
    collect it right away and give the freed RAM back to the OS (#1175)."""
    from alice import resources

    resources.release_memory()


def _cuda_ok(model) -> bool:
    """Don't assume CUDA works just because the model loaded: a DLL error only shows up on the first
    transcription. Test with half a second of silence (the first CUDA call takes ~2.5 s, which also warms it up)."""
    try:
        segs, _ = model.transcribe(io.BytesIO(Audio.silence(0.5, 16000).to_wav()), beam_size=1)
        list(segs)
        return True
    except Exception:  # noqa: BLE001
        return False


_TRY_AGAIN = re.compile(r"try again in\s+(?:(\d+)h)?\s*(?:(\d+)m(?!s))?\s*(?:([\d.]+)(m?s))?", re.I)
DAILY_HINTS = ("per day", "rpd", "daily")
RETRY_MAX = 86400.0


def limit_wait(r: httpx.Response) -> float | None:
    """How long a 429 asks to wait, by the rule the chat models' router uses: the Retry-After header, else the time in
    the body ("Please try again in 14m2.5s", Groq), else until the daily quota resets for a daily limit."""
    from alice.providers.openai_compat import parse_retry_after

    wait = parse_retry_after(r.headers.get("retry-after"))
    if wait is None and (m := _TRY_AGAIN.search(r.text or "")) and any(m.groups()):
        h, mi, sec, unit = m.groups()
        wait = int(h or 0) * 3600 + int(mi or 0) * 60 + float(sec or 0) / (1000 if (unit or "").lower() == "ms" else 1)
    if wait is None and any(h in (r.text or "").lower() for h in DAILY_HINTS):
        from alice.providers.router import seconds_until_reset

        wait = seconds_until_reset("groq")
    return None if wait is None else min(max(wait, 0.0), RETRY_MAX)


def _answer(r: httpx.Response, who: str) -> dict:
    """The JSON object of a cloud engine's answer. A body that is not JSON, or JSON that is not an object (an HTML
    error page from a proxy, a bare list), used to escape as ValueError/AttributeError instead of STTError."""
    if r.status_code != 200:
        wait = limit_wait(r) if r.status_code == 429 else None
        raise STTError(f"{who} {r.status_code}: {r.text[:200]}", retry_after=wait)
    try:
        data = r.json()
    except ValueError as e:
        raise STTError(f"{who}: the answer is not JSON: {r.text[:200]}") from e
    if not isinstance(data, dict):
        raise STTError(f"{who}: unexpected answer: {r.text[:200]}")
    return data


def _seconds(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


class ElevenScribe:
    """ElevenLabs Scribe (ELEVENLABS_API_KEY). Clearly better than Groq Whisper in Turkish: Whisper wrote
    "Alice naber" (Turkish for "what's up") as "Aysenabek" and "Alessandraş". With keyterms, "Alice" and flight
    terms are spelled correctly. If credits run out it raises STTError: the router switches to Groq."""

    URL = "https://api.elevenlabs.io/v1/speech-to-text"
    KEYTERMS = ["Alice", "DCS", "War Thunder", "bingo", "joker", "waypoint", "kneeboard", "chaff", "flare"]
    MAX_KEYTERMS = 50

    def __init__(self, api_key: str, model: str = "scribe_v2", language: str = "tr",
                 client: httpx.Client | None = None, hints: Callable[[], list[str]] = lambda: []):
        self.api_key = api_key
        self.model = model
        self.language = language
        self.hints = hints
        self.name = f"eleven:{model}"
        self.client = client or httpx.Client(timeout=httpx.Timeout(20, connect=8))

    def keyterms(self) -> list[str]:
        """The fixed flight terms, the user's own words ([voice] stt_hints) and the everyday names (#1548), once each. The
        user's come before the names: with many of them it was theirs that fell off the end."""
        return _unique([*self.KEYTERMS, *self.hints(), *NAMES])[: self.MAX_KEYTERMS]

    # Paid by the character of audio: in the chain it only stands in while Groq is off (#1550), and the voice
    # assistant sends it only what the local wake gate let through (STTRouter.transcribe).
    metered = True

    def transcribe(self, audio: Audio) -> str:
        return self._send(audio.resample(16000).to_wav(), "speech.wav", "audio/wav")

    def transcribe_file(self, data: bytes, filename: str) -> str:
        """A recording from the browser (webm/ogg): Scribe decodes it itself."""
        return self._send(data, filename, "application/octet-stream")

    def _send(self, data: bytes, filename: str, mime: str) -> str:
        form = {"model_id": self.model, "language_code": self.language, "tag_audio_events": "false",
                "keyterms": self.keyterms()}
        try:
            r = self.client.post(self.URL, headers={"xi-api-key": self.api_key}, data=form,
                                 files={"file": (filename, data, mime)})
        except httpx.HTTPError as e:
            raise STTError(f"elevenlabs connection error: {e}") from e
        return fix_names(str(_answer(r, "elevenlabs").get("text") or "").strip())


class GroqWhisper:
    URL = "https://api.groq.com/openai/v1/audio/transcriptions"

    def __init__(self, api_key: str, model: str = "whisper-large-v3-turbo", language: str = "tr",
                 client: httpx.Client | None = None, prompt: str = "", hints: Callable[[], list[str]] = lambda: []):
        self.api_key = api_key
        self.model = model
        self.language = language
        self.prompt = prompt
        self.hints = hints  # the user's names ([voice] stt_hints), read on every call so a change applies at once
        self.name = f"groq:{model}"
        self.client = client or httpx.Client(timeout=30)

    def transcribe(self, audio: Audio) -> str:
        data = {"model": self.model, "language": self.language, "response_format": "json", "temperature": "0"}
        if self.prompt:
            data["prompt"] = self.prompt
        try:
            r = self.client.post(self.URL, headers={"Authorization": f"Bearer {self.api_key}"}, data=data,
                                 files={"file": ("speech.wav", audio.resample(16000).to_wav(), "audio/wav")})
        except httpx.HTTPError as e:
            raise STTError(f"groq connection error: {e}") from e
        return str(_answer(r, "groq").get("text") or "").strip()

    def words(self, audio: Audio) -> list[tuple[str, float, float]]:
        """Transcribe with word timings: [(word, start in seconds, end in seconds)]."""
        data = {"model": self.model, "language": self.language, "response_format": "verbose_json",
                "temperature": "0", "timestamp_granularities[]": ["word"]}
        try:
            r = self.client.post(self.URL, headers={"Authorization": f"Bearer {self.api_key}"}, data=data,
                                 files={"file": ("speech.wav", audio.resample(16000).to_wav(), "audio/wav")})
        except httpx.HTTPError as e:
            raise STTError(f"groq connection error: {e}") from e
        words = _answer(r, "groq").get("words")
        # A word that is not an object, or a missing/null time, used to raise AttributeError/TypeError.
        return [(str(w.get("word") or ""), _seconds(w.get("start")), _seconds(w.get("end")))
                for w in (words if isinstance(words, list) else []) if isinstance(w, dict)]

    def transcribe_file(self, data: bytes, filename: str) -> str:
        """Recordings from the browser, such as webm/ogg (Groq decodes them itself). Typed at the mic, not woken by
        "Hey Alice", so the hint also carries the user's own names (#1548)."""
        prompt = file_prompt(self.prompt, self.hints())
        try:
            r = self.client.post(self.URL, headers={"Authorization": f"Bearer {self.api_key}"},
                                 data={"model": self.model, "language": self.language, "response_format": "json",
                                       "temperature": "0", **({"prompt": prompt} if prompt else {})},
                                 files={"file": (filename, data, "application/octet-stream")})
        except httpx.HTTPError as e:
            raise STTError(f"groq connection error: {e}") from e
        return str(_answer(r, "groq").get("text") or "").strip()


class GeminiEars:
    """A recording of the app's microphone written down by a Gemini model (GEMINI_API_KEY): the engine for somebody who
    has no other key. Only for ALICE on the web; on a computer the local model does it without a key."""

    URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    MOST = 14_000_000  # bytes: a request with the recording in it may have 20 MB
    MIMES = {"webm": "audio/webm", "ogg": "audio/ogg", "mp4": "audio/m4a", "wav": "audio/wav"}

    def __init__(self, api_key: str, model: str = "gemini-flash-lite-latest", language: str = "tr",
                 client: httpx.Client | None = None, hints: Callable[[], list[str]] = lambda: []):
        self.api_key, self.model, self.language, self.hints = api_key, model, language, hints
        self.name = f"gemini:{model}"
        self.client = client or httpx.Client(timeout=60)

    def transcribe(self, audio: Audio) -> str:
        return self.transcribe_file(audio.resample(16000).to_wav(), "speech.wav")

    def transcribe_file(self, data: bytes, filename: str) -> str:
        import base64

        if len(data) > self.MOST:
            raise STTError("gemini: the recording is too long")
        ask = (f"Write down what is said in this recording, word for word, in the language it is said in (usually {self.language}). "
               "Answer with those words alone, without quotes or comments; if nobody speaks, answer with an empty line.")
        names = _unique([*NAMES, *self.hints()])
        ask += f" Names that may come up: {', '.join(names)}."
        mime = self.MIMES.get(filename.rpartition(".")[2], "audio/webm")
        try:
            r = self.client.post(self.URL.format(model=self.model), headers={"x-goog-api-key": self.api_key}, json={
                "contents": [{"role": "user", "parts": [
                    {"text": ask}, {"inlineData": {"mimeType": mime, "data": base64.b64encode(data).decode()}}]}],
                "generationConfig": {"temperature": 0}})
        except httpx.HTTPError as e:
            raise STTError(f"gemini connection error: {type(e).__name__}") from e
        found = (_answer(r, "gemini").get("candidates") or [{}])[0]
        parts = ((found if isinstance(found, dict) else {}).get("content") or {}).get("parts") or []
        return " ".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought")).strip()


RECORDING = 300.0  # s: a recording that began this long ago and never came was given up


class LocalWhisper:
    """faster-whisper. large-v3-turbo if the GPU is allowed, otherwise a small model on the CPU."""

    def __init__(self, gpu_model: str = "large-v3-turbo", cpu_model: str = "small", language: str = "tr",
                 allow_gpu: Callable[[], bool] = lambda: True, prompt: str = "", compute: str = GPU_COMPUTE,
                 idle_unload: float = 600, hints: Callable[[], list[str]] = lambda: []):
        self.gpu_model = gpu_model
        self.cpu_model = cpu_model
        self.compute = compute
        self.idle_unload = idle_unload  # fallback engine: unload from memory if unused for this many seconds
        self.last_used = 0.0
        self.language = language
        self.allow_gpu = allow_gpu
        self.prompt = prompt
        self.hints = hints
        self.name = "local-whisper"
        self._models: dict[str, Any] = {}
        self._lock = threading.Lock()
        self._awaited = 0.0  # when it was last made ready for words that are being said; 0 once they have come
        give_back.track(self)

    def _model(self):
        try:
            WhisperModel = whisper_model()
        except ImportError as e:
            raise STTError("faster-whisper is not installed: pip install faster-whisper") from e
        gpu = False
        if self.allow_gpu():
            try:
                import ctranslate2

                gpu = ctranslate2.get_cuda_device_count() > 0
            except (ImportError, RuntimeError):
                gpu = False
        if gpu and "cuda" not in self._models and not self._models.get("cuda_failed"):
            add_cuda_dlls()
            try:
                m = WhisperModel(self.gpu_model, device="cuda", compute_type=self.compute)
                if _cuda_ok(m):
                    self._models["cuda"] = m
                else:
                    self._models["cuda_failed"] = True
            except Exception:  # noqa: BLE001 - no CUDA: fall back to the CPU
                self._models["cuda_failed"] = True
        if gpu and "cuda" in self._models:
            return self._models["cuda"]
        if "cpu" not in self._models:
            self._models["cpu"] = WhisperModel(self.cpu_model, device="cpu", compute_type="int8")
        return self._models["cpu"]

    def transcribe(self, audio: Audio) -> str:
        return self._run(_samples(audio), self.prompt)

    def transcribe_file(self, data: bytes, filename: str) -> str:
        """A recording from the app's mic: the hint also carries the user's own names (#1548)."""
        return self._run(io.BytesIO(data), file_prompt(self.prompt, self.hints()))

    def _run(self, sound: Any, prompt: str) -> str:
        # faster-whisper decodes a file (wav/webm/ogg, all of them) through PyAV.
        self._awaited = 0.0
        with self._lock:
            self.last_used = time.monotonic()
            segments, _ = self._model().transcribe(sound, language=self.language, vad_filter=True,
                                                   beam_size=1, initial_prompt=prompt or None)
            return " ".join(s.text.strip() for s in segments).strip()

    def warm_up(self) -> None:
        """Load the model in the background, so the first sentence after the cloud engine stops isn't a cold start
        (a cold large-v3-turbo load outlasted the app's 60 s wait, #1550). Nothing happens if it's loaded or loading."""
        self._awaited = time.monotonic()
        if self._models.get("cpu") is not None or self._models.get("cuda") is not None or self._warming:
            return
        self._warming = True

        def run() -> None:
            try:
                with self._lock:
                    self.last_used = time.monotonic()  # loaded for a reason: don't drop it as idle at once
                    self._model()
            except Exception:  # noqa: BLE001 - not installed, no memory: the sentence that needs it says why
                pass
            finally:
                self._warming = False

        threading.Thread(target=run, daemon=True, name="alice-stt-warm").start()

    _warming = False

    def trim(self, gpu_ok: bool) -> None:
        """In flight (GPU not allowed) release the model on the graphics card; also drop backup models that have
        been unused for a long time. While the cloud (Groq) works this engine is never used, but once it has been
        loaded, a ~1 GB model kept taking up space permanently."""
        if not self._lock.acquire(blocking=False):
            return  # it is transcribing right now
        try:
            idle = self.last_used and time.monotonic() - self.last_used > self.idle_unload
            drop = [k for k in ("cuda", "cpu") if k in self._models and (idle or (k == "cuda" and not gpu_ok))]
            for k in drop:
                del self._models[k]
            if drop:
                _free_cuda()
        finally:
            self._lock.release()

    gives = "speech"

    def give_back(self) -> str:
        if not any(k in self._models for k in ("cuda", "cpu")):
            return give_back.BUSY if self._warming else ""
        # a recording from the app takes as long as the user talks, and loading a large model again takes a minute
        if (self._awaited and time.monotonic() - self._awaited < RECORDING) or not self._lock.acquire(blocking=False):
            return give_back.BUSY
        try:
            for k in ("cuda", "cpu"):
                self._models.pop(k, None)
        finally:
            self._lock.release()
        _free_cuda()
        return give_back.FREED


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-zçğıöşü0-9 ]", " ", text.lower())).strip()


def speech_segments(segments, prompt: str = "Hey Alice.") -> list:
    """Drop Whisper segments that are not real speech. Because initial_prompt is "Hey Alice.", Whisper can echo
    the hint back word for word on game/engine noise or music: ALICE woke up with nobody speaking. Also dropped:
    looping repetitions (high compression ratio) and segments with a high "no speech" probability plus low
    confidence."""
    hint = _norm(prompt)
    out = []
    for s in segments:
        nsp = float(getattr(s, "no_speech_prob", 0.0) or 0.0)
        lp = float(getattr(s, "avg_logprob", 0.0) or 0.0)
        cr = float(getattr(s, "compression_ratio", 1.0) or 1.0)
        if cr > 2.4 or (nsp > 0.6 and lp < -0.7):
            continue
        t = _norm(getattr(s, "text", ""))
        echo = t in {"hey alice", "alice", "hey alis", "hey"} or (len(t) > 3 and t in hint)
        if echo and (nsp > 0.35 or lp < -0.9):
            continue
        out.append(s)
    return out


# Words often said in flight and misheard ("yakıtım" (my fuel) -> "yakıştın", "cannon" -> "Canon").
FLIGHT_HINT = "How much fuel do I have left? Bingo, cannon, waypoint, tanker, AoA, stall, landing gear, flaps."  # spoken()


SENTENCE = 10.0  # s: a sentence that began this long ago and never came was noise


class WakeGate:
    """Uses a small local Whisper to look only at the start of the sentence and check whether "Hey Alice" is there.

    This way not every conversation in the room is sent to Groq (quota and latency); if there is no wake word,
    the audio never goes to the cloud. If faster-whisper is not installed, available() returns False and the old
    behavior continues."""

    HEAD_SECONDS = 2.5

    def __init__(self, model: str = "base", language: str = "tr", gpu_model: str = "",
                 allow_gpu: Callable[[], bool] = lambda: False, compute: str = GPU_COMPUTE, idle_unload: float = 0):
        # Seconds without speech before the model is dropped from memory (0 = keep it). The assistant loads it again
        # as soon as speech starts, so only the first "Hey Alice" after a quiet spell waits for the load (#1175).
        self.idle_unload = idle_unload
        self.last_used = time.monotonic()
        self.model_name = model
        self.cpu_model = model
        self.compute = compute
        self.load_seconds = 0.0
        self.gpu_model = gpu_model  # model that hears better if there is a graphics card (e.g. small): ~0.1-0.2 s
        self.allow_gpu = allow_gpu
        self.device = ""
        self.last_seconds = 0.0
        self.last_wait = 0.0  # time spent waiting because the model was busy with another transcription
        self.last_conf = 0.0  # confidence of the last head transcription (average log probability)
        self.language = language
        self._model: Any = None
        self._failed = False
        self._lock = threading.Lock()
        self._awaited = 0.0  # when a sentence began that hasn't come yet; 0 once it has
        give_back.track(self)

    def available(self) -> bool:
        if self._failed:
            return False
        try:
            whisper_model()
        except ImportError:
            self._failed = True
            return False
        return True

    def _load(self):
        WhisperModel = whisper_model()

        t0 = time.monotonic()
        try:
            if self.gpu_model and self.allow_gpu():
                add_cuda_dlls()
                try:
                    m = WhisperModel(self.gpu_model, device="cuda", compute_type=self.compute)
                    if _cuda_ok(m):
                        self.device, self.model_name = "cuda", self.gpu_model
                        return m
                except Exception:  # noqa: BLE001 - no CUDA: small model on the CPU
                    pass
                self._cuda_failed = True  # don't try moving to the graphics card again
            # In flight the CPU is needed by DCS: Whisper should use 4 threads, not all the cores.
            m = WhisperModel(self.cpu_model, device="cpu", compute_type="int8", cpu_threads=4)
            # Set only once the model is there: a failed move (sync) keeps the old model, and the device used to
            # say "cpu" anyway, so the gate never tried to move again.
            self.device, self.model_name = "cpu", self.cpu_model
            return m
        finally:
            self.load_seconds = time.monotonic() - t0

    def warm_up(self, log: Callable[[str], None] | None = None) -> None:
        """Load the model in the background so the first "Hey Alice" does not wait for the model to load. Also called
        when speech starts, to bring back a model dropped for being idle: then nothing happens if it is loaded."""
        self.last_used = self._awaited = time.monotonic()
        if self._model is not None or self._warming or self._failed:
            return
        self._warming = True

        def run() -> None:
            try:
                if self.available():
                    with self._lock:
                        if self._model is None:
                            try:
                                self._model = self._load()
                                if log:
                                    log(f"wake model ready: {self.model_name} ({self.device}), "
                                        f"{self.load_seconds:.1f} s")
                            except Exception:  # noqa: BLE001
                                self._failed = True
            finally:
                self._warming = False

        threading.Thread(target=run, daemon=True, name="alice-wake-warm").start()

    _warming = False

    def unload_if_idle(self, now: float | None = None) -> bool:
        """Drop the model when no speech has reached it for idle_unload seconds; True if it was dropped. Skipped while
        it is transcribing (the lock is held) or being moved between the processor and the graphics card."""
        if self.idle_unload <= 0 or self._model is None or getattr(self, "_moving", False):
            return False
        now = time.monotonic() if now is None else now
        if now < self.last_used + self.idle_unload or not self._lock.acquire(blocking=False):
            return False
        try:
            if self._model is None:
                return False
            self._model = None
        finally:
            self._lock.release()
        _free_cuda()  # the memory (also on the graphics card) goes back once the object is collected
        return True

    gives = "wake"

    def give_back(self) -> str:
        if self._model is None:
            return give_back.BUSY if self._warming else ""
        if self.idle_unload <= 0:
            return give_back.KEPT
        if self._awaited and time.monotonic() - self._awaited < SENTENCE:
            return give_back.BUSY  # somebody is talking right now
        return give_back.FREED if self.unload_if_idle(self.last_used + self.idle_unload) else give_back.BUSY

    def sync(self, gpu_ok: bool) -> None:
        """Move the model to the right device when the mode changes: when DCS starts, leave the graphics card and
        switch to the CPU (leaving memory for the game); when it closes, return to the graphics card. The new model
        loads outside the lock; a "Hey Alice" that arrives meanwhile is answered with the old model and
        does not wait."""
        want = "cuda" if gpu_ok and self.gpu_model else "cpu"
        if (self._model is None or self.device == want or self._failed or getattr(self, "_moving", False)
                or (want == "cuda" and getattr(self, "_cuda_failed", False))):
            return
        self._moving = True

        def run() -> None:
            try:
                m = self._load()
                with self._lock:
                    self._model = m
                _free_cuda()
            except Exception:  # noqa: BLE001 - if it cannot be moved, keep the old one
                pass
            finally:
                self._moving = False

        threading.Thread(target=run, daemon=True, name="alice-wake-move").start()

    def flying(self) -> bool:
        """Flight mode: there is a graphics card but its use is turned off (local_gpu = false)."""
        if not self.gpu_model or getattr(self, "_cuda_failed", False):
            return False
        try:
            return not self.allow_gpu()
        except Exception:  # noqa: BLE001
            return False

    def heard(self, audio: Audio) -> str | None:
        """Local transcription of the start of the sentence; None if the local model is unavailable."""
        if not self.available():
            return None
        self._awaited = 0.0
        head = Audio(audio.pcm[: int(self.HEAD_SECONDS * audio.rate) * 2], audio.rate)
        t0 = self.last_used = time.monotonic()
        try:
            with self._lock:
                # Waiting and computing are timed separately: median 1.3 s in game, 0.4 s idle
                # (Nov 7 measurement); which one is growing?
                self.last_wait = time.monotonic() - t0
                if self._model is None:
                    self._model = self._load()
                segments, _ = self._model.transcribe(_samples(head), language=self.language,
                                                     beam_size=1, initial_prompt=None,
                                                     condition_on_previous_text=False)
                segs = speech_segments(segments)
                self.last_seconds = time.monotonic() - t0
                self._errors = 0
                self.last_conf = min((s.avg_logprob for s in segs), default=-9.0)
                return " ".join(s.text.strip() for s in segs).strip()
        except Exception:  # noqa: BLE001 - if the local model is broken, fall back to the cloud
            # A single failure (a game filled GPU memory, CUDA OOM) must not shut the gate for good: drop the model,
            # let it reload on the next sentence; give up only if it fails several times in a row.
            self._errors = getattr(self, "_errors", 0) + 1
            self._model = None
            if self._errors >= 3:
                self._failed = True
            return None

    def transcribe(self, audio: Audio, prompt: str = "Hey Alice.") -> tuple[str, float] | None:
        """Local transcription of the whole sentence and its confidence (average log probability; closer to 0
        means more certain). None if there is no model."""
        if not self.available():
            return None
        sound = _samples(audio)
        self._awaited = 0.0
        self.last_used = time.monotonic()
        try:
            with self._lock:
                if self._model is None:
                    self._model = self._load()
                if self.flying():
                    prompt = f"{prompt} {spoken(FLIGHT_HINT)}".strip()
                segments, _ = self._model.transcribe(sound, language=self.language, beam_size=1,
                                                     initial_prompt=prompt, condition_on_previous_text=False)
                segs = speech_segments(segments, prompt)
        except Exception:  # noqa: BLE001
            return None
        text = " ".join(s.text.strip() for s in segs).strip()
        if not segs:
            return text, -9.0
        return text, min(s.avg_logprob for s in segs)


class STTRouter:
    def __init__(self, engines: list[STT], cooldown: float = 300):
        self.wake_gate: WakeGate | None = None
        self.engines = engines
        self.cooldown = cooldown
        self.down: dict[str, float] = {}
        self._asked_to_wait: set[str] = set()  # engines that are off because the service said how long to stay away
        self.last = ""

    RETRY_MAX = RETRY_MAX

    def transcribe(self, audio: Audio) -> str:
        # Voice-assistant audio: a metered engine (Scribe) only when the local wake gate decides what reaches the
        # cloud; without it every sentence in the room would go there and use up the credits within minutes.
        gate = self.wake_gate
        metered = gate is not None and gate.available()
        return self._try(lambda e: e.transcribe(audio), metered=metered)

    def transcribe_file(self, data: bytes, filename: str) -> str:
        return self._try(lambda e: e.transcribe_file(data, filename))

    def warm_up(self) -> None:
        """Load the local engines in the background (ALICE Live opening, or the cloud engine stopping), so a
        fallback isn't a cold start (#1550)."""
        for e in self.engines:
            if hasattr(e, "warm_up"):
                e.warm_up()

    def trim(self, gpu_ok: bool) -> None:
        """On each turn of the core: if the graphics card permission changed, move the models; drop idle backups."""
        if self.wake_gate is not None:
            self.wake_gate.sync(gpu_ok)
            if hasattr(self.wake_gate, "unload_if_idle"):
                self.wake_gate.unload_if_idle()
        for e in self.engines:
            if hasattr(e, "trim"):
                e.trim(gpu_ok)

    def _try(self, fn, metered: bool = True) -> str:
        errors = []
        now = time.monotonic()
        if not self.engines:
            raise NoKey("no speech recognition engine")
        usable = [(i, e) for i, e in enumerate(self.engines) if metered or not getattr(e, "metered", False)]
        ready = [(i, e) for i, e in usable if self.down.get(e.name, 0) <= now]
        # With none left to fall back to, those that only failed are asked again. One connection error used to drop
        # every sentence for five minutes.
        if not ready:
            ready = [(i, e) for i, e in usable if e.name not in self._asked_to_wait]
        for i, e in ready:
            try:
                text = fix_names(fn(e))
                self.last = e.name
                return text
            except Exception as ex:  # noqa: BLE001 - CUDA memory, model download, broken response:
                # move on to the next engine
                wait = getattr(ex, "retry_after", None)
                self.down[e.name] = now + max(self.cooldown, min(wait or 0.0, self.RETRY_MAX))
                (self._asked_to_wait.add if wait else self._asked_to_wait.discard)(e.name)
                errors.append(f"{e.name}: {ex}" if isinstance(ex, STTError) else f"{e.name}: {type(ex).__name__}: {ex}")
                # The cloud engine is off for a while: get the local one ready for the sentences after this one.
                for later in self.engines[i + 1:]:
                    if hasattr(later, "warm_up"):
                        later.warm_up()
        raise STTError("; ".join(errors) or "no speech recognition engine")


# Whisper makes up sentences it memorized from YouTube subtitles when there is silence or noise
# (such as "Altyazı M.K.", a Turkish subtitle credit).
HALLUCINATIONS = ("altyazı", "alt yazı", "m.k.", "abone ol", "izlediğiniz için", "izlediğin için", "teşekkürler",
                  "teşekkür ederim", "bir sonraki videoda", "videoyu beğen", "kanalıma", "hoşça kalın",
                  "amara.org", "subtitles by", "thanks for watching", "www.", "sesli betimleme")


def is_hallucination(text: str) -> bool:
    t = text.lower().strip(" .,!?…\"'")
    if not t:
        return True
    # It returned several terms from the hint text verbatim (separated by commas/periods): "Hey Alice. ALICE, DCS".
    # A single term ("bingo", "Hey Alice") can be real speech, so leave it alone.
    if len(t) > 3 and any(c in t for c in ",.") and (t in PROMPT.lower() or t in LEGACY_PROMPT.lower()):
        return True
    # A short echo of the old hint: uppercase "ALICE," followed by one garbled word ("ALICE, DIGITI.",
    # "ALICE, D'AMO."). In real speech Whisper writes the name as "Alice"; this format is the hint itself.
    if re.fullmatch(r"\W*(HEY\s+)?ALICE[,.]\s*[\w'’-]{1,12}[.?!]?\W*", text.strip()):
        return True
    # It returned a garbled hint: "ALICE, DIGITAL, Bingo, waypoint, kneeboard." If most of the words
    # come from the hint, it is noise; since it started with "ALICE", ALICE kept waking itself up.
    words = re.findall(r"\w+", t)
    hits = sum(1 for w in words if w in _PROMPT_WORDS)
    tail = sum(1 for w in words if w in ("bingo", "waypoint", "kneeboard"))
    if hits >= 3 and hits / len(words) > 0.75 and tail >= 2:
        return True
    if "alice" in t:
        return False
    if re.fullmatch(r"(tamam|tamamdır|peki|oldu|süper|harika|yok|hayır|alice)\W+(çok )?teşekkür(ler| ederim)(\W+alice)?", t):
        return False  # how a talk is ended; Whisper's own "teşekkürler" stands alone
    return len(t) < 60 and any(h in t for h in HALLUCINATIONS)


# The whole of what Whisper writes for a recording with nobody in it. Matched as a whole only: "altyazıyı aç" and "kanala
# abone ol" are things people ask ALICE to do, so `is_hallucination` above is too broad for the app's own microphones.
_MADE_UP = re.compile(
    r"(alt ?yaz[ıi] (m ?k|çeviri.*|ekleyen.*)|m ?k|(izlediğin(iz)? için )(çok )?teşekkür(ler| ederi[mz])( .{0,30})?|"
    r"(kanalıma|kanalımıza) abone ol(un|mayı unutma(yın)?)?|abone olmayı( ve .*)? unutmayın|bir sonraki videoda görüşmek üzere|"
    r"(videoyu )?beğenmeyi( ve .*)? unutmayın|sesli betimleme.*|(subtitles|captions) by .*|thank(s| you)( so much)? for watching)")


def nothing_said(text: str) -> bool:
    """A transcript of a recording in which nobody spoke: empty, only punctuation, or a line Whisper knows by heart."""
    t = " ".join(re.findall(r"\w+", text.replace("İ", "i").lower()))
    return not t or _MADE_UP.fullmatch(t) is not None


# Hint for Whisper so names are spelled correctly. "Alice" is deliberately NOT here: in noise Whisper returned the
# hint garbled ("ALICE, DIGITI.", "ALICE, D'AMO.", "ALICE, DELİK." (Turkish for "hole")), and since it began with
# ALICE the assistant kept waking itself up (voice.log, dozens of times on the night of Oct 24). strip_wake already
# recognizes the other spellings of the name.
# Everyday names come first (#1548: "GPT" came out as "GPD"); the flight terms stay together at the end so an echo
# of them ("War Thunder, bingo, waypoint, kneeboard.") is still a piece of the hint.
PROMPT = "GPT, OpenAI, Claude, YouTube, DCS, F-16, Unity, War Thunder, bingo, waypoint, kneeboard."
LEGACY_PROMPT = "Hey Alice. ALICE, DCS, F-16, Unity, War Thunder, bingo, waypoint, kneeboard."
# "alice" stays in the list so that echoes of the old hint ("Hey Alice. ALICE, DCS, ...") are recognized too.
_PROMPT_WORDS = set(re.findall(r"\w+", PROMPT.lower())) | {"alice"}


# Names from everyday requests that Whisper misspells in Turkish speech ("GPT" -> "GPD", #1548). Scribe gets all of
# them as keyterms; the Whisper hint (PROMPT) carries the most common few. The user adds their own with
# [voice] stt_hints (Settings → Voice), such as a model name ("GPT-6.3 Astra").
NAMES = ("GPT", "ChatGPT", "OpenAI", "Claude", "Anthropic", "Gemini", "YouTube", "Spotify", "GitHub", "Discord",
         "Steam", "Windows", "Chrome", "Unity")
HINTS_MAX = 50  # names in [voice] stt_hints
HINT_MAX_CHARS = 50  # one name
FILE_PROMPT_MAX = 600  # characters of the Whisper hint; Whisper keeps only the end of a long one


def _unique(names) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for n in names:
        n = " ".join(str(n).split())[:HINT_MAX_CHARS]
        if n and n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
    return out


def user_hints(voice: dict) -> list[str]:
    """[voice] stt_hints: a list, or one text with the names split by commas."""
    raw = voice.get("stt_hints") or []
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, (list, tuple)):
        return []
    return _unique(x for x in raw if isinstance(x, str))[:HINTS_MAX]


def file_prompt(prompt: str, hints: list[str]) -> str:
    """The hint for a recording from the app's mic: PROMPT plus the user's names. Whisper reads the end of a long
    hint, so the user's names go last; names that don't fit are left out."""
    known = {part.strip(" .").lower() for part in prompt.split(",")}
    extra = [h for h in hints if h.lower() not in known]
    if not extra:
        return prompt
    base = prompt.rstrip(" .")
    while extra and len(base) + sum(len(h) + 2 for h in extra) + 1 > FILE_PROMPT_MAX:
        extra.pop()
    return f"{base}, {', '.join(extra)}." if extra else prompt


_CHAT_GPT = re.compile(r"\bchat\s?-?\s?gp[dt]\b", re.I)
_GPD_VERSION = re.compile(r"\bGPD(?=\s?-?\s?\d)", re.I)
_OPENAI_GPD = re.compile(r"\b(open\s?ai\s+)GPD\b", re.I)


def fix_names(text: str) -> str:
    """Known mishearings of names: "GPD" is "GPT" before a version number or after "OpenAI", "Chat GPD" is
    "ChatGPT" (#1548). A lone "GPD" is left alone: it may be meant."""
    if "gp" not in text.lower():
        return text
    text = _CHAT_GPT.sub("ChatGPT", text)
    text = _GPD_VERSION.sub("GPT", text)
    return _OPENAI_GPD.sub(lambda m: m.group(1) + "GPT", text)


def make_stt(cfg: Config) -> STTRouter:
    from alice.voice.tts import core_policy

    v = cfg.data.get("voice", {})
    from alice.i18n import speech_language

    lang = speech_language(v.get("language", "auto"))
    compute = str(v.get("gpu_compute", GPU_COMPUTE) or GPU_COMPUTE)
    engines: list[STT] = []
    eleven = os.environ.get(str(v.get("eleven_api_key_env", "ELEVENLABS_API_KEY")), "")

    def hints() -> list[str]:
        # Read on every call: Settings → Voice changes cfg.data in place, and the app's mic uses the new names at once.
        return user_hints(cfg.data.get("voice", {}) or {})

    # Scribe is only the "second ear": sending every sentence to it used up ElevenLabs credits within minutes.
    scribe = str(v.get("stt_eleven", "scribe_v2") or "")
    second = ElevenScribe(eleven, scribe, lang, hints=hints) if eleven and scribe else None
    for ref in v.get("stt", ["groq:whisper-large-v3-turbo", "local:large-v3-turbo"]):
        kind, _, model = ref.partition(":")
        if kind == "groq":
            env = cfg.data.get("providers", {}).get("groq", {}).get("api_key_env", "GROQ_API_KEY")
            key = os.environ.get(env, "")
            if key:
                engines.append(GroqWhisper(key, model or "whisper-large-v3-turbo", lang, prompt=PROMPT, hints=hints))
        elif kind == "local":
            engines.append(LocalWhisper(model or "large-v3-turbo", v.get("stt_cpu_model", "small"), lang,
                                        allow_gpu=lambda: core_policy().get("local_gpu", True) is not False,
                                        prompt=PROMPT, compute=compute, hints=hints))
    # While Groq is off (its daily limit), Scribe stands in before the local model: a cold local load can take a minute
    # (#1550). Only behind Groq, so it is never the first engine and every sentence doesn't use up its credits.
    if second is not None and v.get("stt_eleven_fallback", True) and engines and isinstance(engines[0], GroqWhisper):
        at = next((i for i, e in enumerate(engines) if not isinstance(e, GroqWhisper)), len(engines))
        engines.insert(at, second)
    if hosts.place() == hosts.WEB:  # no model runs in a person's container; every recording is a press of the button
        engines = [e for e in engines if not isinstance(e, LocalWhisper)]
        gemini = os.environ.get(str(cfg.data.get("providers", {}).get("gemini", {}).get("api_key_env", "GEMINI_API_KEY")), "")
        if gemini:
            engines.append(GeminiEars(gemini, language=lang, hints=hints))
        if second is not None and second not in engines:
            engines.append(second)
    router = STTRouter(engines)
    router.second_ear = second
    gate_model = v.get("wake_local", "base")
    if gate_model:
        from alice.resources import idle_seconds

        router.wake_gate = WakeGate(gate_model, lang, gpu_model=str(v.get("wake_local_gpu", "small") or ""),
                                    allow_gpu=lambda: core_policy().get("local_gpu", True) is not False,
                                    compute=compute, idle_unload=idle_seconds(cfg, "wake_idle_unload"))
    return router
