"""System → Core: background ALICE and voice assistant without requiring the command line.

`alice core status|install|uninstall|mode`, `alice voice on|off|test|status` become buttons here. Core is a separate
process: start with start_detached, stop with ~/.alice/core-stop request (core shuts down within one second;
if an older version does not recognize this request, the process is terminated).
"""

from __future__ import annotations

import importlib.util
import os
import threading
import time
from typing import Any, Callable

from alice.config import alice_home
from alice.i18n import _
from alice.core import service

MODES = ("auto", "normal", "dev", "flight", "quiet")
STOP_WAIT = 15.0  # terminate process if core does not shut down within this period
OPTIONAL = (("sounddevice", "microphone and sound playback"), ("pynput", "push-to-talk and shortcuts"),
            ("webrtcvad", "better speech detection"), ("faster_whisper", "local Whisper (if there is no Groq)"),
            ("openwakeword", "local 'Hey Alice'"), ("sherpa_onnx", "answer only your voice"),
            ("pystray", "tray icon"))
# What pip installs for each of them (the import name isn't always the package's): Core's Install button (#1158)
PIP_NAMES = {"sounddevice": "sounddevice", "pynput": "pynput", "webrtcvad": "webrtcvad-wheels",
             "faster_whisper": "faster-whisper", "openwakeword": "openwakeword", "sherpa_onnx": "sherpa-onnx",
             "pystray": "pystray"}


def pip_install(package: str, say: Callable[[str], None] = lambda _line: None) -> int:
    """pip install one package into ALICE's own Python, with the versions the installer was tested with if it has
    them (features.pip_command does the same for the extras)."""
    from alice import features

    cmd = [features._python(), "-m", "pip", "install", "--disable-pip-version-check"]
    if (features.ROOT / "constraints.txt").is_file():
        cmd += ["-c", str(features.ROOT / "constraints.txt")]
    return features.run_streaming(cmd + [package], say)


def _events(limit: int = 12) -> list[dict[str, Any]]:
    from alice.core.store import Store

    try:
        with Store() as st:
            evs = st.events(limit=limit)
    except Exception:  # noqa: BLE001 - database locked/corrupt: still open the panel
        return []
    return [{"ts": e.ts, "kind": e.kind, "title": e.title, "body": e.body[:300], "severity": e.severity} for e in evs]


def _wait_lock_released(pid: Any, sleep: Callable[[float], None], timeout: float = 15.0) -> None:
    """The state file is deleted when the loop ends, but the process lives for a few more seconds (while voice,
    HUD, app server shut down) and holds the core.pid lock. Meanwhile, a newly started core would say "already running"
    and exit silently: ALICE remained completely shut down after "Restart"."""
    import psutil

    lock = alice_home() / "core.pid"
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            held = lock.read_text().strip() == str(pid)
        except OSError:
            return
        if not held or not pid or not psutil.pid_exists(int(pid)):
            return
        sleep(0.3)


def stop_core(wait: float = STOP_WAIT, sleep: Callable[[float], None] = time.sleep) -> bool:
    """Stop the running core. True if stopped."""
    import psutil

    st = service.read_state()
    if not st.get("running"):
        # A core that is closing has already deleted its state file but still holds the lock: a core started now
        # would see it and end, and ALICE stayed closed.
        holder = service.lock_holder()
        if holder is None:
            return True
        _wait_lock_released(holder, sleep)
        return service.lock_holder() is None
    service.request_stop()
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if not service.read_state().get("running"):
            _wait_lock_released(st.get("pid"), sleep)
            return True
        sleep(0.3)
    try:  # older version does not recognize core-stop: terminate process
        p = psutil.Process(int(st["pid"]))
        p.terminate()
        p.wait(5)
    except (psutil.Error, KeyError, ValueError, TypeError):
        pass  # not running or already gone
    try:
        service.state_path().unlink()
    except OSError:
        pass  # already gone
    service.release_lock_of(st.get("pid"))
    try:
        service.stop_path().unlink()
    except OSError:
        pass  # already gone
    return True


class MicTest:
    """Listen for 5 seconds, show level live, then transcribe what is heard (`alice voice test`)."""

    def __init__(self, cfg: Any, mic: Callable[[], Any] | None = None, stt: Callable[[Any], Any] | None = None,
                 seconds: float = 5.0):
        self.cfg = cfg
        self.make_mic = mic
        self.make_stt = stt
        self.seconds = seconds
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._s: dict[str, Any] = {"state": "idle", "level": 0.0, "peak": 0.0, "left": 0.0, "text": "", "engine": "",
                                   "message": ""}

    def _set(self, **kw: Any) -> None:
        with self._lock:
            self._s.update(kw)

    def view(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._s)

    def start(self) -> dict[str, Any]:
        if self._thread is not None and self._thread.is_alive():
            return {"ok": False, "error": _("a test is running")}
        self._set(state="listening", level=0.0, peak=0.0, left=self.seconds, text="", engine="", message="")
        self._thread = threading.Thread(target=self._run, daemon=True, name="alice-mic-test")
        self._thread.start()
        return {"ok": True}

    def _run(self) -> None:
        from alice.voice.audio import Audio, Microphone, rms

        try:
            mic = (self.make_mic or Microphone)()
        except ModuleNotFoundError as e:
            self._set(state="error", message=_("{name} is not installed", name=e.name or "sounddevice"))
            return
        except Exception as e:  # noqa: BLE001
            self._set(state="error", message=_("could not open the microphone: {error}", error=e))
            return
        frames: list[bytes] = []
        peak = 0.0
        try:
            with mic:
                t0 = time.monotonic()
                while (left := self.seconds - (time.monotonic() - t0)) > 0:
                    f = mic.read()
                    frames.append(f)
                    lvl = rms(f)
                    peak = max(peak, lvl)
                    self._set(level=round(min(1.0, lvl * 6), 3), peak=round(peak, 4), left=round(left, 1))
        except Exception as e:  # noqa: BLE001
            self._set(state="error", message=_("could not read the microphone: {error}", error=e))
            return
        self._set(state="transcribing", level=0.0, left=0.0)
        if peak < 0.004:
            self._set(state="done", message=_("no sound from the microphone: is the right microphone selected in the Windows sound settings, "
                                              "and is it muted?"))
            return
        from alice.voice.stt import make_stt

        try:
            stt = (self.make_stt or make_stt)(self.cfg)
            text = stt.transcribe(Audio(b"".join(frames), 16000))
            self._set(state="done", text=text, engine=str(getattr(stt, "last", "") or ""),
                      message="" if text.strip() else _("sound came in but no speech was understood"))
        except Exception as e:  # noqa: BLE001 - STTError or any engine/router error: never leave "transcribing"
            self._set(state="done", message=_("could not transcribe: {error}", error=e))


class SystemPanel:
    def __init__(self, cfg: Any, restart_core: Callable[[], bool] | None = None):
        """restart_core: restarts the core using its own path if the app is inside the core (True if started)."""
        self.cfg = cfg
        self.mic_test = MicTest(cfg)
        self.restart_core = restart_core
        self._busy = ""  # ongoing core operation (starting / stopping / installing a package)
        self.installed = {"name": "", "ok": True, "error": ""}  # the last package install: Core says how it went
        self._lock = threading.Lock()

    def _restart_in_core(self) -> bool:
        """If the app is running in the core's own process, stop+start cannot be used: stop_core kills this process
        and start_detached never gets reached (Restart, voice assistant, or phone button was shutting ALICE down
        completely). In that case, core uses its own restart path."""
        st = service.read_state()
        if not st.get("running") or str(st.get("pid")) != str(os.getpid()) or self.restart_core is None:
            return False
        return bool(self.restart_core())

    def view(self) -> dict[str, Any]:
        from alice.voice.audio import input_names, mic_available

        st = service.read_state()
        v = self.cfg.data.get("voice", {})
        stt = []
        try:
            from alice.voice.stt import make_stt

            stt = [e.name for e in make_stt(self.cfg).engines]
        except Exception:  # noqa: BLE001
            pass
        return {
            "core": {"running": bool(st.get("running")), "pid": st.get("pid"), "mode": st.get("mode"),
                     "forced": st.get("forced"), "voice": st.get("voice"), "busy": self._busy,
                     "autostart": service.autostart_path().exists()},
            "voice": {"enabled": bool(v.get("enabled")), "mic": mic_available(), "inputs": input_names(), "stt": stt,
                      "wake_phrase": bool(v.get("wake_phrase", True)), "ptt_key": str(v.get("ptt_key", "") or "")},
            "packages": [{"name": m, "why": _(why), "ok": importlib.util.find_spec(m) is not None} for m, why in OPTIONAL],
            "installed": dict(self.installed),
            "events": _events(),
            "modes": list(MODES),
        }

    def _background(self, label: str, fn: Callable[[], None]) -> dict[str, Any]:
        with self._lock:
            if self._busy:
                return {"ok": False, "error": _("{job}, please wait", job=self._busy)}
            self._busy = label

        def run() -> None:
            try:
                fn()
            finally:
                self._busy = ""

        threading.Thread(target=run, daemon=True, name="alice-core-action").start()
        return {"ok": True}

    def action(self, action: str, d: dict[str, Any]) -> dict[str, Any]:
        from alice.config import set_config_value

        if action == "start":
            return self._background(_("starting"), lambda: (service.start_detached(), time.sleep(3)))
        if action == "stop":
            return self._background(_("stopping"), stop_core)
        if action == "restart":
            if self._restart_in_core():
                return {"ok": True, "restarting": True}
            return self._background(_("restarting"),
                                    lambda: (stop_core(), service.start_detached(), time.sleep(3)))
        if action == "autostart":
            if d.get("on"):
                try:
                    service.install_autostart()
                except Exception as e:  # noqa: BLE001
                    return {"ok": False, "error": _("could not install: {error}", error=e)}
            else:
                service.uninstall_autostart()
            return {"ok": True}
        if action == "free_memory":  # measure false: another process of ALICE asks, and measures all of them itself
            from alice import give_back

            return {"ok": True, **(give_back.free_unused() if d.get("measure", True) else give_back.release_here())}
        if action == "mode":
            mode = str(d.get("mode", ""))
            if mode not in MODES:
                return {"ok": False, "error": _("unknown mode: {mode}", mode=mode)}
            service.force_mode(None if mode == "auto" else mode)
            return {"ok": True}
        if action == "quiet":
            # Do not disturb on the phone: turning it off brings back the mode that was there before, so a mode picked
            # by hand (Development, Flight...) isn't lost to Automatic (#1149).
            before = alice_home() / "core-before-quiet"
            if d.get("on"):
                cur = service.force_path().read_text(encoding="utf-8").strip() if service.force_path().exists() else ""
                if cur != "quiet":
                    before.parent.mkdir(parents=True, exist_ok=True)
                    before.write_text(cur, encoding="utf-8")
                service.force_mode("quiet")
                return {"ok": True, "mode": "quiet"}
            prev = before.read_text(encoding="utf-8").strip() if before.exists() else ""
            before.unlink(missing_ok=True)
            prev = prev if prev in MODES and prev not in ("quiet", "auto") else ""
            service.force_mode(prev or None)
            return {"ok": True, "mode": prev or "auto"}
        if action == "voice":
            on = bool(d.get("on"))
            self.cfg.data.setdefault("voice", {})["enabled"] = on
            set_config_value("voice", "enabled", on)
            # Voice assistant is inside core: core restarts to take effect (starts when enabling if stopped).
            running = service.read_state().get("running")
            if not running and not on:
                return {"ok": True}
            if running and self._restart_in_core():
                return {"ok": True, "restarting": True}
            return self._background(_("restarting") if running else _("starting"),
                                    lambda: (stop_core(), service.start_detached(), time.sleep(3)))
        if action == "mic_test":
            return self.mic_test.start()
        if action == "install":
            name = str(d.get("name", ""))
            if name not in PIP_NAMES:  # only the optional packages Core lists, never a name the page made up
                return {"ok": False, "error": _("unknown package: {name}", name=name)}
            return self._background(_("installing {name}", name=name), lambda: self._install(name))
        return {"ok": False, "error": _("unknown action: {action}", action=action)}

    def _install(self, name: str) -> None:
        lines: list[str] = []
        try:
            code = pip_install(PIP_NAMES[name], lines.append)
        except Exception as e:  # noqa: BLE001 - no pip, a broken venv: say so on Core
            code, lines = 1, [str(e)]
        importlib.invalidate_caches()
        ok = code == 0 and importlib.util.find_spec(name) is not None
        err = "" if ok else next((x for x in reversed(lines) if x.lower().startswith("error")), lines[-1] if lines else "")
        self.installed = {"name": name, "ok": ok, "error": err[:200]}
