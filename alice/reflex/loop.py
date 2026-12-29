"""Reflex loop: fast interface navigation with System One.

Each step:
  1. observe  -> the elements on screen are turned into a list with IDs
  2. rank     -> the N candidates most relevant to the goal are picked (so Jev gets few, clear options)
  3. decide   -> one System One call: "next action?" + "is the goal done?". When Jev can see images
                (TypeSafe key, [decider] jev_images) the window's image goes too, and the same request also asks,
                for the "click something that is on screen but not in the list" option, whether the target is there (Noul)
                and where (Box): so that windows whose contents can't be read (WebView, a game menu) can be clicked too.
  4. act      -> the chosen candidate is carried out; if text is needed, the fast LLM writes it
  5. low confidence / the same action repeated / 'stuck' -> hands back to the brain (System 2)

No planning, no long thinking: this loop is for short click sequences toward a known goal.
For complex work the brain model calls this loop piece by piece through the `reflex`
tool.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from alice.decider import Box, Choice, Decider, DeciderError, Noul, padded_fraction, prepare_image
from alice.safety.killswitch import abortable_sleep, global_kill_switch
from alice.reflex.observers import Element, Observation, Observer
from alice.reflex.verify import needs_gate

SPECIAL = {
    "scroll_down": "Scroll down to reveal more elements",
    "scroll_up": "Scroll up",
    "press_enter": "Press Enter to submit what was just typed",
    "back": "Go back to the previous page/screen",
    "done": "The goal is already fully achieved, stop",
    "stuck": "None of the options make progress toward the goal",
}

VISUAL_KEY = "click_on_screen"
VISUAL_OPTION = "Click a button, link, tab, field or menu item that is visible in `screen` but is not one of these options"
TARGET = "the button, link, tab, field or menu item in `screen` that a person would click next to work toward `goal`"
TARGET_VISIBLE = ("Is there a button, link, tab, field or menu item in `screen` that a person would click next to "
                  "work toward `goal`?")
VISIBLE_MIN = 0.7  # below this "is the target on screen?" Box is not trusted (Box always returns a box)
SCREEN_REF = "alice-screen-6f1c0d2e"  # placeholder for the image in the request: a string that can't appear in text by chance
ZOOM_REF = "alice-zoom-3b8e91a7"
ZOOM_MIN = 0.4  # when "is it there?" is at least this, the area around the box is asked about once more, close up
ZOOM_SPAN = (0.3, 0.4)  # the close-up is at least this share of the window (width, height)

# When the goal is a single click ("click the first project"), the job is done once the target seen on screen is clicked.
# Before, Jev's "done?" answer stayed low because it didn't know what had been clicked, the same place got clicked three
# times and it ended with "couldn't do it". Goals with a next step (write, send, then...) don't take this shortcut.
_CLICK_GOAL = re.compile(r"tıkla|tikla|click|\bbas\b|basar|\bseç\b|seçer|\baç\b", re.I)
_MULTI_STEP = re.compile(r"\byaz|gir\b|doldur|gönder|kaydet|sonra|ardından|\bve\b|,|then|\band\b|type|"
                         r"\bara\b|arat|indir|kopyala|yapıştır", re.I)


def single_click_goal(goal: str) -> bool:
    return bool(_CLICK_GOAL.search(goal)) and not _MULTI_STEP.search(goal)


_WORD = re.compile(r"[\wçğıöşüÇĞİÖŞÜ]{3,}", re.U)


def _words(s: str) -> set[str]:
    return {w.lower().replace("ı", "i").replace("İ", "i") for w in _WORD.findall(s)}


def rank(elements: list[Element], goal: str, limit: int, typed: set[int]) -> list[Element]:
    gw = _words(goal)
    scored = []
    for order, el in enumerate(elements):
        if not el.label and not el.editable:
            continue
        overlap = len(gw & _words(el.label + " " + el.value))
        score = overlap * 3 + (2 if el.editable and el.id not in typed else 0) + (1 if el.in_view else 0)
        scored.append((-score, order, el))
    scored.sort(key=lambda t: (t[0], t[1]))
    return [el for _, _, el in scored[:limit]]


def _obs_sig(ob: Observation) -> tuple:
    """Comparable fingerprint of an observation: used to decide whether a mutating action changed anything on screen."""
    return (ob.title, ob.location,
            tuple((e.id, e.kind, e.label, e.value, e.in_view, e.editable) for e in ob.elements))


def _named_in_goal(key: str, by_key: dict[str, Element], elements: list[Element], goal: str) -> bool:
    """Is the chosen click the ONLY element named in the goal that carries that name on screen? ("click Impossible on
    screen") If so, carry it out even though the decider's confidence is low (it can't decide between clicking and typing in the search box)."""
    el = by_key.get(key)
    if el is None or not key.startswith("click_"):
        return False
    gw = _words(goal)

    def hits(e: Element) -> int:
        return len(gw & _words(e.label))

    best = hits(el)
    if best == 0:
        return False
    # The same thing can appear several times on a page (heading, cover image, "play" button): fine if they are all the same element.
    rivals = [_words(e.label) & gw for e in elements if e.id != el.id and hits(e) >= best]
    return all(r == (_words(el.label) & gw) for r in rivals)


@dataclass
class ReflexResult:
    # done (verified) | unverified (the goal looks done but the last mutating action was not confirmed: the screen did not
    # change / the text did not land, see reason for the exact evidence) | failed (the last action failed) | clicked
    # (single-click goal, result not verified) | likely_done (the last action changed the screen, Jev thinks it is done but
    # isn't sure) | steps_done (the plan's steps were done, the whole not verified) | needs_help | needs_login (sign-in
    # screen, the user's job) | max_steps | error
    status: str
    steps: int
    reason: str
    log: list[str] = field(default_factory=list)
    title: str = ""
    location: str = ""
    changes: dict[str, list[str]] | None = None  # texts that appeared/disappeared on screen compared to the start
    # A multi-part goal (#1382): the plan's parts and the index of the part it stopped at (-1: not a plan, or it ran
    # to the end), so a pause can be resumed at that part instead of from the first.
    plan: list[str] = field(default_factory=list)
    plan_at: int = -1

    def report(self) -> str:
        head = f"reflex: {self.status} ({self.steps} steps) - {self.reason}\nscreen: {self.title} | {self.location}"
        out = head + ("\nsteps:\n" + "\n".join(self.log[-15:]) if self.log else "")
        c = self.changes or {}
        if c.get("appeared") or c.get("disappeared"):
            # The result (the number in a calculator) shows here; the main model doesn't spend a separate turn reading it.
            out += ("\nwhat's on screen, by relevance: " + "; ".join(c.get("appeared") or ["-"])
                    + "\ndisappeared: " + "; ".join(c.get("disappeared") or ["-"]))
        return out


# Controls of a sign-in / sign-up screen. Unless the goal asks for that, reflex doesn't touch them: on a signed-out WhatsApp
# Web it had clicked "Use a phone number to sign in" and tried to type into the number field. Signing in is the user's job.
LOGIN_RX = re.compile(r"(?<![\w])(giriş yap|oturum aç|log ?in|sign ?in|sign ?up|kaydol|kayıt ol|üye ol|hesap oluştur|"
                      r"create (an )?account|şifre|parola|password|telefon numara|phone number|doğrulama kodu|"
                      r"verification code|qr kod|qr code)", re.I)


def login_text(text: str, *goals: str) -> bool:
    """Is the text a sign-in / sign-up control, and do the goal(s) not ask to sign in?"""
    return bool(LOGIN_RX.search(text or "")) and not any(LOGIN_RX.search(g or "") for g in goals)


class Refused(Exception):
    """The user doesn't want the next input: the loop ends there."""


class ReflexLoop:
    def __init__(
        self,
        observer: Observer,
        decider: Decider,
        text_writer: Callable[[str, str], str] | None = None,
        min_confidence: float = 0.55,
        max_candidates: int = 40,
        emit: Callable[[str], None] = lambda s: None,
        settle: float = 0.3,
    ):
        self.obs = observer
        self.decider = decider
        self.text_writer = text_writer
        self.min_conf = min_confidence
        self.max_cands = max_candidates
        self.emit = emit
        self.settle = settle
        # (action, label, role) before each input: raises ToolError when the user doesn't want it
        self.before: Callable[[str, str, str], None] = lambda action, label, role: None
        self.visual = True  # once a visual request is refused (no permission, image not accepted) it stays off for this run
        self._into = ("", "")  # (label, role) of the field that was typed into last
        self._no_look = ""  # why the screen couldn't be looked at (the last one said)

    def _look(self) -> tuple[bytes, tuple[float, float], Any] | None:
        """The window's image for Jev, the factor that turns Box fractions into the full image, and the full image;
        None if it can't be had."""
        snap = getattr(self.obs, "snapshot", None)
        why = ("" if self.visual else "the image request was refused in this run") or \
              ("" if callable(snap) else "this observer can't take screenshots") or \
              ("" if getattr(self.decider, "supports_images", False)
               else "no visual decision (no TypeSafe key, [decider] jev_images off, or Jev refused the image)")
        img = None
        if not why:
            try:
                img = snap()
            except Exception as e:  # noqa: BLE001 - no screenshot: carry on without images
                why = f"could not take a screenshot: {e}"
            else:
                why = "" if img is not None else "could not capture the foreground window"
        if why:
            if why != self._no_look:  # don't repeat the same warning at every step
                self.emit(f"not looking at the screen; continuing with the accessibility tree only: {why}")
                self._no_look = why
            return None
        return prepare_image(img), padded_fraction(img.size), img

    def _zoom(self, goal: str, img: Any, box: tuple[float, float, float, float]) -> tuple[float, float, float] | None:
        """Crop the area around the box at full resolution and ask Jev again, close up. On a wide screen (3440x1440) the
        whole window shrunk to 1568 pixels makes the text unreadable, and "is it there?" stayed low even when Box pointed
        roughly at the right place. (is it there?, x, y) in window fractions; None if it fails."""
        l, t, r, b = box
        w, h = img.size
        hw, hh = max((r - l) * 1.5, ZOOM_SPAN[0] / 2), max((b - t) * 1.5, ZOOM_SPAN[1] / 2)
        cx, cy = min(max((l + r) / 2, hw), 1 - hw), min(max((t + b) / 2, hh), 1 - hh)
        x0, y0, x1, y1 = max(0.0, cx - hw), max(0.0, cy - hh), min(1.0, cx + hw), min(1.0, cy + hh)
        crop = img.crop((int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)))
        try:
            d = self.decider.decide(
                {"goal": goal, "screen": ZOOM_REF, "note": "`screen` is a zoomed-in part of the window"},
                {"target_visible": Noul(TARGET_VISIBLE), "target": Box(TARGET)}, images={ZOOM_REF: prepare_image(crop)})
        except DeciderError as e:
            self.emit(f"could not look closer: {e}")
            return None
        zb = d["target"].value
        sx, sy = padded_fraction(crop.size)
        fx = x0 + (zb["left"] + zb["right"]) / 2 * sx * (x1 - x0)
        fy = y0 + (zb["top"] + zb["bottom"]) / 2 * sy * (y1 - y0)
        return d["target_visible"].value, min(1.0, fx), min(1.0, fy)

    def run(self, goal: str, max_steps: int = 25, inputs: dict[str, str] | None = None) -> ReflexResult:
        """Legacy element-list loop (`alice reflex` uses ScreenAgent). Stops at once on the double-Esc kill switch."""
        from alice.reflex.verify import ActionOutcome, unverified, verified
        if hasattr(self.obs, "goal"):
            self.obs.goal = goal  # so the window frame filter knows goals like "close"
        log: list[str] = []
        typed: set[int] = set()
        last_keys: list[str] = []
        ob = Observation("", "", [])
        # Post-action verification (issue #1362): the outcome of the last gated action, judged on the next observation
        # (observer read-back and/or a change in the observation). "done" is never returned on top of an unverified step.
        last_outcome: ActionOutcome | None = None
        last_mutating = False
        pending: tuple[str, tuple, ActionOutcome | None] | None = None
        for step in range(1, max_steps + 1):
            if global_kill_switch.aborted:  # double Esc kill switch (#1378)
                return self._aborted_result(step - 1, log, ob)
            try:
                ob = self.obs.observe()
            except Exception as e:  # noqa: BLE001
                return ReflexResult("error", step - 1, f"observation error: {e}", log)
            if pending is not None:
                pkey, before_sig, obs_outcome = pending
                pending = None
                changed = _obs_sig(ob) != before_sig
                if obs_outcome is not None and obs_outcome.verified:
                    outcome = obs_outcome
                elif obs_outcome is not None and obs_outcome.failed:
                    outcome = obs_outcome
                elif changed:
                    outcome = verified(pkey, f"the screen changed after {pkey}")
                elif obs_outcome is not None and obs_outcome.unverified:
                    outcome = unverified(pkey, f"{obs_outcome.evidence}; the screen did not change")
                elif obs_outcome is not None:
                    outcome = obs_outcome
                else:
                    outcome = unverified(pkey, f"the screen did not change after {pkey} and nothing confirmed it")
                last_outcome, last_mutating = outcome, True
                if not outcome.verified:
                    log.append(f"   ({outcome.status}) {outcome.evidence}")
            cands = rank(ob.elements, goal, self.max_cands, typed)
            options: dict[str, str] = {}
            by_key: dict[str, Element] = {}
            for el in cands:
                key = f"{'type' if el.editable else 'click'}_{el.id}"
                options[key] = f"{'Type into' if el.editable else 'Click'} {el.describe()}"
                by_key[key] = el
            options.update(SPECIAL)
            look = self._look()
            t0 = time.monotonic()
            d = None
            if look is not None:
                # One request asks both for the next step and "is there something to click on screen, where?" (a speculative
                # question: its answer is used only if click_on_screen is picked).
                state = {"goal": goal, "window": f"{ob.title} | {ob.location}", "screen": SCREEN_REF,
                         "recent_actions": log[-8:]}
                try:
                    d = self.decider.decide(state, {
                        "next": Choice("Which single next action moves closest to `goal`?",
                                       {**options, VISUAL_KEY: VISUAL_OPTION}),
                        "done": Noul("Looking at `screen` and `recent_actions`, is `goal` already fully achieved?"),
                        "target_visible": Noul(TARGET_VISIBLE),
                        "target": Box(TARGET),
                    }, images={SCREEN_REF: look[0]})
                except DeciderError as e:
                    self.visual = False
                    self.emit(f"no visual decision; continuing without the image: {e}")
            if d is None:
                state = (
                    f"GOAL: {goal}\nSCREEN: {ob.title} | {ob.location}\n"
                    f"ELEMENTS: {len(ob.elements)} on screen, {len(cands)} shown as options\n"
                    "RECENT ACTIONS (oldest first):\n" + ("\n".join(log[-8:]) or "(none yet)")
                )
                try:
                    d = self.decider.decide(state, {
                        "next": Choice("Which single next action moves closest to the GOAL?", options),
                        "done": Noul("Looking at the SCREEN and RECENT ACTIONS, is the GOAL already fully achieved?"),
                    })
                except DeciderError as e:
                    return ReflexResult("error", step - 1, f"decision engine error: {e}", log, ob.title, ob.location)
            nxt, done = d["next"], d["done"]
            tv = d.answers.get("target_visible")
            seen_on_screen = tv.value if tv is not None else None
            self.emit(f"[{step}] {nxt.value} (confidence {nxt.confidence:.2f}, done? {done.value:.2f}"
                      + (f", on screen? {seen_on_screen:.2f}" if seen_on_screen is not None else "")
                      + f") {(time.monotonic() - t0) * 1000:.0f} ms via {d.engine}"
                      + (" [visual]" if seen_on_screen is not None else " [text]"))

            if done.value >= 0.85 or nxt.value == "done":
                if last_mutating and last_outcome is not None and not last_outcome.verified:
                    # Zero false-done (issue #1362): the goal looks reached but the last mutating step was not confirmed.
                    why = (f"the goal looks done, but the last action was not confirmed ({last_outcome.status}): "
                           f"{last_outcome.evidence}")
                    log.append(f"{step}. not done: {why}")
                    return ReflexResult("failed" if last_outcome.failed else "unverified", step - 1, why, log,
                                        ob.title, ob.location)
                return ReflexResult("done", step - 1, "goal reached", log, ob.title, ob.location)
            if (seen_on_screen is not None and seen_on_screen >= ZOOM_MIN and nxt.value != VISUAL_KEY
                    and (nxt.value == "stuck" or nxt.confidence < self.min_conf)):
                # Not among the options (e.g. a WebView2 window is just "Document" in the tree) but Jev sees the target on
                # screen: click where it sees it instead of giving up.
                self.emit(f"[{step}] no suitable option, but the goal is visible on screen: clicking that place on screen")
                nxt = replace(nxt, value=VISUAL_KEY)
            if nxt.value == "stuck":
                return ReflexResult("needs_help", step - 1, "no suitable option", log, ob.title, ob.location)
            if nxt.value == VISUAL_KEY:
                # Box always returns a box: if "is it on screen?" is low, don't trust the box, leave it to the brain.
                seen = d["target_visible"].value
                b = d["target"].value
                sx, sy = look[1] if look else (1.0, 1.0)
                box = (min(1.0, b["left"] * sx), min(1.0, b["top"] * sy), min(1.0, b["right"] * sx),
                       min(1.0, b["bottom"] * sy))
                fx, fy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
                close = self._zoom(goal, look[2], box) if look is not None and seen >= ZOOM_MIN else None
                if close is not None:
                    self.emit(f"[{step}] close up: there? {close[0]:.2f}, box ({close[1]:.2f}, {close[2]:.2f}) "
                              f"(from afar {seen:.2f}, ({fx:.2f}, {fy:.2f}))")
                    if close[0] >= VISIBLE_MIN:
                        seen, fx, fy = close
                if seen < VISIBLE_MIN:
                    near = f", close up {close[0]:.2f}" if close is not None else ""
                    return ReflexResult("needs_help", step - 1,
                                        f"nothing to click found on screen (there? {seen:.2f}{near})",
                                        log, ob.title, ob.location)
                last_keys.append(f"{VISUAL_KEY}@{fx:.2f},{fy:.2f}")
                if len(last_keys) >= 3 and len(set(last_keys[-3:])) == 1:
                    return ReflexResult("needs_help", step - 1, "clicking the same place again and again",
                                        log, ob.title, ob.location)
                try:
                    self.before("click", goal, "")  # nothing names the place: what is wanted there does
                    self.obs.click_at(fx, fy)
                    log.append(f"{step}. clicked on screen ({fx:.2f}, {fy:.2f}) there? {seen:.2f}")
                except Refused as e:
                    return ReflexResult("stopped", step - 1, str(e), log, ob.title, ob.location)
                except Exception as e:  # noqa: BLE001
                    log.append(f"{step}. click on screen -> ERROR {e}")
                    if abortable_sleep(self.settle, time.sleep, time.monotonic):
                        return self._aborted_result(step, log, ob)
                    continue
                if abortable_sleep(self.settle, time.sleep, time.monotonic):
                    return self._aborted_result(step, log, ob)
                if single_click_goal(goal):
                    return ReflexResult("clicked", step, f"clicked where the goal was seen on screen ({fx:.2f}, {fy:.2f})",
                                        log, ob.title, ob.location)
                pending = (VISUAL_KEY, _obs_sig(ob), None)  # a pixel click counts only if the observation changes
                continue
            if nxt.confidence < self.min_conf and not _named_in_goal(nxt.value, by_key, ob.elements, goal):
                return ReflexResult("needs_help", step - 1,
                                    f"low confidence ({nxt.confidence:.2f}) - '{options.get(nxt.value, nxt.value)}'",
                                    log, ob.title, ob.location)
            el = by_key.get(nxt.value)
            if el is not None and login_text(f"{el.label} {el.value}", goal):
                # Signing in is the user's job (see LOGIN_RX): don't try to type a number on a signed-out site.
                return ReflexResult("needs_login", step - 1, f"sign-in screen: '{el.label[:60]}' asks for the user's "
                                    "sign-in", log, ob.title, ob.location)
            last_keys.append(nxt.value)
            if len(last_keys) >= 3 and len(set(last_keys[-3:])) == 1:
                return ReflexResult("needs_help", step - 1, f"the same action keeps repeating: {nxt.value}",
                                    log, ob.title, ob.location)

            try:
                entry = self._act(nxt.value, by_key, goal, inputs or {}, typed, options)
            except Refused as e:
                return ReflexResult("stopped", step - 1, str(e), log, ob.title, ob.location)
            except Exception as e:  # noqa: BLE001
                log.append(f"{step}. {nxt.value} -> ERROR {e}")  # model-facing (the report): English, was "HATA"
                pending = None
                if global_kill_switch.aborted:
                    return self._aborted_result(step - 1, log, ob)
                continue
            log.append(f"{step}. {entry}")
            if needs_gate(nxt.value):
                o = getattr(self.obs, "last_outcome", None)
                pending = (nxt.value, _obs_sig(ob), o if isinstance(o, ActionOutcome) else None)
            else:
                pending = None
            if abortable_sleep(self.settle, time.sleep, time.monotonic):
                return self._aborted_result(step, log, ob)
        return ReflexResult("max_steps", max_steps, "the step limit ran out", log, ob.title, ob.location)

    @staticmethod
    def _aborted_result(step: int, log: list[str], ob: Observation) -> ReflexResult:
        """The global double-Esc kill switch fired (#1378): the loop stops right here, no further action is taken."""
        log.append("KILL SWITCH: aborted by the user (double Esc)")
        return ReflexResult("aborted", max(0, step), "aborted by the user (double Esc kill switch)", log, ob.title,
                            ob.location)

    def _act(self, key: str, by_key: dict[str, Element], goal: str, inputs: dict[str, str],
             typed: set[int], options: dict[str, str]) -> str:
        if key == "scroll_down":
            self.obs.scroll(True)
        elif key == "scroll_up":
            self.obs.scroll(False)
        elif key == "back":
            self.obs.back()
        elif key == "press_enter":
            self.before("key", *self._into)  # what was typed into last: Enter sends in a message field
            self.obs.press_enter()
        elif key.startswith("click_"):
            self.before("click", by_key[key].label, getattr(by_key[key], "role", ""))
            self.obs.click(by_key[key].id)
        elif key.startswith("type_"):
            el = by_key[key]
            text = self._text_for(el, goal, inputs)
            self.before("type", el.label, getattr(el, "role", ""))
            self.obs.type(el.id, text, submit=False)
            self._into = (el.label, getattr(el, "role", ""))
            typed.add(el.id)
            return f"{options[key]} <- '{text}'"
        return options.get(key, key)

    def _text_for(self, el: Element, goal: str, inputs: dict[str, str]) -> str:
        label = el.label.lower()
        for k, v in inputs.items():
            if k.lower() in label:
                return v
        if len(inputs) == 1:
            return next(iter(inputs.values()))
        if self.text_writer is None:
            raise DeciderError("no text generator")
        return self.text_writer(goal, el.describe())


def make_text_writer(router) -> Callable[[str, str], str]:
    """System One doesn't write text, so the fast LLM writes the text to type."""

    def write(goal: str, field_desc: str) -> str:
        res = router.chat("fast", [
            {"role": "system", "content": "Return ONLY the exact text to type into the field. No quotes, no "
             "explanation. If the goal asks for several lines (a list, numbers one under another), put each on its "
             "own line."},
            {"role": "user", "content": f"Goal: {goal}\nField: {field_desc}\nText to type:"},
        ], temperature=0, max_tokens=400)
        return clean_typed(res.text)

    return write


def clean_typed(text: str) -> str:
    """The text the model will type: quotes and code fences are removed, lines are kept. Only the first line was taken:
    with the goal "write 1 to 10 one under the other", "1, Enter" was typed for 20 steps."""
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        t = t.rsplit("```", 1)[0]
    return t.strip().strip('"').strip("'")
