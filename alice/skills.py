"""Skills and custom subagents (like skills and .claude/agents in Claude Code).

Skill: a folder with a SKILL.md inside. Only its name and one-line description go into the system prompt; when a
task matches, the model reads the whole thing with the `skill` tool (along with the paths of the scripts and files
next to it). This way, things like "how to set up a trigger in the DCS mission editor" or "make a Unity build" are
taught without writing code or bloating the prompt.

  ~/.alice/skills/unity-build/SKILL.md
  ---
  name: unity-build
  description: Build a Windows player from a Unity project (from the command line, without opening the editor)
  ---
  1. Run Unity.exe with `-batchmode -quit -projectPath ... -buildWindows64Player ...` ...

Subagent: a single markdown file. The body is the agent's system prompt; the front matter holds the tool list and model.

  ~/.alice/agents/inceleyici.md
  ---
  name: inceleyici
  description: Reviews code changes for bugs and risks, makes no changes
  tools: read_file, grep, glob, list_dir, git
  model: brain            # role (brain/fast/vision) or "provider:model"
  max_steps: 30
  ---
  You are a meticulous code reviewer...

Locations (later ones override earlier ones): ~/.alice/..., <proje>/.claude/..., <proje>/.alice/...
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from alice.config import alice_home
from alice.i18n import _

MAX_LISTED = 40


def _scalar(v: str) -> str:
    return v.split(" #", 1)[0].strip().strip('"').strip("'")


def front_matter(text: str) -> tuple[dict[str, str], str]:
    """Simple `key: value` front matter. YAML lists (`tools: [Read, Grep]`, or `tools:` followed by `- Read` lines)
    become a comma separated value: the block form used to be read as an empty tool list, which gives a subagent
    meant to only read every tool, and the inline form as tool names "[Read" and "Grep]" that match nothing."""
    meta: dict[str, str] = {}
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            open_key = ""  # a key with no value of its own: "- item" lines below it are its list
            for line in text[3:end].splitlines():
                item = line.strip()
                if open_key and item.startswith("-"):
                    item = _scalar(item[1:])
                    if item:
                        meta[open_key] = f"{meta[open_key]}, {item}" if meta[open_key] else item
                    continue
                k, sep, v = line.partition(":")
                if sep and k.strip():
                    key, val = k.strip().lower(), _scalar(v)
                    if val.startswith("[") and val.endswith("]"):
                        val = ", ".join(x for x in (_scalar(p) for p in val[1:-1].split(",")) if x)
                    meta[key] = val
                    open_key = key if not val else ""
            text = text[end + 4:]
    return meta, text.strip()


def _dirs(cwd: Path | None, kind: str) -> list[Path]:
    out = [alice_home() / kind]
    if kind == "skills":
        from alice import kasa
        from alice.config import load_config

        if kasa.supported() and kasa.skills_dir().is_dir() and not kasa.switched_off(load_config()):
            out.insert(0, kasa.skills_dir())  # the memory vault's skills (beyin, beyin-doktor...); the user's override them
    if cwd is not None:
        out += [Path(cwd) / ".claude" / kind, Path(cwd) / ".alice" / kind]
    return out


# ------------------------------------------------------------------------------------------- skills
def _off_path() -> Path:
    return alice_home() / "skills-off.json"


def off_names(kind: str) -> set[str]:
    """Skills ("skills") or subagents ("agents") the user turned off in Settings (#1158). Kept apart from the files:
    a skill can come from the memory vault or a project's .claude folder, which aren't the user's to edit."""
    try:
        data = json.loads(_off_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    names = data.get(kind) if isinstance(data, dict) else None
    return {str(n).lower() for n in names if isinstance(n, str)} if isinstance(names, list) else set()


def set_off(kind: str, name: str, off: bool, cwd: Path | None = None) -> None:
    if kind not in ("skills", "agents"):
        raise ValueError(_("unknown kind: {kind}", kind=kind))
    name = (name or "").strip().lower()
    known = load_skills(cwd, include_off=True) if kind == "skills" else load_agents(cwd, include_off=True)
    if name not in known and not (not off and name in off_names(kind)):  # a gone one can still be turned back on
        raise ValueError(_("no such skill or subagent: {name}", name=name))
    try:
        data = json.loads(_off_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    names = off_names(kind) - {name} | ({name} if off else set())
    data[kind] = sorted(names)
    p = _off_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(p)


@dataclass
class Skill:
    name: str
    description: str
    path: Path  # SKILL.md
    off: bool = False  # turned off in Settings: not offered to the model

    def body(self) -> str:
        return front_matter(self.path.read_text(encoding="utf-8", errors="replace"))[1]

    def files(self, limit: int = 30) -> list[str]:
        root = self.path.parent
        out = []
        for p in sorted(root.rglob("*")):
            if p.is_file() and p != self.path and not any(part.startswith(".") for part in p.relative_to(root).parts):
                out.append(str(p.relative_to(root)).replace("\\", "/"))
            if len(out) >= limit:
                break
        return out


NOT_HERS = frozenset({"beyin-guncelle"})  # ALICE brings the vault's new versions herself (alice/kasa.py refuses its commands)


def load_skills(cwd: Path | None = None, include_off: bool = False) -> dict[str, Skill]:
    """Skills by name, later folders winning. include_off: also the ones turned off (marked off), for Settings."""
    from alice import kasa

    out: dict[str, Skill] = {}
    vault = kasa.skills_dir()
    for d in _dirs(cwd, "skills"):
        if not d.is_dir():
            continue
        for md in sorted(d.glob("*/SKILL.md")):
            try:
                meta, body = front_matter(md.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            name = (meta.get("name") or md.parent.name).strip().lower()
            desc = meta.get("description") or (body.splitlines()[0][:120] if body else "")
            if d == vault and name in NOT_HERS:
                continue
            out[name] = Skill(name, desc, md)
    off = off_names("skills")
    for s in out.values():
        s.off = s.name in off
    return out if include_off else {k: v for k, v in out.items() if not v.off}


def skills_prompt(cwd: Path | None = None) -> str:
    skills = load_skills(cwd)
    if not skills:
        return ""
    lines = [f"- {s.name}: {s.description}" for s in list(skills.values())[:MAX_LISTED]]
    return ("# Skills\nThe user taught you these skills (instructions + files). When a task matches one, call the "
            "`skill` tool with its name FIRST and follow what it says:\n" + "\n".join(lines))


def _folder(kind: str, where: str, cwd: Path | None) -> Path:
    if where == "project":
        if cwd is None:
            raise ValueError(_("no project folder"))
        return Path(cwd) / ".alice" / kind
    return alice_home() / kind


def save_skill(name: str, description: str, body: str, where: str = "user", cwd: Path | None = None) -> Skill:
    """Write a skill's SKILL.md from Settings (#1158), or update it. A skill that lives elsewhere (the memory vault, a
    project's .claude folder) is not changed in place: the copy goes to the chosen folder, and that copy wins, the
    same way save_agent does. Scripts and files next to an existing SKILL.md stay as they are."""
    name = (name or "").strip().lower().replace(" ", "-")
    if not _AGENT_NAME.match(name):
        raise ValueError(_("the name must be lowercase letters, digits, - and _ (at most 40), e.g. 'test-writer'"))
    if not (description or "").strip() or not (body or "").strip():
        raise ValueError(_("a description and instructions are needed"))
    folder = _folder("skills", where, cwd)
    existing = load_skills(cwd, include_off=True).get(name)
    dirs = _dirs(cwd, "skills")
    there = existing.path.parent.parent if existing is not None else None
    if there in dirs and folder in dirs and dirs.index(there) > dirs.index(folder):
        folder = dirs[-1]  # a copy in ~/.alice would lose to the project's .claude one; the project's .alice wins
    inside = existing is not None and existing.path.parent.parent == folder
    path = existing.path if existing is not None and inside else folder / name / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    desc = " ".join(description.split())
    text = "\n".join(["---", f"name: {name}", f"description: {desc}", "---", "", body.strip(), ""])
    tmp = path.with_suffix(".md.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return Skill(name, desc, path, name in off_names("skills"))


# ------------------------------------------------------------------------------------------- subagents
@dataclass
class AgentDef:
    name: str
    description: str
    prompt: str
    tools: list[str] = field(default_factory=list)  # empty: all
    model: str = ""  # empty: same as the parent agent
    max_steps: int = 40
    path: Path | None = None
    off: bool = False  # turned off in Settings: the task tool doesn't offer it


def load_agents(cwd: Path | None = None, include_off: bool = False) -> dict[str, AgentDef]:
    out: dict[str, AgentDef] = {}
    for d in _dirs(cwd, "agents"):
        if not d.is_dir():
            continue
        for md in sorted(d.glob("*.md")):
            try:
                meta, body = front_matter(md.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            name = (meta.get("name") or md.stem).strip().lower()
            tools = [t.strip() for t in meta.get("tools", "").replace(";", ",").split(",") if t.strip()]
            try:
                steps = int(meta.get("max_steps", "40") or 40)
            except ValueError:
                steps = 40
            desc = meta.get("description") or (body.splitlines()[0][:120] if body else "")
            out[name] = AgentDef(name, desc, body, tools, meta.get("model", ""), steps, md)
    off = off_names("agents")
    for a in out.values():
        a.off = a.name in off
    return out if include_off else {k: v for k, v in out.items() if not v.off}


_AGENT_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


def save_agent(name: str, description: str, prompt: str, tools: list[str] | None = None, model: str = "",
               max_steps: int = 40, where: str = "user", cwd: Path | None = None) -> AgentDef:
    """Write a custom subagent definition (updates it if it exists). where=user: ~/.alice/agents (in every project);
    where=project: <proje>/.alice/agents (only in that project; can be shared through the repo)."""
    name = (name or "").strip().lower().replace(" ", "-")
    if not _AGENT_NAME.match(name):
        raise ValueError(_("the name must be lowercase letters, digits, - and _ (at most 40), e.g. 'test-writer'"))
    if not (description or "").strip() or not (prompt or "").strip():
        raise ValueError(_("a description and instructions (prompt) are needed"))
    existing = load_agents(cwd, include_off=True).get(name)
    if where == "project":
        if cwd is None:
            raise ValueError(_("no project folder"))
        folder = Path(cwd) / ".alice" / "agents"
    else:
        folder = alice_home() / "agents"
    path = existing.path if existing and existing.path and existing.path.parent == folder else folder / f"{name}.md"
    folder.mkdir(parents=True, exist_ok=True)
    clean_tools = [t.strip() for t in tools or [] if t and t.strip()]
    steps = max(1, min(int(max_steps or 40), 200))
    lines = ["---", f"name: {name}", f"description: {' '.join(description.split())}"]
    if clean_tools:
        lines.append(f"tools: {', '.join(clean_tools)}")
    if model.strip():
        lines.append(f"model: {model.strip()}")
    lines += [f"max_steps: {steps}", "---", "", prompt.strip(), ""]
    tmp = path.with_suffix(".md.tmp")
    tmp.write_text("\n".join(lines), encoding="utf-8")
    tmp.replace(path)
    return AgentDef(name, " ".join(description.split()), prompt.strip(), clean_tools, model.strip(), steps, path)


def delete_agent(name: str, cwd: Path | None = None) -> Path:
    adef = load_agents(cwd, include_off=True).get((name or "").strip().lower())
    if adef is None or adef.path is None:
        raise ValueError(_("no such subagent: {name}", name=name))
    adef.path.unlink()
    return adef.path


def agents_note(cwd: Path | None = None) -> str:
    agents = load_agents(cwd)
    if not agents:
        return ""
    return ("Custom subagents (task tool, agent=<name>): "
            + "; ".join(f"{a.name}: {a.description}" for a in list(agents.values())[:20]))


def spawn(parent, adef: AgentDef, ctx=None, ui=None):
    """From the parent agent, spawn a subagent with the prompt/tools/model from the definition. ctx/ui: the subagent's
    own context and interface (alice/subagents.py); if not given, the parent agent's are used."""
    from alice.agent import Agent, tool_is_off
    from alice.tools.base import full_spec

    tools = list(parent.tools.values())
    if adef.tools:
        wanted = set(adef.tools)
        tools = [t for t in tools if t.name in wanted or any(t.name.startswith(w.rstrip("*")) for w in wanted
                                                              if w.endswith("*"))]
    system = (f"{adef.prompt}\n\n# Environment\n- Working directory: {parent.ctx.cwd}\n"
              "You are a subagent: do the task you are given and reply with the result; the parent agent reads it.")
    model = adef.model.strip()
    router = parent.router
    role = ""
    if model and ":" in model:
        # The model from the definition applies only to this subagent. Writing it into the shared router's
        # role_overrides let a .alice/agents/*.md file in a project folder leak into other chats' model menu/chain.
        # Shallow copy: health/cooldown/usage records and clients stay shared; only the role mapping is separated.
        import copy

        role = f"agent:{adef.name}"
        try:
            fallback = parent.router.chain(parent.role)
        except Exception:  # noqa: BLE001
            fallback = []
        router = copy.copy(parent.router)
        router.role_overrides = {**parent.router.role_overrides,
                                 role: [model] + [r for r in fallback if r != model]}
    child = Agent(parent.config, router, tools, ctx or parent.ctx, parent.permissions, ui or parent.ui,
                  getattr(parent, "decider", None), system_prompt=system, is_child=True)
    if adef.tools:
        # chosen tools stay visible regardless of group filter; one the user switched off is not sent here either
        child.tool_specs = lambda: [full_spec(t) for t in child.tools.values() if not tool_is_off(t.name, child.tools_off())]
    if role:
        child.role = role
    elif model:
        child.role = model
    else:
        child.role = parent.role
    return child
