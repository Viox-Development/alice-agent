"""Speaker verification: ALICE only answers the user's voice.

Friends on Discord, people in the room, or someone in a video used to wake ALICE by saying "Alice".
The user enrolls their voice with Settings → ALICE → Voice → Voiceprint (or `alice voice enroll`): they read a few
sentences, a "voice fingerprint" (speaker embedding) is extracted from them and saved to ~/.alice/voice/speaker.json.
Then, on every wake-up and in the follow-up window where the user keeps talking without saying "Alice", the voice of
the sentence is compared with this fingerprint. If it does not match, no answer is given. Push-to-talk (the user
pressed the key) is always accepted.

Model: NVIDIA TitaNet-small (sherpa-onnx, ~40 MB, ~20 ms per recording, offline). In a test with 14 different voices,
it never rejected the voice enrolled with 4 sentences; at threshold 0.6 it accepted 3% of the other voices.
The threshold is adjusted per person from how similar their enrollment recordings are, and stays between 0.45-0.6
(a wrong rejection is more annoying than a wrong acceptance: an assistant that does not answer the user is useless).
The score of every comparison is written to voice.log.

The fingerprint follows the voice over time (SpeakerGate.learn): a voice changes with the day, a cold, a tired evening
or a different mic, and one enrollment didn't keep up (Oct 24 profile, own voice scoring 0.30-0.80 a month later).
Sentences that are clearly the user's (called "Alice" and scored well, or push-to-talk) are added to a bank of recent
recordings; the fingerprint is the mean of the enrollment and that bank. A new recording must still resemble the
enrollment itself, so a friend's voice can't pull the fingerprint away step by step.
"""

from __future__ import annotations

import json
import math
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

from alice import give_back
from alice.i18n import spoken
from alice.config import alice_home

MODEL_NAME = "nemo_en_titanet_small.onnx"
MODEL_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/" + MODEL_NAME)
MIN_SECONDS = 0.6  # voice fingerprints are unreliable on shorter audio: no decision is made, it is accepted
THRESHOLD_RANGE = (0.45, 0.6)
LEARN_MAX = 60  # recent recordings kept in the bank; the oldest goes first
LEARN_MARGIN = 0.10  # a sentence is learned only if it scores this far above the threshold
LEARN_GAP = 30.0  # s: at most one recording per this interval, so one long talk doesn't fill the bank
ENROLL_WEIGHT = 5  # the enrollment counts as this many recordings in the mean
# Read aloud while enrolling: English keys, read in the speech language (enroll_sentences()).
ENROLL_SENTENCES = [
    "Hey Alice, what time is it?",
    "Open YouTube and play a song.",
    "What will the weather be like today, will it rain?",
    "Can you look at the latest messages on Discord?",
    "How fast am I flying right now, do I have enough fuel?",
    "Remind me to call my friend in an hour.",
]


def enroll_sentences() -> list[str]:
    return [spoken(s) for s in ENROLL_SENTENCES]


def voice_dir() -> Path:
    return alice_home() / "voice"


def model_path() -> Path:
    return voice_dir() / "models" / MODEL_NAME


def profile_path() -> Path:
    return voice_dir() / "speaker.json"


def enrolling_path() -> Path:
    return voice_dir() / "enrolling"


def enrolling() -> bool:
    """Is a voice being enrolled in the app? The sentences read out ("Hey Alice, saat kaç?") must not wake
    the running ALICE. The wizard touches the file every few seconds; if it crashes midway, it becomes
    invalid on its own after two minutes."""
    try:
        return time.time() - enrolling_path().stat().st_mtime < 120
    except OSError:
        return False


def available() -> bool:
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        return False
    return True


def download_model(emit: Callable[[str], None] = lambda s: None,
                   progress: Callable[[int, int], None] = lambda done, total: None) -> Path:
    """Download the model once (~40 MB). It is first written to .part so that an unfinished download does not
    break the next one. progress(downloaded, total bytes) is called for each chunk (0 if the total is unknown)."""
    path = model_path()
    if path.is_file() and path.stat().st_size > 1_000_000:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    emit(f"downloading the voice recognition model (~40 MB): {MODEL_NAME}")
    with urllib.request.urlopen(MODEL_URL, timeout=60) as r, open(part, "wb") as f:  # noqa: S310 - sabit https adresi
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(1 << 18):
            f.write(chunk)
            done += len(chunk)
            progress(done, total)
    part.replace(path)
    return path


def _norm(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(_norm(a), _norm(b)))


def mean_vector(vectors: list[list[float]]) -> list[float]:
    return _norm([sum(col) / len(vectors) for col in zip(*vectors)])


def calibrate(embeddings: list[list[float]]) -> tuple[float, float]:
    """(threshold, consistency). Consistency: how similar each recording is to the fingerprint made from the others
    (the worst one). If the user's own recordings are not very similar to each other (noisy room, distant mic),
    the threshold goes down too."""
    if len(embeddings) < 2:
        return THRESHOLD_RANGE[0], 0.0
    loo = [cosine(mean_vector([e for j, e in enumerate(embeddings) if j != i]), embeddings[i])
           for i in range(len(embeddings))]
    worst = min(loo)
    lo, hi = THRESHOLD_RANGE
    return round(min(hi, max(lo, worst - 0.15)), 3), round(worst, 3)


class Embedder:
    """sherpa-onnx TitaNet: 16 kHz int16 PCM -> voice fingerprint vector."""

    def __init__(self, path: Path | None = None):
        import sherpa_onnx

        self._so = sherpa_onnx
        cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(path or model_path()), num_threads=1)
        self._ex = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
        self._lock = threading.Lock()  # the extractor is not thread-safe

    def embed(self, pcm: bytes, rate: int = 16000) -> list[float]:
        import array

        samples = array.array("h", pcm)
        floats = [s / 32768.0 for s in samples]
        with self._lock:
            st = self._ex.create_stream()
            st.accept_waveform(rate, floats)
            st.input_finished()
            return list(self._ex.compute(st))


def save_profile(embeddings: list[list[float]], path: Path | None = None) -> dict[str, Any]:
    """A new enrollment: the learned bank starts over, it belonged to the old voice."""
    threshold, consistency = calibrate(embeddings)
    vector = mean_vector(embeddings)
    data = {"model": MODEL_NAME, "vector": vector, "enrolled": vector, "learned": [], "threshold": threshold,
            "consistency": consistency, "samples": len(embeddings), "created": time.time()}
    _write_profile(data, path or profile_path())
    return data


def _write_profile(data: dict[str, Any], path: Path) -> None:
    """Atomic write: the core re-reads the file when it changes and must never see half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)


def blended_vector(enrolled: list[float], learned: list[list[float]]) -> list[float]:
    """Enrollment (weighted as ENROLL_WEIGHT recordings) + the recent recordings."""
    if not learned:
        return _norm(list(enrolled))
    base = _norm(list(enrolled))
    rows = [[x * ENROLL_WEIGHT for x in base]] + [_norm(v) for v in learned]
    return _norm([sum(col) for col in zip(*rows)])


def load_profile(path: Path | None = None) -> dict[str, Any] | None:
    try:
        data = json.loads((path or profile_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    vec = data.get("vector")
    # A vector that is not a list of numbers (hand-edited, half-written) made every comparison fail; such a profile
    # counts as missing, so ALICE answers everyone instead of erroring on every wake-up.
    if not isinstance(vec, list) or not vec or not all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                                       for x in vec):
        return None
    return data


class SpeakerGate:
    """On wake-up, the question: "is this voice the user's?". If there is no profile, model or package, everything
    is accepted.

    If path is given, the profile file is watched: when the voice is enrolled or removed in the app, the running core
    uses the new profile without restarting. The model (Embedder) is loaded when first needed and, with idle_unload,
    dropped again after that many seconds without speech (#1175: ~125 MB that otherwise stayed for good)."""

    def __init__(self, profile: dict[str, Any] | None = None, embedder: Any = None, threshold: float | None = None,
                 path: Path | None = None, make_embedder: Callable[[], Any] | None = None,
                 log: Callable[[str], None] = lambda s: None, idle_unload: float = 0):
        self.idle_unload = idle_unload  # 0: keep the model once it is loaded
        self.last_used = 0.0
        self._warming = False
        self._load_lock = threading.Lock()
        self.fixed_threshold = threshold
        self.vector: list[float] | None = None
        self.threshold = THRESHOLD_RANGE[0]
        self._apply(profile)
        self.embedder = embedder
        self.make_embedder = make_embedder
        self.path = path
        self._mtime: float | None = None
        self.log = log
        self._warned = ""
        self.last_score = 0.0
        self.last_embedding: list[float] | None = None
        self._profile: dict[str, Any] | None = None
        self._learned_at = 0.0
        self.last_note = ""  # if no decision was made, the reason (short audio, error): written to voice.log
        self._awaited = 0.0  # when a sentence began that hasn't been checked yet; 0 once it has
        give_back.track(self)
        if path is not None:
            self.refresh()

    def _apply(self, profile: dict[str, Any] | None) -> None:
        self._profile = profile
        self.vector = list(profile["vector"]) if profile and profile.get("vector") else None
        thr = self.fixed_threshold if self.fixed_threshold is not None else (profile or {}).get("threshold")
        try:
            self.threshold = float(thr if thr is not None else THRESHOLD_RANGE[0])
        except (TypeError, ValueError):
            # A threshold that is not a number raised ValueError here: the voice assistant failed to start, and a
            # running core stopped checking when it re-read the profile.
            self.threshold = THRESHOLD_RANGE[0]

    @property
    def active(self) -> bool:
        return self.vector is not None

    def refresh(self) -> None:
        """Re-read the profile file if it changed (if it was deleted, the check is turned off)."""
        if self.path is None:
            return
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            mtime = None
        if mtime == self._mtime:
            return
        self._mtime = mtime
        self._apply(load_profile(self.path) if mtime is not None else None)
        if mtime is not None:
            self.log(f"voice recognition profile loaded (threshold {self.threshold:.2f})" if self.active
                     else "could not read the voice recognition profile")

    @classmethod
    def load(cls, cfg: Any = None, log: Callable[[str], None] = lambda s: None) -> "SpeakerGate | None":
        """When the voice assistant starts: the gate is set up even without a profile yet; it switches on by itself
        once a profile arrives."""
        v = (getattr(cfg, "data", None) or {}).get("voice", {}) if cfg is not None else {}
        if v.get("speaker_check") is False:
            return None
        thr = v.get("speaker_threshold")
        from alice.resources import idle_seconds

        # The same quiet spell as the "Hey Alice" model: both are only needed when speech arrives.
        return cls(threshold=float(thr) if thr is not None else None, path=profile_path(),
                   make_embedder=Embedder, log=log, idle_unload=idle_seconds(cfg, "wake_idle_unload"))

    def _ensure_embedder(self) -> bool:
        self.last_used = time.monotonic()
        if self.embedder is not None:
            return True
        with self._load_lock:  # a warm-up running in the background and a check must not load it twice
            return self._load_embedder()

    def _load_embedder(self) -> bool:
        if self.embedder is not None:
            return True
        why = ""
        if self.make_embedder is None:
            why = "the model can't be loaded"
        elif not available():
            why = "sherpa-onnx is not installed (Settings → ALICE → Voice → Voiceprint installs it)"
        elif not model_path().is_file():
            why = "no voice recognition model (Settings → ALICE → Voice → Voiceprint downloads it)"
        else:
            try:
                self.embedder = self.make_embedder()
                return True
            except Exception as e:  # noqa: BLE001 - broken model or incompatible package: the assistant still runs
                why = f"could not start voice recognition: {e}"
        self.last_note = why + ", not checked"
        if why != self._warned:
            self._warned = why
            self.log("voice recognition: " + why)
        return False

    def warm_up(self) -> threading.Thread | None:
        """Speech has started: load a dropped model in the background while the sentence is still being said, so the
        check at its end does not wait for it. Nothing happens without a profile or when the model is loaded."""
        self.refresh()
        if not self.active or self.make_embedder is None:
            return None
        self.last_used = self._awaited = time.monotonic()
        if self.embedder is not None or self._warming:
            return None
        self._warming = True

        def run() -> None:
            try:
                self._ensure_embedder()
            finally:
                self._warming = False

        t = threading.Thread(target=run, daemon=True, name="alice-voiceprint-load")
        t.start()
        return t

    def unload_if_idle(self, now: float | None = None) -> bool:
        """Drop the model after idle_unload seconds without speech; True if it was dropped. A model that was handed
        in (no factory to load it again) stays. A check that is running keeps its own reference to the model."""
        if self.idle_unload <= 0 or self.embedder is None or self.make_embedder is None or self._warming:
            return False
        now = time.monotonic() if now is None else now
        if now < self.last_used + self.idle_unload or not self._load_lock.acquire(blocking=False):
            return False
        try:
            self.embedder = None
        finally:
            self._load_lock.release()
        from alice import resources

        resources.release_memory()
        self.log(f"voice recognition model unloaded after {time.monotonic() - self.last_used:.0f} s without speech")
        return True

    gives = "voiceprint"

    def give_back(self) -> str:
        if self.embedder is None or self.make_embedder is None:
            return give_back.BUSY if self._warming else ""
        if self.idle_unload <= 0:
            return give_back.KEPT
        if self._awaited and time.monotonic() - self._awaited < 10:
            return give_back.BUSY  # somebody is talking right now
        return give_back.FREED if self.unload_if_idle(self.last_used + self.idle_unload) else give_back.BUSY

    def usable(self) -> bool:
        """A profile exists and the model can be opened: the voice can really be compared."""
        self.refresh()
        return self.active and self._ensure_embedder()

    def check(self, pcm: bytes, rate: int = 16000) -> bool:
        """True: the user's voice (or there is no profile / the audio is too short to decide)."""
        self._awaited = 0.0
        self.refresh()
        self.last_note = ""
        if not self.active:
            self.last_score = 1.0
            return True
        if len(pcm) / 2 / rate < MIN_SECONDS:
            self.last_score = 1.0
            self.last_note = f"short audio {len(pcm) / 2 / rate:.2f} s, not checked"
            return True
        if not self._ensure_embedder():
            self.last_score = 1.0
            return True
        embedder = self.embedder  # an idle unload on the core's thread may clear the attribute meanwhile
        if embedder is None:
            self.last_score = 1.0
            self.last_note = "voice recognition model was just unloaded, not checked"
            return True
        try:
            emb = embedder.embed(pcm, rate)
            self.last_embedding = list(emb)
            self.last_score = cosine(self.vector or [], emb)
        except Exception as e:  # noqa: BLE001 - if voice recognition fails, do not penalize the user
            self.last_score = 1.0
            self.last_note = f"voice recognition error, not checked: {type(e).__name__}: {str(e)[:120]}"
            return True
        return self.last_score >= self.threshold

    def learn(self, embedding: list[float] | None, score: float, sure: bool = False) -> bool:
        """Add a recording that is clearly the user's to the bank and move the fingerprint toward it.

        sure: push-to-talk (the key was pressed), so no margin above the threshold is needed. Returns True if learned."""
        profile = self._profile
        if not embedding or self.path is None or not profile or not self.active:
            return False
        if not sure and score < self.threshold + LEARN_MARGIN:
            return False
        now = time.monotonic()
        if self._learned_at and now - self._learned_at < LEARN_GAP:
            return False
        enrolled = list(profile.get("enrolled") or profile["vector"])
        if cosine(enrolled, embedding) < self.threshold:
            return False  # not close enough to the enrolled voice itself: never let the fingerprint drift that far
        learned = [list(v) for v in profile.get("learned") or []] + [_norm(list(embedding))]
        data = {**profile, "enrolled": enrolled, "learned": learned[-LEARN_MAX:], "updated": time.time()}
        data["vector"] = blended_vector(enrolled, data["learned"])
        try:
            _write_profile(data, self.path)
            self._mtime = self.path.stat().st_mtime
        except OSError as e:
            self.log(f"voice recognition profile could not be updated: {e}")
            return False
        self._learned_at = now
        self._apply(data)
        return True

    def forget_last(self) -> bool:
        """The last learned sentence turned out not to be the user's ("sana demedim"): take it out again."""
        profile = self._profile
        if (not profile or not profile.get("learned") or self.path is None or not self._learned_at
                or time.monotonic() - self._learned_at > 120):
            return False
        learned = [list(v) for v in profile["learned"]][:-1]
        enrolled = list(profile.get("enrolled") or profile["vector"])
        data = {**profile, "enrolled": enrolled, "learned": learned, "vector": blended_vector(enrolled, learned)}
        try:
            _write_profile(data, self.path)
            self._mtime = self.path.stat().st_mtime
        except OSError:
            return False
        self._learned_at = 0.0
        self._apply(data)
        return True
