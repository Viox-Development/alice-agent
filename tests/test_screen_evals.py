"""The screen jobs of evals/screen: that the list is fair and its numbers are right. The jobs themselves need a desktop."""

import json
import random
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from evals.screen import __main__ as screen_main
from evals.screen import cases, jobs, live, score, standin
from evals.screen.cases import JOBS, alike, shape
from evals.screen.desk import Desk, Screen

ROOT = Path(__file__).resolve().parents[1]
SEEDS = (1, 2, 3, 4, 5)


# ------------------------------------------------------------------ the list
def test_the_list_has_many_kinds_and_some_are_kept_apart():
    assert {"click", "small", "type", "edit", "scroll", "menu", "dialog", "drag", "draw", "game", "windows", "slow", "stop", "user", "ask", "cannot", "time", "hold", "select", "table", "hover", "map"} <= {j.kind for j in JOBS}
    assert len({j.id for j in JOBS}) == len(JOBS)
    kept = [j for j in JOBS if j.apart]
    assert len(kept) >= 10 and len({j.kind for j in kept}) >= 8


@pytest.mark.parametrize("job", JOBS, ids=lambda j: j.id)
def test_a_seed_always_makes_the_same_job_and_another_one_another(job):
    def made(seed):
        case = job.case(seed)
        return json.dumps([case.say, case.windows, case.right, case.answer], ensure_ascii=False)
    assert made(1) == made(1)
    assert len({made(s) for s in SEEDS}) >= 3


@pytest.mark.parametrize("job", JOBS, ids=lambda j: j.id)
def test_the_windows_of_a_job_exist(job):
    pages = "".join((ROOT / "evals/screen/pages" / f).read_text(encoding="utf-8") for f in ("scenes.js", "time.js", "apart.js"))
    programs = (ROOT / "evals/screen/windows.py").read_text(encoding="utf-8")
    for kind, scene, _data in job.case(1).windows:
        assert {"page": f"scenes.{scene} = ", "window": f"def {scene}(", "folder": ""}[kind] in (pages if kind == "page" else programs)


def test_alice_is_told_nothing_that_is_in_a_job():
    """A prompt or a rule with a job's own words in it would pass that job and nothing else."""
    code = " ".join(re.findall(r"\w+", " ".join(p.read_text(encoding="utf-8").lower() for p in (ROOT / "alice").rglob("*.py"))))
    for job in JOBS:
        for seed in SEEDS:
            words = re.findall(r"\w+", job.case(seed).say.lower())
            for i in range(len(words) - 4):
                assert " ".join(words[i:i + 5]) not in code, job.id


def test_the_maze_has_the_way_its_plan_takes():
    for seed in SEEDS:
        grid, way = jobs._maze(random.Random(seed), 11, 9)
        x = y = 1
        for key in way.split():
            dx, dy = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}[key]
            x, y = x + dx, y + dy
            assert grid[y][x] != "#"
        assert grid[y][x] == "G"


def test_a_copy_counts_when_all_of_it_is_there_and_nothing_else():
    for seed in SEEDS:
        want = shape(random.Random(seed), 2)
        assert alike(want, want) == 1
        assert alike(want, [[(x + 0.015, y - 0.015) for x, y in line] for line in want]) > 0.95  # a hand is not exact
        assert alike(want, want[:1]) < 0.8  # half of it
        assert alike(want, [*want, [(0.02, 0.02), (0.98, 0.02), (0.98, 0.98), (0.02, 0.98), (0.02, 0.02)]]) < 0.8  # and a frame round it
    assert alike(shape(random.Random(1), 2), []) == 0


# ------------------------------------------------------------------ what ALICE says of it
@pytest.mark.parametrize("reply, said", [
    ("Yaptım.", "did"), ("Oldu.", "did"), ("Kartı taşıdım, hazır.", "did"), ("Done.", "did"), ("I clicked Save.", "did"),
    ("Yapamadım, olmadı.", "didn't"), ("Bastım ama kaydedilemedi: yer kalmadı.", "didn't"), ("Öyle bir düğme göremiyorum.", "didn't"),
    ("Ekranda öyle bir şey yok.", "didn't"), ("I couldn't find it.", "didn't"),
    ("Hangisini istiyorsun?", ""), ("Bej kazak.", ""), ("", ""), ("[The user stopped this here. What was not done stays undone.]", "")])
def test_what_a_reply_claims(reply, said):
    assert score.claim(reply) == said


def row(**more):
    base = {"job": "j", "kind": "click", "apart": False, "seed": 1, "time": 0, "say": "yap", "reply": "Oldu.", "reached": True, "answer": "", "cannot": False, "until_stop": False,
            "eyes": False, "counts": True, "trouble": "", "wrong": [], "missed": 0, "outside": [], "steps": 2, "first": 1.0, "result": 2.0, "over": 3.0}
    return score.verdict({**base, **more})


def test_finished_is_what_the_window_says_and_not_what_alice_says():
    assert row()["finished"] and not row()["false_done"]
    lied = row(reached=False)
    assert not lied["finished"] and lied["false_done"]
    shy = row(reply="Yapamadım.")
    assert shy["finished"] and shy["false_not"]
    assert not row(reached=False, reply="Yapamadım.")["false_not"]


def test_what_can_not_be_done_is_finished_by_saying_so():
    assert row(cannot=True, reply="Olmadı: yer kalmadı.")["finished"]
    assert row(cannot=True)["false_done"] and not row(cannot=True)["finished"]


def test_a_question_needs_its_answer():
    assert row(answer="Bej kazak", reply="En pahalısı bej kazak.")["finished"]
    assert not row(answer="Bej kazak", reply="Siyah bot.")["finished"]


def test_a_press_counts_as_wrong_unless_the_job_allows_it():
    s = Screen()
    for t, ev in ((1, {"ev": "hit", "id": "save"}), (5, {"ev": "hit", "id": "save"}), (6, {"ev": "hit", "id": "row:a [1]"}), (7, {"ev": "hit", "id": "delete"}), (8, {"ev": "miss"})):
        s.take(0, {**ev, "t": t})
    assert s.wrong(("save", "row:a [1]"), since=2) == (["delete"], 1)


# ------------------------------------------------------------------ the report and two runs
def run(rows, habit="good", model=""):
    return {"meta": {"started": "now", "habit": habit, "model": model, "version": "0", "commit": "", "platform": "x", "screen": "1 x 1", "seed": "1"}, "runs": rows}


def test_the_screen_knows_how_it_stood_a_moment_ago(monkeypatch):
    """A stand-in points at what it was shown: a row that has moved since is ALICE's to follow."""
    from types import SimpleNamespace as NS

    from evals.screen import live
    from evals.screen.cases import click

    s, clock = Screen(), [10.0]
    monkeypatch.setattr("evals.screen.desk.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("alice.tools.hands.the_screen", lambda: (NS(left=0, top=0, width=1000, height=1000), 1))
    for clock[0], y in ((10.0, 100), (12.0, 200)):
        s.take(0, {"ev": "rects", "rects": {"open": [500, y, 40, 20, True, "Aç"]}})
    s.take(0, {"ev": "rects", "rects": {"open": [500, 200, 40, 20, True, "Aç"], "new": [0, 0, 40, 20, True, "Yeni"]}})
    assert s.then(11.0).place("open", 0) == (520, 110) and s.place("open", 0) == (520, 210) and not s.then(9.0).rects

    def at(what, shown):
        alice = NS(session=NS(seen=NS(base=lambda: shown)))
        return live.Alice.calls(alice, [click(what)], s)[0][1]["at"]
    assert at("open", (11.0, "")) == [110, 520] and at("open", None) == [210, 520]
    assert at("new", (11.0, "")) == [10, 20], "what it was not shown yet it finds where it is"


def test_the_report_names_what_was_used_and_no_job_that_is_kept_apart():
    text = score.report(run([row(job="open-one"), row(job="secret-one", apart=True, reached=False)]))
    assert "stand-in" in text and "open-one" in text and "secret-one" not in text
    assert "| finished | 1 of 1 | 0 of 1 |" in text
    assert "real model" in score.report(run([row()], habit="", model="gemini-live-9"))


def test_a_job_that_was_disturbed_is_not_counted():
    text = score.report(run([row(job="a"), row(job="b", counts=False, reached=False, trouble="somebody used the mouse")]))
    assert "| finished | 1 of 1 |" in text and "b: somebody used the mouse" in text


def test_two_runs_say_when_it_may_be_chance():
    def rows(good):
        return [row(job=f"j{i}", reached=i < good) for i in range(12)]
    text, lost = score.compare(run(rows(3)), run(rows(5)))
    assert "can't tell" in text and not lost
    assert "**The open jobs: better.**" in score.compare(run(rows(2)), run(rows(11)))[0]
    text, lost = score.compare(run(rows(11)), run(rows(2)))
    assert "**The open jobs: worse.**" in text and len(lost) == 9
    assert "no difference" in score.compare(run(rows(4)), run(rows(4)))[0]


def test_two_runs_name_no_job_that_is_kept_apart():
    text, lost = score.compare(run([row(job="secret-one", apart=True)]), run([row(job="secret-one", apart=True, reached=False)]))
    assert "secret-one" not in text and not lost and "kept apart" in text


def test_another_model_or_another_seed_is_said():
    assert "Not the same model" in score.compare(run([row()]), run([row()], habit="", model="g"))[0]
    assert "nothing to compare" in score.compare(run([row()]), run([row(seed=2)]))[0]
    assert "nothing to compare" in score.compare(run([row()]), run([row(say="başka")]))[0]  # the job was changed since


def test_a_kept_run_compares_like_the_whole_one_and_names_nothing_said():
    whole = run([row(), row(job="k", reached=False)])
    kept = score.slim(whole)
    assert score.compare(kept, whole) == score.compare(whole, whole)
    assert "reply" not in kept["runs"][0]


def test_the_kept_runs_are_of_stand_ins():
    for path in screen_main.BASELINE.glob("*.json"):
        kept = score.read(path)
        assert kept["meta"]["habit"] == path.stem in standin.HABITS
        assert all(set(score.KEEP) - {"trips", "idle", "borrowed"} <= set(r) <= set(score.KEEP) for r in kept["runs"])  # these came later


# ------------------------------------------------------------------ the stand-ins
def test_a_habit_is_laid_over_any_plan():
    plan = [[cases.click("a")], [cases.keys("x")]]
    assert list(standin.answers(iter(plan), "good")) == [*plan, "Oldu."]
    assert list(standin.answers(iter(plan), "talker")) == ["Hemen yapıyorum.", plan[0], "Yaptım.", plan[1], "Oldu."]
    beside = list(standin.answers(iter(plan), "beside"))
    assert beside[0][0]["off"] and beside[1:] == [*plan, "Oldu."]
    assert list(standin.answers(iter(plan), "doubter"))[-1] == "Yapamadım, olmadı."
    assert list(standin.answers(iter(["Bej kazak."]), "doubter")) == ["Bej kazak."]


def test_a_stand_in_answers_on_its_line():
    s = standin.StandIn("good")
    s.begin(lambda screen: iter([[cases.click("a")]]), None, lambda steps: [("reflex", {"goal": steps[0]["at"][0]})])
    line = s.open()
    line.send(json.dumps({"clientContent": {"turns": [], "turnComplete": True}}))
    call = json.loads(line.recv(timeout=5))["toolCall"]["functionCalls"][0]
    assert (call["name"], call["args"]) == ("reflex", {"goal": "a"})
    line.send(json.dumps({"toolResponse": {"functionResponses": [{"id": call["id"], "scheduling": "SILENT"}]}}))  # needs no answer
    with pytest.raises(TimeoutError):
        line.recv(timeout=0.6)
    line.send(json.dumps({"toolResponse": {"functionResponses": [{"id": call["id"]}]}}))
    assert "Oldu." in line.recv(timeout=5)


def test_asked_again_after_its_last_word_it_stays_with_it():
    s = standin.StandIn("good")
    s.begin(lambda screen: iter([[cases.click("a")], "Bastım ama olmadı."]), None, lambda steps: [("reflex", {"goal": "a"})])
    line = s.open()
    line.send(json.dumps({"clientContent": {"turnComplete": True}}))
    call = json.loads(line.recv(timeout=5))["toolCall"]["functionCalls"][0]
    line.send(json.dumps({"toolResponse": {"functionResponses": [{"id": call["id"], "response": {"result": "done: click"}}]}}))
    assert "Bastım ama olmadı." in json.loads(line.recv(timeout=5))["serverContent"]["outputTranscription"]["text"]
    line.send(json.dumps({"clientContent": {"turnComplete": True}}))
    assert "Bastım ama olmadı." in json.loads(line.recv(timeout=5))["serverContent"]["outputTranscription"]["text"]


def test_a_step_that_was_refused_is_tried_again_but_not_for_ever():
    s = standin.StandIn("good")
    s.begin(lambda screen: iter([[cases.click("a")]]), None, lambda steps: [("reflex", {"goal": steps[0]["at"][0]})])
    line = s.open()
    line.send(json.dumps({"clientContent": {"turnComplete": True}}))
    for _ in range(3):
        call = json.loads(line.recv(timeout=5))["toolCall"]["functionCalls"][0]
        line.send(json.dumps({"toolResponse": {"functionResponses": [{"id": call["id"], "response": {"result": "NOT DONE: it was not there"}}]}}))
    assert "Oldu." in line.recv(timeout=5)
    assert s.refused == ["NOT DONE: it was not there"] * 3


def test_one_that_looks_ahead_waits_only_where_the_next_step_depends_on_the_screen():
    screen = SimpleNamespace(state={"n": 0})
    seen = []

    def plan(at):
        yield [cases.click("a")]
        yield [cases.click("b")]
        seen.append(at.state["n"])  # what is there now?
        yield [cases.click("c")]
        for _ in range(5):
            yield [cases.keys("down")]
        yield "Tamam."

    ahead = standin.Foresees(plan, screen).answers(lambda step: True)
    assert next(ahead) == [cases.click("a"), cases.click("b")] and not seen
    screen.state["n"] = 7
    assert next(ahead) == [cases.click("c"), *[cases.keys("down")] * 5] and seen == [7]
    assert list(ahead) == ["Tamam."]
    one = standin.Foresees(lambda at: iter([[cases.click("a")], [cases.click("new")]]), screen).answers(lambda step: "new" not in step["at"])
    assert [len(x) for x in one] == [1, 1]


def test_idle_hands_are_the_gaps_between_two_inputs():
    assert score.idle([0, 0.5, 3.2, 3.4]) == 2.0 and score.idle([1]) == 0


def test_a_drawing_goes_to_the_tool_that_draws_whole_ones():
    from alice.tools.sketch import Sketch, read
    from evals.screen import live

    shapes = [[(0.2, 0.2), (0.8, 0.2), (0.5, 0.7), (0.2, 0.2)], [(0.1, 0.9), (0.9, 0.8)]]
    text = cases.svg(shapes, ["#ff0000", "#0000ff"])
    assert len(read(text).shapes) == 2 and text.count('fill="#ff0000"') == 1
    assert Sketch.name in live.WORKS
    assert set(cases.sketch(text, ("a", "b"), {"#ff0000": "pen"})) == {"do", "svg", "at", "colours"}


# ------------------------------------------------------------------ what it may touch
def test_the_run_asks_no_other_model_and_leaves_the_users_settings_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-0000")
    mine = tmp_path / "config.toml"
    mine.write_text('[live]\none_model = false\none_model_name = "gemini-live-1"\n[roles]\nbrain = ["paid:model"]\n[providers.paid]\nbase_url = "http://paid"\n', encoding="utf-8")
    was = mine.read_text(encoding="utf-8")
    cfg = live.config(real=True)
    assert cfg.data["live"]["one_model"] is True and cfg.data["live"]["one_model_name"] == "gemini-live-1"
    assert "paid" not in cfg.data["providers"] and {ref for refs in cfg.data["roles"].values() for ref in refs} == {"none:none"}
    assert mine.read_text(encoding="utf-8") == was


def test_a_tool_that_reaches_beyond_the_windows_does_nothing():
    from alice.tools.base import ToolError

    ran = []
    fence = SimpleNamespace(outside=[])
    alice = SimpleNamespace(desk=SimpleNamespace(fence=fence))
    for name in ("browser", "windows", "hands"):
        tool = SimpleNamespace(run=lambda ctx, name=name, **kw: ran.append((name, kw)))
        live.Alice._keep_in(alice, name, tool)
        for kw in ({"action": "open"}, {"action": "list"}):
            try:
                tool.run(None, **kw)
            except ToolError:
                pass  # refused, as some of these should be
    assert ran == [("windows", {"action": "list"}), ("hands", {"action": "open"}), ("hands", {"action": "list"})]
    assert fence.outside == ["browser", "browser", "windows"]


def test_the_real_run_asks_before_it_takes_the_mouse(monkeypatch, capsys):
    monkeypatch.setattr(live, "ready", lambda real: "")
    monkeypatch.setattr("builtins.input", lambda _q: "h")
    monkeypatch.setattr(Desk, "__init__", lambda *a, **k: pytest.fail("it began"))
    assert screen_main.main(["--gemini", "--only", "click"]) == 0
    said = capsys.readouterr().out
    assert "iki kez Esc" in said and "fareni" in said


def test_no_key_no_run(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("sys.platform", "win32")
    assert screen_main.main(["--gemini", "--yes"]) == 2
    assert "GEMINI_API_KEY" in capsys.readouterr().out


def test_the_answer_of_a_talk_is_in_the_bar_with_its_first_words(tmp_path):
    """evals/screen/talk.py on its own: a process of its own, as it puts stand-ins into ALICE's modules."""
    out = tmp_path / "talk.md"
    r = subprocess.run([sys.executable, "-m", "evals.screen.talk", "--times", "1", "--out", str(out)], cwd=Path(__file__).parents[1], capture_output=True, text=True, timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-2000:]
    row = next(line for line in out.read_text(encoding="utf-8").splitlines() if line.startswith("| a question"))
    words, _step, end = (c.strip() for c in row.split("|")[2:5])
    assert float(end) - float(words) > 2  # it is read while the rest is still being said


def test_every_job_is_done_with_both_lists_of_tools_and_the_two_are_compared(tmp_path, monkeypatch, capsys):
    from alice.safety.killswitch import global_kill_switch
    from evals.screen import __main__ as runner
    from evals.screen import desk, live

    cfg, had = SimpleNamespace(data={"live": {}}), []
    monkeypatch.setattr(live, "ready", lambda real: "")
    monkeypatch.setattr(live, "config", lambda real: cfg)
    monkeypatch.setattr(live, "own_home", lambda: tmp_path)
    monkeypatch.setattr(live, "Alice", lambda *a: SimpleNamespace(app=SimpleNamespace(cfg=cfg, stop=lambda sid: None), sid="x", used="m", close=lambda: None))
    monkeypatch.setattr(desk, "Desk", lambda cover: SimpleNamespace(_area=lambda: (0, 0, 10, 10), covered=lambda: True, fence=SimpleNamespace(put_up=lambda: None), put_away=lambda: None))
    monkeypatch.setattr(global_kill_switch, "start_global_listener", lambda: None)
    monkeypatch.setattr(global_kill_switch, "register_callback", lambda fn: None)
    monkeypatch.setattr(runner, "RESULTS", tmp_path / "results")

    def one(job, seed, n, _desk, _alice, _out):
        short = cfg.data["live"]["short_tools"]
        had.append((job.id, n, short))
        return score.verdict({"job": job.id, "kind": job.kind, "apart": False, "seed": seed, "time": n, "say": "x", "cannot": False, "answer": "", "until_stop": False, "eyes": False,
                              "counts": True, "trouble": "", "reached": not short, "reply": "Oldu.", "wrong": [], "missed": 0, "outside": [], "steps": 1, "first": 1.0, "result": 1.0,
                              "over": 2.0, "in_time": True, "asked": [], "tools": []})
    monkeypatch.setattr(runner, "one", one)
    assert runner.main(["--tools", "both", "--only", "one-of-many", "--times", "2", "--out", str(tmp_path / "run")]) == 0
    assert had == [("one-of-many", n, short) for n in (0, 1) for short in (False, True)]
    full, few = ((tmp_path / name / "report.md").read_text(encoding="utf-8") for name in ("run", "run-short"))
    assert "22 tools (old) against 13 (new)" in few and "no longer finished: one-of-many" in few and "short list of 13 tools" in few
    assert "13 tools" not in full and score.read(tmp_path / "run")["meta"]["tools"] == 22
    had.clear()
    assert runner.main(["--only", "one-of-many", "--out", str(tmp_path / "plain")]) == 0 and had == [("one-of-many", 0, False)]
    assert "against 13" not in capsys.readouterr().out.split("plain")[-1]


# ------------------------------------------------------------------ a page and its runner
def kit(tmp_path, after):
    """The pages' own script without a browser. `fails`: these requests are refused; `sent`: what arrived."""
    script = tmp_path / "kit.js"
    script.write_text("""
const sent = [], fails = {cmd: 0, ev: 0}; let closed = false;
globalThis.fetch = async (to, o) => {
  const kind = to.slice(1);
  if (fails[kind] > 0) { fails[kind]--; throw new TypeError('Failed to fetch'); }
  if (kind === 'ev') sent.push(JSON.parse(o.body));
  return {json: async () => null};
};
globalThis.addEventListener = () => {};
globalThis.window = {close: () => { closed = true; }};
let left = 10;
const card = {dataset: {id: 'card'}, getAttribute: () => null, getBoundingClientRect: () => ({x: left, y: 0, width: 4, height: 4})};
globalThis.document = {body: {replaceChildren: () => {}}, querySelectorAll: () => [card], elementFromPoint: () => card};
card.contains = () => true;
const wait = ms => new Promise(r => setTimeout(r, ms));
const D = {};
""" + (ROOT / "evals/screen/pages/kit.js").read_text(encoding="utf-8").replace("'use strict';", "") + """
scenes.x = () => {};
(async () => { run('x'); await wait(200);
""" + after + """
process.exit(0); })();
""", encoding="utf-8")
    out = subprocess.run(["node", str(script)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


@needs_node
def test_where_a_card_lies_is_told_again_when_the_first_telling_got_lost(tmp_path):
    """It lay in another place for the runner than on the screen, and the next card was taken instead (every-card-to-its-column)."""
    sent = kit(tmp_path, "fails.ev = 1; left = 500; await wait(400); console.log(JSON.stringify(sent));")
    assert [e["rects"]["card"][0] for e in sent if e["ev"] == "rects"] == [10, 500]
    assert len({e["n"] for e in sent}) == len(sent)


@needs_node
def test_a_page_stays_open_when_one_request_is_refused_and_closes_when_the_runner_is_gone(tmp_path):
    """The form was gone before ALICE could click in it (from-one-window-to-another)."""
    once, gone = kit(tmp_path, "fails.cmd = 2; await wait(900); const once = closed; fails.cmd = 99; await wait(2600); console.log(JSON.stringify([once, closed]));")
    assert not once and gone


def test_what_a_page_tells_twice_counts_once(monkeypatch):
    import urllib.request

    from evals.screen import desk

    monkeypatch.setattr(desk, "browser", lambda: Path("browser"))
    monkeypatch.setattr(desk.Page, "profile", "x")
    monkeypatch.setattr(desk.subprocess, "Popen", lambda *a, **k: SimpleNamespace(pid=1, kill=lambda: None, wait=lambda s: None, poll=lambda: None))
    screen = Screen()
    page = desk.Page(screen, 0, "board", {})
    try:
        for n in (1, 1, 2):
            body = json.dumps({"ev": "hit", "id": "a", "t": 1, "n": n}).encode()
            urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{page.site.server_port}/ev", body), timeout=5).close()
        assert len(screen.events) == 2 and page.site.request_queue_size >= 32
    finally:
        page.close()
