"""Optional features: what each one needs, whether it is installed, and installing it from the app.

The Windows installer only sets up ALICE itself and the app window. Voice, computer control, the browser, the
background core and the rest are optional: the first-run wizard and the features dialog (Settings → System → Core →
Manage features) install the ones a person picks, with pip in the background, and show the progress.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
WIN = os.name == "nt"


@dataclass(frozen=True)
class Feature:
    id: str
    extras: tuple[str, ...]        # pyproject extras to install
    modules: tuple[str, ...]       # importable when installed (all of them)
    size_mb: int                   # rough download size, shown on the card
    title: dict[str, str] = field(default_factory=dict)
    text: dict[str, str] = field(default_factory=dict)
    needs: tuple[str, ...] = ()    # other features this one builds on
    windows_only: bool = False
    recommended: bool = False
    flag: tuple[str, str] | None = None  # config switch that must also be on, e.g. ("phone", "enabled")
    # Removing: a feature with a switch is just turned off; one without has these pip packages uninstalled.
    packages: tuple[str, ...] = ()


FEATURES: tuple[Feature, ...] = (
    # Voice runs in the background core, and the default [voice] config needs local Whisper (faster-whisper, in the
    # voice extra): picking Voice used to leave both out and "Hey Alice" never worked (#1189).
    Feature("voice", ("voice",), ("sounddevice", "edge_tts", "webrtcvad", "pynput", "av", "websockets", "sherpa_onnx",
                                  "faster_whisper"), 150,
            {"en": "Voice", "tr": "Ses"},
            {"en": "Talk to ALICE: \"Hey Alice\", push-to-talk and spoken replies. Hears \"Hey Alice\" on this PC.",
             "tr": "ALICE ile konuş: \"Hey Alice\", bas-konuş ve sesli cevaplar. \"Hey Alice\"i bu bilgisayarda duyar."},
            needs=("core",), recommended=True, flag=("voice", "enabled")),
    Feature("computer", ("computer",), ("mss", "pyautogui"), 40,
            {"en": "Computer control", "tr": "Bilgisayar kontrolü"},
            {"en": "Screenshots, mouse and keyboard, app windows. Also needed for the game and flight coach.",
             "tr": "Ekran görüntüsü, fare ve klavye, uygulama pencereleri. Oyun ve uçuş koçu için de gerekir."},
            recommended=True, packages=("mss", "pyautogui", "pyperclip", "pygetwindow", "pywinauto")),
    Feature("browser", ("browser",), ("playwright",), 60,
            {"en": "Browser automation", "tr": "Tarayıcı otomasyonu"},
            {"en": "ALICE opens pages, fills forms and reads sites in its own browser window.",
             "tr": "ALICE kendi tarayıcı penceresinde sayfa açar, form doldurur, siteleri okur."}, recommended=True,
            packages=("playwright",)),
    Feature("core", ("core",), ("pystray",), 5,
            {"en": "Background core", "tr": "Arka plan çekirdeği"},
            {"en": "Runs in the tray: notifications, scheduled tasks, \"Hey Alice\" and system warnings, "
                   "starting when you sign in.",
             "tr": "Tepside çalışır: bildirimler, zamanlanmış görevler, \"Hey Alice\" ve sistem uyarıları; "
                   "oturum açınca başlar."}, recommended=True, flag=("core", "autostart")),
    Feature("phone", ("home",), ("websockets",), 5,
            {"en": "Phone app", "tr": "Telefon uygulaması"},
            {"en": "Chat, notifications and remote control from your Android phone on the same Wi-Fi.",
             "tr": "Aynı Wi-Fi'daki Android telefondan sohbet, bildirim ve uzaktan kontrol."}, needs=("core",),
            flag=("phone", "enabled")),
)
BY_ID = {f.id: f for f in FEATURES}


def _switch_on(flag: tuple[str, str], cfg: Any) -> bool:
    if flag == ("core", "autostart"):  # the core has no config switch: on when it starts at sign-in or is running
        from alice.core import service

        return service.autostart_path().exists() or bool(service.read_state().get("running"))
    return bool(cfg.data.get(flag[0], {}).get(flag[1]))


def installed(f: Feature, cfg: Any = None) -> bool:
    """Packages importable and, when given a config, the feature's switch on (voice and the phone are off until
    turned on, and the phone shares voice's packages)."""
    if not all(importlib.util.find_spec(m) is not None for m in f.modules):
        return False
    if cfg is not None and f.flag is not None:
        return _switch_on(f.flag, cfg)
    return True


# ---------------------------------------------------------------------------------------------------- wizard state
def _state_path() -> Path:
    from alice.config import alice_home

    return alice_home() / "setup.json"


def wizard_state() -> dict[str, Any]:
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def set_wizard_state(**changes: Any) -> dict[str, Any]:
    data = {**wizard_state(), **changes}
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return data


# ---------------------------------------------------------------------------------------------------- install
def _python() -> str:
    """The venv's console python: under pythonw, pip output goes nowhere and its children open windows (#1073)."""
    from alice import runtime

    return str(runtime.console_python())


def pip_command(extras: list[str]) -> list[str]:
    from alice import deps  # its own source, never the bare name (deps.install_line)

    spec = ",".join(sorted(set(extras)))
    target = f"{ROOT}[{spec}]" if (ROOT / "pyproject.toml").exists() else f"alice-harness[{spec}] @ git+{deps.SOURCE}"
    cmd = [_python(), "-m", "pip", "install", "--disable-pip-version-check"]
    # An install from ALICE-Setup.exe carries the versions it was tested with (uv.lock): features added later get
    # those too, not whatever is newest that day.
    if (ROOT / "constraints.txt").is_file():
        cmd += ["-c", str(ROOT / "constraints.txt")]
    return cmd + (["-e", target] if (ROOT / "pyproject.toml").exists() else [target])


def has_system_browser() -> bool:
    if not WIN:
        return any(shutil.which(b) for b in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"))
    pf, pf86 = os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")
    local = os.environ.get("LOCALAPPDATA", "")
    return any(Path(p).exists() for p in (
        rf"{pf}\Google\Chrome\Application\chrome.exe", rf"{pf86}\Google\Chrome\Application\chrome.exe",
        rf"{local}\Google\Chrome\Application\chrome.exe", rf"{pf86}\Microsoft\Edge\Application\msedge.exe",
        rf"{pf}\Microsoft\Edge\Application\msedge.exe"))


def with_needs(ids: list[str]) -> list[str]:
    """The picked features plus what they build on, in catalog order, unknown ids dropped."""
    want: set[str] = set()

    def add(i: str) -> None:
        f = BY_ID.get(i)
        if f is None or i in want:
            return
        want.add(i)
        for n in f.needs:
            add(n)

    for i in ids:
        add(i)
    return [f.id for f in FEATURES if f.id in want]


def with_dependents(ids: list[str]) -> list[str]:
    """Features to remove: the picked ones plus everything built on them (no core means no voice and no phone)."""
    out = set(i for i in ids if i in BY_ID)
    changed = True
    while changed:
        changed = False
        for f in FEATURES:
            if f.id not in out and any(n in out for n in f.needs):
                out.add(f.id)
                changed = True
    return [f.id for f in FEATURES if f.id in out]


Runner = Callable[[list[str], Callable[[str], None]], int]


# ---------------------------------------------------------------------------------------------------- voice models
def has_nvidia() -> bool:
    """An NVIDIA card the local Whisper models can run on (the same test the voice installer uses)."""
    if shutil.which("nvidia-smi") is None:
        return False
    try:
        return subprocess.run(["nvidia-smi", "-L"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def voice_models(cfg: Any, gpu: bool | None = None, groq_key: bool | None = None) -> list[str]:
    """The Whisper models the [voice] config loads, so setup downloads them and not the first "Hey Alice" (#1189).

    Always the "Hey Alice" check (wake_local). Without a Groq key the local Whisper is the speech recognition, so its
    model too (stt_cpu_model, or the "local:" model on a graphics card). On an NVIDIA card the GPU versions."""
    v = (cfg.data.get("voice", {}) if cfg is not None else {}) or {}
    if gpu is None:
        gpu = has_nvidia()
    if groq_key is None:
        env = (cfg.data.get("providers", {}).get("groq", {}).get("api_key_env") if cfg is not None else None)
        groq_key = bool(os.environ.get(str(env or "GROQ_API_KEY"), "").strip())
    stt = [str(r) for r in v.get("stt", ["groq:whisper-large-v3-turbo", "local:large-v3-turbo"])]
    local_stt = next((r.partition(":")[2] or "large-v3-turbo" for r in stt if r.partition(":")[0] == "local"), "")
    groq_first = any(r.partition(":")[0] == "groq" for r in stt) and groq_key
    names = [str(v.get("wake_local", "base") or "")]
    if gpu:
        names.append(str(v.get("wake_local_gpu", "small") or ""))
    if local_stt and not groq_first:
        names.append(str(v.get("stt_cpu_model", "small") or ""))
        if gpu:
            names.append(local_stt)
    out: list[str] = []
    for n in names:
        if n and n not in out:
            out.append(n)
    return out


def download_command(model: str) -> list[str]:
    """Fetch one Whisper model into the cache WhisperModel(name) reads (Hugging Face), in ALICE's own Python."""
    script = ("import sys; from faster_whisper import download_model; download_model(sys.argv[1]); "
              "print('Successfully downloaded Whisper ' + sys.argv[1])")
    return [_python(), "-c", script, model]


def sound_check_command() -> list[str]:
    """sounddevice needs the PortAudio library from the system on Linux; pip can't install it."""
    return [_python(), "-c", "import sounddevice"]


PORTAUDIO_HINT = {"en": "PortAudio is missing, so the microphone can't be used. Install it, then try again: "
                        "sudo apt install libportaudio2 (Fedora: sudo dnf install portaudio, Arch: sudo pacman -S "
                        "portaudio)"}




def run_streaming(cmd: list[str], say: Callable[[str], None]) -> int:
    flags = subprocess.CREATE_NO_WINDOW if WIN else 0
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                         errors="replace", creationflags=flags)
    assert p.stdout is not None
    for line in p.stdout:
        line = line.strip()
        # pip prints a lot; keep the lines that say what is happening.
        if line.startswith(("Collecting", "Downloading", "Installing", "Successfully", "Uninstalling", "ERROR",
                            "error")):
            say(line[:200])
    return p.wait()


class Installer:
    """One background install at a time; the app polls view()."""

    def __init__(self, runner: Runner = run_streaming,
                 after: Callable[[list[str], dict[str, Any]], list[str]] | None = None,
                 turn_off: Callable[[list[str]], list[str]] | None = None,
                 models: Callable[[], list[str]] | None = None):
        # models: the Whisper models voice needs (voice_models with the app's config); downloaded with voice.
        self.runner, self.after, self.turn_off, self.models = runner, after, turn_off, models
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.s: dict[str, Any] = {"state": "idle", "lines": [], "ids": [], "done": [], "error": ""}

    def view(self) -> dict[str, Any]:
        with self._lock:
            return {**self.s, "lines": list(self.s["lines"][-14:])}

    def _say(self, line: str) -> None:
        with self._lock:
            self.s["lines"].append(line)

    def start(self, ids: list[str], opts: dict[str, Any] | None = None,
              remove: list[str] | None = None) -> dict[str, Any]:
        remove = with_dependents(remove or [])
        ids = [i for i in with_needs(ids) if i not in remove]
        if not ids and not remove:
            return {"ok": False, "error": "no feature picked"}
        # Checked and claimed under the lock: two clicks (or two app windows) arriving together both saw no running
        # thread and started two pip processes on the same environment.
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return {"ok": False, "error": "an install is already running"}
            self.s = {"state": "running", "lines": [], "ids": ids, "remove": remove, "done": [], "removed": [],
                      "error": "", "started": time.time()}
            self._thread = threading.Thread(target=self._run, args=(ids, opts or {}, remove), daemon=True,
                                            name="alice-features")
            self._thread.start()
        return {"ok": True, "ids": ids, "remove": remove}

    def _run(self, ids: list[str], opts: dict[str, Any], remove: list[str] | None = None) -> None:
        try:
            if remove:
                self._remove(remove)
            if not ids:
                with self._lock:
                    self.s.update(state="done")
                return
            todo = [BY_ID[i] for i in ids if not installed(BY_ID[i])]
            extras = [e for f in todo for e in f.extras]
            if extras:
                self._say("pip install " + ", ".join(sorted(set(extras))))
                code = self.runner(pip_command(extras), self._say)
                if code != 0:
                    raise RuntimeError(f"pip exited with code {code}")
                importlib.invalidate_caches()
            if "browser" in ids and not has_system_browser():
                self._say("no Chrome or Edge found: downloading Chromium for the browser tools")
                if self.runner([_python(), "-m", "playwright", "install", "chromium"], self._say) != 0:
                    self._say("Chromium download failed; browser tools will retry when first used")
            missing = [i for i in ids if not installed(BY_ID[i])]
            errors = ["not importable after install: " + ", ".join(missing)] if missing else []
            if "voice" in ids and "voice" not in missing:
                problem = self._voice_ready()
                if problem:
                    missing.append("voice")
                    errors.append(problem)
            if self.after is not None and not missing:
                for line in self.after(ids, opts):  # turn the features on: core autostart, voice, phone
                    self._say(line)
            with self._lock:
                self.s["done"] = [i for i in ids if i not in missing]
                self.s.update(state="error" if missing else "done", error="; ".join(errors))
        except Exception as e:  # noqa: BLE001 - shown in the app
            with self._lock:
                self.s.update(state="error", error=str(e) or type(e).__name__)

    def _voice_ready(self) -> str:
        """After the packages: can the microphone open (PortAudio on Linux), and the Whisper models voice loads are
        downloaded now, with progress here, instead of on the first "Hey Alice" (#1189). Returns what stops voice."""
        if sys.platform.startswith("linux") and self.runner(sound_check_command(), self._say) != 0:
            self._say(PORTAUDIO_HINT["en"])
            return PORTAUDIO_HINT["en"]
        for model in (self.models() if self.models is not None else []):
            self._say(f"downloading the Whisper model {model} (once; voice uses it to hear you)")
            if self.runner(download_command(model), self._say) != 0:
                # Not fatal: WhisperModel fetches it on first use, as before.
                self._say(f"Whisper {model} could not be downloaded now; voice will fetch it when first used")
        return ""

    def _remove(self, remove: list[str]) -> None:
        """Turn off the switches (voice, phone, core autostart), then uninstall the packages of the others."""
        if self.turn_off is not None:
            for line in self.turn_off(remove):
                self._say(line)
        pkgs = [p for i in remove for p in BY_ID[i].packages]
        if pkgs:
            self._say("pip uninstall " + ", ".join(pkgs))
            if self.runner([_python(), "-m", "pip", "uninstall", "-y", *pkgs], self._say) != 0:
                raise RuntimeError("pip uninstall failed (a file may be in use: close ALICE's other windows and retry)")
            importlib.invalidate_caches()
        with self._lock:
            self.s["removed"] = list(remove)


def catalog(lang: str = "en", cfg: Any = None) -> list[dict[str, Any]]:
    lang = lang if lang in ("en", "tr") else "en"
    out = []
    for f in FEATURES:
        if f.windows_only and not WIN:
            continue
        out.append({"id": f.id, "title": f.title.get(lang, f.id), "text": f.text.get(lang, ""), "size_mb": f.size_mb,
                    "needs": list(f.needs), "recommended": f.recommended, "installed": installed(f, cfg)})
    return out
