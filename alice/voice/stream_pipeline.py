"""Overlapped voice + screen preparation (issue #1360): use the time the user is still talking.

The sequential path is ``speech end -> transcript -> screen capture -> plan -> safety -> act``: every stage waits for
the one before it, so the user hears and sees nothing for seconds after they stop talking. While they speak, though,
ALICE already has most of what it needs: the words arrive as partial transcripts and the screen is right there.

`StreamPipeline` overlaps those stages and keeps every *acting* stage where it was:

- **speech start**: the first transcript fragment starts one screen capture in the background (only when the pipeline
  is given one; the live sessions read the window for the reflex call themselves, when ``voice.live_prepare`` is on);
- **partial transcripts**: each fragment re-runs the cheap, model-free preparation on the words so far: the
  instant-command matcher (#1357) and a word-overlap pre-ranking of the captured items. An optional ``highlight``
  callback may *show* the best candidate (a dry-run visual); nothing is clicked, typed or sent;
- **endpoint** (the user stopped talking, or the model started answering): the HUD switches to "thinking" at once,
  which is the user's first feedback (``t_feedback``), and `endpoint()` returns a `Prepared` with the warm screen,
  the plan and the candidates. A capture still running gets a short grace period, then the caller falls back to the
  cold path.

Nothing here can act. The pipeline is given no action callable at all; the only way to act on a preparation is
`commit()`, which takes a `Prepared` (only `endpoint()` makes one) and applies the same gates as the instant fast
path: Guide mode refuses, a dry run only describes, an irreversible step waits for the user's explicit ask, and an
optional ``gate`` (the confirmation pill of #1379) must approve. So zero mutating actions run before end of utterance
plus the safety gate, by construction rather than by convention.

Each endpoint writes a Six Clocks row of task type ``voice_stream`` (t_request = end of speech) so the overlapped and
sequential paths can be compared with `alice/telemetry/replay.py` and the bench.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

PREPARE_WAIT = 0.15  # s: at the endpoint, how long to wait for a capture that is still running before going cold
ENDPOINT_SILENCE = 0.35  # s of silence after the last speech frame that counts as the end of the utterance
MIN_SPECULATE_CHARS = 4  # shorter partials ("ok", "şey") are not worth matching
TOP_CANDIDATES = 5
DRY_MODES = ("dry_run", "dry-run", "preview")

_WORD = re.compile(r"[\wçğıöşüÇĞİÖŞÜ]{3,}", re.U)


def _words(text: str) -> set[str]:
    return {w.lower().replace("ı", "i").replace("İ", "i") for w in _WORD.findall(text or "")}


def prerank(screen: Any, text: str, limit: int = TOP_CANDIDATES) -> list[Any]:
    """Items of `screen` whose label or value shares words with `text`, best first. No model, no OCR: a pure function
    of what the capture already read, so it is cheap enough to run on every partial transcript."""
    words = _words(text)
    if screen is None or not words:
        return []
    scored = []
    for order, item in enumerate(getattr(screen, "items", None) or []):
        label = f"{getattr(item, 'label', '')} {getattr(item, 'value', '')}"
        overlap = len(words & _words(label))
        if overlap:
            scored.append((-overlap, order, item))
    scored.sort(key=lambda t: (t[0], t[1]))
    return [item for _, _, item in scored[:limit]]


@dataclass
class Prepared:
    """What was ready when the user stopped talking. Only `StreamPipeline.endpoint` makes one."""

    text: str
    plan: Any = None  # an InstantPlan when the words are an unambiguous one-step command
    screen: Any = None  # the warm capture (None: not ready, or the pipeline is off: capture cold)
    candidates: list[Any] = field(default_factory=list)
    warm: bool = False  # the capture finished during speech (or within PREPARE_WAIT of the endpoint)
    speculated: bool = False  # the preparation made from the partials already matched the final words
    capture_ms: float | None = None
    t_speech_start: float | None = None  # perf_counter (the pipeline's clock)
    t_endpoint: float = 0.0  # perf_counter
    t_feedback: float | None = None  # perf_counter: when the "thinking" feedback went out
    clocks: Any = None  # the SixClocksTracker of this utterance, finalised by commit() or close()
    utterance: int = 0

    @property
    def feedback_ms(self) -> float | None:
        if self.t_feedback is None:
            return None
        return round((self.t_feedback - self.t_endpoint) * 1000, 3)

    def close(self, status: str = "unverified") -> None:
        """Finish the utterance's trace when nothing was committed (a plain answer, a model-driven tool call)."""
        if self.clocks is not None and not self.clocks.finalized:
            self.clocks.finalize(status=status, meta=_meta(self))


@dataclass
class CommitResult:
    status: str  # acted | done | preview | needs_confirmation | refused | error
    detail: str
    first_action_ms: float | None = None  # from the endpoint to the first dispatched input


def _meta(p: Prepared) -> dict[str, Any]:
    return {"warm": p.warm, "speculated": p.speculated, "capture_ms": p.capture_ms,
            "candidates": len(p.candidates), "plan": p.plan.describe() if p.plan is not None else ""}


class StreamPipeline:
    """Overlaps screen capture and model-free preparation with the user's speech. See the module docstring.

    capture: returns a screen (a `perceive.Screen` or anything with ``items``); runs once per utterance, off the
    caller's thread. hud: called with "listen" when an utterance starts and "think" at the endpoint. highlight: called
    with the best candidate during speech, for a dry-run visual only. mode: returns the execution mode
    (drive / guide / dry_run) so a Guide session never even highlights for an action it would refuse."""

    def __init__(self, *, enabled: bool, consent: bool, capture: Callable[[], Any] | None = None,
                 hud: Callable[[str], Any] | None = None, highlight: Callable[[Any], Any] | None = None,
                 mode: Callable[[], str] | None = None, trace_dir: Any = None,
                 endpoint_silence: float = ENDPOINT_SILENCE, prepare_wait: float = PREPARE_WAIT,
                 clock: Callable[[], float] = time.perf_counter, log: Callable[[str], None] = lambda s: None):
        self.enabled = bool(enabled)
        self.consent = bool(consent)
        self.capture = capture
        self.hud = hud
        self.highlight = highlight
        self.mode = mode or (lambda: "drive")
        self.trace_dir = trace_dir
        self.endpoint_silence = float(endpoint_silence)
        self.prepare_wait = float(prepare_wait)
        self.clock = clock
        self.log = log
        self.captures = 0  # how many captures ran (a pipeline that is off must keep this at 0)
        self.highlights = 0
        self._lock = threading.Lock()
        self._utterance = 0
        self._reset_state()

    # ------------------------------------------------------------------ state
    @property
    def active(self) -> bool:
        """Capture and speculation run only with live voice on, the user's consent and a capture to call."""
        return self.enabled and self.consent and self.capture is not None

    @property
    def speaking(self) -> bool:
        return self._started is not None and self._prepared is None

    def _reset_state(self) -> None:
        self._text = ""
        self._started: float | None = None
        self._last_voice: float | None = None
        self._screen: Any = None
        self._capture_ms: float | None = None
        self._captured = threading.Event()
        self._spec_text = ""
        self._spec_plan: Any = None
        self._spec_candidates: list[Any] = []
        self._spec_screen: Any = None  # the capture the speculation was ranked on (None: made before it landed)
        self._prepared: Prepared | None = None

    def reset(self) -> None:
        """Drop the current utterance (the turn was interrupted, hushed or ended). A capture still running finishes
        in the background and its result is thrown away."""
        with self._lock:
            prepared = self._prepared
            self._utterance += 1
            self._reset_state()
        if prepared is not None:
            prepared.close()

    # ------------------------------------------------------------------ speech
    def speech_start(self) -> bool:
        """The user started an utterance. Starts the background capture when the pipeline is active. Idempotent."""
        with self._lock:
            if self._started is not None and self._prepared is None:
                return False
            if self._prepared is not None:  # a new utterance after an endpoint
                self._utterance += 1
                self._reset_state()
            self._started = self._last_voice = self.clock()
            utterance = self._utterance
        self._show("listen")
        if not self.active:
            return True
        self.captures += 1
        threading.Thread(target=self._capture, args=(utterance,), daemon=True, name="alice-voice-prepare").start()
        return True

    def _capture(self, utterance: int) -> None:
        t0 = time.perf_counter()
        try:
            screen = self.capture() if self.capture is not None else None
        except Exception as e:  # noqa: BLE001 - preparation is optional; the cold path still works
            self.log(f"voice prepare: capture failed: {type(e).__name__}: {e}")
            screen = None
        ms = round((time.perf_counter() - t0) * 1000, 3)
        with self._lock:
            if utterance != self._utterance:
                return  # the utterance was reset meanwhile: this capture is stale
            self._screen, self._capture_ms = screen, ms
            self._captured.set()
            text = self._text
        if text:
            self._speculate(text, utterance)

    def partial(self, fragment: str) -> None:
        """A partial transcript arrived: add it and refresh the speculative preparation. Never acts."""
        if not fragment:
            return
        if not self.speaking:
            self.speech_start()
        with self._lock:
            self._text += fragment
            self._last_voice = self.clock()
            text, utterance = self._text, self._utterance
        self._speculate(text, utterance)

    def voice(self, speaking: bool) -> Prepared | None:
        """A mic frame: speaking or silent. After `endpoint_silence` of silence following speech, the utterance ends
        here, before the model has answered. Returns the preparation when this frame was the endpoint."""
        now = self.clock()
        with self._lock:
            if self._started is None or self._prepared is not None:
                return None
            if speaking:
                self._last_voice = now
                return None
            ended = bool(self._text) and now - (self._last_voice or now) >= self.endpoint_silence
        return self.endpoint() if ended else None

    def _speculate(self, text: str, utterance: int) -> None:
        if not self.active or len(text.strip()) < MIN_SPECULATE_CHARS:
            return
        plan, candidates, screen = self._prepare(text)
        with self._lock:
            if utterance != self._utterance or self._prepared is not None:
                return
            if self._spec_text == text and self._spec_screen is not None and screen is None:
                return  # an older call without the capture must not replace a ranking made on it
            self._spec_text, self._spec_plan, self._spec_candidates = text, plan, candidates
            self._spec_screen = screen
        if candidates and self.highlight is not None and str(self.mode() or "drive").lower() != "guide":
            try:
                self.highlight(candidates[0])  # a visual only: the dry-run highlight never touches the target
                self.highlights += 1
            except Exception:  # noqa: BLE001 - a HUD error must not break the conversation
                pass

    def _prepare(self, text: str) -> tuple[Any, list[Any], Any]:
        from alice.reflex.instant import match_instant_command

        try:
            plan = match_instant_command(text)
        except Exception:  # noqa: BLE001
            plan = None
        with self._lock:
            screen = self._screen
        return plan, prerank(screen, text), screen

    # ------------------------------------------------------------------ endpoint
    def endpoint(self, final_text: str | None = None) -> Prepared:
        """The utterance ended: show "thinking" now and hand over what is ready. Idempotent per utterance (the
        local silence detector and the model's first answer can both report the end)."""
        with self._lock:
            if self._prepared is not None:
                return self._prepared
            if self._started is None:
                self._started = self.clock()
        t_end = self.clock()
        wall_end = time.time()
        self._show("think")
        t_feedback = self.clock()
        clocks = None
        if self.active:  # the sequential path's turns are already traced as task type "voice" (latency.py)
            from alice.telemetry.clocks import SixClocksTracker

            clocks = SixClocksTracker("voice_stream", (final_text or self._text)[:200], trace_dir=self.trace_dir,
                                      measure_resources=False, t_request=wall_end)
            clocks.mark_feedback(t=wall_end + (t_feedback - t_end))
        if self.active and not self._captured.is_set():
            self._captured.wait(self.prepare_wait)  # a capture almost done is still worth more than a cold one
        with self._lock:
            text = final_text if final_text is not None else self._text
            screen, capture_ms = self._screen, self._capture_ms
            spec_text, spec_plan, spec_candidates = self._spec_text, self._spec_plan, self._spec_candidates
            spec_screen = self._spec_screen
            started, utterance = self._started, self._utterance
        warm = self.active and screen is not None
        # The speculation counts only when it was made on the words that were finally said AND on the capture that
        # is handed over: a ranking made before the capture landed would hand over no candidates.
        speculated = bool(spec_text) and spec_text.strip() == (text or "").strip() and spec_screen is screen
        if speculated:
            plan, candidates = spec_plan, spec_candidates
        elif self.active:
            plan, candidates, _ = self._prepare(text or "")
        else:
            plan, candidates = None, []
        if clocks is not None:
            if plan is not None:
                clocks.mark_intent()  # a deterministic route: no model call
            clocks.add_step("prepare", ms=capture_ms, warm=warm, speculated=speculated,
                            candidates=len(candidates), plan=plan.describe() if plan is not None else None)
        prepared = Prepared(text=text or "", plan=plan, screen=screen if warm else None,
                            candidates=list(candidates) if warm else [], warm=warm, speculated=speculated,
                            capture_ms=capture_ms, t_speech_start=started, t_endpoint=t_end,
                            t_feedback=t_feedback, clocks=clocks, utterance=utterance)
        with self._lock:
            if self._utterance == utterance and self._prepared is None:
                self._prepared = prepared
            elif self._prepared is not None:
                return self._prepared
        return prepared

    def refine(self, text: str) -> Prepared | None:
        """The final transcript arrived after the endpoint (a backend that only transcribes whole utterances):
        re-match the words against the warm screen. Still preparation only; returns the updated `Prepared`."""
        with self._lock:
            prepared = self._prepared
        if prepared is None or not text:
            return prepared
        prepared.text = text
        if self.active:
            plan, candidates, _ = self._prepare(text)
            prepared.plan = plan
            prepared.candidates = list(candidates) if prepared.warm else []
            if plan is not None and prepared.clocks is not None:
                prepared.clocks.mark_intent()
        return prepared

    def _show(self, state: str) -> None:
        if self.hud is None:
            return
        try:
            self.hud(state)
        except Exception:  # noqa: BLE001 - a HUD error must not break the conversation
            pass


class NotEndpointed(RuntimeError):
    """`commit` was given something that did not come from `StreamPipeline.endpoint`."""


def commit(prepared: Prepared, act: Callable[[Prepared], Any], *, mode: str = "drive", mutating: bool = True,
           irreversible: bool | None = None, allow_irreversible: bool = False,
           gate: Callable[[Prepared], bool] | None = None) -> CommitResult:
    """The only way to act on a preparation: after the endpoint and through the safety gate.

    Guide mode refuses a mutating step, a dry run only describes it, an irreversible one (the plan says so, or
    `irreversible=True`) waits for the user's explicit ask, and `gate` (the confirmation pill) must return True.
    Only then is `act(prepared)` called, and the utterance's Six Clocks row gets its first action."""
    if not isinstance(prepared, Prepared) or not prepared.t_endpoint:
        raise NotEndpointed("act only on what StreamPipeline.endpoint() prepared")
    clocks = prepared.clocks
    what = prepared.plan.describe() if prepared.plan is not None else (prepared.text or "the request")

    def finish(res: CommitResult, status: str) -> CommitResult:
        if clocks is not None and not clocks.finalized:
            clocks.finalize(status=status, error=res.detail if res.status == "error" else "",
                            meta={**_meta(prepared), "commit": res.status})
        return res

    mode = (mode or "drive").strip().lower()
    if irreversible is None:
        irreversible = bool(getattr(prepared.plan, "irreversible", False))
    if mutating and mode == "guide":
        return finish(CommitResult("refused", "guide mode: ALICE only shows, it does not act on the screen"), "stopped")
    if irreversible and not allow_irreversible:
        return finish(CommitResult("needs_confirmation", f"'{what}' cannot be undone; ask the user first"),
                      "needs_confirmation")
    if mutating and mode in DRY_MODES:
        return finish(CommitResult("preview", f"would {what} (dry run: nothing was sent)"), "unverified")
    if gate is not None:
        try:
            approved = gate(prepared) is True
        except Exception as e:  # noqa: BLE001 - a gate that fails does not approve
            return finish(CommitResult("needs_confirmation", f"the safety gate failed: {type(e).__name__}: {e}"),
                          "needs_confirmation")
        if not approved:
            return finish(CommitResult("needs_confirmation", f"the safety gate held '{what}'"), "needs_confirmation")
    t_act = time.perf_counter()  # the pipeline's default clock: fine-grained on Windows too (monotonic ticks 15.6 ms)
    if clocks is not None:
        clocks.mark_first_action()
    first_ms = round((t_act - prepared.t_endpoint) * 1000, 3) if prepared.t_endpoint <= t_act else None
    try:
        out = act(prepared)
    except Exception as e:  # noqa: BLE001
        return finish(CommitResult("error", f"{type(e).__name__}: {e}", first_ms), "failed")
    verified = out is True or (isinstance(out, str) and out.startswith("done"))
    if verified and clocks is not None:
        clocks.mark_verified_done()
    detail = out if isinstance(out, str) else what
    return finish(CommitResult("done" if verified else "acted", detail, first_ms), "verified" if verified
                  else "unverified")


def passive_capture(ctx: Any) -> Callable[[], Any]:
    """A capture of the foreground window's items that touches nothing: no focus change and no mouse move (the desktop
    observer's first screen() moves a parked mouse out of the corner; a capture during speech must not)."""

    def capture() -> Any:
        import dataclasses

        from alice.reflex.observers import DesktopObserver

        # A state of its own: the element numbers of a job that runs meanwhile are in ctx.state, and a list made here put
        # other elements under them (ALICE pressed "Delete all" for "Archive").
        own = dataclasses.replace(ctx, state=dict(ctx.state)) if dataclasses.is_dataclass(ctx) else ctx
        obs = DesktopObserver(own)
        obs.quiet = True  # with the Live bar in front it brought the window behind it forward, and took the bar's keyboard
        obs._unparked = True
        return obs.screen()

    return capture


def for_session(session: Any, hud: Callable[[str], Any] | None) -> StreamPipeline:
    """The pipeline of one live conversation, from the session's `[voice] live_prepare` setting. With it off the
    pipeline still tracks the utterance but never captures, highlights or traces."""
    ctx = getattr(getattr(session, "agent", None), "ctx", None)
    task_state = getattr(ctx, "state", None)

    def mode() -> str:
        return str(task_state.get("execution_mode") or "drive") if isinstance(task_state, dict) else "drive"

    on = bool(getattr(session, "prepare", False))
    # No capture of its own: nothing took what it read. A live session reads the window for the reflex call instead
    # (`_prepare_screen`), with the observer that call then uses.
    capture = getattr(session, "prepare_capture", None)
    silence = getattr(session, "silence_ms", None)
    return StreamPipeline(enabled=on, consent=on, capture=capture, hud=hud if on else None, mode=mode,
                          endpoint_silence=min(float(silence) / 1000, 0.6) if silence else ENDPOINT_SILENCE,
                          log=getattr(session, "log", None) or (lambda s: None))
