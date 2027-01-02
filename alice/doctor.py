"""Checks for the new `alice doctor` features: each returns a row of (name, status, detail).

Status: "ok" working | "warn" working but missing/limited | "off" disabled/not installed (not an error) | "fail" broken.
Checks that make network requests run with a short timeout; if one fails, the others still run.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from alice import keyshapes
from alice.i18n import _


@dataclass
class Check:
    name: str
    status: str  # ok | warn | off | fail
    detail: str
    fix: str = ""


def _safe(name: str, fn: Callable[[], Check]) -> Check:
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - if a check crashes, record it as "fail" so the others keep running
        return Check(name, "fail", f"{type(e).__name__}: {str(e)[:160]}")


# ------------------------------------------------------------------------------------------- checks
def _connect_calendar() -> str:
    return _google("alice connect google_calendar")


def _google(command: str, page: str = "") -> str:
    """Where Google is connected; the command too, where there is a terminal."""
    from alice import hosts

    page = page or _("Connections → Services → Google")
    return page if hosts.place() == hosts.WEB else _("{page} (command: {command})", page=page, command=command)


def key_refused(key: str) -> bool:
    """Does Google refuse this Gemini key? Asking for the list of models costs nothing. Raises httpx.HTTPError offline."""
    import httpx

    return httpx.get("https://generativelanguage.googleapis.com/v1beta/models", params={"pageSize": 1}, timeout=15,
                     headers={"x-goog-api-key": key}).status_code in (400, 401, 403)


def check_live(cfg, network: bool = True) -> Check:
    """What the live voice needs here: a key Google takes, the websockets package, a microphone. A refused key was
    "Cloud voice: ready" everywhere, as only its presence was looked at."""
    import importlib.util

    from alice.voice import live_models, one_model
    from alice.voice.audio import mic_available

    name, wanted = _("Live voice"), one_model.enabled(cfg)
    if not wanted and str((cfg.data.get("voice") or {}).get("mode", "live")) != "live":
        return Check(name, "off", _("off ([voice] mode)"))
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return Check(name, "fail" if wanted else "off", _("no GEMINI_API_KEY, so Gemini Live can't be used"),
                     _("add GEMINI_API_KEY"))
    if importlib.util.find_spec("websockets") is None:
        from alice.deps import install_line

        return Check(name, "fail", _("the websockets package is missing"), install_line("voice"))
    from alice.config import read_env

    saved = read_env().get("GEMINI_API_KEY", "")
    if saved and saved != key:  # a variable of the system comes before ~/.alice/.env
        return Check(name, "warn", _("another GEMINI_API_KEY is set in the system's environment variables, and it is used "
                                     "in place of the one saved in Settings"), _("remove that variable and restart ALICE"))
    model = live_models.models(cfg)[0]
    if network:
        import httpx

        try:
            refused = key_refused(key)
        except httpx.HTTPError as e:
            return Check(name, "warn", _("Google can't be reached: {error}", error=str(e)[:120]))
        if refused:
            return Check(name, "fail", _("Google refuses the Gemini key"), _("paste a new one in Settings, Keys"))
    if live_models.unpaid(cfg):
        return Check(name, "warn", _("the Gemini balance or spend cap is used up"), "aistudio.google.com/billing")
    if not mic_available():
        return Check(name, "warn", _("no microphone found"), _("plug one in or allow it in the system's privacy settings"))
    return Check(name, "ok", _("{model}: the key works", model=model) if network else _("key present (not tested)"))


def check_keys() -> Check:
    """Is every key saved in Settings the one in use? A refused provider with a good key on the page had no explanation."""
    from alice.config import overridden_keys, read_env

    name, other = _("Keys"), overridden_keys()
    if other:
        return Check(name, "warn", _("set in the system's environment variables too, and used in place of the ones saved in "
                                     "Settings: {keys}", keys=", ".join(other)), _("remove those variables and restart ALICE"))
    saved = len(read_env())
    return Check(name, "ok" if saved else "off", _("{n} saved in Settings, all in use", n=saved) if saved else _("none saved"))


def check_grounding(cfg, network: bool = True) -> Check:
    name = _("Google search")
    if not cfg.agent.get("search_grounding", True):
        return Check(name, "off", _("off ([agent] search_grounding = false)"))
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return Check(name, "off", _("no GEMINI_API_KEY: web_search uses DuckDuckGo/Bing"), _("add GEMINI_API_KEY"))
    if not network:
        return Check(name, "ok", _("key present (not tested)"))
    from alice.tools import web

    t0 = time.monotonic()
    try:
        res = web.gemini_search("today's date", key, str(cfg.agent.get("grounding_model", "gemini-flash-latest")),
                                timeout=20)
    except ValueError as e:
        return Check(name, "warn", _("not working ({error}); falling back to DuckDuckGo/Bing", error=str(e)[:120]),
                     _("grounding may be off on a free key; that's fine, the classic search works"))
    finally:
        web._grounding["down_until"] = 0.0  # the doctor's probe must not lock real usage for an hour
    return Check(name, "ok", _("working ({secs} s, {n} sources)", secs=f"{time.monotonic() - t0:.1f}",
                                n=len(res["sources"])))


def check_memory(cfg) -> Check:
    """Memory is the beyin vault (alice.kasa, ~/.alice/kasa): on or off, and how many notes it holds."""
    name = _("Memory")
    from alice import kasa

    if not (cfg.data.get("memory") or {}).get("enabled", True):
        return Check(name, "off", _("off ([memory] enabled = false)"))
    if not kasa.supported():
        return Check(name, "warn", _("needs Python 3.11 or newer"))
    notes = len(kasa.tree())
    if not notes:
        return Check(name, "ok", _("empty so far (it fills up with the first conversations)"))
    return Check(name, "ok", _("{notes} notes in the vault", notes=notes))


def check_projects(cfg) -> Check:
    name = _("Projects")
    from alice import hosts, projects

    if not projects.enabled(cfg):
        return Check(name, "off", _("off ([projects] enabled = false)"))
    scanned, found = projects.load()
    if hosts.place() == hosts.WEB and not found:  # a new home has none, and nobody there has a folder to name
        projects.get(cfg)  # looks in the background, when the last look is old
        return Check(name, "ok", _("none yet; ALICE finds them by herself"))
    if not scanned:
        return Check(name, "warn", _("not scanned yet (scanned in the background on first start)"),
                     _("start a conversation with alice"))
    age = (time.time() - scanned) / 3600
    top = ", ".join(p.name for p in found[:4])
    return Check(name, "ok" if found else "warn", _("{n} projects (scanned {hours} hours ago)", n=len(found),
                                                       hours=f"{age:.0f}")
                 + (f": {top}" if top else ""), "" if found else _("add your project folder to [projects] paths"))


def check_calendar(cfg, network: bool = True) -> Check:
    name = _("Google Calendar")
    from alice.connect import runner
    from alice.connect.manifest import discover

    m = discover(cfg)[0].get("google_calendar")
    if m is None:
        return Check(name, "off", _("connection definition is off"))
    ok, why = runner.ready(m)
    if ok and network and "upcoming" in m.actions:
        # Looked "Bağlı" (connected) but 404'd on every request ({calendarId} unfilled): read it once for real.
        from datetime import datetime, timedelta

        now = datetime.now().astimezone()
        try:
            runner.call(m, m.actions["upcoming"], {"timeMin": now.isoformat(),
                                                   "timeMax": (now + timedelta(days=1)).isoformat(), "maxResults": 1},
                        cache=False)
        except Exception as e:  # noqa: BLE001
            return Check(name, "fail", _("connected but can't be read: {error}", error=str(e)[:120]), _connect_calendar())
    if ok:
        return Check(name, "ok", _("connected"))
    from alice.connect import oauth, shared_google, store

    if oauth.needs_sign_in(m.name):
        ended = _("the Google sign-in is invalid; ALICE can't refresh the token itself")
        if store.get(m.name).get("shared"):  # ALICE's own client: there is no app of the user's to publish
            return Check(name, "fail", ended, _connect_calendar())
        from alice.setup_google import PUBLISH_STEP, STEPS

        # Was connected, but Google rejects the sign-in: not "off" (disabled), but something the user must fix.
        return Check(name, "fail", ended,
                     _connect_calendar() + _(". If it happens every week, first press 'Publish app' at {url}, so that "
                                            "it says 'In production'", url=STEPS[PUBLISH_STEP][1]))
    no_client = ("GOOGLE_CLIENT_ID" in why or not os.environ.get("GOOGLE_CLIENT_ID")) and not shared_google.client(m.name)[0]
    fix = _google("alice setup google") if no_client else _connect_calendar()
    return Check(name, "off", why, fix)


def check_gmail(cfg, network: bool = True) -> Check:
    name = "Gmail"
    from alice.connect import store
    from alice.tools import gmail

    accs = gmail.accounts()
    if not accs:
        return Check(name, "off", _("no connected account"),
                     _google("alice setup google", _("Connections → Services → Google → Add a Gmail account")))
    from alice.connect import oauth

    parts, bad = [], []
    for acc in accs:
        email = store.get(gmail.PREFIX + acc).get("email", "")
        if oauth.needs_sign_in(gmail.PREFIX + acc):
            bad.append(_("{account}: sign-in invalid, sign in again", account=acc))
            continue
        if network:
            try:
                gmail.token(acc)
            except Exception as e:  # noqa: BLE001
                bad.append(f"{acc}: {str(e)[:80]}")
                continue
        parts.append(f"{acc}" + (f" ({email})" if email else ""))
    if bad:
        return Check(name, "warn", "; ".join(parts + bad),
                     _("connect the broken account again: Connections → Services → Google → Add a Gmail account (same name)"))
    return Check(name, "ok", ", ".join(parts))


def check_sandbox(cfg) -> Check:
    name = _("Command sandbox")
    from alice import hosts, sandbox

    ctx = type("C", (), {"config": cfg})()
    m = sandbox.mode(ctx)
    if m == "off":
        return Check(name, "off", _("off ([agent] sandbox = off)"))
    if hosts.place() == hosts.WEB and m == "auto":
        return Check(name, "ok", _("commands run in a container of your own; in a turn that read outside content they ask for approval"))
    backend, problem = sandbox.backend()
    if problem:
        return Check(name, "warn", _("{mode} mode but it can't be set up: {problem}", mode=m, problem=problem)
                     + (_("; in a turn that read outside content, commands ask for approval") if m == "auto"
                        else _("; commands fail")),
                     problem.split(": ", 1)[-1] if "apt" in problem else "")
    return Check(name, "ok", _("{mode} mode, backend: {backend}", mode=m, backend=backend))


def check_greeting(cfg) -> Check:
    name = _("Welcome back")
    from alice import presence

    s = presence.settings(cfg)
    if not s.get("enabled", True):
        return Check(name, "off", _("off ([greeting] enabled = false)"))
    idle = presence.idle_seconds()
    if idle is None:
        return Check(name, "warn", _("idle time can't be measured (Linux needs xprintidle)"),
                     "sudo apt install xprintidle")
    return Check(name, "ok", _("after {minutes} min away; idle for {secs} s now (while the core runs)",
                                minutes=s["away_minutes"], secs=f"{idle:.0f}"))


def check_rules(cfg, cwd=None) -> Check:
    name = _("Rules, hooks, skills")
    from alice import hooks as hk
    from alice.permissions import Permissions
    from alice.skills import load_agents, load_skills

    ctx = type("C", (), {"config": cfg, "cwd": cwd})()
    rules = Permissions("auto").rules_for(ctx)
    hooks = hk.Hooks.from_config(cfg, cwd)
    config = getattr(cfg, "path", None)
    files: list[tuple[Any, Any]] = [(hk.read_file(), hk.hooks_path()), (hk.config_hooks(cfg), config)]
    files += zip(Permissions("auto").files(ctx), (config, Path(cwd or ".") / ".alice" / "permissions.toml"))
    if wrong := [(text, str(path)) for source, path in files if (text := source.text())]:
        return Check(name, "warn", "\n".join(text for text, _path in wrong), " · ".join(dict.fromkeys(path for _text, path in wrong)))
    return Check(name, "ok", _("permission rules {rules} (allow {allow}, deny {deny}), hooks {hooks}, skills {skills}, "
                               "subagents {agents}", rules=sum(len(v) for v in rules.values()),
                               allow=len(rules["allow"]), deny=len(rules["deny"]), hooks=len(hooks.hooks),
                               skills=len(load_skills(cwd)), agents=len(load_agents(cwd))))


def check_state_files() -> Check:
    """What ALICE keeps for the user: is a file damaged, or was one (alice/state_file.py)? Only looks, changes nothing."""
    from alice import app_notes, selftools, session, state_file, watch_store
    from alice.config import alice_home
    from alice.core.rules import RuleSet
    from alice.core.schedule import ScheduledTask
    from alice.core.wakes import Wake
    from alice.extras import notes
    from alice.sims import kneeboard
    from alice.sync import logins

    name, home = _("Saved lists and chats"), alice_home()
    files: dict[str, tuple[Any, ...]] = {
        "tasks.json": (ScheduledTask.from_dict,), "rules.json": (RuleSet.entry,), "rules-removed.json": (str,), "wakes.json": (Wake.from_dict,),
        "watches.json": (watch_store.entry,), "kneeboard-notes.json": (kneeboard.entry,), "notes.jsonl": (notes.entry, state_file.LINES),
        "session_meta.json": (session.meta_entry, state_file.DICT), "app-notes.json": (app_notes.entry, state_file.DICT),
        "feeds.toml": (), "selftools.json": (selftools.entry, state_file.DICT), f"sync/{logins.PREFS}": (logins.entry, state_file.DICT)}
    now = [text for file, how in files.items() if (text := state_file.problem(home / file, *how))]
    now += [_("{file} is damaged. ALICE keeps a copy of it when she opens it next.", file=f.name) for f in session.damaged_now()[:10]]
    if kept := state_file.notes(home):
        return Check(name, "warn", "\n".join(now + [state_file.text(n, home) for n in kept]),
                     _("Delete the copy when you don't need it any more."))
    return Check(name, "warn", "\n".join(now), str(home)) if now else Check(name, "ok", _("tasks, rules, wake-ups, watches, notes, chats and their names can be read"))


def check_update_health(cfg) -> Check:
    name = _("Update health")
    from alice import updater

    st = updater.read_state()
    rb = st.get("rollback") if isinstance(st.get("rollback"), dict) else None
    bad = st.get("bad") or []
    if rb and time.time() - float(rb.get("ts") or 0) < 7 * 86400:
        return Check(name, "warn", _("the last update was rolled back ({old} → {new}): {reason}",
                                     old=str(rb.get("from"))[:7], new=str(rb.get("to"))[:7], reason=rb.get("reason")),
                     _("ALICE tries this version again by itself")
                     if (st.get("deps_retry") or {}).get("sha") == rb.get("from")
                     else _("it updates by itself once a fix commit arrives"))
    if st.get("pending_health"):
        return Check(name, "ok", _("trying a new version (counted as healthy after 90 s up)"))
    return Check(name, "ok", _("no problems") + (_(" ({n} broken versions skipped)", n=len(bad)) if bad else ""))


def check_ocr(cfg) -> Check:
    name = _("Screen reading (OCR)")
    from alice.reflex import perceive

    ok, why = perceive.ocr_available()
    if ok:
        return Check(name, "ok", _("Windows OCR ready: reflex reads the text on screen too"))
    from alice.deps import install_command

    return Check(name, "off", _("{why}; reflex works only with the accessibility tree", why=why),
                 _("ALICE installs missing packages itself on start; right now: {command}",
                   command=install_command([])) if "package" in why else "")


def check_computer_use(cfg, router=None) -> Check:
    """Screen control readiness (#1380) as one row: what is missing and where to turn it on."""
    from alice.safety.readiness import check_computer_use_readiness

    name = _("Computer use")
    rep = check_computer_use_readiness(cfg, router)
    from alice.deps import install_line

    lacking = [c for c in rep.missing if c.fix == install_line("computer")]
    if lacking and len(lacking) == len([c for c in rep.missing if c.name != "kill_switch"]):  # never installed: nothing is broken
        return Check(name, "off", _("not installed"), install_line("computer"))
    if rep.missing:
        return Check(name, "fail", "; ".join(f"{c.label}: {c.detail}" for c in rep.missing),
                     " · ".join(c.fix for c in rep.missing if c.fix))
    warn = [c for c in rep.checks if c.status == "warn"]
    if warn:
        return Check(name, "warn", "; ".join(f"{c.label}: {c.detail}" for c in warn),
                     " · ".join(c.fix for c in warn if c.fix))
    return Check(name, "ok", _("ready: {items}", items=", ".join(c.label for c in rep.checks if c.status == "ok")))


def run_all(cfg, cwd=None, network: bool = True) -> list[Check]:
    from alice import hosts

    pc = hosts.place() != hosts.WEB  # on the web what only a computer has is no fault
    rows = [
        (True, _("Google search"), lambda: check_grounding(cfg, network)),
        (True, _("Memory"), lambda: check_memory(cfg)),
        (True, _("Projects"), lambda: check_projects(cfg)),
        (True, _("Google Calendar"), lambda: check_calendar(cfg, network)),
        (True, "Gmail", lambda: check_gmail(cfg, network)),
        (True, _("Command sandbox"), lambda: check_sandbox(cfg)),
        (pc, _("Welcome back"), lambda: check_greeting(cfg)),
        (True, _("Rules, hooks, skills"), lambda: check_rules(cfg, cwd)),
        (True, _("Saved lists and chats"), check_state_files),
        (pc, _("Screen reading (OCR)"), lambda: check_ocr(cfg)),
        (pc, _("Computer use"), lambda: check_computer_use(cfg)),
        (pc, _("Update health"), lambda: check_update_health(cfg)),
        (pc, _("Live voice"), lambda: check_live(cfg, network)),
        (True, _("Keys"), check_keys),
    ]
    return [_safe(name, check) for here, name, check in rows if here]


PROBE_TIMEOUT = 30.0  # sec: in "Try all", a provider waits at most this long (normally 180 sec)
PROBE_TOKENS = 512  # thinking models (GLM Flash) think first; with 50 tokens they were cut off before answering


# For a credit-billed provider (Vercel), the model that looks cheapest to test with; pattern order matters.
CHEAP_HINTS = ("flash-lite", "nano", "haiku", "mini", "small", "flash", "8b")


def test_refs(router, name: str, pc: Any, explicit: str = "", limit: int = 3) -> list[str]:
    """The models to try a provider with, at most `limit`: the one written in the role, its fixed list, else what it
    lists now, ALICE's own order first. Several, because one busy model (Z.ai) says nothing about its siblings."""
    from alice.providers import order

    out: list[str] = [explicit] if explicit else []
    out += [f"{name}:{m}" for m in (getattr(pc, "models", None) or [])]
    if len(set(out)) < limit:
        try:
            ids = order.listed(name, router.client(name).list_models())
        except Exception:  # noqa: BLE001 - if the list can't be fetched, try with what we have
            ids = list(order.KNOWN.get(name, ()))
        if not getattr(pc, "auto", True):  # credit-billed: the one that looks cheapest
            def cheap(i: str) -> int:
                return next((n for n, h in enumerate(CHEAP_HINTS) if h in i.lower()), len(CHEAP_HINTS))
            ids.sort(key=cheap)
        else:
            ids.sort(key=lambda i: (order.place(i), order.newness(i)))
        out += [f"{name}:{i}" for i in ids]
    seen: list[str] = []
    for ref in out:
        if ref not in seen:
            seen.append(ref)
    return seen[:limit]


def short_err(err: str, limit: int = 160) -> str:
    """Short readable text from a provider error: the "message" inside instead of raw JSON; known cases in plain words."""
    kind = ""
    m = re.match(r"\[(\w+)\]\s*", err)
    if m:
        kind, err = m.group(1), err[m.end():]
    low = err.lower()
    if "payment_method_required" in low or "payment method is required" in low:
        return _("wants a payment method: the provider requires a card on the account even for free use")
    if "insufficient" in low and ("credit" in low or "balance" in low or "funds" in low):
        return _("out of credit or has none")
    msg = re.search(r'"message"\s*:\s*"((?:[^"\\]|\\.)*)"', err)
    text = (msg.group(1) if msg else err).replace("\\n", " ").strip()
    text = " ".join(text.split())
    prefix = {"auth": _("key rejected"), "quota": _("quota full or payment needed"), "not_found": _("no such model"),
              "rate_limit": _("rate limited/busy"), "server": _("provider error"),
              "too_large": _("request too large")}.get(kind, "")
    out = f"{prefix}: {text}" if prefix and text else (prefix or text)
    return out if len(out) <= limit else out[:limit - 1] + "…"


def probe_providers(cfg: Any, emit: Callable[[str], None] = lambda s: None,
                    timeout: float = PROBE_TIMEOUT, factory: Callable[[Any], Any] | None = None,
                    only: set[str] | None = None) -> list[dict[str, Any]]:
    """A short request to each provider: `alice doctor` and the Models page's Try all share it.
    status: ok | warn (temporary: busy/rate limit) | fail | off (no key, not installed, chosen by hand).
    `only`: probe just these providers (the setup wizard tests the key that was just pasted)."""
    from alice.providers.chatgpt import make_client
    from alice.providers.router import AllProvidersFailed, Router

    router = Router(cfg, max_wait=0, provider_factory=factory or (lambda pc: make_client(pc, timeout=timeout)))
    explicit: dict[str, str] = {}
    for chain in cfg.roles.values():
        for ref in chain:
            p = ref.split(":", 1)[0]
            if p in router.providers_cfg:  # "auto" is not a provider
                explicit.setdefault(p, ref)
    rows = []
    for name, pc in router.providers_cfg.items():
        if only is not None and name not in only:
            continue
        key = "gerekmez" if not pc.needs_key else ("var" if pc.api_key else "yok")
        row = {"name": name, "key": key, "env": pc.api_key_env or "", "model": "", "status": "off", "detail": ""}
        rows.append(row)
        if not pc.enabled:
            row["detail"] = (_("no key ({env})", env=pc.api_key_env) if key == "yok"
                             else _("account ID missing") if "${" in pc.base_url else _("off"))
            continue
        credit = not getattr(pc, "auto", True)
        refs = test_refs(router, name, pc, explicit.get(name, ""), limit=1 if credit else 3)
        if not refs:
            row["detail"] = _("key present but the model list couldn't be fetched (the address or key may be wrong)")
            continue
        tried: list[str] = []
        for ref in refs:
            emit(_("trying {name} ({model})…", name=name, model=ref.split(":", 1)[1]))
            row["model"] = ref
            t0 = time.monotonic()
            try:
                res = router.chat(ref, [{"role": "user", "content": "Reply with just: ok"}], max_tokens=PROBE_TOKENS)
            except AllProvidersFailed as e:
                err = (e.errors[-1] if e.errors else _("error")).split(": ", 1)[-1]
                tried.append(f"{ref.split(':', 1)[1]}: {short_err(err, 70)}")
                if not pc.needs_key and ("unreachable" in err or "bağlanılamadı" in err):
                    row.update(status="off", detail=_("not running (a local model; fine if you didn't install it)"))
                    break
                if err.startswith("[auth]"):
                    row.update(status="fail", detail=short_err(err) + _(" · check it in Connections → Model keys and accounts"))
                    break
                if "payment" in err.lower() and "required" in err.lower():
                    row.update(status="fail", detail=short_err(err))
                    break  # other models are on the same account too: no need to try them
                if err.startswith(("[rate_limit]", "[server]")):
                    row.update(status="warn", detail=_("busy or rate limited right now (provider side, temporary); "
                                                       "ALICE goes on with the next model"))
                elif "timed out" in err or "zaman aşımı" in err:  # providers now say "timed out"
                    row.update(status="fail", detail=_("no answer in {secs} s; slow or stuck right now, ALICE goes on "
                                                       "with the next model for a while", secs=f"{timeout:.0f}"))
                else:
                    row.update(status="fail", detail=short_err(err))
                continue
            if not (res.text or "").strip():
                tried.append(_("{model}: empty answer", model=ref.split(":", 1)[1]))
                row.update(status="fail", detail=_("returned an empty answer"))
                continue
            row.update(status="ok", detail=_("{secs} s", secs=f"{time.monotonic() - t0:.1f}")
                       + (_(" · uses credit (very little)") if credit else ""))
            break
        if row["status"] != "ok" and len(tried) > 1:
            row["detail"] += _(" · tried: {items}", items="; ".join(tried))
        elif row["status"] == "ok" and tried:
            row["detail"] += _(" · the first one tried failed ({why})", why=tried[0][:60])
    return rows


# ---------------------------------------------------------------------------------------- --json
# Keys that slipped into a detail text are masked by their shape too, whatever their name.
_KEY_STATES = {"gerekmez": "not needed", "var": "set", "yok": "missing"}


def secret_values(cfg: Any) -> list[str]:
    """Values that must never show up in a report: environment variables and config values whose name looks secret,
    and the providers' keys. Longest first, so a key that contains another one is masked whole."""
    from alice.config_cli import is_secret_key

    found = {v for k, v in os.environ.items() if is_secret_key(k)}

    def walk(node: Any, key: str = "") -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, str(k))
        elif isinstance(node, list):
            for v in node:
                walk(v, key)
        elif isinstance(node, str) and is_secret_key(key):
            found.add(os.path.expandvars(node))

    walk(getattr(cfg, "data", {}) or {})
    try:
        found |= {pc.api_key for pc in cfg.providers().values() if pc.api_key}
    except Exception:  # noqa: BLE001 - a broken provider table: the environment and config values still count
        pass
    # Very short values ("1", "true") would mask ordinary words all over the report.
    return sorted((v for v in found if len(v) >= 6), key=len, reverse=True)


def redact(value: Any, secrets: list[str], home: str = "") -> Any:
    """The report with every secret replaced by *** and the home folder by ~, inside lists and dicts too."""
    if isinstance(value, dict):
        return {k: redact(v, secrets, home) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, secrets, home) for v in value]
    if not isinstance(value, str):
        return value
    for s in secrets:
        value = value.replace(s, "***")
    value = keyshapes.LOOSE_RX.sub("***", value)
    if home and len(home) > 1:
        for h in {home, home.replace("\\", "/")}:
            value = value.replace(h, "~")
    return value


def report(cfg: Any, version: str, cwd: Any = None, network: bool = True, optional: Any = (),
           probe: Callable[[Any], list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    """`alice doctor --json`: one object for bug reports, with no keys and with ~ for the home folder."""
    import importlib.util
    import platform
    from dataclasses import asdict
    from pathlib import Path

    providers = [{"name": r["name"], "key": _KEY_STATES.get(r["key"], r["key"]), "env": r["env"],
                  "model": r["model"], "status": r["status"], "detail": r["detail"]}
                 for r in (probe or probe_providers)(cfg)]
    data = {
        "version": version,
        "os": platform.platform(),
        "python": platform.python_version(),
        "providers": providers,
        "checks": [asdict(c) for c in run_all(cfg, cwd, network)],
        "optional_packages": {m: importlib.util.find_spec(m) is not None for m in optional},
    }
    return redact(data, secret_values(cfg), str(Path.home()))
