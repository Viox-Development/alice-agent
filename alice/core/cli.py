"""Core commands.

  alice core run [--tray] [--once]   run the core (--tray: in system tray)
  alice core install | uninstall     auto-start on login / remove
  alice core status                  is it running, which mode, recent events
  alice core mode <mode|auto>        manually lock mode (normal, dev, flight, quiet) or return to auto
  alice core stats <key> [period]    e.g. alice core stats pc.gpu.temp 1d
  alice rules [list|add "phrase"|rm|on|off <id>]
  alice tasks [list|add "phrase"|rm|run <id>]
  alice feeds [list|--new|--test <name>] feeds that monitor connected services and notify
"""

from __future__ import annotations

import sys
from typing import Any

from rich.console import Console
from rich.markup import escape

from alice.config import load_config
from alice.i18n import _

console = Console(highlight=False)


def _confirm(question: str) -> bool:
    """A yes that was typed. Enter alone is none, and neither is an input that is closed."""
    try:
        return console.input(f"{question} [bold]\\[y/n][/] > ").strip().lower() in ("e", "evet", "y", "yes")
    except EOFError:
        return False


def core_cmd(argv: list[str]) -> int:
    from alice.core import service

    sub = argv[0] if argv else "status"
    if sub == "run":
        from alice import runtime

        if "--once" not in argv and runtime.redirect_core(argv):
            return 0  # started from another Python (e.g. .venv startup shortcut): restarted with registered Python
        cfg = load_config()
        if not service.acquire_lock():
            console.print(_("[yellow]the core is already running[/]"))
            return 1
        if "--once" not in argv:
            service.enable_crash_log()
        from alice.decider import Decider
        from alice.providers.router import Router

        router = Router(cfg, background=True)
        from alice import updater

        if updater.boot_check() == "rolled":  # new version crashed repeatedly: rolled back to previous version
            service.release_lock()
            updater.restart(env={"ALICE_RESTARTED": "1"})
        updater.mark_running()  # if code on disk gets newer than this, restart when idle
        updater.watch_health()
        from alice.config import refresh_home

        refresh_home()  # write new key lines from the update into .env
        from alice.safety.killswitch import global_kill_switch, listen
        from alice.tools.computer import _dpi_aware

        _dpi_aware()  # before the tray and the shortcuts open a window: later on Windows no longer takes it
        # Global double-Esc kill switch (#1378): registered before any UI/voice exists so a runaway action loop can
        # always be aborted. A failure is kept in global_kill_switch.problem; live/drive mode refuses to start then.
        if "--once" not in argv:
            listen(cfg)
        if "--once" not in argv:
            import threading

            from alice.modes import own

            threading.Thread(target=own.clean, name="alice-own-clean", daemon=True).start()  # a pointer a crash left on the screen (X11)
        core = service.Core(cfg, decider=Decider.from_config(cfg, router), run_agent=service.make_agent_runner(cfg))
        core.prime()  # is DCS open: voice module chooses whether to use GPU based on this
        announce_update(core, updater)
        from alice import config

        if config.load_problem:
            tell(core, _("Settings"), _("config.toml can't be read, so ALICE runs with the default settings: {error}",
                                        error=config.load_problem))
        if config.wrong_sections:
            tell(core, _("Settings"), _("These settings in config.toml are not written as a section, so ALICE uses the defaults for them: {names}",
                                        names=", ".join(config.wrong_sections)))
        tell_hooks(core, cfg)
        voice = _start_voice(cfg, core) if cfg.data.get("voice", {}).get("enabled") and "--once" not in argv else None
        core.greeter.voice = voice  # allow answering after greeting without saying "Hey Alice"
        if cfg.data.get("voice", {}).get("enabled") and "--once" not in argv:
            core.voice = "listening" if voice is not None else "no-mic"
        if "--once" not in argv:
            _start_browser_ext(cfg)
            from alice import deps

            # Whichever Python it was started from (login .venv, manual system Python), don't leave missing packages
            deps.heal_in_background(lambda s: print(f"[packages] {s}", flush=True))
        hud = _start_hud(cfg, core) if (cfg.data.get("hud", {}) or {}).get("enabled") and "--once" not in argv else None
        if hud is not None:
            from alice.extras import nowplaying
            from alice.hud import views as hud_views

            nowplaying.Watcher(hud_views.now_playing).start()  # briefly show on Island when song changes
        sims = _start_sims(cfg, core, show=_hud_show(hud)) if "--once" not in argv else None
        tl = _start_timeline(cfg, core) if (cfg.data.get("timeline", {}) or {}).get("enabled") and             "--once" not in argv else None
        host = _start_app(cfg, core) if (cfg.data.get("app", {}) or {}).get("in_core", True) and \
            "--once" not in argv else None
        # Desktop app, quick bar, and phone share single app state: all three see the same chat, tools and
        # MCP servers are initialized once.
        windows = _start_windows(host)
        shared = getattr(host, "state", None)
        if voice is not None and shared is not None:
            from alice.voice.assistant import voice_log
            from alice.voice.one_alice import attach

            attach(cfg, voice, shared, log=voice_log)  # [live] one_alice: "Hey Alice" and the bar in one chat (#1643)
        phone = _start_phone(cfg, core, shared) if cfg.data.get("phone", {}).get("enabled") and \
            "--once" not in argv else None
        if phone is not None and shared is not None and host is not None:
            host.publish()  # phone changed the shared state key: desktop address also changed
        # with [quick] off too: ALICE Live's shortcut and its hold-to-talk key are not the quick bar's (#1686)
        quick = _start_quick(cfg, shared, tell=lambda text: tell(core, _("Shortcuts"), text)) if "--once" not in argv else None
        try:
            if "--once" in argv:
                core.tick()
                for e in reversed(core.store.events(limit=10)):
                    console.print(escape(e.line()))
                return 0
            console.print(_("[bold magenta]ALICE core[/] running, every {secs} s. [dim]Ctrl+C to stop[/]",
                            secs=f"{core.interval:g}"))
            if "--tray" in argv and service.run_tray(core):
                return 0
            core.run_forever()
        except KeyboardInterrupt:
            core.stop()
        finally:
            if windows is not None:
                windows.stop()
            if host is not None:
                host.stop()  # open window detects this and closes
            if voice is not None:
                voice.stop()
            if quick is not None:
                quick.stop()
            if sims is not None:
                sims.stop()
            if hud is not None:
                hud.stop()
            if tl is not None:
                tl.stop()
            if phone is not None:
                phone.stop()
            global_kill_switch.stop_global_listener()
            if core.stop_event.is_set():  # asked to stop: a core whose loop died of an error was not
                service.mark_ended()
            service.release_lock()
        return 0
    if sub == "install":
        p = service.install_autostart()
        console.print(_("[green]auto-start set up:[/] {path}", path=p))
        if "pystray" not in sys.modules:
            import importlib.util

            if importlib.util.find_spec("pystray") is None:
                from alice.deps import install_line

                console.print(_("[dim]For the tray icon: {command}[/]", command=escape(install_line("core"))))
        return 0
    if sub == "uninstall":
        console.print(_("[green]removed[/]") if service.uninstall_autostart() else _("[dim]not set up anyway[/]"))
        return 0
    if sub == "mode":
        if len(argv) < 2 or argv[1] not in ("auto", "normal", "dev", "flight", "quiet"):
            console.print(_("usage: alice core mode <auto|normal|dev|flight|quiet>"))
            return 2
        service.force_mode(None if argv[1] == "auto" else argv[1])
        console.print(_("mode: [bold]{mode}[/]", mode=argv[1]))
        return 0
    if sub == "stats":
        from alice.core.store import Store, parse_time

        if len(argv) < 2:
            console.print(_("usage: alice core stats <key|glob> [period, e.g. 1d]"))
            return 2
        since = parse_time(argv[2] if len(argv) > 2 else "1d")
        with Store() as st:
            keys = st.keys(argv[1], since=since) if any(c in argv[1] for c in "*?[") else [argv[1]]
            for k in keys:
                console.print(escape(st.stats(k, since).line()))
        return 0
    if sub == "status":
        s = service.read_state()
        if s.get("running"):
            p = s.get("policy", {})
            console.print(_("[green]running[/] (pid {pid}), mode: [bold]{mode}[/]{forced}, lowest notification: "
                            "{severity}, local GPU: {gpu}", pid=s.get("pid"), mode=s.get("mode"),
                            forced=_(" (set by hand)") if s.get("forced") else "", severity=p.get("min_severity"),
                            gpu=p.get("local_gpu")))
        else:
            console.print(_("[yellow]not running[/]  [dim]start: alice core run · permanently: alice core install[/]"))
        from alice.core.store import Store

        with Store() as st:
            evs = st.events(limit=10)
        if evs:
            console.print(_("[bold]Recent events[/]"))
            for e in reversed(evs):
                console.print("  " + escape(e.line()))
        return 0
    console.print(_("unknown core command: {command}", command=sub), markup=False)
    console.print(__doc__, markup=False)
    return 2


def _start_phone(cfg, core, state=None):
    from alice.app.phone import PhoneServer

    try:
        ps = PhoneServer(cfg, core.store, state=state)
    except OSError as e:
        console.print(_("[yellow]could not open the phone bridge:[/] {error}", error=e))
        return None
    console.print(_("phone: {url}", url=ps.url))
    return ps


def _start_windows(host):
    """Windows: the app window is opened as this core's child, so Task Manager shows one ALICE (#1198)."""
    if host is None or sys.platform != "win32":
        return None
    from alice.app.host import WindowOwner

    return WindowOwner(host).start()


def _start_app(cfg, core):
    """App stays open inside the core: `alice app` only connects the window to it (alice/app/host.py)."""
    from alice.app.host import AppHost, deliver

    # Set up immediately because quick bar and phone share this state (previously quick bar set up its own copy here,
    # without waiting; startup time is the same).
    host = AppHost(cfg, restart=core.restart).start(background=False)
    core.busy_hook = lambda: host.busy  # do not restart for updates while a chat is in progress
    if host.state is not None:
        host.state.core_busy = lambda: bool(core.running_tasks or getattr(core.standing, "running", None))
    core.chat_delivery = lambda sid, text: deliver(host.state, sid, text)
    core.project_starter = lambda d: host.state.create_project(d) if host.state is not None else None
    core.tell_phone = lambda title, text: host.state.tell_phone(title, text) if host.state is not None else None
    return host


def _start_sims(cfg, core, show=None):
    """Start DCS and War Thunder listeners."""
    from alice.sims.hub import SimHub

    return SimHub(cfg.data.get("sims", {}), core.store, core.notifier, processes=lambda: core.pc.processes,
                  show=show).start()


def _start_browser_ext(cfg) -> None:
    """Local server for ALICE browser extension to connect to. While extension is connected, the browser tool never
    uses remote debugging (Opera won't ask permission on each launch). If no websockets or port busy, fallback quietly."""
    port = int(cfg.agent.get("browser_ext_port", 9340) or 0)
    if not port:
        return
    try:
        from alice.tools import browser_ext

        browser_ext.start_hub(port, allowed_ids=cfg.agent.get("browser_ext_ids") or ())
    except Exception:  # noqa: BLE001
        pass


def _start_hud(cfg, core):
    """Start on-screen HUD in a separate process; supervisor restarts if it crashes. Notifications arrive as ALICE's
    card instead of Windows toast balloon."""
    from alice.hud import PORT, backend, client, views
    from alice.hud.supervisor import HudSupervisor

    def unavailable(reason: str) -> None:
        store = getattr(core, "store", None)
        if store is not None:
            store.add_event("error", _("The HUD is not available"), reason, "warn", "core")

    reason = backend.unsupported_reason()
    if reason:  # logged once; notifications stay the desktop's own
        unavailable(reason)
        return None
    port = int((cfg.data.get("hud", {}) or {}).get("port") or PORT)
    client.configure(port)
    notifier = core.notifier
    sv = HudSupervisor(port, on_unsupported=lambda: unavailable(
        _("it could not open a window on this desktop; `alice hud --demo` shows why")))
    desktop = notifier._desktop if notifier._desktop in notifier.channels else None
    if desktop is not None:
        notifier.channels.remove(desktop)

    def card(n, pol) -> None:
        if sv.alive():
            views.notification(n)
        elif desktop is not None:  # HUD crashed/restarting: don't lose notification, show toast balloon
            desktop(n, pol)

    notifier.channels.append(card)
    # Show temperature/RAM nearing critical threshold as small bar in corner (without speaking). Hook is only
    # added when HUD is on: zero cost to core tick if HUD is off.
    hooks = getattr(core, "hooks", None)
    if hooks is not None and getattr(core, "store", None) is not None:
        from alice.core.watchdogs import SystemGauges

        hooks.append(SystemGauges(core.store, getattr(core, "interval", 15.0)))
    return sv.start()


def _start_timeline(cfg, core):
    """Time machine memory: write foreground window text to encrypted timeline (pauses in flight mode)."""
    from alice.timeline import Recorder, Timeline, recording_supported

    if not recording_supported():
        core.store.add_event("error", "Timeline recording is unavailable", "Recording foreground windows is supported on Windows only.",
                             "warn", "core")
        return None
    try:
        return Recorder(Timeline(), cfg.data.get("timeline", {}) or {}, mode=lambda: core.modes.current).start()
    except Exception as e:  # noqa: BLE001 - let core run even if recording fails to start
        core.store.add_event("error", "Timeline did not start", str(e)[:200], "warn", "core")
        return None


def _hud_show(hud):
    """If HUD is active, draw flight threats as arrows and edge glow as well."""
    if hud is None:
        return None
    from alice.hud import client

    return client.show


def tell(core, title: str, text: str) -> None:
    """Show something that doesn't work. The core has no window: what it only printed or logged nobody saw."""
    from alice.core.notify import Notification

    core.notifier.send(Notification(title=title, body=text, severity="warn", topic="pc", spoken=False))


def tell_hooks(core, cfg) -> None:
    """A mistake in the hooks or the permission rules, when ALICE starts: after that the chats say it (Hooks.say_once)."""
    from alice import hooks, permission_file

    try:
        for source in (hooks.read_file(), hooks.config_hooks(cfg)):
            if text := source.text():
                tell(core, _("Hooks"), text)
        if text := permission_file.config(cfg).text():
            tell(core, _("Permission rules"), text)
    except Exception as e:  # noqa: BLE001 - ALICE starts whatever is in that file
        print(f"WARNING: could not check the hooks and permission rules: {e}", file=sys.stderr)


def _start_quick(cfg, state=None, tell=lambda text: None):
    """Start quick bar shortcuts alongside the core. On Wayland the quick bar keeps running without them, so a
    desktop shortcut bound to `alice quick --open` opens it; elsewhere it is skipped if shortcuts can't start."""
    import importlib.util

    from alice.hotkeys import IS_WIN, pynput_problem, wayland_session

    if IS_WIN and importlib.util.find_spec("pynput") is None:  # Windows: unchanged, needs the voice extra
        return None
    if not IS_WIN and pynput_problem() and not wayland_session():
        return None
    from alice.app.quick import QuickBar

    qb = QuickBar(cfg, state=state)
    works = qb.start_hotkeys()
    problem = getattr(qb, "hotkey_problem", "")
    if problem and not wayland_session():
        tell(problem)
    if not works and not wayland_session():
        qb.stop()
        return None
    return qb


def _raise_priority(v: dict, log) -> None:
    """Keep "Alice" wake check from queuing when game maxes CPU: core is raised to "above normal" priority.
    On idle PC check took 0.4s, with War Thunder running median 1.3s, worst 16.7s (Nov 7).
    Since checks are short per sentence (~0.4s), impact on game is small. Disabled with [voice] priority = "normal"."""
    want = str(v.get("priority", "above_normal")).lower()
    if sys.platform != "win32" or want != "above_normal":
        return
    try:
        import psutil

        psutil.Process().nice(psutil.ABOVE_NORMAL_PRIORITY_CLASS)
        log("process priority: above normal (so the wake check doesn't wait during games)")
    except Exception as e:  # noqa: BLE001 - continue with normal priority if lacking permission
        log(f"could not change the process priority: {e}")


def _start_voice(cfg, core):
    """Start voice assistant in the same process as core; notifications are voiced too."""
    import threading
    import time

    from types import SimpleNamespace

    from alice.core.notify import Notification
    from alice.voice.assistant import VoiceAssistant, build_voice_agent, live_text_options, make_live, voice_log
    from alice.voice.errors import describe
    from alice.voice.one_model import with_one_model
    from alice.voice.social import SocialWatch
    from alice.voice.speaker_id import SpeakerGate
    from alice.voice.audio import mic_available
    from alice.voice.stt import make_stt
    from alice.voice.vocab import known_names

    t0 = time.monotonic()
    v = cfg.data.get("voice", {})
    # Longest task is loading wake model (several seconds including first CUDA call on GPU): start in
    # parallel while agent, voice and mic are prepared. Also don't make first "Hey Alice" wait for app/site names.
    stt = make_stt(cfg)
    if stt.wake_gate is not None and mic_available():
        stt.wake_gate.warm_up(log=voice_log)
        _raise_priority(v, voice_log)
    threading.Thread(target=known_names, args=(cfg,), daemon=True, name="alice-vocab").start()

    def trouble(text: str) -> None:
        """What went wrong with "Hey Alice". Nobody saw it: the core gave the voice module nowhere to say it."""
        voice_log(f"told the user: {text}")
        core.notifier.send(Notification(title="Hey Alice", body=text, severity="warn", topic="voice", spoken=False))

    def info(text: str, level: str = "") -> None:
        voice_log(text)
        if level == "live":  # why the live model can't go on (balance, limit)
            trouble(text)

    agent, speaker, _ctx = build_voice_agent(cfg, inner_ui=SimpleNamespace(info=info, seen=lambda: False))

    def no_sound(text: str) -> None:
        voice_log(text)
        trouble(_("ALICE's voice can't be heard: {reason}", reason=describe(text)))

    speaker.on_error = no_sound

    def gpu_hook(pol) -> None:
        gpu_ok = pol.local_gpu is not False
        stt.trim(gpu_ok)
        if not gpu_ok and hasattr(speaker.tts, "release_gpu"):
            speaker.tts.release_gpu()

    core.hooks.append(gpu_hook)

    def speak(n, pol):
        # In quiet mode (voice = false), notification is text-only. A finished reply is never read aloud (#1018), nor is a report.
        if pol.voice and getattr(n, "spoken", True) and not getattr(n, "read_only", False):
            speaker.say(n.body or n.title, n.emotion or None, severity=n.severity, topic=n.topic)

    core.notifier.channels.append(speak)

    # Toggle game/flight alerts (topic "flight") with a single key; voice chat is unaffected.
    # Previously checked SocialWatch.reason() for "is War Thunder open"; on Discord it returned "in Discord voice
    # call", causing key to do nothing. Now works unconditionally, beeps the state.
    alert_mute_key = v.get("game_mute_key", "")
    # WinHotkeys is Windows-only (RegisterHotKey / ctypes.windll). If registration was attempted on Linux/macOS, worker
    # crashed, _ready never set, and start() waited 5s returning pseudo-success; registration bound to platform.
    if alert_mute_key and sys.platform == "win32":
        from alice.hotkeys import WinHotkeys

        def beep(muted: bool) -> None:
            try:
                import winsound

                if muted:  # muted: two descending beeps
                    winsound.Beep(880, 90); winsound.Beep(440, 140)
                else:  # unmuted: two ascending beeps
                    winsound.Beep(440, 90); winsound.Beep(880, 140)
            except Exception:  # noqa: BLE001
                pass

        def toggle_alerts() -> None:
            speaker.alerts_muted = not speaker.alerts_muted
            if speaker.alerts_muted:
                speaker.stop_alerts()
            state = "off" if speaker.alerts_muted else "on"
            voice_log(f"game alert sound {state} ({alert_mute_key})")
            console.print(_("[dim]game alert sound {state}[/]", state=state))
            try:
                from alice.config import set_config_value

                set_config_value("voice", "game_alerts", not speaker.alerts_muted)
            except Exception as e:  # noqa: BLE001
                voice_log(f"could not save the game alert setting: {e}")
            threading.Thread(target=beep, args=(speaker.alerts_muted,), daemon=True).start()

        alert_hotkey = WinHotkeys({alert_mute_key: toggle_alerts})
        alert_hotkey.start()
        if alert_hotkey.failed:
            voice_log(f"could not register the alert mute shortcut (another program may hold it): {alert_hotkey.failed}")
        else:
            voice_log(f"alert mute shortcut ready: {alert_mute_key}")
    if v.get("prewarm_callouts", True):
        # Prewarm flight alert audio to disk: flight audio comes from cloud, cached ones play instantly.
        from alice.sims.flight import callouts

        warm = threading.Timer(120, speaker.prewarm, args=(callouts(),),
                               kwargs={"limit": int(v.get("prewarm_per_start", 12)), "log": voice_log})
        warm.daemon = True
        warm.start()
        # Anticipation: based on habit, prepare remaining flight audio ~20 min before War Thunder opens.
        core.anticipator.hooks.append(lambda: speaker.prewarm(callouts(), limit=int(v.get("prewarm_per_start", 12)),
                                                              log=voice_log))
    if not mic_available():
        console.print(_("[yellow]no microphone;[/] ALICE will only speak notifications"))
        return None
    gate = SpeakerGate.load(cfg, log=voice_log)
    if gate is not None:
        core.hooks.append(lambda _pol: gate.unload_if_idle())  # voiceprint model out of RAM when quiet (#1175)
    va = VoiceAssistant(agent, speaker, stt, ptt_key=v.get("ptt_key", ""),
                        wake_model=v.get("wake_model", ""), wake_phrase=v.get("wake_phrase", True),
                        barge_in=v.get("barge_in", True), follow_up=float(v.get("follow_up", 5)),
                        live=with_one_model(cfg, agent, make_live(cfg, agent), voice_log),
                        end_silence=float(v.get("end_silence", 0.5)), **live_text_options(v),
                        speaker_gate=gate, social=SocialWatch(cfg, log=voice_log).reason,
                        social_ptt=v.get("social_mode", "wake") == "ptt", on_trouble=trouble)
    # Raw audio stays on disk only with [safety] debug_trace = true, or when these keys are turned on by hand (#1380).
    from alice.safety.privacy import retain_raw_media

    keep_raw = retain_raw_media(cfg)
    va.keep_recent = bool(v.get("keep_recent_audio", keep_raw))
    if v.get("corpus", keep_raw):  # real voice corpus: wake-ups and corrections become test recordings (alice voice replay)
        from alice.voice import corpus

        corpus.attach(va, log=voice_log)
    threading.Thread(target=va.run, daemon=True, name="alice-voice").start()
    voice_log(f"voice module started: {time.monotonic() - t0:.1f} s")
    return va


FEED_TEMPLATE = """# ALICE feeds: they tell you when something new happens in connected services.
# Polled while the core runs (alice core run). Details: docs/guide/feeds.md

[[feed]]
name = "example"
connector = "discord"      # a connection listed by alice connect
action = "messages"        # one of that connection's actions
args = { channel_id = "CHANNEL_ID" }
every_minutes = 5
id_field = "id"            # the field that tells a new item apart
title = "Discord · {author.username}"
body = "{content}"
topic = "discord"
# agent = "Look at these messages and summarise them for me"   # if set, ALICE wakes up and does this job
# quiet = "23:00-08:00"      # collect during these hours and send a summary in the morning
# digest_minutes = 60        # a summary every hour instead of one by one
# cooldown_minutes = 10      # after a notification, collect what comes next

[feed.when]                  # which messages are worth a notification (empty: all)
any = ["alice", "@everyone"] # at least one must appear
none = ["bot"]               # these must not appear
# ask = "Is this message asking me something, or is it urgent?"   # by meaning: the fast model decides

[feed.escalate]              # if this matches, it becomes critical and is said even in quiet hours
regex = '\\b(urgent|acil|hemen)\\b'   # single quotes: TOML does no escaping

# Tell me when a friend starts a game (Steam):
# [[feed]]
# name = "friends"
# connector = "steam"
# action = "profile"
# args = { steamids = "STEAMID1,STEAMID2" }
# mode = "change"
# watch = ["gameextrainfo"]
# id_field = "steamid"
# every_minutes = 3
# title = "{personaname} started a game"
# body = "{gameextrainfo}"
# [feed.when]
# fields = { gameextrainfo = "*" }
"""


def announce_update(core, updater) -> None:
    """If we were just updated, say so once. If the app is open, it writes to the chat and the core stays quiet."""
    if updater.app_running():
        return
    from alice.core.notify import Notification

    rb = updater.consume_rollback("core")
    if rb:
        back = _("The new version could not start; went back to the previous version ({reason}).", reason=rb.get("reason")) \
            if rb.get("ok") is not False else \
            _("The new version could not start, and going back didn't work completely ({reason}). Install ALICE again over this one.",
              reason=rb.get("reason"))
        core.notifier.send(Notification(_("ALICE update rolled back") if rb.get("ok") is not False else _("ALICE needs your help"), back,
                                        "warn", "core", kind="info"))
    ann = updater.consume_announcement("core")
    if not ann:
        return
    from alice.core.notify import Notification

    changes = ann.get("changes") or []
    body = "; ".join(changes[:3]) + (_(" and {n} more changes", n=len(changes) - 3) if len(changes) > 3 else "")
    core.notifier.send(Notification(_("ALICE updated"), body or _("moved to version {sha}", sha=ann.get("to", "")[:7]),
                                    "info", "core", kind="info"))


def feeds_cmd(argv: list[str]) -> int:
    """alice feeds [list] | --new | --test <name>"""
    from alice.core.feeds import FeedMonitor, feeds_path, load_feeds

    sub = argv[0] if argv else "list"
    if sub == "--new":
        p = feeds_path()
        if p.exists():
            console.print(_("[yellow]already exists:[/] {path}", path=p))
            return 1
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(FEED_TEMPLATE, encoding="utf-8")
        console.print(_("[green]created:[/] {path}", path=p))
        return 0

    feeds, errors = load_feeds()
    for e in errors:
        console.print(f"[yellow]{escape(e)}[/]")

    if sub == "--test" and len(argv) > 1:
        feed = next((f for f in feeds if f.name == argv[1]), None)
        if feed is None:
            console.print(_("[red]no such feed:[/] {name}", name=escape(argv[1])))
            return 1
        cfg = load_config()
        decider = None
        if feed.when.ask or feed.escalate.ask:
            from alice.decider import Decider
            from alice.providers.router import Router

            decider = Decider.from_config(cfg, Router(cfg))
        mon = FeedMonitor(cfg=cfg, decider=decider, emit=lambda s: console.print(f"[dim]{escape(s)}[/]"))
        try:
            verdicts = mon.explain(feed)
        except Exception as e:  # noqa: BLE001 - test command: show the error, don't crash
            console.print(f"[red]{escape(str(e))}[/]")
            return 1
        passed = sum(v.ok for v in verdicts)
        console.print(_("[bold]{n} items, {passed} meet the condition[/]  [dim]{feed}[/]", n=len(verdicts), passed=passed,
                        feed=escape(feed.describe())))
        for v in verdicts[:15]:
            mark = "[red]![/]" if v.ok and v.severity == "critical" else ("[green]✓[/]" if v.ok else "[dim]✗[/]")
            line = escape(v.title + (f" — {v.body}" if v.body else ""))[:140]
            console.print(f"  {mark} {line}  [dim]{escape(v.reason)}[/]")
        if feed.mode == "change":
            console.print(_("[dim]in change mode a notification goes out when the watched field differs from the previous poll.[/]"))
        return 0

    if not feeds:
        console.print(_("[dim]no feeds. To create a sample file: alice feeds --new  ({path})[/]", path=feeds_path()))
        return 0
    for f in feeds:
        console.print(f"[bold]{escape(f.name)}[/]" + ("" if f.enabled else _(" [dim](off)[/]"))
                      + f"  [dim]{escape(f.describe())}[/]")
    return 0


def rules_cmd(argv: list[str]) -> int:
    return _with_file(_rules_cmd, argv)


def tasks_cmd(argv: list[str]) -> int:
    return _with_file(_tasks_cmd, argv)


def _with_file(run: Any, argv: list[str]) -> int:
    """Say that the file was damaged, or why it can't be opened, instead of "no rules"."""
    from alice import state_file
    from alice.config import alice_home

    try:
        return run(argv)
    except state_file.Closed as e:
        console.print(f"[red]{escape(str(e))}[/]")
        return 1
    finally:
        for text in state_file.untold(alice_home()):
            console.print(f"[yellow]{escape(text)}[/]")


def _rules_cmd(argv: list[str]) -> int:
    from alice.core.rules import RuleSet, parse_rule

    rs = RuleSet()
    rs.known()
    sub = argv[0] if argv else "list"
    if sub == "list":
        for r in rs.rules:
            console.print(escape(r.summary()) + (f"  [dim]{escape(r.description)}[/]" if r.description else ""))
        if not rs.rules:
            console.print(_("[dim]no rules[/]"))
        return 0
    if sub == "add" and len(argv) > 1:
        from alice.core.store import Store
        from alice.providers.router import AllProvidersFailed, Router

        text = " ".join(argv[1:])
        try:
            with console.status(_("turning it into a rule...")), Store() as st:
                rule = parse_rule(text, Router(load_config()), st)
        except (ValueError, TypeError, AllProvidersFailed) as e:
            console.print(_("[red]not understood:[/] {error}", error=escape(str(e))))
            return 1
        console.print(f"[bold]{escape(rule.summary())}[/]\n" + _("  message: {message}", message=escape(rule.message)))
        if rule.confirm:
            console.print(_("  will ask you: {question}", question=escape(rule.confirm)))
        if rule.action == "agent":
            console.print(_("  when triggered, ALICE: {prompt}", prompt=escape(rule.prompt)))
        if not _confirm(_("Set it up?")):
            return 1
        rs.add(rule)
        console.print(_("[green]set up[/]"))
        return 0
    if sub in ("rm", "on", "off") and len(argv) > 1:
        ok = rs.remove(argv[1]) if sub == "rm" else rs.set_enabled(argv[1], sub == "on")
        console.print(_("[green]done[/]") if ok else _("[red]no such rule: {id}[/]", id=escape(argv[1])))
        return 0 if ok else 1
    console.print(__doc__, markup=False)
    return 2


def _tasks_cmd(argv: list[str]) -> int:
    from alice.core.schedule import Cron, TaskStore, parse_task

    ts = TaskStore()
    ts.known()
    sub = argv[0] if argv else "list"
    if sub == "list":
        for t in ts.tasks:
            console.print(escape(t.summary()))
            if t.last_result:
                console.print(_("  [dim]last result: {result}[/]", result=escape(t.last_result[:150])))
        if not ts.tasks:
            console.print(_("[dim]no scheduled tasks[/]"))
        return 0
    if sub == "add" and len(argv) > 1:
        from alice.providers.router import AllProvidersFailed, Router

        text = " ".join(argv[1:])
        try:
            with console.status(_("turning it into a schedule...")):
                task = parse_task(text, Router(load_config()))
        except (ValueError, TypeError, AllProvidersFailed) as e:
            console.print(_("[red]not understood:[/] {error}", error=escape(str(e))))
            return 1
        console.print(_("[bold]When:[/] {when}  [dim]({cron})[/]\n[bold]What:[/] {prompt}\n[bold]If missed:[/] {missed}",
                        when=Cron(task.cron).describe(), cron=task.cron, prompt=escape(task.prompt),
                        missed=_("made up for on start") if task.catch_up else _("skipped")))
        if not _confirm(_("Set it up?")):
            return 1
        ts.add(task)
        console.print(_("[green]set up[/] ({id}), next: {next}", id=task.id, next=f"{task.next_run():%d.%m %H:%M}"))
        from alice.core.service import read_state

        if not read_state().get("running"):
            console.print(_("[yellow]the core is not running;[/] for the task to run: [bold]alice core install[/]"))
        return 0
    if sub in ("rm", "run") and len(argv) > 1:
        t = ts.get(argv[1])
        if t is None:
            console.print(_("[red]no such task: {id}[/]", id=escape(argv[1])))
            return 1
        if sub == "rm":
            ts.remove(t.id)
        else:
            t.pending = True
            ts.save()
        console.print(_("[green]done[/]") + (_(" (it runs on the next core tick)") if sub == "run" else ""))
        return 0
    console.print(__doc__, markup=False)
    return 2
