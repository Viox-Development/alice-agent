"""The side pages, Tasks (a task's page) and This chat, on the desktop and the phone (#1094).

workview.js holds the rules both screens share; these tests run its pure part in node."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from alice.app.server import STATIC

SHARED = (STATIC / "workview.js").read_text(encoding="utf-8")
node = pytest.mark.skipif(shutil.which("node") is None, reason="node yok")


def _run_pure(script: str) -> object:
    pure = SHARED[SHARED.index("/* pure:start") : SHARED.index("/* pure:end */")]
    prelude = "const _ = (s, a) => s.replace(/\\{(\\w+)\\}/g, (m, k) => (a && k in a ? a[k] : m));\n"
    p = subprocess.run(
        ["node", "-e", prelude + pure + "\nconsole.log(JSON.stringify((() => {" + script + "})()));"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert p.returncode == 0, p.stderr[-800:]
    return json.loads(p.stdout)


@node
def test_main_chat_is_not_titled_by_its_first_request():
    """The bug in #1094: Everything showed "Bana bir kedi çiz", the main chat's title made once from its first
    request weeks earlier. The main chat is shown as Everything, whatever that old title says."""
    out = _run_pure("""
      const main = {id: "m1", title: "Bana bir kedi çiz", main: true};
      return {
        flagged: wvChatTitle(main, ""),
        byId: wvChatTitle({id: "m1", title: "Bana bir kedi çiz"}, "m1"),
        session: wvChatTitle({id: "s2", title: "Komut testi"}, "m1"),
        renamed: wvChatTitle({id: "s3", title: "My name", auto_title: "Generated"}, "m1"),
        task: wvChatTitle({id: "t1", title: "Fix the build", task: true}, "m1"),
        channel: wvChatTitle({id: "c1", title: "x", channel: {name: "Garden"}}, "m1"),
        unknown: wvChatTitle(undefined, "m1"),
        blank: wvChatTitle({id: "s4", title: "  "}, "m1"),
      };
    """)
    assert out["flagged"] == {"title": "Everything", "kicker": "Main chat"}
    assert out["byId"]["title"] == "Everything"
    assert out["session"] == {"title": "Komut testi", "kicker": "Session"}
    assert out["renamed"]["title"] == "My name"
    assert out["task"] == {"title": "Fix the build", "kicker": "Task chat"}
    assert out["channel"] == {"title": "Garden", "kicker": "Channel"}
    assert out["unknown"]["title"] == out["blank"]["title"] == "This chat"


@node
def test_summary_is_short_plain_text():
    reply = (
        "## Komut testi bitti\n\nSonuçlar geldi. **Toplam 27** deneme yapıldı: 25'i çalıştı, 2 hata bekleniyordu.\n\n"
        "* gh 2.85.0 (hayatexe), `ssh` OpenSSH 9.5p2\n* [rapor](https://example.com/r) hazır\n\n"
        "```bash\ngit status\n```\n| a | b |\n|---|---|\n| 1 | 2 |\n" + "Uzun bir cümle daha geliyor burada. " * 20
    )
    out = _run_pure(f"""
      const r = {json.dumps(reply)};
      return {{ short: wvSummary(r, 120), long: wvSummary(r, 2000), tiny: wvSummary("Merhaba", 50),
               words: wvSummary("a".repeat(30) + " " + "b".repeat(30) + " " + "c".repeat(30), 70), none: wvSummary("", 80) }};
    """)
    short = out["short"]
    assert len(short) <= 120
    for mark in ("#", "**", "`", "](", "|", "```", "* "):
        assert mark not in short, (mark, short)
    assert short.startswith("Komut testi bitti Sonuçlar geldi. Toplam 27 deneme yapıldı")
    assert "git status" not in out["long"] and "rapor hazır" in out["long"]
    assert out["tiny"] == "Merhaba"
    # no sentence fits: a cut at a word, with an ellipsis
    assert out["words"].endswith("…") and out["words"].split()[-1] in ("b" * 30 + "…", "a" * 30 + "…")
    assert out["none"] == ""


@node
def test_chat_and_task_states():
    out = _run_pure("""
      const s = (o) => wvChatState(o);
      const open = [{state: "done"}, {state: "doing"}], all = [{state: "done"}, {state: "done"}];
      const t = (o) => wvTaskState(o);
      return {
        chat: [s({}), s({busy: true}), s({items: open}), s({items: all}), s({busy: true, needs: true}), s({items: open, busy: true})],
        task: [t({state: "running"}), t({state: "ready"}), t({state: "ready", outcome: "error"}), t({state: "ready", outcome: "limit"}),
               t({state: "ready", outcome: "stopped"}), t({state: "done"}), t({suggestion: true})],
        labels: ["run", "needs", "review", "nope"].map(wvStateLabel),
      };
    """)
    # an old bug: a chat with open steps and nothing running said "Done"
    assert out["chat"] == ["idle", "run", "paused", "done", "needs", "run"]
    assert out["task"] == ["run", "review", "stopped", "wait", "paused", "done", "suggested"]
    assert out["labels"] == ["Working", "Needs you", "Ready for review", "Idle"]


@node
def test_steps_fold_earlier_ones_and_mark_the_current():
    out = _run_pure("""
      const mk = (st) => st.map((x, i) => ({text: "s" + i, state: x}));
      const f = (st, open) => { const v = wvSteps(mk(st), open); return {fold: v.folded, cur: v.current, done: v.done,
        shown: v.shown.map((x) => x.text + (x.current ? "*" : ""))}; };
      return {
        mid: f(["done", "done", "done", "doing", "", ""]),
        open: f(["done", "done", "done", "doing", "", ""], true),
        fresh: f(["", "", ""]),
        finished: f(["done", "done", "done"]),
        err: f(["done", "error", "doing"]),
        none: f([]),
      };
    """)
    assert out["mid"] == {"fold": 2, "cur": 3, "done": 3, "shown": ["s2", "s3*", "s4", "s5"]}
    assert out["open"]["fold"] == 0 and out["open"]["shown"][0] == "s0"
    assert out["fresh"] == {"fold": 0, "cur": 0, "done": 0, "shown": ["s0*", "s1", "s2"]}
    assert out["finished"] == {"fold": 2, "cur": -1, "done": 3, "shown": ["s2"]}
    assert out["err"]["shown"] == ["s1", "s2*"]
    assert out["none"] == {"fold": 0, "cur": -1, "done": 0, "shown": []}


@node
def test_tool_steps_from_a_task_history():
    out = _run_pure("""
      const items = [{type: "user", text: "do it"}, {type: "tool", name: "shell", summary: "git   status\\n"},
                     {type: "assistant", text: "ok"}, {type: "tool", name: "read", is_error: true},
                     {type: "tool", name: "write", summary: "x".repeat(300)}];
      return {run: wvToolSteps(items, true), idle: wvToolSteps(items, false).map((s) => s.state),
              named: wvToolSteps(items, false, (it) => it.name.toUpperCase()).map((s) => s.text.split(" ")[0])};
    """)
    assert [s["state"] for s in out["run"]] == ["done", "error", "doing"]
    assert out["run"][0]["text"] == "shell · git status"
    assert len(out["run"][2]["text"]) <= len("write · ") + 140
    assert out["idle"] == ["done", "error", "done"]
    assert out["named"] == ["SHELL", "READ", "WRITE"]


@node
def test_task_navigation():
    out = _run_pure("""
      const k = ["a", "b", "c"];
      return [wvNav(k, "a"), wvNav(k, "b"), wvNav(k, "c"), wvNav(k, "x"), wvNav([], "a")];
    """)
    assert out[0] == {"index": 1, "total": 3, "prev": None, "next": "b"}
    assert out[1] == {"index": 2, "total": 3, "prev": "a", "next": "c"}
    assert out[2] == {"index": 3, "total": 3, "prev": "b", "next": None}
    assert out[3] == {"index": 0, "total": 3, "prev": None, "next": None}
    assert out[4]["total"] == 0


@node
def test_plan_and_history():
    out = _run_pure("""
      const plan = "[x] Read the code\\n[~] Write the page\\n[ ] Test it\\nnot a step\\n  [X] upper";
      const items = [{type: "user", text: "first ask"}, {type: "tool", name: "todo_write", text: "[ ] old"},
                     {type: "assistant", text: "one"}, {type: "user", text: "second"},
                     {type: "tool", name: "todo_write", text: plan}, {type: "tool", name: "todo_write", is_error: true, text: "[ ] bad"},
                     {type: "tool", name: "shell", summary: "ls"}, {type: "assistant", text: "last"}];
      const h = wvFromHistory(items);
      return {parsed: wvParsePlan(plan), ask: h.ask, answer: h.answer, plan: h.plan.map((s) => s.state),
              steps: wvTaskSteps(items, false).map((s) => s.text),
              tools: wvTaskSteps([{type: "tool", name: "todo_write", is_error: true}, {type: "tool", name: "shell"}], true)};
    """)
    assert out["parsed"] == [
        {"state": "done", "text": "Read the code"},
        {"state": "doing", "text": "Write the page"},
        {"state": "", "text": "Test it"},
        {"state": "done", "text": "upper"},
    ]
    assert out["ask"] == "first ask" and out["answer"] == "last"
    assert out["plan"] == ["done", "doing", "", "done"]
    assert out["steps"] == ["Read the code", "Write the page", "Test it", "upper"]
    # no plan: the tools it ran, the plan tool itself left out
    assert out["tools"] == [{"text": "shell", "state": "doing"}]


# ------------------------------------------------------------------ the pages themselves

import re  # noqa: E402

DESKTOP = (STATIC / "index.html").read_text(encoding="utf-8")
PHONE = (STATIC / "m.html").read_text(encoding="utf-8")


def _scripts(page: str) -> list[str]:
    return re.findall(r'<script[^>]*src="/static/([^"]+)"', page)


def test_both_pages_load_the_shared_rules_before_the_pages_that_use_them():
    desk = _scripts(DESKTOP)
    assert desk.index("duet.js") < desk.index("workview.js") < desk.index("side.js") < desk.index("main.js")
    phone = _scripts(PHONE)
    assert phone.index("dm.js") < phone.index("workview.js") < phone.index("dm-work.js")
    assert 'href="/static/side.css"' in DESKTOP
    assert 'href="/static/dm-work.css"' in PHONE


def test_the_new_files_are_served():
    from alice.app.server import STATIC_FILES

    for name in ("workview.js", "side.js", "side.css", "dm-work.js", "dm-work.css"):
        assert name in STATIC_FILES, name
        assert (STATIC / name).exists(), name


def _bundle_check(tmp_path, page: str, name: str) -> None:
    # the page's scripts share one global scope: a name declared twice with let/const would stop the later file
    src = "\n;\n".join((STATIC / f).read_text(encoding="utf-8") for f in _scripts(page) if (STATIC / f).exists())
    bundle = tmp_path / name
    bundle.write_text(src, encoding="utf-8")
    p = subprocess.run(["node", "--check", str(bundle)], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stderr[-800:]


@node
def test_desktop_scripts_share_scope_without_conflicts(tmp_path):
    _bundle_check(tmp_path, DESKTOP, "desktop.js")


@node
def test_phone_scripts_share_scope_without_conflicts(tmp_path):
    _bundle_check(tmp_path, PHONE, "phone.js")


def _declared(src: str) -> list[str]:
    return re.findall(r"^(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", src, re.M)


def test_each_page_is_written_once():
    """The old pages are gone from duet.js and dm.js, so nothing draws the old look underneath or wins by load order."""
    duet = _declared((STATIC / "duet.js").read_text(encoding="utf-8"))
    for gone in (
        "dChatTitle",
        "dChatAbout",
        "dChatCard",
        "dChatPage",
        "dPlanSteps",
        "dWorkPage",
        "dWorkFill",
        "dSuggestPage",
    ):
        assert gone not in duet, gone
    assert "dChatPage" in _declared((STATIC / "side.js").read_text(encoding="utf-8"))
    dm = _declared((STATIC / "dm.js").read_text(encoding="utf-8"))
    work = _declared((STATIC / "dm-work.js").read_text(encoding="utf-8"))
    for name in ("dmWorkPage", "dmTaskPage", "dmSuggestPage", "dmTeamPage"):
        assert name not in dm and name in work, name


def test_the_pages_use_the_design_language():
    """The new pages take their colours and shapes from atelier.css (docs/DESIGN.md), not values of their own."""
    for js in ("side.js", "dm-work.js"):
        src = (STATIC / js).read_text(encoding="utf-8")
        for part in ("at-display", "at-btn", "at-in", "at-field"):
            assert part in src, (js, part)
        # #1094 round two: no hero card, no coloured icon tiles, no card in a card
        for gone in ("at-hero", "at-ic", "at-group", "at-chip"):
            assert gone not in src, (js, gone)
    for css in ("side.css", "dm-work.css"):
        src = (STATIC / css).read_text(encoding="utf-8")
        rules = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", rules), css
        assert "prefers-reduced-motion" in src, css


def test_this_chat_takes_its_title_from_the_shared_rule():
    side = (STATIC / "side.js").read_text(encoding="utf-8")
    phone = (STATIC / "dm-work.js").read_text(encoding="utf-8")
    assert "wvChatTitle(row, DUET.main)" in side
    assert "wvChatTitle(row, DM.main)" in phone


def test_this_chat_does_not_show_the_last_reply():
    """The chat's line comes from its state and plan, never from the last answer ("Correction: ..." at the top, #1094)."""
    side = (STATIC / "side.js").read_text(encoding="utf-8")
    phone = (STATIC / "dm-work.js").read_text(encoding="utf-8")
    assert "svLastReply" not in side
    assert "wvChatLine(" in side and "wvChatLine(" in phone
    for src in (side, phone):
        assert not re.search(r"wvSummary\([^)]*(answer|reply|Reply)", src)


def test_the_phone_chat_page_has_the_five_parts_and_their_pages():
    # #1094: the phone's "This chat" page shows the same five parts as the desktop pane, each with its own page
    js = (STATIC / "dm-work.js").read_text(encoding="utf-8")
    for fn in ("dmwChangesPage", "dmwContextPage", "dmwBrowserPage", "dmwPrsPage", "dmwAgentsPage"):
        assert f"function {fn}(" in js
    for path in ("/api/changes", "/api/prs", "/api/subagents", "/api/browser/tabs"):
        assert f'"{path}"' in js
    assert "dmwDoors()" in js


def test_this_chat_holds_only_doors_to_the_part_pages():
    # #1094 round 3: "This chat" shows one door per part, never the parts' contents; each door opens that part's own page
    side = (STATIC / "side.js").read_text(encoding="utf-8")
    phone = (STATIC / "dm-work.js").read_text(encoding="utf-8")
    assert "ldIn(ldDoors(), 2)" in side
    assert 'dmwSec(_("In this chat"), dmwDoors())' in phone
    for gone in ("function ldPart(", "function ldQuiet(", "function dmwParts("):
        assert gone not in side and gone not in phone
    for part in ("changes", "context", "browser", "prs", "agents"):
        assert f'ldDoor("{part}"' in side
    for fn in ("dmwChangesPage", "dmwContextPage", "dmwBrowserPage", "dmwPrsPage", "dmwAgentsPage"):
        assert f"dmwDoor(" in phone and fn in phone


def test_phone_part_pages_carry_the_desktop_actions():
    # the phone pages do what the desktop ones do: undo a file, compact, drive the browser, watch PRs, stop agents
    js = (STATIC / "dm-work.js").read_text(encoding="utf-8")
    for call in ('"/api/changes/revert"', "dmwCompact", '"/api/subagents', "confirmSheet("):
        assert call in js


def test_the_tasks_lists_are_written_anew():
    # the Tasks list on both screens: its own tabs, the add line, groups by what a task asks of you, and a row's quick act
    side = (STATIC / "side.js").read_text(encoding="utf-8")
    phone = (STATIC / "dm-work.js").read_text(encoding="utf-8")
    assert "drawPane = function" in side and "function ltRow(" in side and "function ltAdd(" in side
    assert "renderBell = function" in phone and "function dmtRow(" in phone and "function dmtWaiting(" in phone
    for g in ('"you"', '"run"', '"done"', '"sug"', '"on"', '"off"'):
        assert g in side and g in phone
    # a paused scheduled task is turned on from its mark, a live one is run
    assert '"enable"' in side.split("function ltTick(")[1].split("function ")[0]
    assert 'action: "enable"' in phone.split("function dmtScheduled(")[1].split("function ")[0]
    # the Waiting tab answers with the same calls as the rest of the phone
    for call in ('"/api/choice"', '"/api/permission"', 'action: "answer"', '"/api/project/action"'):
        assert call in phone.split("async function dmtWaiting(")[1]
