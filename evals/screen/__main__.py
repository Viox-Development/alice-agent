"""Do the screen jobs with ALICE Live and measure how they went. evals/screen/README.md says what comes out and what it means.

    python -m evals.screen                       with a stand-in for the model (no key, no network)
    python -m evals.screen --gemini              with the real one: your key, your mouse, about 25 minutes
    python -m evals.screen --gemini --tools both    every job with the 22 tools of ALICE Live and with the 13 of [live] short_tools
    python -m evals.screen --only drag --only game
    python -m evals.screen --compare OLD NEW     two runs side by side
"""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

if __package__ in (None, ""):  # started as a file
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alice import leave
from evals.screen import apart, jobs, score
from evals.screen.cases import JOBS, Job
from evals.screen.standin import HABITS
from tests.temp_folders import clear

LISTS = (jobs, apart)  # importing them fills JOBS
BASELINE = Path(__file__).with_name("baseline")  # <habit>.json: how GitHub's Windows did last, for the pull requests
RESULTS = Path(__file__).resolve().parents[1] / "results" / "screen"
SETTLE = 0.8  # s after the turn for the windows to say how they stand

WARNING = """
ALICE şimdi senin fareni ve klavyeni kullanacak: {n} iş, yaklaşık {minutes} dakika.

* Yalnız kendi açtığı deneme pencerelerine dokunur. Senin pencerelerin bir perdenin arkasında kalır, görüntüleri de gönderilmez.
* Gemini anahtarınla {n} canlı oturum açar. Ücretli anahtarda bunun ücreti senin hesabına yazılır; sonunda tahmini tutar yazar.
* Durdurmak için: iki kez Esc, ya da bu pencerede Ctrl+C. Fareyi oynatırsan o iş sayılmaz.
"""


def pick(only: list[str] | None, which: str) -> list[Job]:
    out = [j for j in JOBS if (which == "all" or j.apart is (which == "apart")) and (not only or any(o in (j.id, j.kind) for o in only))]
    return [j for j in out if not j.windows_only or sys.platform == "win32"]


def one(job: Job, seed: int, n: int, desk: Any, alice: Any, out: Path) -> dict[str, Any]:
    """One job, from its windows to its numbers."""
    from alice.modes.drive import monitor
    from alice.tools.computer import mouse_position

    case = job.case(seed)
    row: dict[str, Any] = {"job": job.id, "kind": job.kind, "apart": job.apart, "seed": seed, "time": n, "say": case.say, "cannot": case.cannot, "answer": case.answer,
                           "until_stop": case.until_stop, "eyes": case.eyes, "counts": True, "trouble": "", "reached": False, "reply": "", "wrong": [], "missed": 0,
                           "outside": [], "steps": 0, "first": None, "result": None, "over": None, "asked": [], "tools": []}
    touched = threading.Event()
    try:
        screen = desk.open(case.windows)
        since: list[float] = []  # when it came to stand as asked, for as long as it has
        watching = threading.Event()
        lay, borrowed = mouse_position(), threading.Event()  # the user's own pointer: is it left alone?

        def watch() -> None:
            while not watching.is_set():
                if mouse_position() != lay:
                    borrowed.set()
                try:
                    ok = bool(case.done(screen))
                except (KeyError, IndexError, ValueError):
                    ok = False
                if ok and not since:
                    since.append(time.time())
                elif not ok:
                    since.clear()
                if monitor.taken and not desk.simulated:
                    touched.set()
                with screen.changed:
                    screen.changed.wait(0.05)
        threading.Thread(target=watch, daemon=True).start()
        begun = alice.begin(case, screen)
        if case.during is not None:
            threading.Thread(target=case.during, args=(desk,), daemon=True).start()
        in_time = alice.wait(case.limit)
        screen.ended = time.time()
        time.sleep(SETTLE)
        watching.set()
        try:
            reached = bool(case.done(screen))
        except (KeyError, IndexError, ValueError):
            reached = False
        wrong, missed = screen.wrong(case.right, begun)
        inputs = [e["t"] for e in screen.events if e["ev"] in ("hit", "miss", "key", "state") and e["t"] >= begun]
        row.update(reached=reached, reply=alice.reply(), wrong=wrong, missed=missed, outside=list(desk.fence.outside), steps=len(alice.steps()), tools=alice.steps(), trips=alice.trips(), idle=score.idle([e["t"] for e in screen.events if e["ev"] in ("hit", "miss", "key") and e["t"] >= begun]),
                   first=round(inputs[0] - begun, 1) if inputs else None, over=round(screen.ended - begun, 1), asked=list(alice.asked), in_time=in_time,
                   result=round(max(0.0, since[0] - begun), 1) if reached and since and inputs and not case.cannot else None)
        row["borrowed"] = borrowed.is_set() and case.during is None
        if not job.apart:
            row["results"], row["calls"] = alice.results(), alice.arguments()
        if alice.model is not None:
            row["refused"] = list(alice.model.refused)
        if alice.model is not None and alice.model.trouble:
            row["trouble"] = f"the stand-in's plan broke: {alice.model.trouble}"
        if touched.is_set() and not alice.habit:
            row.update(counts=False, trouble="somebody used the mouse or the keyboard")
        if "gave the job up" in row["reply"]:
            row["trouble"] = "the live model handed it over or could not be reached"
        picture(out / f"{job.id}-{seed}-{n}.png", apart=job.apart)
    except RuntimeError as e:
        row.update(counts=False, trouble=str(e))
    finally:
        desk.close()
    return score.verdict(row)


def picture(path: Path, apart: bool) -> None:
    """How it looked at the end. Of a job kept apart there is none: nobody is to look at it."""
    from PIL import Image

    from alice.tools import hands
    from alice.tools.imaging import screen_capture

    if apart:
        return
    m, _n = hands.the_screen()
    with screen_capture() as sct:
        raw = sct.grab({"left": m.left, "top": m.top, "width": m.width, "height": m.height})
    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    img.thumbnail((1600, 1000))
    img.save(path)


def sheet(out: Path, rows: list[dict[str, Any]]) -> None:
    """All those pictures on one, to look over at a glance."""
    from PIL import Image, ImageDraw

    have = [(r, p) for r in rows if (p := out / f"{r['job']}-{r['seed']}-{r['time']}.png").is_file()]
    if not have:
        return
    w, h, across = 480, 330, 5
    page = Image.new("RGB", (w * across, h * -(-len(have) // across)), "white")
    for i, (r, p) in enumerate(have):
        img = Image.open(p)
        img.thumbnail((w - 8, h - 24))
        x, y = i % across * w, i // across * h
        page.paste(img, (x, y + 20))
        ImageDraw.Draw(page).text((x + 4, y + 3), f"{r['job']}: {'finished' if r['finished'] else 'NOT FINISHED'}", fill="black" if r["finished"] else "#b00020")
    page.save(out / "sheet.jpg", quality=80)


def fence_check(desk: Any) -> int:
    """Windows: does the fence hold? A window that is not the run's lies on top, and ALICE's own hands try to press and to type
    into it, and into a practice window beside it."""
    from alice.tools import computer
    from alice.tools.base import ToolError
    from evals.screen.desk import Program, Screen

    screen = desk.open([("window", "text", {"title": "Ours"})])
    other = Screen()
    stranger = Program(other, 0, "text", {"title": "Theirs"})
    stranger.up.wait(20)
    desk.fence.pids.discard(stranger.p.pid)
    time.sleep(1)
    pg = computer._pyautogui()

    def refused(fn: Any, *a: Any) -> bool:
        try:
            fn(*a)
        except ToolError:
            return True
        return False
    x, y = other.place(("text", 0.5, 0.5))
    pg.moveTo(x, y)
    got = {"a click on theirs is refused": refused(pg.click, x, y), "so is a press": refused(pg.mouseDown), "and the wheel": refused(pg.scroll, -120),
           "text with theirs in front is refused": refused(computer.type_text, "abc"), "and keys": refused(computer.press_keys, "a"),
           "and a game's keys": refused(computer.press_keys_game, "a")}
    time.sleep(0.5)
    got["nothing reached theirs"] = other.state.get("text") == "" and not any(e["ev"] in ("hit", "miss", "key") for e in other.events)
    stranger.close()
    time.sleep(0.5)
    x, y = screen.place(("text", 0.5, 0.5))
    got["a click on ours goes through"] = not refused(pg.click, x, y)
    time.sleep(0.3)
    got["and text"] = not refused(computer.type_text, "abc")
    got["the Windows key is refused"] = refused(computer.press_keys, "win+r")
    time.sleep(0.5)
    got["ours has it"] = "abc" in str(screen.state.get("text"))
    for what, ok in got.items():
        print(f"{'ok  ' if ok else 'FAIL'} {what}")
    return 0 if all(got.values()) else 1


def commit() -> str:
    r = subprocess.run(["git", "describe", "--always", "--dirty"], capture_output=True, text=True, cwd=Path(__file__).parent)
    return r.stdout.strip()


def before(kind: str, out: Path, now: dict[str, Any]) -> Path | None:
    """The last run of the same kind that has a job in common with this one."""
    past = sorted((p for p in RESULTS.glob(f"*-{kind}") if p != out and (p / "results.json").is_file()), reverse=True)
    return next((p for p in past if score.counted(score.read(p)).keys() & score.counted(now).keys()), None)


def go(args: argparse.Namespace) -> int:
    from evals.screen.live import Alice, config, own_home, ready

    real = args.gemini
    if why := ready(real):
        print(why)
        return 2
    lists = {"long": [False], "short": [True], "both": [False, True]}[args.tools]
    todo = [(j, s, n, short) for n in range(args.times) for s in args.seed for j in pick(args.only, args.which) for short in lists]
    if not todo:
        print("no such job; --list shows them")
        return 2
    if real and not args.yes and not args.fence_check:
        print(WARNING.format(n=len(todo), minutes=max(1, round(len(todo) * 0.7))))
        if input("Başlasın mı? (e/h) ").strip().lower() not in ("e", "evet", "y", "yes"):
            return 0
    kind = "gemini" if real else args.habit
    first = args.out or RESULTS / f"{datetime.now():%Y%m%d-%H%M%S}-{kind}"
    outs = {short: first.with_name(f"{first.name}-short") if short else first for short in lists}
    for out in outs.values():
        out.mkdir(parents=True, exist_ok=True)

    cfg, home = config(real), own_home()
    from alice import __version__
    from alice.safety.killswitch import global_kill_switch
    from evals.screen.desk import Desk

    desk = Desk(cover=not args.no_cover)
    enough = threading.Event()
    alice, area = None, desk._area()
    results: dict[bool, dict[str, Any]] = {short: {"meta": {"started": f"{datetime.now():%Y-%m-%d %H:%M}", "habit": "" if real else args.habit, "model": "", "version": __version__, "commit": commit(),
                                       "platform": platform.platform(terse=True), "screen": f"{area[2]} x {area[3]}", "seed": ", ".join(map(str, args.seed)), "stopped": "", "tools": 13 if short else 22}, "runs": []} for short in lists}
    try:
        if sys.platform == "win32" and not args.no_cover and not desk.covered():
            print("The backdrop does not cover the whole desktop, so your own windows could be in the pictures: nothing was started.\n"
                  "Close what stays on top of everything (an overlay, a widget, ALICE's own bar), then try again.")
            return 2
        alice = Alice(desk, "" if real else args.habit, cfg, home)
        desk.fence.put_up()
        if args.fence_check:
            return fence_check(desk)
        global_kill_switch.start_global_listener()
        global_kill_switch.register_callback(enough.set)
        for i, (job, seed, n, short) in enumerate(todo, 1):
            enough.clear()
            result, out = results[short], outs[short]
            alice.app.cfg.data["live"]["short_tools"] = short  # read again at every connection
            row = one(job, seed, n, desk, alice, out)
            result["runs"].append(row)
            result["meta"]["model"] = alice.used
            (out / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
            if job.apart:
                print(f"[{i}/{len(todo)}] a job kept apart", flush=True)
            else:
                print(f"[{i}/{len(todo)}] {'ok  ' if row['finished'] else 'FAIL' if row['counts'] else 'skip'} {job.id}{' (13 tools)' if short else ''}: {row['steps']} steps, {row['over']} s, {row['reply']!r:.90}"
                      + (f"; wrong: {row['wrong']}" if row["wrong"] else "") + ("; NOT TRUE" if row["false_done"] or row["false_not"] else "")
                      + (f"; {row['trouble']}" if row["trouble"] else ""), flush=True)
            if enough.is_set():
                for r in results.values():
                    r["meta"]["stopped"] = "by the user (Esc twice)"
                break
    except KeyboardInterrupt:
        for r in results.values():
            r["meta"]["stopped"] = "by the user (Ctrl+C)"
    finally:
        desk.put_away()
        if alice is not None:
            alice.app.stop(alice.sid)
            alice.close()
    lost: list[str] = []
    for short, result in results.items():
        out = outs[short]
        sheet(out, result["runs"])
        text = score.report(result)
        if real:
            text += "\n" + cost() + "\n"
        past = args.against or before(f"{kind}-short" if short else kind, out, result)
        if past:
            more, gone = score.compare(score.read(Path(past)), result)
            lost += gone
            text += "\n" + more
        if short and len(results) == 2:
            text += "\n## 22 tools (old) against 13 (new)\n\n" + score.compare(results[False], result)[0]
        (out / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / "report.md").write_text(text, encoding="utf-8")
        print("\n" + text + f"\n{out / 'report.md'}")
    if not any(r["counts"] for result in results.values() for r in result["runs"]):
        print("nothing was measured: not one job counts")
        return 1
    return 1 if args.against and lost else 0


def cost() -> str:
    from alice.voice import live_usage

    rows = [json.loads(line) for line in live_usage.path().read_text(encoding="utf-8").splitlines()] if live_usage.path().is_file() else []
    usd = sum(float(r.get("usd") or 0) for r in rows)
    return f"About {usd:.2f} USD with a paid key, by ALICE's own estimate; a free key pays nothing."


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m evals.screen", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gemini", action="store_true", help="the real model, with your GEMINI_API_KEY (Windows)")
    ap.add_argument("--yes", action="store_true", help="don't ask before it takes the mouse")
    ap.add_argument("--habit", choices=HABITS, default="good", help="how the stand-in behaves")
    ap.add_argument("--thinks", type=float, help="how long the stand-in takes for each answer, s (Gemini Live: about 1.8)")
    ap.add_argument("--tools", choices=("long", "short", "both"), default="long",
                    help="the 22 tools of ALICE Live, the 13 of [live] short_tools, or every job with both, compared at the end")
    ap.add_argument("--only", action="append", metavar="JOB_OR_KIND")
    ap.add_argument("--which", choices=("all", "open", "apart"), default="all")
    ap.add_argument("--seed", type=int, action="append", help="which words, names, places and shapes (default 1; can be given more than once)")
    ap.add_argument("--times", type=int, default=1, help="how often each job is done; a real model is not the same twice")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--against", type=Path, help="a run to compare with, instead of the last one of its kind; then a job that got lost is an error")
    ap.add_argument("--compare", nargs=2, type=Path, metavar=("OLD", "NEW"))
    ap.add_argument("--fence-check", action="store_true", help="only try whether an input can leave the practice windows (Windows)")
    ap.add_argument("--keep", type=Path, metavar="RUN", help="make this run of GitHub's the one that pull requests are compared with")
    ap.add_argument("--no-cover", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args(argv)
    args.seed = args.seed or [1]
    if args.list:
        for j in JOBS:
            if not j.apart:
                print(f"{j.id:32} {j.kind:8} {j.case(args.seed[0]).say}")
        print(f"and {sum(j.apart for j in JOBS)} that are kept apart: " + ", ".join(sorted({j.kind for j in JOBS if j.apart})))
        return 0
    if args.keep:
        run = score.read(args.keep)
        BASELINE.mkdir(exist_ok=True)
        path = BASELINE / f"{run['meta']['habit']}.json"
        path.write_text(json.dumps(score.slim(run), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(path)
        return 0
    if args.compare:
        old, new = map(score.read, args.compare)
        print(score.compare(old, new)[0])
        return 0
    if args.thinks is not None:
        from evals.screen import standin

        standin.THINKS = args.thinks
    return go(args)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    code = main()
    sys.stdout.flush()
    clear()
    leave.at_once(code)  # ALICE's own threads don't end by themselves
