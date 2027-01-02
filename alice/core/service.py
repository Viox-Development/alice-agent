"""Core service: a loop that runs in the background at fixed intervals.

Each tick: collect data from the observers -> write it to the store -> update the mode -> evaluate the
rules -> run the due tasks. Jobs that need an agent (tasks, action=agent rules) run in a separate thread
so they do not hold up the loop.

The live state is written to ~/.alice/core-state.json, so the app, the REPL or the voice module can later
read "which mode are we in right now, can I use the GPU?" without connecting to the service.
"""

from __future__ import annotations

import json
import os
import re
import sys
import traceback
import threading
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import psutil

from alice import state_file
from alice.config import Config, alice_home
from alice.core.modes import ModeManager, Policy
from alice.core.monitors import Monitor, PCMonitor
from alice.core.notify import Notification, Notifier
from alice.core.rules import RuleEngine, RuleSet
from alice.core.schedule import ScheduledTask, TaskStore, is_project_failure
from alice.core.store import MODE_KEY, Store
from alice.i18n import _, pick

# Display names (English keys, translated with _() where shown).
MODE_NAMES = {"normal": "Normal", "dev": "Development", "flight": "Flight", "quiet": "Quiet"}


def state_path() -> Path:
    return alice_home() / "core-state.json"


def force_path() -> Path:
    return alice_home() / "core-force"


def force_mode(mode: str | None) -> None:
    """Pin the mode by hand (None = automatic). The running core reads it on the next tick."""
    p = force_path()
    if mode:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(mode, encoding="utf-8")
    elif p.exists():
        p.unlink()


def stop_path() -> Path:
    return alice_home() / "core-stop"


def request_stop() -> None:
    """Ask the running core to shut down (the Stop / Restart buttons in the app). It notices within a second."""
    p = stop_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(str(time.time()), encoding="utf-8")


def _take_stop_request() -> bool:
    try:
        stop_path().unlink()
        return True
    except OSError:
        return False


def read_state() -> dict[str, Any]:
    """The last state the service wrote. If the service is not running, {"running": False}."""
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"running": False}
    pid = data.get("pid")
    data["running"] = bool(pid) and time.time() - data.get("ts", 0) < 300 and is_core(pid)
    return data


def is_core(pid: Any) -> bool:
    """Is this process a core? After a crash or a restart of the computer its number can belong to another program."""
    pid = int(pid)
    if pid == os.getpid():
        return True
    if not psutil.pid_exists(pid):
        return False
    try:
        cmd = " ".join(psutil.Process(pid).cmdline()).lower()
    except psutil.Error:
        return False  # unreadable process: treat it as not ours
    return "alice" in cmd and ("core" in cmd or "server account" in cmd)  # an account's core on the server


def make_agent_runner(cfg: Config, cwd: Path | None = None) -> Callable[[str], str]:
    """Unattended agent: a clean context on every call. Steps that need approval are rejected."""

    def run(prompt: str) -> str:
        from alice.agent import Agent, NullUI
        from alice.decider import Decider
        from alice.permissions import Permissions
        from alice.providers.router import Router
        from alice.tools import ToolContext, all_tools, cleanup

        router = Router(cfg, background=True)
        decider = Decider.from_config(cfg, router)
        from alice import workspace
        from uuid import uuid4

        folder = workspace.chat_cwd(f"job-{uuid4().hex}") if workspace.active() else cwd or Path.home()
        ctx = ToolContext(cwd=folder, config=cfg, router=router, decider=decider)
        mode = cfg.data.get("core", {}).get("task_permission_mode", "auto")
        agent = Agent(cfg, router, all_tools(cfg), ctx, Permissions(mode), NullUI(approve="n"), decider, place="job")
        try:
            text = agent.run_turn(
                prompt + "\n\n(This task runs in the background while the user is away. Don't ask questions; when "
                         f"done, summarise the result in 1-3 short sentences in {pick('English', 'Turkish')}.)")
            if agent.halt_reason in ("error", "limit"):  # the text is the agent's own notice, not a result
                from alice.core.schedule import JobFailed

                reason = next((p for p in (text or "").split("\n\n")[1:2]), "") or text
                raise JobFailed(reason or _("(no result)"), started=any(m.get("role") == "tool" for m in agent.messages))
        finally:
            cleanup(ctx)
            decider.close()
            router.close()  # a new router for every task, so HTTP connections don't pile up for hours
        return text or _("(no result)")

    return run


class Core:
    cloud = False  # True on the server (set in __init__; tests that skip __init__ get the PC)
    place = "pc"

    def __init__(self, cfg: Config, store: Store | None = None, monitors: list[Monitor] | None = None,
                 notifier: Notifier | None = None, rules: RuleSet | None = None, tasks: TaskStore | None = None,
                 decider=None, run_agent: Callable[[str], str] | None = None,
                 restart: Callable[[], None] | None = None, standing=None, host: str | None = None):
        self.cfg = cfg
        # On the server (host "cloud", #1050) the core runs only what doesn't need a PC: feeds, rules, scheduled jobs,
        # standing tasks, mail, memory care, PR watch. The PC's monitors, game and voice prep, the welcome back,
        # KAIROS and the self-update (the server is updated by its deploy) are left out. For a browser (hosts.WEB) it runs
        # in a computer of the person's own on the server: alice/places.py says what of this runs where.
        from alice import hosts

        self.cloud = hosts.is_cloud(host if host is not None else hosts.this_host())
        self.place = hosts.CLOUD if self.cloud else hosts.place()
        c = cfg.data.get("core", {})
        self.interval = float(c.get("interval", 15))
        self.voice = "off"  # written to core-state.json: "listening" (microphone is being listened to), "no-mic", "off"
        self.retention_days = float(c.get("retention_days", 30))
        self.store = store or Store()
        self.pc = PCMonitor()
        self.modes = ModeManager(c)
        # After a game or flight, one notification lists what its mode muted (#577).
        self.muted_summary_modes = {str(m) for m in c.get("muted_summary_modes", ["flight"]) or []}
        self.muted_summary_min = float(c.get("muted_summary_min_minutes", 5) or 0) * 60
        self._muting_since: float | None = None
        self._quiet_since: float | None = None
        self.notifier = notifier or Notifier(self.store, lambda: self.modes.policy,
                                             desktop=bool(c.get("desktop_notifications", True)))
        if monitors is None:
            monitors = [self.pc] if self.does("pc_monitor") else []
            export = cfg.data.get("watch", {}).get("export_path", "") if self.does("watch_export") else ""
            if export:
                from alice.health.watch import WatchMonitor

                monitors.append(WatchMonitor(self.store, export))
            # Feeds: report important things from connected services (~/.alice/feeds.toml). The monitor is attached
            # even with no feeds: a feed added from the chat takes effect without a core restart (costs nothing
            # when empty).
            from alice.core.feeds import FeedMonitor

            monitors.append(FeedMonitor(self.notifier.send, run_agent, cfg, decider=decider,
                                        emit=lambda s: self.store.add_event("info", s, topic="feed")))
            if c.get("net_watch", True) and self.does("net_watch"):
                from alice.core.watchdogs import NetWatch

                monitors.append(NetWatch(self.store, self.notifier.send))
            if c.get("phone_notifications", True) and self.does("phone_watch"):
                from alice.home.phone_watch import PhoneWatch

                monitors.append(PhoneWatch(self.notifier.send, mode=lambda: self.modes.current))
        self.monitors: list[Monitor] = monitors
        from alice.core.watchdogs import GameHealth

        self.game_health = GameHealth(self.store, self.notifier.send)
        self.rules = rules or RuleSet()
        self.tasks = tasks or TaskStore()
        self.run_agent = run_agent
        # Tasks ("Görevler", alice/core/tasks.py): standing responsibilities with their own triggers, memory and
        # approvals. They run only when the core can run an agent (the same condition as scheduled jobs).
        if standing is None:
            from alice.core.tasks import TaskBook, TaskRunner, make_task_agent

            standing = TaskRunner(TaskBook(), make_task_agent(cfg) if run_agent is not None else None,
                                  notify=self._task_notify, store=self.store, mode=lambda: self.modes.current,
                                  cfg=cfg)
        self.standing = standing
        self.engine = RuleEngine(self.rules, self.store, self.notifier, decider, run_agent,
                                 mode=lambda: self.modes.current)
        self.stop_event = threading.Event()
        self.running_tasks: set[str] = set()
        # Called on every tick with the mode policy (e.g. voice: when DCS starts, the models are unloaded from the GPU).
        self.hooks: list[Callable[[Policy], None]] = []
        from alice.now import Anticipator

        self.anticipator = Anticipator(self.store)  # preparation before an expected game (the voice module adds a hook)
        from alice.anticipate import Morning, QuietGame

        ant = cfg.data.get("anticipate", {}) or {}
        self.quiet_game = QuietGame(enabled=bool(ant.get("quiet_notifications", True)))
        self.morning = Morning(cfg) if ant.get("morning", True) else None
        if ant.get("game_update", True):
            self.anticipator.hooks.append(self._prep_game_update)
        self._last_prune = 0.0
        self._last_files: float | None = None  # None: the files have not been checked yet at all
        self._config_seen: float | None = None  # config.toml's time when it was last read (None: not looked yet)
        self._lock = threading.Lock()
        # Self-update: the check runs in a background thread (so the network does not slow down the ticks); restart
        # only when no task is running.
        from alice import updater

        # Update on start: the app runs inside the core by default, so the core does it, shortly after it starts
        # (#1263). A standalone app does its own on start and the core leaves the update to it while it is open.
        self._last_update_check = updater.first_core_check(cfg)
        self._update_thread: threading.Thread | None = None
        self.restart_pending = False
        self.restart = restart or self._restart_process
        self.busy_hook: Callable[[], bool] | None = None  # is a chat running in the app attached to the core?
        # Background job: mail, health report, weekly summary, night cycle, memory care, anticipation (every 10 min,
        # in the background).
        self.memory_every = float(c.get("memory_every_minutes", 10)) * 60
        # On the web it runs for minutes at a time, not all day: the first look is right away, not after ten minutes.
        self._last_memory = time.monotonic() - (self.memory_every if self.place == hosts.WEB else 0.0)
        self._memory_thread: threading.Thread | None = None
        self._router: Any = None
        # PR tracking (alice/prwatch.py): the watched PRs are checked in the background every few minutes.
        self._prwatch_last = 0.0
        self._prwatch_thread: threading.Thread | None = None
        self._account_sync: Any = None  # alice/sync/pc.py, made on the first tick that needs it
        # When the app connects to the core: (chat id, message) -> "" or the reason it could not be delivered
        # (alice/core/cli.py).
        self.chat_delivery: Callable[[str, str], str] | None = None
        self.project_starter: Callable[[dict[str, Any]], str] | None = None  # scheduled project (provided by the app)
        # (chat id, text, quiet): puts a job's result into the chat it was made in (a cloud core, alice/cloud.py)
        self.job_report: Callable[[str, str, bool], None] | None = None
        # (title, text): a reminder for the phone app, at once (provided by the app)
        self.tell_phone: Callable[[str, str], None] | None = None
        # Welcome back after a long absence (alice/presence.py); greeter.voice is attached when voice starts.
        from alice.presence import Greeter

        self.greeter = Greeter(cfg, self.notifier.send, router=self.router)
        # Background watch (alice/kairos.py): wakes up at intervals it chooses itself and keeps an eye on the state.
        from alice.kairos import Kairos

        self.kairos = Kairos(cfg, self.store, policy=lambda: self.modes.policy)

    def does(self, what: str) -> bool:
        """Does this part of the core's work run where this core runs? (alice/places.py CORE)"""
        from alice import places

        return places.core_runs(what, self.place)

    # ------------------------------------------------------------------ tick
    def tick(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        rows = []
        for m in self.monitors:
            try:
                rows += m.collect()
            except Exception as e:  # if one observer crashes, the others still run
                try:
                    self.store.add_event("error", _("{name} monitor failed", name=getattr(m, "name", m)), str(e)[:300])
                except Exception:  # noqa: BLE001
                    pass
        if rows:
            self.store.add_many(rows, now)
        self._update_mode(now)
        try:
            if self.does("game_health"):
                self.game_health.check(self.modes.current, now)
        except Exception as e:  # noqa: BLE001 - the watchdog must not stop the tick
            self.store.add_event("error", _("game health check failed"), repr(e)[:300], topic="core")
        for hook in self.hooks:
            try:
                hook(self.modes.policy)
            except Exception as e:  # noqa: BLE001 - even if one hook crashes, the tick goes on
                self.store.add_event("error", _("core hook failed"), repr(e)[:300], topic="core")
        # The steps are independent: when one (a broken rule, a locked file) failed on every tick, the rest
        # (tasks, update, state file) never ran; once the state file got stale, the app thought the core was off.
        # The same error is written once a day.
        steps: list[tuple[str, Callable[[], Any]]] = [
            (_("loading the rule/task files"), self._reload_if_changed),
            (_("loading the rule/task files"), self._tell_damaged),
            (_("reading config.toml"), self._reload_config_if_changed),
            (_("rule evaluation"), lambda: self.engine.evaluate(now)),
            (_("scheduled tasks"), lambda: self._run_due(now)),
            (_("tasks"), lambda: self.standing.tick(now)),
        ]
        if self.does("update"):
            steps.append((_("update check"), lambda: self._maybe_update(now)))
        if self.does("account_sync"):
            steps.append((_("account"), self._maybe_account_sync))
        steps += [
            (_("memory job"), self._maybe_memory),
            (_("PR watch"), lambda: self._maybe_prwatch(now)),
        ]
        for name, step in steps:
            try:
                step()
            except Exception as e:  # noqa: BLE001 - a step must not stop the tick
                self._step_error(name, e)
        try:
            if self.does("greeting"):
                self.greeter.tick()
        except Exception as e:  # noqa: BLE001 - the greeter must not stop the core
            self.store.add_event("error", _("greeting failed"), repr(e)[:300], topic="core")
        try:
            if self.does("kairos"):
                self.kairos.tick()
        except Exception as e:  # noqa: BLE001 - the watch must not stop the core
            self.store.add_event("error", _("KAIROS failed"), repr(e)[:300], topic="core")
        if now - self._last_prune > 3600:
            self._last_prune = now
            try:
                self.store.prune(self.retention_days, now)
                self._prune_screen(now)
            except Exception as e:  # noqa: BLE001 - if the database is locked, it is tried again the next hour
                self._step_error(_("pruning old data"), e)
        self.write_state(now)

    def prime(self) -> None:
        """At startup, before the voice and other modules start, set and write the mode. Otherwise there is no
        state file until the first tick, and the voice module, thinking "GPU is free", loaded the models onto the
        GPU even while DCS was open."""
        now = time.time()
        try:
            from alice import sandbox

            sandbox.repair_old_labels()  # Windows: personal folders labeled low by old versions back to medium
        except Exception:  # noqa: BLE001 - must not stop the core from starting
            pass
        try:
            if self.does("pc_monitor"):
                self.pc._procs()  # process names only; temperature/GPU queries wait for the first tick
        except Exception:  # noqa: BLE001
            pass
        self._update_mode(now)
        try:
            self.write_state(now)
        except OSError as e:  # don't crash at startup; the first tick writes it again
            print(f"could not write the core state: {e!r}", file=sys.stderr)

    def _prune_screen(self, now: float) -> None:
        """What was read from the screen is deleted after keep_days, also once the recording is off."""
        from alice import timeline

        section = self.cfg.data.get("timeline")
        if not timeline.db_path().exists() or (isinstance(section, dict) and section.get("enabled")):
            return  # nothing kept, or the recorder does it
        tl = timeline.Timeline()
        try:
            tl.prune(timeline._number((section or {}).get("keep_days") if isinstance(section, dict) else None,
                                      timeline.DEFAULTS["keep_days"]), now)
        finally:
            tl.close()

    def _update_mode(self, now: float) -> None:
        try:
            forced = force_path().read_text(encoding="utf-8").strip() or None
        except OSError:
            forced = None
        self.modes.forced = forced if forced in self.modes.policies else None
        procs = set()
        for m in self.monitors:
            procs |= set(getattr(m, "processes", set()))
        mode, changed = self.modes.update(procs, datetime.fromtimestamp(now))
        # The mode is written on every tick so the interval calculations stay correct even while the service is off;
        # "off" is written at shutdown, but if that write is lost, the last mode must not last forever.
        self.store.add(MODE_KEY, text=mode, ts=now)
        if not self.does("hud"):  # no HUD or game on the server
            if changed:
                self.store.add_event("mode", _("Mode: {mode}", mode=_(MODE_NAMES.get(mode, mode))), severity="info",
                                     topic="mode")
            return
        try:  # every tick, so the HUD knows we are in a game even after a restart (games show only threats/warnings)
            from alice.hud import views

            views.game_context(mode == "flight")
        except Exception:  # noqa: BLE001
            pass
        first, self._mode_known = not getattr(self, "_mode_known", False), True
        if first and not changed:  # a game that ended while ALICE was off: its "do not disturb" is taken back now
            try:
                self.quiet_game.mode(mode)
            except Exception:  # noqa: BLE001
                pass
        if changed:
            self.store.add_event("mode", _("Mode: {mode}", mode=_(MODE_NAMES.get(mode, mode))), severity="info", topic="mode")
            try:  # Windows notification balloons are muted during a match and restored when it ends
                did = self.quiet_game.mode(mode)
                if did:
                    self.store.add_event("info", did, topic="now")
            except Exception:  # noqa: BLE001
                pass
            try:
                self._held_results(mode, now)
                self._muted_summary(mode, now)
            except Exception as e:  # noqa: BLE001 - a locked database must not stop the tick
                self._step_error(_("muted notifications summary"), e)

    def _held_results(self, mode: str, now: float) -> None:
        """What scheduled jobs and tasks brought during the quiet hours is shown when they end."""
        if mode == "quiet":
            self._quiet_since = self._quiet_since or now
            return
        if mode == "flight" or self._quiet_since is None:
            return  # a game in the middle of the night: still held back
        start, self._quiet_since = self._quiet_since, None
        if "quiet" in self.muted_summary_modes:
            return  # they come in its summary
        for e in reversed(self.store.events(since=start, kind="task", limit=20, delivered=False)):
            if e.ts <= now:
                self.notifier.send(Notification(e.title, e.body, e.severity, "task", kind="task"))

    MUTED_SUMMARY_LINES = 3

    def _muted_summary(self, mode: str, now: float) -> None:
        """When a game or flight ends, send one notification with what its mode muted, highest severity first,
        instead of leaving them to be found by asking. Nothing for a short session or when nothing was muted."""
        if mode in self.muted_summary_modes:
            if self._muting_since is None:
                self._muting_since = now
            return
        start, self._muting_since = self._muting_since, None
        if start is None or now - start < self.muted_summary_min:
            return
        muted = [e for e in self.store.events(since=start, limit=1000, delivered=False)
                 if e.kind != "mode" and e.ts <= now]
        if not muted:
            return
        rank = {"warn": 1, "critical": 2}
        muted.sort(key=lambda e: (rank.get(e.severity, 0), e.ts), reverse=True)
        titles = list(dict.fromkeys(e.body.strip()[:120] if e.title == "ALICE" and e.body.strip() else e.title
                                    for e in muted))  # a rule's own message has only her name on top
        lines = titles[:self.MUTED_SUMMARY_LINES]
        if len(muted) > len(lines):
            lines.append(_("and {n} more", n=len(muted) - len(lines)))
        title = (_("While you were playing: 1 notification") if len(muted) == 1
                 else _("While you were playing: {n} notifications", n=len(muted)))
        severity = muted[0].severity if muted[0].severity in rank else "info"
        self.notifier.send(Notification(title, "\n".join(lines), severity, "mode", kind="info"))

    def _tell_damaged(self) -> None:
        for text in state_file.untold(alice_home()):
            self.notifier.send(Notification(_("Damaged file"), text, "warn", "pc", spoken=False))

    def _reload_if_changed(self) -> None:
        """Reload the rule/task files if another process (the CLI, an agent tool) changed them."""
        mt = max((p.stat().st_mtime for p in (self.rules.path, self.tasks.path) if p.exists()), default=0.0)
        unread = self.rules.unread or self.tasks.unread
        if self._last_files is None or mt > self._last_files or unread:
            if self._last_files is not None or unread:  # not on the first look; a file created later is loaded too
                if not all([self.rules.load(), self.tasks.load()]):
                    return  # one can't be opened now: the next tick looks again
            self._last_files = mt

    # Sections the core reads at the moment it uses them; the Settings window saves them while the core runs (#1158).
    # The voice, the HUD, the quick bar and the timeline read theirs when they start, so they wait for a restart.
    LIVE_SECTIONS = ("kairos", "greeting", "notify", "gmail", "night", "brief", "anticipate", "thinking")

    def _reload_config_if_changed(self) -> None:
        """config.toml changed since the last look: take the live sections, the quiet hours and the desktop toasts from it.
        A file that doesn't parse changes nothing; the next save is read again."""
        import tomllib

        from alice.config import alice_home, load_config
        from alice.core.modes import parse_hours

        path = alice_home() / "config.toml"
        try:
            mt = path.stat().st_mtime
        except OSError:
            return
        seen = getattr(self, "_config_seen", None)
        self._config_seen = mt
        if seen is None or mt == seen:
            return
        try:  # load_config opens a broken file with the defaults; here that would undo every live setting
            tomllib.loads(path.read_text(encoding="utf-8-sig"))
            fresh = load_config(path).data
        except Exception:  # noqa: BLE001 - a half-written or hand-broken file: keep what runs, look again next tick
            self._config_seen = seen
            return
        for sec in self.LIVE_SECTIONS:
            if isinstance(fresh.get(sec), dict):
                self.cfg.data[sec] = fresh[sec]
        c = fresh.get("core") or {}
        mine = self.cfg.data.setdefault("core", {})
        for key in ("quiet_hours", "desktop_notifications", "task_permission_mode"):
            if key in c:
                mine[key] = c[key]
        if "http_hooks" in (fresh.get("agent") or {}):  # switched off in Settings, nothing may go out from here either
            self.cfg.data.setdefault("agent", {})["http_hooks"] = fresh["agent"]["http_hooks"]
        self.modes.quiet_hours = parse_hours(str(c.get("quiet_hours", "")))
        n = self.notifier
        on = bool(c.get("desktop_notifications", True))
        if hasattr(n, "_desktop") and (n._desktop in n.channels) != on:
            if on:
                n.channels.append(n._desktop)
            else:
                n.channels.remove(n._desktop)

    # ---------------------------------------------------------- memory
    def _maybe_account_sync(self) -> None:
        """While this PC is signed in to the ALICE account, keep its chat list in the account's vault (alice/sync/).
        Only when the app runs inside this core (the default): it owns the one account client of the PC, and a second
        client in another process would refresh the same single-use token."""
        if (self.cfg.data.get("app") or {}).get("in_core", True) is False:
            return
        if self._account_sync is None:
            from alice.sync.pc import PcSync

            self._account_sync = PcSync(asks=self._ask_about_notes)
        self._account_sync.maybe_start()

    def _maybe_memory(self) -> None:
        if self.memory_every <= 0 or time.monotonic() - self._last_memory < self.memory_every:
            return
        if self._memory_thread is not None and self._memory_thread.is_alive():
            return
        self._last_memory = time.monotonic()
        self._memory_thread = threading.Thread(target=self.memory_job, daemon=True, name="alice-core-memory")
        self._memory_thread.start()

    def router(self):
        if self._router is None:
            from alice.providers.router import Router

            self._router = Router(self.cfg, background=True)
        return self._router

    def memory_job(self) -> None:
        """The core's background steps, even while the app is closed. The old memory engine (alice.memory), with its
        conversation digests, Dream, follow-ups and their reminders, is retired: ALICE's memory is the beyin vault
        (alice.kasa), which the "memory care" step tidies (#1262).

        The steps are independent: because the calendar returned a 404, no reminder or e-mail notification had gone
        out for two weeks. The same error is not written to the log every hour; it is written once a day."""
        steps: list[tuple[str, Callable[[], Any]]] = []
        if self.does("voice_latency"):
            steps.append((_("voice mode latency report"), self._latency_report))
        steps += [
            (_("important e-mails"), self._important_mail),
            (_("ended sign-ins"), self._ended_sign_ins),
            (_("health report"), self._health_report),
        ]
        if self.does("weekly"):  # the week on this PC: flights, the programs used and the modes (it never needed the old memory)
            steps.append((_("weekly summary"), self._weekly))
        if self.does("night"):
            steps.append((_("night cycle"), self._night))
        steps.append((_("memory care"), self._kasa_care))
        if self.does("worktree_cleanup"):
            steps.append((_("worktree cleanup"), self._worktree_cleanup))
        if self.does("anticipation"):  # game prep and the spoken morning prep are for the PC
            steps.append((_("anticipation"), lambda: self.anticipator.check()))
        if self.does("morning"):
            steps.append((_("morning prep"), self._morning))
        for name, fn in steps:
            try:
                fn()
            except Exception as e:  # noqa: BLE001 - one step must not stop the others
                self._step_error(name, e)

    def _worktree_cleanup(self) -> None:
        """Worktrees ALICE opened whose pull request is merged are taken away (alice/worktree_care.py)."""
        from alice import worktree_care

        done = worktree_care.sweep(self.cfg)
        if done:
            self.notifier.send(Notification(_("Worktree cleanup"), "\n".join(done), "info", "github", kind="info"))

    def _maybe_prwatch(self, now: float) -> None:
        """If there is a watched PR and it is time, check in the background. A fix can take minutes: the tick does not
        wait, and only one check runs at a time."""
        from alice import prwatch

        if self._prwatch_thread is not None and self._prwatch_thread.is_alive():
            return
        if now - self._prwatch_last < prwatch.interval(self.cfg) or not prwatch.store_path().exists():
            return
        self._prwatch_last = now
        if not prwatch.load():
            return

        def notify(title: str, body: str) -> None:
            self.notifier.send(Notification(title, body, "info", "github", kind="info"))

        def work() -> None:
            try:
                for line in prwatch.check_all(self.cfg, notify, deliver=self.chat_delivery):
                    self.store.add_event("info", _("PR watch"), line, topic="github")
            except Exception as e:  # noqa: BLE001 - no key, no network: the core keeps running
                self._step_error(_("PR watch"), e)

        self._prwatch_thread = threading.Thread(target=work, daemon=True, name="alice-prwatch")
        self._prwatch_thread.start()

    def _latency_report(self) -> None:
        from alice.voice import latency

        week = latency.weekly_report()
        if week:  # the weekly latency of voice mode: slowness should be seen from measurements, not guesses
            self.store.add_event("info", _("Voice mode: this week's latency"), week, topic="voice")

    def _important_mail(self) -> None:
        from alice.tools.gmail import new_important

        mails = new_important(self.cfg)
        if mails:
            self.notifier.send(Notification(_("{n} new important e-mails", n=len(mails)), "; ".join(mails[:3]),
                                            "info", "mail", kind="info"))

    def _ended_sign_ins(self) -> None:
        from alice.connect.oauth import newly_ended

        names = [_("Gmail: {account}", account=n[len("gmail:"):]) if n.startswith("gmail:") else n.replace("_", " ").title()
                 for n in newly_ended()]
        if names:
            self.notifier.send(Notification(_("Sign in again: {services}", services=", ".join(names)),
                                            _("The sign-in ended, so ALICE can't use it. Settings → Connections → Services."),
                                            "warn", "connect", kind="info"))

    def _processes(self) -> set[str]:
        procs: set[str] = set()
        for m in self.monitors:
            procs |= set(getattr(m, "processes", set()))
        return procs

    def _prep_game_update(self) -> None:
        from alice import anticipate

        # Sending the notification and opening Steam can be slow: work on a copy without holding the lock, then write
        # only the changed keys into the fresh state under the lock (so the dnd_prev that QuietGame wrote
        # in the meantime survives).
        before = anticipate.load_state()
        st = dict(before)
        msg = anticipate.prep_game_update(self._processes(), lambda t, b: self.notifier.send(
            Notification(t, b, "info", "now", kind="info")), st)
        changed = {k: v for k, v in st.items() if before.get(k, object()) != v}
        if changed:
            with anticipate.state_edit() as cur:
                cur.update(changed)
        if msg:
            self.store.add_event("info", _("Anticipation: game update"), msg, "info", "now")

    def _morning(self) -> None:
        morning = getattr(self, "morning", None)
        if morning is None:  # an old install, or __init__ was skipped (tests)
            return
        answers = morning.check()
        if answers:
            # Show not only the topic names but also the prepared answers (shortened).
            def short(v: Any) -> str:
                t = " ".join(str(v or "").split())
                return t if len(t) <= 160 else t[:157].rstrip() + "…"

            text = "; ".join(f"{k}: {s}" if s else str(k) for k, s in ((k, short(v)) for k, v in answers.items()))
            self.store.add_event("info", _("Anticipation: morning answers ready"), text, "info", "now")

    def _health_report(self) -> None:
        from alice import health_report

        def send(title: str, body: str) -> bool:
            # Only to read: held back during a game, it was read aloud later out of nowhere, error texts and all
            return self.notifier.send(Notification(title, body, "warn", "core", kind="alert", read_only=True))

        health_report.report(self.cfg, self.store, send)

    def _weekly(self) -> None:
        from alice.extras import weekly

        weekly.maybe_send(self.store, self.router(), lambda t, b: self.notifier.send(
            Notification(t, b, "info", "memory", kind="info", emotion="cheerful", read_only=True)))

    def _kasa_care(self) -> None:
        """Once a day after 03:00, ALICE tidies its memory vault (alice/kasa_care.py). In a thread: it is a model run
        and the hourly steps must not wait for it."""
        from alice import kasa, kasa_care

        if time.localtime().tm_hour < 3 or not kasa.enabled(self.cfg) or not kasa_care.due():
            return
        t = getattr(self, "_care_thread", None)
        if t is not None and t.is_alive():
            return

        def go() -> None:
            try:
                rec = kasa_care.run(self.cfg)
            except Exception as e:  # noqa: BLE001 - logged like the other steps
                self._step_error(_("memory care"), e)
                return
            if rec and rec.get("questions"):
                self.store.add_event("info", _("Memory care: a question for you"), " ".join(rec["questions"]),
                                     "info", "now")

        self._care_thread = threading.Thread(target=go, name="kasa-care", daemon=True)
        self._care_thread.start()

    def _night(self) -> None:
        """At night, read its own records, find problems and connections, and ask in the morning (alice/night.py)."""
        if not (self.cfg.data.get("night", {}) or {}).get("enabled", True):
            return
        from alice import night

        night.maybe_run(self.store)
        night.maybe_tell(lambda t, b: self.notifier.send(Notification(t, b, "info", "night", kind="info", read_only=True)))

    def _ask_about_notes(self, n: int) -> None:
        self.notifier.send(Notification(
            _("Should {n} notes be deleted?", n=n),
            _("They disappeared all at once on one of your devices. I haven't deleted them anywhere else. Answer on the Memory page."),
            "warn", "memory"))

    def _step_error(self, name: str, e: Exception) -> None:
        key = "|".join((name, type(e).__name__, str(e)[:80]))
        now = time.time()
        # On disk: kept in memory, the same error was written again on every restart (calendar permission:
        # 13 times in 2 days).
        path = alice_home() / "step-errors.json"
        try:
            seen = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            seen = {}
        if now - float(seen.get(key, 0)) < 86400:
            return
        seen = {k: v for k, v in seen.items() if now - float(v) < 86400}
        seen[key] = now
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass  # saved again on the next check
        try:
            self.store.add_event("error", _("{name} failed", name=name), repr(e)[:300], "warn", "core")
        except Exception:  # noqa: BLE001
            pass

    # ---------------------------------------------------------- update
    def _maybe_update(self, now: float) -> None:
        from alice import updater

        s = updater.settings(self.cfg)
        if s.get("mode") == "off":
            return
        if self.restart_pending:
            # don't cut off a running task, chat, or an open window: restart once idle and closed
            from alice.app import host

            standing = getattr(self, "standing", None)  # None when __init__ was skipped (tests)
            if (not self.running_tasks and not (standing is not None and standing.running) and self.modes.current != "flight"
                    and not (self.busy_hook is not None and self.busy_hook())
                    and not host.window_open()):
                self.restart()
            return
        every = max(5.0, float(s.get("check_every_minutes") or 60)) * 60
        if now - self._last_update_check < every:
            return
        if self._update_thread is not None and self._update_thread.is_alive():
            return
        self._last_update_check = now
        self._update_thread = threading.Thread(target=self.update_job, daemon=True, name="alice-core-update")
        self._update_thread.start()

    def update_job(self) -> None:
        """Check whether a new version exists; pull it if the app is closed.
        If the code on disk is newer than this process, mark a restart."""
        from alice import updater

        try:
            info = updater.check(self.cfg, details=False)
            if info.stale and info.hand_pulled:
                # The checkout was moved by hand (developing ALICE in the folder it runs from: every branch switch or
                # pull). Restarting on that cut the user off mid-conversation again and again; the app's dot and
                # "Yeniden başlat" button leave the moment to them. Only updates ALICE pulled itself restart alone.
                if getattr(self, "_hand_pull_noted", "") != info.local:
                    self._hand_pull_noted = info.local
                    self.store.add_event("core", _("The code was changed by hand; restarting is up to you"), topic="core")
                return
            if info.stale:
                self.store.add_event("core", _("A new version is downloaded; the core restarts when it is idle"),
                                     topic="core")
                self.restart_pending = True
                return
            if not info.available or updater.settings(self.cfg).get("mode") != "auto":
                return
            from alice.app import host

            if updater.app_running() or host.window_open():
                return  # the app window is open: the one with the UI should do the update
            updater.prepare(info, self.cfg)
            if not info.can_auto:
                if info.ci == "pending":
                    # CI finishes in a few minutes: check again after a few minutes, not an hour.
                    every = max(5.0, float(updater.settings(self.cfg).get("check_every_minutes") or 60)) * 60
                    self._last_update_check = time.time() - every + updater.CI_RECHECK
                    return
                self.store.add_event("core", _("A new version is available but was not pulled automatically"), info.blocked, topic="core")
                return
            ok, msg = updater.apply_update(info, self.cfg)
            self.store.add_event("core", _("ALICE updated") if ok else _("Update failed"), msg,
                                 "info" if ok else "warn", "core")
            if ok:
                self.restart_pending = True
        except Exception as e:  # noqa: BLE001 - the update check must not bring down the core
            self.store.add_event("error", _("{name} failed", name=_("update check")), repr(e)[:300], topic="core")

    def _restart_process(self) -> None:
        """Restart with the same command. The single-instance lock is released first, otherwise the new
        process says 'already running'."""
        from alice import updater

        from alice.app import host
        from alice.app.host import mark_restarting

        self.store.add_event("core", _("The core is restarting with the new version"), topic="core")
        mark_restarting()  # keep the open window from closing; it moves to the new core's address
        env = {"ALICE_RESTARTED": "1"}
        # The window is this core's child (#1198): the new core opens a new one under itself and only then ends this
        # one, so the window stays in the core's process tree. If the new core never comes up, this window stays,
        # follows as before and can revive it.
        owner = host.OWNER
        if owner is not None and owner.alive():
            env[host.OPEN_WINDOW_ENV] = "1"
            env[host.REPLACE_WINDOW_ENV] = str(owner.proc.pid)
        release_lock()
        try:
            state_path().unlink()
        except OSError:
            pass  # already gone
        from alice import winlauncher

        # A console-less core comes back as alice-core.exe when that is current for this Python, else as the real
        # pythonw (never a stale copy); a core run in a terminal (python.exe) stays in its console.
        exe = Path(sys.executable)
        if exe.name.lower() in ("pythonw.exe", *runtime_launchers()):
            exe = winlauncher.exe("core", winlauncher.real_python(exe))
        updater.restart([str(exe), "-m", "alice", *sys.argv[1:]], env=env)

    def _task_notify(self, title: str, body: str, severity: str = "info", kind: str = "task") -> None:
        """A task's notification: desktop toast + event. Approvals are warnings, so the phone app's poller pushes
        them to the phone too."""
        self.notifier.send(Notification(title, body[:500], severity, "task", kind=kind))

    def _run_due(self, now: float) -> None:
        if self.run_agent is None:
            return
        due = self.tasks.due(now)
        for t in getattr(self.tasks, "gone", ()):  # it was for one moment, ALICE was off then, and it isn't to be done late
            self.store.add_event("info", _("Not done: {title}", title=t.description or t.prompt[:60]),
                                 _("Its time passed while ALICE was off."), "warn", "schedule")
        for task, late in due:
            if task.id in self.running_tasks:
                continue
            self.running_tasks.add(task.id)
            # Mark it right away to prevent a double run; it is updated when the result arrives.
            try:
                self.tasks.mark_run(task, _("(running)"), now)
            except Exception:
                self.running_tasks.discard(task.id)  # otherwise this task would never run again
                raise
            threading.Thread(target=self._run_task, args=(task, late), daemon=True).start()

    def _run_task(self, task: ScheduledTask, late: bool) -> None:
        from alice.core.schedule import JobFailed

        failed: JobFailed | None = None
        # What is due once is due at that time; a recurring job says itself that it is a reminder.
        asked = task.notify and not task.project and (task.once or task.remind)
        try:
            try:
                if task.project:
                    from alice.core.schedule import start_project

                    result = start_project(task, self.project_starter)
                else:
                    result = self.run_agent(task.prompt)  # type: ignore[misc]
                sev = "warn" if is_project_failure(result) else "info"
                if sev == "warn":
                    failed = JobFailed(result, started=True)
            except Exception as e:
                failed = e if isinstance(e, JobFailed) else JobFailed(str(e), started=True)
                result, sev = _("task failed: {error}", error=e), "warn"
            title = (_("Task (catch-up): {name}") if late else _("Task: {name}")).format(name=task.description or task.prompt[:40])
            if failed is not None and asked and task.remind:
                # The words of a reminder are known without a model, and later is too late for them.
                result, sev, failed = task.prompt, "info", None
            again = False
            with self._lock:
                fresh = self.tasks.get(task.id) or task
                if failed is not None and fresh.once:
                    again = self.tasks.failed(fresh, result, again=not failed.started)
            if again:
                text = _("{error}\nTrying again at {when}.", error=result[:1500], when=f"{fresh.next_run():%H:%M}")
                if asked and fresh.tries == 1:  # it may be a reminder: say that it is due, once
                    self.notifier.send(Notification(title, text[:500], sev, "reminder", kind="task", asked=True))
                else:
                    self.store.add_event("task", title, text, sev, "task")
                return
            if failed is not None and fresh.once:
                result += "\n" + _("It is still in the list of scheduled tasks; you can run it from there.")
            # Before the task is marked or removed: a once task's result is nowhere else afterwards.
            report = getattr(self, "job_report", None)  # None when __init__ was skipped (tests)
            if task.chat and report is not None:
                try:
                    report(task.chat, f"{title}\n\n{result[:2000]}", not task.notify)
                except Exception as e:  # noqa: BLE001 - a chat that can't take it never stops the schedule
                    self.store.add_event("error", _("{name} failed", name=title), repr(e)[:300], "warn", "core")
            with self._lock:
                fresh = self.tasks.get(task.id) or task
                self.tasks.mark_run(fresh, result, fresh.last_run)
                if fresh.once and failed is None:
                    # A one-time task left in the list fired again on the same day every year
                    # ("call me in 1 minute" would call again the next year too), and removing it was left to the user.
                    self.tasks.remove(fresh.id)
            if task.notify:
                self.notifier.send(Notification(title, result[:500], sev, "reminder" if asked else "task", kind="task",
                                                asked=asked))
                # a warning reaches the phone by itself (alice/app/remote.py)
                tell = getattr(self, "tell_phone", None)
                if asked and sev == "info" and tell is not None:
                    try:
                        tell(title, result)
                    except Exception as e:  # noqa: BLE001 - the computer has shown it; the phone reads it later
                        self.store.add_event("error", _("{name} failed", name=title), repr(e)[:300], "warn", "core")
            else:
                self.store.add_event("task", title, result[:2000], sev, "task")
        finally:
            self.running_tasks.discard(task.id)

    def write_state(self, now: float | None = None) -> None:
        pol: Policy = self.modes.policy
        data = {"pid": os.getpid(), "ts": now or time.time(), "mode": self.modes.current,
                "forced": self.modes.forced, "policy": asdict(pol), "interval": self.interval, "voice": self.voice}
        p = state_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        for attempt in range(5):
            try:
                os.replace(tmp, p)
                return
            except PermissionError:  # Windows: a reader (the voice module, the app) has the file open right now
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))

    # ---------------------------------------------------------------- loop
    def run_forever(self) -> None:
        self.store.add_event("core", _("Core started"), severity="info", topic="core")
        self.tasks.pick_up()
        _take_stop_request()  # an unused stop request sent to the previous core must not shut down the new one
        clip = None
        if (self.cfg.data.get("core") or {}).get("clipboard_history", True) and self.does("clipboard"):
            try:  # clipboard history, for "az önce kopyaladığım" ("what I just copied") (alice/core/clipwatch.py)
                from alice.core.clipwatch import ClipWatch

                clip = ClipWatch().start()
            except Exception:  # noqa: BLE001 - without pyperclip, no history is kept
                clip = None
        try:
            while not self.stop_event.is_set():
                t0 = time.monotonic()
                try:
                    self.tick()
                except Exception as e:
                    try:  # even if the event cannot be written (database locked), the loop must not die
                        self.store.add_event("error", _("core tick failed"), repr(e)[:500], "warn", "core")
                    except Exception:  # noqa: BLE001
                        traceback.print_exc()
                # Wait between ticks in one-second steps, so a stop request from the app is noticed within a second.
                # The number of steps is limited; even if the clock jumps or wait returns early,
                # the loop does not spin out of control.
                end = t0 + max(1.0, self.interval)
                for _tick in range(int(max(1.0, self.interval)) + 1):
                    left = end - time.monotonic()
                    if self.stop_event.is_set() or left <= 0:
                        break
                    self.stop_event.wait(min(1.0, left))
                    if _take_stop_request():
                        self.store.add_event("core", _("The core was stopped from the app"), topic="core")
                        self.stop()
        finally:
            if clip is not None:
                clip.stop()
            self.store.add(MODE_KEY, text="off")
            self.store.add_event("core", _("Core stopped"), topic="core")
            try:
                state_path().unlink()
            except OSError:
                pass  # already gone

    def stop(self) -> None:
        self.stop_event.set()


# ----------------------------------------------------------- single-instance lock
def lock_holder() -> int | None:
    """The pid of another live core that holds core.pid, else None."""
    try:
        pid = int((alice_home() / "core.pid").read_text().strip())
        if pid != os.getpid() and is_core(pid):
            return pid
    except (OSError, ValueError):
        pass  # no lock file, or not a number in it
    return None


def acquire_lock() -> bool:
    """Only one core runs at a time. Returns False if another live core is running."""
    lock = alice_home() / "core.pid"
    lock.parent.mkdir(parents=True, exist_ok=True)
    pid = lock_holder()
    if pid is not None:
        # A core started in the background has no stdout: without this line in core.log it ends without a trace.
        try:
            print(f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} core not started (pid {os.getpid()}): "
                  f"another core (pid {pid}) is still running", file=sys.stderr, flush=True)
        except Exception:  # noqa: BLE001 - no stderr, so it doesn't matter
            pass
        return False
    lock.write_text(str(os.getpid()))
    return True


def release_lock() -> None:
    lock = alice_home() / "core.pid"
    try:
        if lock.read_text().strip() == str(os.getpid()):
            lock.unlink()
    except (OSError, ValueError):
        pass  # already gone or held by another process


def release_lock_of(pid: Any) -> None:
    """Remove the lock of a core that was shut down from outside (if the lock belongs to that process)."""
    lock = alice_home() / "core.pid"
    try:
        if pid and lock.read_text().strip() == str(pid):
            lock.unlink()
    except (OSError, ValueError):
        pass  # already gone or held by another process


# ------------------------------------------------------------ system tray
def run_tray(core: Core) -> bool:
    """If pystray is available, run with a tray icon (it blocks the main thread). Otherwise False."""
    try:
        import pystray  # pyright: ignore[reportMissingImports] - optional 'core' extra
        from PIL import Image
    except ImportError:
        return False
    icon_path = Path(__file__).resolve().parent.parent / "app" / "static" / "icon.png"
    image = Image.open(icon_path) if icon_path.exists() else Image.new("RGB", (64, 64), (120, 80, 200))

    def set_mode(mode):
        def _set(icon, item):
            force_mode(mode)
            core.modes.forced = mode
        return _set

    def is_mode(mode):
        return lambda item: core.modes.forced == mode

    def open_app(icon, item):
        from alice.app import host

        if host.OWNER is not None and host.OWNER.open():  # the window as the core's child (#1198)
            return
        import subprocess

        exe = Path(sys.executable)
        pyw = exe.with_name("pythonw.exe")
        subprocess.Popen([str(pyw if pyw.exists() else exe), "-m", "alice", "app"])

    def quit_(icon, item):
        try:  # so the later question "why did it close?" does not go unanswered
            core.store.add_event("core", _("The core was closed from the tray"), topic="core")
        except Exception:  # noqa: BLE001
            pass
        core.stop()
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem(lambda item: _("Mode: {mode}", mode=_(MODE_NAMES.get(core.modes.current, core.modes.current))),
                         None,
                         enabled=False),
        pystray.MenuItem(_("Open ALICE"), open_app, default=True),
        pystray.MenuItem(_("Pin mode"), pystray.Menu(
            pystray.MenuItem(_("Auto"), set_mode(None), checked=is_mode(None), radio=True),
            *(pystray.MenuItem(_(MODE_NAMES[m]), set_mode(m), checked=is_mode(m), radio=True)
              for m in ("normal", "dev", "flight", "quiet")))),
        pystray.MenuItem(_("Quit"), quit_),
    )
    icon = pystray.Icon("alice", image, "ALICE", menu)
    def loop() -> None:
        try:
            core.run_forever()
        finally:
            icon.stop()  # so the tray icon also goes away when stopped from the app

    threading.Thread(target=loop, daemon=True).start()
    icon.run()
    return True


# ------------------------------------------------------ autostart
def runtime_launchers() -> tuple[str, ...]:
    from alice import runtime

    return runtime.LAUNCHERS


def start_detached(open_window: bool = False) -> bool:
    """Start the core in the background without a console (does nothing if it is already running).
    True if it was started. open_window: the core opens the app window as its child once the app is up (#1198)."""
    import subprocess

    if read_state().get("running"):
        return False
    from alice import runtime, winlauncher
    from alice.app.host import OPEN_WINDOW_ENV

    # Always the same environment (see alice.runtime), as alice-core.exe when there is one (#1198)
    exe = winlauncher.exe("core", runtime.python())
    # Error output goes to core.log: it used to go to DEVNULL, so no trace was left when the core crashed.
    err = _open_core_log()
    env = {k: v for k, v in os.environ.items() if k != OPEN_WINDOW_ENV}
    if open_window:
        env[OPEN_WINDOW_ENV] = "1"
    kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                              "stderr": err if err is not None else subprocess.DEVNULL, "cwd": str(Path.home()),
                              "env": env}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen([str(exe), "-m", "alice", "core", "run", "--tray"], **kwargs)
    finally:
        if err is not None:
            err.close()
    return True


def _open_core_log():
    """~/.alice/core.log (once it passes 2 MB it is moved to core.log.1), opened in append mode;
    None if it cannot be opened."""
    try:
        log = alice_home() / "core.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        if log.exists() and log.stat().st_size > 2_000_000:
            log.replace(log.with_suffix(".log.1"))
        return open(log, "ab")
    except OSError:
        return None


_crash_file = None
# faulthandler writes every Windows exception as it is raised, handled or not. UI Automation and comtypes raise COM
# errors (RPC facility, 0x8001....) and handle them all day, and it has no way to leave them out: the next start does.
# A block ends at the next header wherever it is, since two threads can write into the same line.
_HANDLED_COM = re.compile(rb"^Windows fatal exception: code 0x8001[0-9a-f]{4}\r?\n.*?"
                          rb"(?=Windows fatal exception|Fatal Python error|^--- |\Z)", re.M | re.S)


def _tidy_crash_log(path: Path, keep_raw: bool) -> None:
    """Take the handled COM errors out of the crash log. keep_raw: the last run did not end normally, so the file as
    it was goes to core-crash.log.1 too, in case one of them was the last thing it did."""
    try:
        raw = path.read_bytes()
        kept = _HANDLED_COM.sub(b"", raw)
        if kept == raw:
            return
        if keep_raw:
            path.with_name(path.name + ".1").write_bytes(raw)
        new = path.with_name(path.name + ".new")
        new.write_bytes(kept)
        new.replace(path)
    except OSError:
        pass  # not there yet, or still held open: the next start tidies it


def run_path() -> Path:
    """"<pid> <start time>" while a core runs, "ended" once it has ended on purpose."""
    return alice_home() / "core-run"


def _last_run() -> str:
    """How the run before this one ended, for the log; "" when nothing is known."""
    try:
        words = run_path().read_text(encoding="utf-8").split()
        if words == ["ended"]:
            return "the last run ended normally"
        pid, started = int(words[0]), float(words[1])
    except (OSError, ValueError, IndexError):
        return ""
    if pid == os.getpid():
        return ""
    said = f"the last run (pid {pid}) did NOT end normally: it crashed or was killed"
    if psutil.boot_time() > started:
        said += ", or the PC shut down (it has started again since)"
    return said


def mark_ended() -> None:
    """This core is ending on purpose (stopped, or restarting). Does nothing in any other process."""
    try:
        if run_path().read_text(encoding="utf-8").split()[0] == str(os.getpid()):
            run_path().write_text("ended", encoding="utf-8")
    except (OSError, IndexError):
        pass  # no mark to change


def enable_crash_log() -> None:
    """Native crashes (audio driver, CUDA, COM) were killing the process without leaving a Python trace:
    have faulthandler write the stacks of all threads to ~/.alice/core-crash.log. Each start is marked with a line
    that also says how the run before it ended; core.log gets the same line."""
    global _crash_file
    import faulthandler

    last = _last_run()
    try:
        run_path().write_text(f"{os.getpid()} {time.time()}", encoding="utf-8")
    except OSError:
        pass  # the next start then says nothing about this run
    started = f"{time.strftime('%Y-%m-%d %H:%M:%S')} core started (pid {os.getpid()})"
    if last:
        started += f"; {last}"
    try:
        path = alice_home() / "core-crash.log"
        _tidy_crash_log(path, keep_raw="NOT" in last)
        f = open(path, "a", encoding="utf-8")
        f.write(f"\n--- {started}\n")
        f.flush()
        faulthandler.enable(f, all_threads=True)
        old, _crash_file = _crash_file, f  # must stay open: faulthandler holds the file handle
        if old is not None:
            # A second start in the same process (tests, an in-process restart): faulthandler now writes to the new
            # file, so close the old one instead of leaving it to the garbage collector (ResourceWarning).
            old.close()
    except (OSError, ValueError, RuntimeError):
        pass  # crash logging is optional
    try:
        print(f"=== {started}", file=sys.stderr, flush=True)
    except Exception:  # noqa: BLE001 - no stderr, so it doesn't matter
        pass


def autostart_path() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home())) / r"Microsoft\Windows\Start Menu\Programs\Startup" / "ALICE Core.lnk"
    if sys.platform == "darwin":
        return Path.home() / "Library/LaunchAgents/ai.alice.core.plist"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "autostart" / "alice-core.desktop"


def install_autostart() -> Path:
    """Start the core without a console when the session starts."""
    import subprocess

    from alice import runtime

    path = autostart_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    from alice import winlauncher

    # autostart should use the same Python as a manual start (see alice.runtime), as alice-core.exe (#1198)
    exe = winlauncher.exe("core", runtime.python())
    if sys.platform == "win32":
        target = exe
        icon = Path(__file__).resolve().parent.parent / "app" / "static" / "alice.ico"
        ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('" + str(path).replace("'", "''") + "');"
              f"$s.TargetPath='{target}';$s.Arguments='-m alice core run --tray';"
              f"$s.WorkingDirectory='{Path.home()}';$s.IconLocation='{icon}';$s.Description='ALICE core';$s.Save()")
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, capture_output=True)
    elif sys.platform == "darwin":
        path.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict>'
            "<key>Label</key><string>ai.alice.core</string><key>ProgramArguments</key><array>"
            f"<string>{exe}</string><string>-m</string><string>alice</string><string>core</string>"
            "<string>run</string></array><key>RunAtLoad</key><true/></dict></plist>\n", encoding="utf-8")
    else:
        path.write_text(f"[Desktop Entry]\nType=Application\nName=ALICE Core\nExec={exe} -m alice core run --tray\n"
                        "X-GNOME-Autostart-enabled=true\nNoDisplay=true\n", encoding="utf-8")
    return path


def uninstall_autostart() -> bool:
    p = autostart_path()
    if p.exists():
        p.unlink()
        return True
    return False
