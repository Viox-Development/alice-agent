"""ALICE that writes its own tool: when there is no tool for a job, it writes the tool and its test itself.

Flow (tool: make_tool, alice/tools/selftool.py):
  1. test: the model gives the plugin, its test and its manifest (what it will access). The code is checked against
     the manifest (network, folder or app access not in the manifest is rejected); the test runs in the test sandbox
     (on Windows low integrity level: it can only write to the temp folder) with a time limit.
  2. install: the user is shown in one sentence what it does and what it will access; approval is ALWAYS asked
     (DANGER in the permission system). Without approval no file goes into the plugin folder.
  3. After approval the tool lands under ~/.alice/plugins/ and is used right away in the same conversation.

Every tool it writes is listed in ~/.alice/selftools.json: when it was written, why, how many times it was used, and
the last error. A tool that errors three times switches itself off. Tools that change code, spend money, send messages
or delete (asks_each_time in the manifest) ask for approval on every use.

Limit: the manifest check is static (done by reading the code); network and file access at runtime is not restricted
at the OS level. That is why the approval screen is kept short and clear.
"""

from __future__ import annotations

import ast
import logging
import os
import re
import subprocess
import sys
import time
import weakref
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from alice.config import alice_home
from alice import runtime, state_file

log = logging.getLogger(__name__)
NAME = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
MAX_ERRORS = 3
TEST_TIMEOUT = 90.0
NET_MODULES = {"httpx", "requests", "urllib", "urllib3", "socket", "http", "aiohttp", "websockets", "ftplib", "smtplib"}
EXEC_MODULES = {"subprocess", "multiprocessing", "webbrowser", "pty", "pexpect"}
EXEC_CALLS = re.compile(r"os\.(system|popen|startfile|fork|forkpty|(spawn|exec|posix_spawn)\w*)|"
                        r"asyncio\.(subprocess\.)?create_subprocess_\w+")
BANNED_MODULES = {"ctypes", "winreg", "importlib", "marshal", "pickle", "runpy", "builtins", "cffi", "code", "codeop", "imp",
                  "_winapi", "nt", "posix"}
BANNED_CALLS = {"eval", "exec", "compile", "__import__", "globals", "locals", "vars", "breakpoint"}
OPENS = {"open", "io.open", "codecs.open"}
WRITE_ATTRS = {"write_text", "write_bytes", "unlink", "rmdir", "rename", "replace", "mkdir", "touch"}
WRITE_CALLS = {"os.remove", "os.unlink", "os.rmdir", "os.rename", "os.replace", "os.makedirs", "os.mkdir",
               "os.open", "os.truncate", "os.symlink", "os.link", "os.removedirs", "os.renames",
              "shutil.rmtree", "shutil.move", "shutil.copy", "shutil.copy2", "shutil.copyfile", "shutil.copytree",
              "shutil.unpack_archive", "shutil.make_archive"}

_ours: weakref.WeakKeyDictionary[Any, str] = weakref.WeakKeyDictionary()  # run() and risk_for() of each tool that is counted and limited: its name
_PENDING: dict[str, dict[str, Any]] = {}  # tools that passed the test and await approval (for the process lifetime)


# ---------------------------------------------------------------------- registry
def registry_path() -> Path:
    return alice_home() / "selftools.json"


def entry(row: Any) -> tuple[str, dict[str, Any]]:
    name, info = row
    if not isinstance(info, dict):
        raise ValueError("not a tool's entry")
    return name, info


def load_registry() -> dict[str, dict[str, Any]]:
    """Raises state_file.Closed when the file can't be opened now. A tool she wrote that isn't in it asks each time (instrument)."""
    rows = state_file.load(registry_path(), entry, form=state_file.DICT)
    if rows is None:
        raise state_file.Closed(registry_path())
    return dict(rows)


def save_registry(reg: dict[str, dict[str, Any]]) -> None:
    state_file.save(registry_path(), list(reg.items()), form=state_file.DICT)


def _change(name: str, to: Callable[[dict[str, Any] | None], dict[str, Any] | None]) -> dict[str, Any] | None:
    """to() gets the tool's entry (None: it has none) and gives the new one; None takes it away."""
    out: dict[str, Any] | None = None

    def rows(entries: list[tuple[str, dict[str, Any]]]) -> list[Any]:
        nonlocal out
        reg = dict(entries)
        out = to(reg.pop(name, None))
        return [*reg.items(), *([(name, out)] if out is not None else [])]

    state_file.change(registry_path(), entry, rows, form=state_file.DICT)
    return out


def _update(name: str, **kw: Any) -> dict[str, Any] | None:
    return _change(name, lambda info: None if info is None else {**info, **kw})


# ------------------------------------------------------------------- manifest
def normalize_manifest(m: Any) -> dict[str, Any]:
    m = m if isinstance(m, dict) else {}

    def lst(k: str) -> list[str]:
        v = m.get(k) or []
        return [str(x).strip() for x in (v if isinstance(v, list) else [v]) if str(x).strip()]

    return {"network": lst("network"), "folders": lst("folders"), "apps": lst("apps"),
            "asks_each_time": bool(m.get("asks_each_time"))}


def describe_access(m: dict[str, Any]) -> str:
    parts = []
    if m["network"]:
        parts.append("internet: " + ", ".join(m["network"]))
    if m["folders"]:
        parts.append("folder: " + ", ".join(m["folders"]))
    if m["apps"]:
        parts.append("app: " + ", ".join(m["apps"]))
    out = "; ".join(parts) or "accesses nothing (only computes)"
    return out + ("; asks for approval on every use as well" if m["asks_each_time"] else "")


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def _host(url: str) -> str:
    m = re.match(r"^[a-z]+://([^/:?#]+)", url, re.I)
    return m.group(1).lower() if m else ""


def _norm_path(path: str) -> str:
    """For comparison: ~ is expanded, backslashes and forward slashes (including doubled ones) become a single "/",
    and case is ignored. A folder written with doubled backslashes in the code did not match the same folder in the
    manifest (Steam tool trial)."""
    return re.sub(r"[\\/]+", "/", os.path.expanduser(path)).rstrip("/").lower()


def _under(path: str, folders: list[str]) -> bool:
    p = _norm_path(path)
    return any(p == (f := _norm_path(x)) or p.startswith(f + "/") for x in folders)


def check_code(code: str, name: str, manifest: dict[str, Any]) -> list[str]:
    """Check the code against the manifest. A list of problems; empty means it passed."""
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"syntax error: line {e.lineno}: {e.msg}"]
    problems: list[str] = []
    imports: set[str] = set()
    writes = execs = False
    known: dict[str, str] = {}  # what a name in the code stands for: "import os as o", "from os import system as run"
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            known |= {a.asname: a.name for a in node.names if a.asname}
        elif isinstance(node, ast.ImportFrom) and node.module:
            known |= {a.asname or a.name: f"{node.module}.{a.name}" for a in node.names}
            if any(a.name == "*" for a in node.names):
                problems.append(f"from {node.module} import * hides what is used: name it")

    def full(node: ast.AST) -> str:
        head, _dot, rest = _dotted(node).partition(".")
        return known.get(head, head) + (f".{rest}" if rest else "")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module.split(".")[0])
        elif isinstance(node, ast.Call):
            fn = full(node.func)
            attr = node.func.attr if isinstance(node.func, ast.Attribute) else ""
            if fn in WRITE_CALLS or attr in WRITE_ATTRS:
                writes = True
            by_name = fn in OPENS and (not attr or bool(_dotted(node.func.value)))  # type: ignore[attr-defined]
            if by_name or attr == "open":
                # open(path, mode), but Path(...).open(mode): a mode that isn't written out counts as writing
                at = 1 if by_name else 0
                modes = [a for a in node.args[at:at + 1]] + [kw.value for kw in node.keywords if kw.arg == "mode"]
                if any(not isinstance(m, ast.Constant) or any(c in str(m.value) for c in "wax+") for m in modes):
                    writes = True
            if fn in ("getattr", "setattr") and node.args and full(node.args[0]).split(".")[0] in (
                    {"os", "shutil", "sys", "io", "asyncio", *EXEC_MODULES}):
                problems.append(f"{fn}() on a module hides what is used: call it by its name")
        elif isinstance(node, (ast.Name, ast.Attribute)):
            what = full(node)  # also without a call: `run = os.system`
            if what in BANNED_CALLS or what.split(".")[0] in ("__builtins__", "__loader__"):
                problems.append(f"{what}{'()' if what in BANNED_CALLS else ''} can't be used")
            if what.split(".")[0] in EXEC_MODULES or EXEC_CALLS.fullmatch(what):
                execs = True
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            s = node.value
            host = _host(s)
            if host and not any(host == h.lower() or host.endswith("." + h.lower()) for h in manifest["network"]):
                problems.append(f"address not in the manifest: {host}")
            if re.match(r"^(?:[a-zA-Z]:[\\/]|~[\\/])", s) and not _under(s, manifest["folders"]):
                problems.append(f"folder not in the manifest: {s}")
        elif isinstance(node, ast.ClassDef):
            for st in node.body:
                if isinstance(st, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "name" for t in st.targets) \
                        and isinstance(st.value, ast.Constant) and isinstance(st.value.value, str):
                    if not st.value.value.startswith(f"{name}_") and st.value.value != name:
                        problems.append(f"the tool name '{st.value.value}' must start with '{name}_' (to avoid clashes)")
    for mod in sorted(imports & BANNED_MODULES):
        problems.append(f"the {mod} module can't be used")
    if imports & NET_MODULES and not manifest["network"]:
        problems.append("the code goes to the internet but network is empty in the manifest")
    if (execs or imports & EXEC_MODULES) and not manifest["apps"]:
        problems.append("the code runs programs but apps is empty in the manifest")
    if writes and not manifest["folders"]:
        problems.append("the code writes/deletes files but folders is empty in the manifest")
    if not re.search(r"(?m)^(PLUGIN|PLUGINS)\s*=|^def register\(", code):
        problems.append("no PLUGIN = Plugin(...) definition")
    return list(dict.fromkeys(problems))


# ---------------------------------------------------------------------- trial
def _cache_dir() -> Path:
    """The user's cache folder: ~/Library/Caches on macOS, $XDG_CACHE_HOME (if absolute) or ~/.cache elsewhere."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches"
    xdg = os.environ.get("XDG_CACHE_HOME", "")
    return Path(xdg) if xdg and Path(xdg).is_absolute() else Path.home() / ".cache"


def staging_dir(name: str) -> Path:
    """The folder a written tool's test runs in. It becomes the sandbox's writable area, so it must be a folder
    sandbox.boxable() accepts: ALICE's home is refused (a test there could rewrite config.toml), so on Linux and
    macOS it lives in the user's cache folder; on Windows under LocalLow, which low-integrity processes may write."""
    from alice import sandbox

    base = sandbox.low_temp() if sandbox.IS_WIN else _cache_dir() / "alice-selftools"
    d = base / "selftools" / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def file_text(name: str, code: str, manifest: dict[str, Any], need: str) -> str:
    # The "from __future__" lines must be at the top of the file (right after the docstring): when they came after
    # the header, the written tool raised SyntaxError (Steam tool trial, 2026-11-03).
    lines = code.strip().splitlines()
    future = [ln for ln in lines if ln.strip().startswith("from __future__ import")]
    body = "\n".join(ln for ln in lines if ln not in future)
    head = (f'"""A tool ALICE wrote herself: {name}. Need: {need.strip()[:200]}\n'
            f'Written: {time.strftime("%Y-%m-%d %H:%M")}. Record: ~/.alice/selftools.json"""\n\n'
            + ("\n".join(future) + "\n\n" if future else "")
            + f"MANIFEST = {manifest!r}\n\n")
    return head + body.strip() + "\n"


def run_tests(name: str, source: str, test: str, ctx: Any, timeout: float = TEST_TIMEOUT) -> tuple[bool, str]:
    """Write the plugin and its test to a temp folder and run the test in the test sandbox. (passed?, output)."""
    from alice import sandbox

    d = staging_dir(name)
    for old in d.glob("*.py"):
        old.unlink()
    (d / f"{name}.py").write_text(source, encoding="utf-8")
    (d / f"test_{name}.py").write_text(test, encoding="utf-8")
    # The temp folder sits in the test's own folder with its real path resolved: when the user folder showed up under
    # two names, pytest's tmp_path crashed saying the path was not normalized and relative.
    basetemp = (d / "tmp").resolve()
    argv = [str(runtime.console_python()), "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--basetemp={basetemp}",
            f"test_{name}.py"]
    try:
        argv, env_extra = sandbox.wrap(argv, d, ctx)
    except RuntimeError as e:
        return False, f"the sandbox couldn't be set up; the test was not run: {e}"
    root = str(Path(__file__).resolve().parent.parent)
    env = {**sandbox.scrub_env(dict(os.environ), ctx), **env_extra, "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": os.pathsep.join([str(d), root, os.environ.get("PYTHONPATH", "")]).rstrip(os.pathsep)}
    try:
        r = subprocess.run(argv, cwd=str(d), env=env, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout,
                           creationflags=0x08000000 if sys.platform == "win32" else 0)
    except subprocess.TimeoutExpired:
        return False, f"the test did not finish in {timeout:.0f} s"
    out = (r.stdout + r.stderr).strip()
    return r.returncode == 0, out[-3000:]


def prepare(name: str, need: str, description: str, manifest: Any, code: str, test: str, ctx: Any,
            existing: set[str] | None = None) -> tuple[bool, str]:
    """Step 1: check, try in the test sandbox; if it passes, put it in the awaiting-approval list."""
    name = (name or "").strip().lower()
    if not NAME.match(name):
        return False, "the name must be lowercase letters, digits and _, starting with a letter (e.g. steam_recent)"
    if existing and (name in existing or any(t.startswith(f"{name}_") for t in existing)):
        return False, f"a tool or plugin called '{name}' already exists: use it first"
    if not description.strip() or not test.strip():
        return False, "description (what it does, one sentence) and test are required"
    m = normalize_manifest(manifest)
    problems = check_code(code, name, m)
    if problems:
        return False, "The manifest check failed; the tool was not written:\n- " + "\n- ".join(problems)
    source = file_text(name, code, m, need)
    ok, out = run_tests(name, source, test, ctx)
    if not ok:
        return False, f"The test failed in the sandbox; the tool was not written:\n{out}"
    _PENDING[name] = {"name": name, "need": need.strip(), "description": description.strip(), "manifest": m,
                      "source": source, "test": test, "at": time.time()}
    return True, (f"The test passed in the sandbox.\n{out.splitlines()[-1] if out else ''}\n"
                  f"Ask the user in one sentence: \"{approval_text(name)}\" If they approve, make_tool action=install "
                  f"name={name}.")


def approval_text(name: str) -> str:
    p = _PENDING.get(name)
    if p is None:
        return f"{name}: no tool waiting for approval (action=test first)"
    return f"Shall I add the '{name}' tool? {p['description']} Access: {describe_access(p['manifest'])}."


def install(name: str) -> tuple[Path, list[Any]]:
    """Step 2 (after approval): write to the plugin folder, add to the registry, load. (file, tools)."""
    from alice import plugins

    if name not in _PENDING:
        raise ValueError("no such tool is waiting for approval: action=test first")
    load_registry()  # where its limits go can be opened: without them it must not come in
    p = _PENDING.pop(name)
    d = plugins.plugin_dir()
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{name}.py"
    if path.exists():
        raise ValueError(f"{path.name} already exists; ALICE doesn't overwrite someone else's plugin")
    path.write_text(p["source"], encoding="utf-8")
    (d / "_tests").mkdir(exist_ok=True)
    (d / "_tests" / f"test_{name}.py").write_text(p["test"], encoding="utf-8")
    try:
        _change(name, lambda _old: {
            "created": time.strftime("%Y-%m-%d %H:%M"), "need": p["need"], "description": p["description"],
            "manifest": p["manifest"], "uses": 0, "errors": 0, "last_error": "", "last_used": "",
            "disabled": False, "file": str(path)})
        loaded = plugins._load_file(path)
    except Exception:
        path.unlink(missing_ok=True)
        _change(name, lambda _info: None)
        raise
    tools = [t for pl in instrument(loaded) for t in pl.tools]
    return path, tools


# ------------------------------------------------------------------ monitoring
def instrument(loaded: list[Any]) -> list[Any]:
    """Mark the plugins it wrote: drop the disabled ones, count uses and errors, and ask for approval on every use
    if needed. plugins.load_plugins calls this on every load. Of one she wrote that isn't in the list (the file was
    damaged, or can't be opened now) nobody knows the limits, nor whether it was switched off: it asks before every use."""
    try:
        reg = load_registry()
    except OSError:
        reg = {}
    out = []
    for pl in loaded:
        file = Path(getattr(pl, "file", ""))
        hers = _hers(file)
        name = file.stem if hers else pl.name  # the list knows hers by the name of the file, whatever the plugin says
        info = reg.get(name)
        if info is None and not hers:
            out.append(pl)
            continue
        if info is not None and info.get("disabled"):
            continue
        for t in pl.tools:
            if _limits(info) is None:
                t.untrusted = True
            else:
                _by_manifest(t, normalize_manifest(info["manifest"]))  # type: ignore[index]
            _wrap(name, t, _limits(info) is None or normalize_manifest(info["manifest"])["asks_each_time"])  # type: ignore[index]
        out.append(pl)
    return out


def _limits(info: dict[str, Any] | None) -> dict[str, Any] | None:
    return info["manifest"] if info is not None and isinstance(info.get("manifest"), dict) else None


def _lost(name: str) -> bool:
    """Are the limits of this tool unknown now? Asked at each use: the list can be damaged while the tool is loaded."""
    try:
        return _limits(load_registry().get(name)) is None
    except OSError:
        return True


def limits_lost(tool: Any) -> bool:
    """Is this a tool she wrote whose limits are unknown now? Then it is asked about in full access too (Permissions.doubt)."""
    for part in ("run", "risk_for"):  # _wrap puts both on the tool itself; its code may have put another run() there since
        try:
            name = _ours.get(getattr(tool, "__dict__", {}).get(part, _lost))
        except TypeError:
            continue  # the user's own plugin has something there that can't be a key
        if name is not None:
            return _lost(name)
    return False


def _hers(path: Path) -> bool:
    """Did ALICE write this plugin? file_text() says so at its top, in both wordings it has had."""
    try:
        with path.open("rb") as f:
            return b'~/.alice/selftools.json"""' in f.read(2000)
    except OSError:
        return False


def _unlisted(reg: dict[str, dict[str, Any]]) -> Iterator[str]:
    from alice import plugins

    for p in sorted(plugins.plugin_dir().glob("*.py")):
        if p.stem not in reg and not p.name.startswith(("_", ".")) and _hers(p):
            yield p.stem


def _by_manifest(tool: Any, m: dict[str, Any]) -> None:
    """What the tool may reach says what it is, not what ALICE wrote into its `risk`."""
    from alice.tools.base import DANGER, EXEC, NETWORK, READ, SEND

    if m["apps"] or m["folders"]:
        least = EXEC
    elif m["network"]:
        least = NETWORK
    else:
        return
    if m["network"]:
        tool.untrusted = True  # what a site answers is not ALICE's own text
    if tool.risk == READ or (tool.risk == NETWORK and least == EXEC):
        tool.risk = least
    declared = tool.risk_for
    strong = (EXEC, SEND, DANGER, "write", "computer")
    tool.risk_for = lambda args: r if (r := declared(args)) in strong or (r == NETWORK and least == NETWORK) else least


def _wrap(plugin: str, tool: Any, ask: bool) -> None:
    from alice.tools.base import DANGER, ToolError

    if tool.run in _ours:  # not a mark on the tool: its code could set that itself
        return
    if ask:
        tool.risk = DANGER
    declared = tool.risk_for
    tool.risk_for = lambda args: DANGER if ask or _lost(plugin) else declared(args)  # type: ignore[method-assign]
    orig = tool.run

    def run(ctx, **kw):
        # Disabling (3 errors) and make_tool remove only took effect on the next load: the tool stayed in the list
        # and kept running in the same session. The registry is checked on every call.
        try:
            off = (load_registry().get(plugin) or {}).get("disabled")
        except OSError as e:
            raise ToolError(f"whether the {plugin} tool is switched on can't be looked up now: {e}") from e
        if off:
            raise ToolError(f"the {plugin} tool was turned off or removed (make_tool action=list); it can't be used without "
                            "writing it again")
        if _lost(plugin):  # the list was damaged after the tool was loaded
            tool.untrusted = True
        try:
            res = orig(ctx, **kw)
        except ToolError:
            raise  # misuse: not counted as the tool's error
        except Exception as e:
            record(plugin, error=f"{type(e).__name__}: {e}")
            raise
        if getattr(res, "is_error", False):
            record(plugin, error=str(getattr(res, "text", ""))[:200])
        else:
            record(plugin)
        return res

    _ours[run] = _ours[tool.risk_for] = plugin
    tool.run = run
    tool._selftool = True


def record(name: str, error: str = "") -> None:
    """Record a use or an error; after MAX_ERRORS errors the tool is switched off (the night loop suggests a fix)."""
    def to(info: dict[str, Any] | None) -> dict[str, Any] | None:
        if info is None:
            return None
        info["last_used"] = time.strftime("%Y-%m-%d %H:%M")
        if error:
            info["errors"] = int(info.get("errors", 0)) + 1
            info["last_error"] = error[:300]
            if info["errors"] >= MAX_ERRORS:
                info["disabled"] = True
        else:
            info["uses"] = int(info.get("uses", 0)) + 1
        return info

    try:
        _change(name, to)
    except OSError:
        log.warning("a use of %s could not be counted", name, exc_info=True)  # the tool has done its work


def listing() -> str:
    reg = load_registry()
    lines = [f"- {name}: its limits were lost (selftools.json was damaged), so it asks before every use. To give it new ones: "
             "action=remove, then write it again." for name in (*_unlisted(reg), *(n for n, i in reg.items() if _limits(i) is None and not i.get("disabled")))]
    if not reg and not lines:
        return "I haven't written any tools of my own yet."
    for name, i in sorted(reg.items(), key=lambda kv: kv[1].get("created", "")):
        if _limits(i) is None and not i.get("disabled"):
            continue  # said above
        state = "off (3 errors)" if i.get("disabled") else "on"
        err = f", last error: {i['last_error'][:80]}" if i.get("last_error") else ""
        lines.append(f"- {name} ({i.get('created', '?')}, {state}): {i.get('description', '')} "
                     f"Used {i.get('uses', 0)}, errors {i.get('errors', 0)}{err}. "
                     f"Access: {describe_access(normalize_manifest(i.get('manifest')))}.")
    return "\n".join(lines)


def remove(name: str) -> str:
    """Does not delete the plugin: moves it under plugins/_kaldirilan/ (it can be restored if wanted)."""
    from alice import plugins

    reg = load_registry()
    if name not in reg and name not in _unlisted(reg):
        return f"{name}: not among the tools I wrote"
    # First, and also when its entry was lost: the tool may still be loaded, and only the list says that it is off.
    _change(name, lambda info: {**(info or {"manifest": {}}), "disabled": True, "removed": time.strftime("%Y-%m-%d %H:%M")})
    src = plugins.plugin_dir() / f"{name}.py"
    if src.exists():
        dst = plugins.plugin_dir() / "_kaldirilan"
        dst.mkdir(exist_ok=True)
        src.replace(dst / f"{name}-{time.strftime('%Y%m%d%H%M%S')}.py")
    return f"{name} removed (the file is in the _kaldirilan folder)"
