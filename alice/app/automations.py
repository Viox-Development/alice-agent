"""Automations → Rules and tasks: rules, scheduled tasks and feeds (`alice rules`, `alice tasks`, `alice feeds`).

Rules and tasks are written as plain sentences, as on the command line ("GPU 85 dereceyi 2 dakika geçerse haber ver"
= notify me if the GPU stays above 85 degrees for 2 minutes, "her sabah 9'da Discord'u özetle" = summarize Discord
every morning at 9). The fast model translates the sentence, the app shows what it understood, and it is saved once
the user confirms. The running core re-reads the files on every turn; no restart is needed.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

from alice import hosts, state_file
from alice.config import alice_home
from alice.core.rules import Rule, RuleSet, fmt_duration, parse_rule
from alice.core.schedule import Cron, ScheduledTask, TaskStore, parse_task
from alice.i18n import _


def _failed(e: Exception) -> str:
    """What the form shows when no model could read the sentence: why in words, not the router's raw lines (#1034)."""
    from alice.providers.explain import one_line

    return _("No model could read the sentence: {why}", why=one_line(list(getattr(e, "errors", []) or [str(e)])))


def _unreadable(what: str, e: Exception) -> dict[str, Any]:
    """The model's answer broke in a way nothing expects (an empty reply, a bad shape): the form says the sentence
    couldn't be read, instead of the request failing with a 500 (#1158 item 46)."""
    logging.getLogger(__name__).warning("reading a sentence as %s failed", what, exc_info=e)
    return {"ok": False, "error": _("Couldn't read this as {what}: {error}", what=what, error=str(e) or type(e).__name__)}


def _when(ts: float | None) -> str:
    return datetime.fromtimestamp(ts).strftime("%d.%m %H:%M") if ts else ""


def _at(d: dict[str, Any]) -> int | None:
    """Where Undo puts a deleted rule, task or hook back (#1151); absent for a new one, which goes at the end."""
    at = d.get("at")
    return None if at is None or at == "" else int(at)


def rule_view(r: Rule) -> dict[str, Any]:
    cond = f"{r.metric} {r.op} {r.threshold:g}" + (_(", for {duration}", duration=fmt_duration(r.duration)) if r.duration else "")
    # "Ekran kartı {value:.0f}°C" -> "Ekran kartı …°C": so placeholders don't show up raw on screen
    message = re.sub(r"\{(value|match|key|threshold)(:[^}]*)?\}", "…", _(r.message))
    return {"id": r.id, "text": _(r.description) if r.description else cond, "condition": cond, "message": message, "severity": r.severity,
            "modes": r.modes, "confirm": r.confirm, "agent": r.prompt if r.action == "agent" else "",
            "enabled": r.enabled}


def task_view(t: ScheduledTask) -> dict[str, Any]:
    try:
        nxt = _when(t.next_run(datetime.now().timestamp()).timestamp()) if t.enabled else ""
    except ValueError:
        nxt = _("never comes")
    return {"id": t.id, "text": t.description or t.prompt[:80], "prompt": t.prompt, "when": Cron(t.cron).describe(),
            "cron": t.cron, "next": nxt, "last": _when(t.last_run), "result": t.last_result[:600],
            "catch_up": t.catch_up, "once": t.once, "enabled": t.enabled, "pending": t.pending}


def wake_view(w: Any) -> dict[str, Any]:
    """A wake as its row shows it, and as the form shows it before it is saved."""
    last, now = w.state.get("last_event") or {}, datetime.now().timestamp()
    try:
        nxt = w.next_time(now) if w.enabled else None
    except ValueError:
        nxt = None
    then = {"chat": _("goes on in the chat"), "new_chat": _("starts a task"), "notify": _("sends a notification"),
            "command": _("runs a command")}[w.then]
    return {"id": w.id, "text": w.description or w.describe(), "when": w.when(), "only_if": "; ".join(w.only_if()), "then": then,
            "task": w.task, "notify": w.then == "notify", "command": w.then == "command", "every": w.every, "enabled": w.enabled, "status": w.status(),
            "on": w.on, "last": _when(w.state.get("last_run")), "event": _when(last.get("at")), "why": last.get("why") or "",
            "next": _when(nxt), "until": _when(w.until), "waiting": len(w.state.get("waiting") or [])}


def open_file(path: Path) -> None:
    if hosts.place() == hosts.WEB:
        return  # nobody sits here: the page shows the file itself (alice/app/own_files.py)
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)



KIND_PROMPT = """A desktop assistant keeps three kinds of standing requests.
task: do something at a given time or on a schedule ("every morning at 9 summarize my mail", "remind me tomorrow at 10").
rule: watch for something and tell the user when it happens ("tell me when the build fails", "let me know if the price drops").
  Also everything about a measurement (temperature, disk, memory, heart rate), whatever is to be done then.
wake: do a job, not only tell, when something happens ("when a zip arrives in Downloads, unpack it", "when the report file changes, sum it up").
The request may be in any language. Reply with one word, task or rule or wake, for this request: {text}"""


WAKE_PROMPT = """Convert the user's request into a trigger for a desktop assistant (ALICE): when something happens, and only if
a condition holds, she does a job. Now: {now}. The user's home folder: {home}.
Reply ONLY with JSON; leave out what the request does not say:
{{"on": "file" (a file appears or changes) | "time" | "task" (one of her tasks ends) | "command" (a background command ends)
    | "program_starts" | "program_ends" | "pr" (the checks of a pull request end, or it is merged or closed)
    | "message" (one of the feeds brings something: {feeds}),
  "target": "<file: absolute path, folder or pattern like {home}/Downloads/*.zip; time: 5-field cron; program_*: its name, like blender;
    pr: owner/repo#12; message: the feed's name>",
  "match": "<regular expression for the file's name, the task's title or the sender of a message>",
  "result": "ok" | "fail", "contains": "<regular expression in the result>",
  "hours": "<only then, like 08:00-22:00>", "modes": ["!flight"] (not while DCS or War Thunder runs),
  "question": "<a yes/no question about the event, only if no pattern can decide it>",
  "then": "new_chat" (she does the job) | "notify" (only tell the user), "every": <true if it is meant each time>,
  "days": <how long to wait, if the request says so>,
  "task": "<complete, self-contained instruction in the user's language; for notify, the words to tell them>"}}
User request: {text}"""


def sentence_kind(text: str, router) -> str:
    """task, rule or wake for one typed sentence, decided by the fast model in whatever language the sentence is in."""
    res = router.chat("fast", [{"role": "user", "content": KIND_PROMPT.format(text=text)}], temperature=0, max_tokens=5)
    word = (res.text or "").strip().lower()
    return "task" if "task" in word else "wake" if "wake" in word else "rule"



def _fields(value: Any) -> tuple[str, ...]:
    """The fields of an HTTP hook: a list, or what was typed ("name, ok")."""
    rows = value if isinstance(value, list) else str(value or "").split(",")
    return tuple(dict.fromkeys(f for f in (str(r).strip() for r in rows) if f))


class Automations:
    def __init__(self, router: Any, cfg: Any = None, rules_path: Path | None = None, tasks_path: Path | None = None,
                 wakes: Any = None):
        self.router, self.cfg = router, cfg
        self.wakes = wakes  # alice/core/wakes.py
        self.rules_path, self.tasks_path = rules_path, tasks_path

    def view(self) -> dict[str, Any]:
        from alice.core.feeds import feeds_path, load_feeds
        from alice.core.service import read_state

        feeds, errors = load_feeds()
        rules, tasks = RuleSet(self.rules_path), TaskStore(self.tasks_path)
        closed = [s.path for s in (rules, tasks, self.wakes) if s is not None and s.unread]
        return {"rules": [rule_view(r) for r in rules.rules],
                "tasks": [task_view(t) for t in tasks.tasks],
                "file_problems": [str(state_file.Closed(p)) for p in closed] + [
                    state_file.text(n, alice_home()) for n in state_file.notes(alice_home()) if not state_file.is_chat(n)],
                "feeds": [{"name": f.name, "describe": f.describe(), "enabled": f.enabled, "agent": f.agent}
                          for f in feeds],
                "feed_errors": errors, "feeds_path": str(feeds_path()), "feeds_file": feeds_path().exists(),
                "core_running": bool(read_state().get("running")), **self._hooks_view(),
                "wakes": [wake_view(w) for w in reversed(self.wakes.rows)] if self.wakes is not None else []}

    # ------------------------------------------------------------------ wakes: when this happens, do that (#1970)
    def _wake_parse(self, d: dict[str, Any]) -> dict[str, Any]:
        """Like a rule: the user sees what was understood before it is saved."""
        from alice.decider import extract_json
        from alice.providers.router import AllProvidersFailed
        from alice.tools.wake import built, unknown

        text = str(d.get("text", "")).strip()
        if not text:
            return {"ok": False, "error": _("empty")}
        from alice.core.feeds import load_feeds

        feeds = ", ".join(f.name for f in load_feeds()[0] if f.enabled) or "none"
        ask = WAKE_PROMPT.format(feeds=feeds, now=datetime.now().strftime("%Y-%m-%d %A %H:%M"), home=Path.home().as_posix(), text=text)
        try:
            res = self.router.chat("fast", [{"role": "user", "content": ask}], temperature=0, max_tokens=800)
            data = extract_json(res.text)
        except AllProvidersFailed as e:
            return {"ok": False, "error": _failed(e)}
        except Exception as e:  # noqa: BLE001 - see _unreadable
            return _unreadable(_("a job for when something happens"), e)
        if not isinstance(data, dict):
            return _unreadable(_("a job for when something happens"), ValueError(str(res.text)[:200]))
        w = built({"then": "new_chat", **data, "description": text})
        if unknown(self.wakes, w):
            return {"ok": False, "error": _("{name} can't be looked at. Check its name and the connection.", name=w.target or _("a feed"))}
        return {"ok": True, "wake": asdict(w), "view": wake_view(w)}

    def _wake_add(self, d: dict[str, Any]) -> dict[str, Any]:
        from alice.core.wakes import Wake

        w = Wake.from_dict(dict(d.get("wake") or {}))
        for k in ("waiting", "left_out", "going", "going_left", "again", "tries", "yes"):
            w.state.pop(k, None)  # one put back by Undo starts anew
        old = dict(d.get("replace") or {})  # a rule or a task that was edited until it became one of these
        self.wakes.add(w)
        if old.get("kind") == "rule":
            RuleSet(self.rules_path).remove(str(old.get("id", "")))
        elif old.get("kind") == "task":
            TaskStore(self.tasks_path).remove(str(old.get("id", "")))
        return {"ok": True}

    def _wake_rm(self, d: dict[str, Any]) -> dict[str, Any]:
        w = self.wakes.get(str(d.get("id", "")))
        if w is None:
            return {"ok": False, "error": _("this one is gone already")}
        gone = asdict(w)
        self.wakes.remove(w.id)
        return {"ok": True, "undo": {"action": "wake_add", "wake": gone}}

    def _wake_enable(self, d: dict[str, Any]) -> dict[str, Any]:
        ok = self.wakes.enable(str(d.get("id", "")), bool(d.get("on")))
        return {"ok": True} if ok else {"ok": False, "error": _("this one is gone already")}

    def _wake_test(self, d: dict[str, Any]) -> dict[str, Any]:
        """Plays one sample event: would it fire, and what would ALICE read? Nothing is done and no model is asked."""
        from alice.core.wakes import ENDS
        from alice.happened import Happening

        w = self.wakes.get(str(d.get("id", "")))
        if w is None:
            return {"ok": False, "error": _("this one is gone already")}
        ok = bool(d.get("fine", True))
        h = Happening(w.on, str(d.get("name") or ""), str(d.get("sample") or ""), w.sid, w.target.lstrip("#"),
                      ok if w.on in ENDS else None)
        says, _sep, reads = self.wakes.test(w, h).partition("\n")
        return {"ok": True, "says": says, "reads": reads if w.then != "notify" else w.task}

    # ------------------------------------------------------------------ hooks
    def _hooks_view(self) -> dict[str, Any]:
        from alice import hook_http
        from alice import hooks as hk

        source, in_config = hk.read_file(), hk.config_hooks(self.cfg)
        row = lambda h, i: {"index": i, "event": h.event, "matcher": h.matcher, "command": h.label,  # noqa: E731
                            "timeout": h.timeout, "fixed": i < 0, "background": not h.waited, "last": h.last(),
                            "fields": list(h.fields), "http": bool(h.url)}
        return {"hooks": [row(h, i) for i, h in enumerate(source.hooks)] + [row(h, -1) for h in in_config.hooks],
                "hook_problems": [text for s in (source, in_config) if (text := s.text())],
                "hook_http_on": hk.Hooks([], cfg=self.cfg).http_on, "hook_fields": list(hook_http.FIELDS),
                "hook_events": list(hk.EVENTS), "hook_background": [e for e in hk.EVENTS if e not in (*hk.CAN_BLOCK, *hk.TELLS)],
                "hooks_path": str(hk.hooks_path())}

    def _hook_add(self, d: dict[str, Any]) -> dict[str, Any]:
        from alice import hook_http
        from alice import hooks as hk

        url, fields, form = str(d.get("url") or "").strip(), _fields(d.get("fields")), str(d.get("format") or "json")

        def add(address: str) -> None:
            hk.add_hook(str(d.get("event", "")), str(d.get("command", "")), str(d.get("matcher", "")),
                        float(d.get("timeout") or 30), str(d.get("on_failure") or "ignore"), _at(d),
                        d.get("background") is True, address, fields, form)

        if not url:
            add("")
            return {"ok": True}
        hook_http.check(url, fields, form)
        hk.saveable()  # before the address is put away
        with hook_http.saving():
            try:
                add(hook_http.keep(url))
            finally:  # a hook that was refused, and the ones deleted before, leave no address behind
                source, in_config = hk.read_file(), hk.config_hooks(self.cfg)
                if not source.problems and not in_config.problems and not getattr(self.cfg, "problem", ""):  # a hook that can't be read may still use one
                    hook_http.forget_unused(h.url for h in source.hooks + in_config.hooks)
        return {"ok": True}

    def _hook_rm(self, d: dict[str, Any]) -> dict[str, Any]:
        from alice import hooks as hk

        i = int(d.get("index", -1))
        h = hk.remove_hook(i)
        if h.url:
            return {"ok": True, "undo": {"action": "hook_add", "event": h.event, "url": h.url, "fields": list(h.fields),
                                         "format": h.format, "matcher": h.matcher, "timeout": h.timeout, "at": i}}
        return {"ok": True, "undo": {"action": "hook_add", "event": h.event, "command": h.command, "matcher": h.matcher,
                                     "timeout": h.timeout, "on_failure": h.on_failure, "at": i,
                                     **({"background": True} if h.background else {})}}

    def _hook_test(self, d: dict[str, Any]) -> dict[str, Any]:
        from alice import hooks as hk

        rows = hk.file_hooks()
        i = int(d.get("index", -1))
        if not 0 <= i < len(rows):
            raise ValueError(_("no such hook"))
        h = rows[i]
        r = hk.Hooks([h], cfg=self.cfg)._run_one(h, *hk.sample(h.event))
        return {"ok": True, "code": r.code, "stdout": r.stdout, "stderr": r.stderr}

    def action(self, action: str, d: dict[str, Any]) -> dict[str, Any]:
        # Only the panel's own "_name" methods: a leading underscore would reach dunders like __init__.
        fn = getattr(self, "_" + action, None) if action.isidentifier() and not action.startswith("_") else None
        if fn is None:
            return {"ok": False, "error": _("unknown action: {action}", action=action)}
        try:
            return fn(d)
        except (ValueError, TypeError, KeyError, OSError) as e:  # OSError: a rule, task or feeds file can't be written
            return {"ok": False, "error": str(e) or type(e).__name__}

    # ------------------------------------------------------------------ one sentence, either kind
    def _parse(self, d: dict[str, Any]) -> dict[str, Any]:
        """A sentence typed into one box: the model says whether it is a task (do something at a time or on a schedule)
        or a rule (tell me when something happens), so it works in any language (#1120). The answer carries kind."""
        from alice.providers.router import AllProvidersFailed

        text = str(d.get("text", "")).strip()
        if not text:
            return {"ok": False, "error": _("empty")}
        try:
            kind = sentence_kind(text, self.router)
        except AllProvidersFailed as e:
            return {"ok": False, "error": _failed(e)}
        except Exception as e:  # noqa: BLE001 - see _unreadable
            return _unreadable(_("a rule or a task"), e)
        if kind == "wake" and self.wakes is None:
            kind = "rule"  # the core without the app has no chats to wake
        out = self._task_parse(d) if kind == "task" else self._wake_parse(d) if kind == "wake" else self._rule_parse(d)
        return {**out, "kind": kind}

    # ------------------------------------------------------------------ rules
    def _rule_parse(self, d: dict[str, Any]) -> dict[str, Any]:
        """Translate the sentence into a rule but don't save it: the user should see what was understood and confirm."""
        from alice.core.store import Store
        from alice.providers.router import AllProvidersFailed

        text = str(d.get("text", "")).strip()
        if not text:
            return {"ok": False, "error": _("empty")}
        try:
            with Store() as st:
                rule = parse_rule(text, self.router, st)
        except AllProvidersFailed as e:
            return {"ok": False, "error": _failed(e)}
        except ValueError:
            raise  # the model answered, with no rule in it: action() shows that message
        except Exception as e:  # noqa: BLE001 - see _unreadable
            return _unreadable(_("a rule"), e)
        return {"ok": True, "rule": rule.__dict__, "view": rule_view(rule)}

    def _rule_add(self, d: dict[str, Any]) -> dict[str, Any]:
        rule = Rule.from_dict(dict(d.get("rule") or {}))
        return self._save("rule", rule, d.get("replace"), _at(d))

    def _save(self, kind: str, item: Rule | ScheduledTask, replace: Any, at: int | None = None) -> dict[str, Any]:
        """Save a new rule or task, or one edited from a row (#1158): replace = {kind, id} of the row. The same kind
        takes the old one's place; the other kind is added and only then is the old one removed, so a save that fails
        loses nothing."""
        rules, tasks = RuleSet(self.rules_path), TaskStore(self.tasks_path)
        old_kind, old_id = "", ""
        if replace:
            old_kind, old_id = str(dict(replace).get("kind", "")), str(dict(replace).get("id", ""))
            if old_kind not in ("rule", "task"):
                return {"ok": False, "error": _("unknown kind: {kind}", kind=old_kind)}
            old = rules.get(old_id) if old_kind == "rule" else tasks.get(old_id)
            if old is None:
                return {"ok": False, "error": _("no such rule") if old_kind == "rule" else _("no such task")}
            item.enabled = old.enabled
        if isinstance(item, Rule):
            if old_kind == "rule":
                rules.replace(old_id, item)
            else:
                rules.add(item, at)
        elif old_kind == "task":
            tasks.replace(old_id, item)
        else:
            tasks.add(item, at)
        if old_kind and old_kind != kind:
            if old_kind == "rule":
                rules.remove(old_id)
            else:
                tasks.remove(old_id)
        return {"ok": True}

    def _rule_rm(self, d: dict[str, Any]) -> dict[str, Any]:
        rules, rid = RuleSet(self.rules_path), str(d.get("id", ""))
        rules.known()
        i = next((i for i, r in enumerate(rules.rules) if r.id == rid), None)
        if i is not None:
            gone = asdict(rules.rules[i])
            if rules.remove(rid):
                # what Undo sends back to put it in its place (#1151)
                return {"ok": True, "undo": {"action": "rule_add", "rule": gone, "at": i}}
        return {"ok": False, "error": _("no such rule")}

    def _rule_enable(self, d: dict[str, Any]) -> dict[str, Any]:
        if RuleSet(self.rules_path).set_enabled(str(d.get("id", "")), bool(d.get("on"))):
            return {"ok": True}
        return {"ok": False, "error": _("no such rule")}

    # ------------------------------------------------------------------ tasks
    def _task_parse(self, d: dict[str, Any]) -> dict[str, Any]:
        from alice.providers.router import AllProvidersFailed

        text = str(d.get("text", "")).strip()
        if not text:
            return {"ok": False, "error": _("empty")}
        try:
            task = parse_task(text, self.router)
        except AllProvidersFailed as e:
            return {"ok": False, "error": _failed(e)}
        except ValueError:
            raise  # the model answered, with no task in it: action() shows that message
        except Exception as e:  # noqa: BLE001 - see _unreadable
            return _unreadable(_("a task"), e)
        v = task_view(task)
        v["next"] = _when(task.next_run(datetime.now().timestamp()).timestamp())
        return {"ok": True, "task": task.__dict__, "view": v}

    def _task_add(self, d: dict[str, Any]) -> dict[str, Any]:
        task = ScheduledTask.from_dict(dict(d.get("task") or {}))
        return self._save("task", task, d.get("replace"), _at(d))

    def _task_rm(self, d: dict[str, Any]) -> dict[str, Any]:
        tasks, tid = TaskStore(self.tasks_path), str(d.get("id", ""))
        tasks.known()
        i = next((i for i, t in enumerate(tasks.tasks) if t.id == tid), None)
        if i is not None:
            gone = asdict(tasks.tasks[i])
            if tasks.remove(tid):
                return {"ok": True, "undo": {"action": "task_add", "task": gone, "at": i}}
        return {"ok": False, "error": _("no such task")}

    def _task_set(self, d: dict[str, Any], **change: Any) -> dict[str, Any]:
        ts = TaskStore(self.tasks_path)
        t = ts.get(str(d.get("id", "")))
        if t is None:
            return {"ok": False, "error": _("no such task")}
        for k, v in change.items():
            setattr(t, k, v)
        ts.save()
        return {"ok": True}

    def _task_run(self, d: dict[str, Any]) -> dict[str, Any]:
        """Runs on the next core turn (when the core starts, if it is off)."""
        return self._task_set(d, pending=True)

    def _task_enable(self, d: dict[str, Any]) -> dict[str, Any]:
        return self._task_set(d, enabled=bool(d.get("on")))

    # ------------------------------------------------------------------ feeds
    def _feed_open(self, d: dict[str, Any]) -> dict[str, Any]:
        """Open feeds.toml in the editor; if it doesn't exist, create it with the sample file."""
        from alice.core.cli import FEED_TEMPLATE
        from alice.core.feeds import feeds_path

        p = feeds_path()
        created = not p.exists()
        if created:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(FEED_TEMPLATE, encoding="utf-8")
        try:
            open_file(p)
        except OSError as e:
            return {"ok": False, "error": _("could not open: {error}", error=f"{e} ({p})")}
        return {"ok": True, "created": created, "path": str(p)}

    def _feed_enable(self, d: dict[str, Any]) -> dict[str, Any]:
        """A feed's switch (#1158): it was on or off only by editing feeds.toml. The core reads the file again when it
        changes."""
        from alice.core.feeds import load_feeds, set_feed_enabled

        name, on = str(d.get("name", "")), bool(d.get("on"))
        set_feed_enabled(name, on)
        feeds, errors = load_feeds()
        feed = next((f for f in feeds if f.name == name), None)
        if on and feed is not None and not feed.enabled:  # an unfilled sample value keeps it off
            why = next((e for e in errors if name in e), "")
            return {"ok": False, "error": why or _("{name} stays off", name=name)}
        return {"ok": True}

    def _feed_test(self, d: dict[str, Any]) -> dict[str, Any]:
        """Poll now and show what the condition says for each item (no notification is sent)."""
        from alice.core.feeds import FeedMonitor, load_feeds

        feeds, _errors = load_feeds()
        feed = next((f for f in feeds if f.name == d.get("name")), None)
        if feed is None:
            return {"ok": False, "error": _("no such feed")}
        decider = None
        if feed.when.ask or feed.escalate.ask:
            from alice.decider import Decider

            decider = Decider.from_config(self.cfg, self.router)
        try:
            verdicts = FeedMonitor(cfg=self.cfg, decider=decider).explain(feed)
        except Exception as e:  # noqa: BLE001 - service error (wrong key, no channel): show it on screen
            return {"ok": False, "error": str(e)[:400]}
        return {"ok": True, "total": len(verdicts), "passed": sum(v.ok for v in verdicts),
                "items": [{"title": v.title[:160], "body": v.body[:200], "ok": v.ok, "reason": v.reason,
                           "severity": v.severity} for v in verdicts[:20]]}
