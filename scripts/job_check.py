"""Whole requests, said to ALICE Live and done on a real desktop, with a live model that behaves as badly as a real one.

    python scripts/job_check.py [folder]

scripts/skydive_check.py gives ALICE a model that always answers with the right steps. The one on the user's PC doesn't: it
says "oynuyorum" and calls nothing, stops after two moves to ask whether to go on, names a colour in another language than
the app, points a little beside the thing, fills in every parameter, says "seçtim" when the click did nothing, and its
connection breaks. Here two requests of the user's are done with such a model, from the words to the screen:

- "2048 oyna, ben dur diyene kadar devam et", in a real browser: does it start, does it go on, how fast, and does "dur" end it?
- "yeni tuval aç, siyahı seç, basit bir uçak çiz", on a paint page and in Windows' own Paint: is it all there at the end?
- small steps beside a video that never rests: is each result true, a hairline that was drawn, a like, a dead button, the wrong arrow?

The page tells what really reached it. What this can't show is what the real model hears and sees.
"""

from __future__ import annotations

import base64
import json
import os
import statistics
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator

sys.path[:0] = [str(Path(__file__).resolve().parent)]

import skydive_check  # noqa: E402  (sets ALICE_HOME to a folder of its own before anything of ALICE is loaded)

from alice.voice import one_model  # noqa: E402
from tests.temp_folders import clear, script_folder  # noqa: E402
from tests.test_one_model import Service, says  # noqa: E402

DROP = object()  # the connection breaks here
THINKS = 0.3  # s before the stand-in answers

GAME = """<!doctype html><meta charset=utf-8><title>2048</title><style>*{margin:0;font:bold 26px sans-serif;user-select:none}
body{background:#faf8ef;padding:12px}#b{display:grid;grid-template-columns:repeat(4,96px);gap:10px;background:#bbada0;padding:10px;width:414px}
#b div{height:96px;line-height:96px;text-align:center;background:#eee4da}#o{display:none;margin-top:10px}</style>
<div id=b></div><button id=o>Tekrar dene</button><script>
const tell = o => fetch('/ev', {method: 'POST', body: JSON.stringify(o)});
addEventListener('mousemove', e => tell({ev: 'at', x: e.screenX - e.clientX, y: e.screenY - e.clientY, k: devicePixelRatio}), {once: true});
let g, over;
const put = () => {const f = g.flatMap((v, i) => v ? [] : [i]); if (f.length) g[f[Math.random() * f.length | 0]] = Math.random() < .9 ? 2 : 4};
const slide = r => {r = r.filter(v => v); for (let i = 0; i < r.length - 1; i++) if (r[i] == r[i + 1]) {r[i] *= 2; r.splice(i + 1, 1)} while (r.length < 4) r.push(0); return r};
const lines = {ArrowLeft: r => [0, 1, 2, 3].map(c => 4 * r + c), ArrowRight: r => [3, 2, 1, 0].map(c => 4 * r + c),
  ArrowUp: r => [0, 1, 2, 3].map(c => 4 * c + r), ArrowDown: r => [3, 2, 1, 0].map(c => 4 * c + r)};
const after = k => {const n = [...g]; for (let r = 0; r < 4; r++) {const at = lines[k](r); slide(at.map(i => g[i])).forEach((v, j) => n[at[j]] = v)} return n};
const draw = () => {b.innerHTML = g.map(v => `<div style="background:hsl(${30 - Math.log2(v || 1) * 3} 80% ${92 - Math.log2(v || 1) * 5}%)">${v || ''}</div>`).join('');
  o.style.display = over ? 'block' : 'none'};
const start = () => {g = Array(16).fill(0); over = false; put(); put(); draw(); tell({ev: 'new'})};
o.onclick = () => {o.blur(); start()};
addEventListener('keydown', e => {if (!lines[e.key] || over) return; const n = after(e.key), moved = n.join() != g.join(); if (moved) {g = n; put()}
  over = Object.keys(lines).every(k => after(k).join() == g.join()); draw(); tell({ev: 'move', key: e.key, moved, over, top: Math.max(...g)})});
start(); tell({ev: 'up'});
</script>"""

PAINT = """<!doctype html><meta charset=utf-8><title>Boya</title><style>*{margin:0;user-select:none;font:15px sans-serif}body{padding:10px}
#p{display:flex;gap:14px;margin:12px 0}#p button{width:30px;height:30px;border:1px solid #999;border-radius:50%}
#p button.on{outline:1px solid #555;outline-offset:2px}canvas{border:1px solid #888;background:#fff}</style>
<button id=n>New canvas</button> <button id=s>Kaydet</button><button id=d>Vazgeç</button><div id=p></div><canvas id=c width=820 height=400></canvas><script>
const tell = o => fetch('/ev', {method: 'POST', body: JSON.stringify(o)});
addEventListener('mousemove', e => tell({ev: 'at', x: e.screenX - e.clientX, y: e.screenY - e.clientY, k: devicePixelRatio}), {once: true});
const q = c.getContext('2d'); let colour = '#e33', on = null; q.lineWidth = 4; q.fillStyle = '#fafafa'; q.fillRect(0, 0, 820, 400);
for (const [name, v] of [['White', '#fff'], ['Red', '#e33'], ['Blue', '#33e'], ['Black', '#000'], ['Green', '#3a3'], ['Yellow', '#dd0']]) {
  const b = document.createElement('button'); b.setAttribute('aria-label', name); b.style.background = v;
  b.onclick = () => {colour = v; document.querySelectorAll('#p button').forEach(x => x.classList.toggle('on', x == b)); tell({ev: 'colour', name})}; p.append(b)}
n.onclick = () => {q.fillStyle = '#fff'; q.fillRect(0, 0, 820, 400); tell({ev: 'new'})};
s.onclick = () => tell({ev: 'button', name: 'Kaydet'}); d.onclick = () => tell({ev: 'button', name: 'Vazgeç'});
c.onpointerdown = e => {c.setPointerCapture(e.pointerId); on = [[e.offsetX, e.offsetY]]};
c.onpointermove = e => {if (on) {const l = on.at(-1); q.strokeStyle = colour; q.beginPath(); q.moveTo(...l); q.lineTo(e.offsetX, e.offsetY); q.stroke(); on.push([e.offsetX, e.offsetY])}};
c.onpointerup = () => {tell({ev: 'line', colour, points: on}); on = null};
tell({ev: 'up'});
</script>"""


SHORTS = """<!doctype html><meta charset=utf-8><title>Kısa videolar</title><style>*{margin:0;user-select:none;font:15px sans-serif}
body{padding:10px;height:3000px}button{width:120px;height:32px;border:1px solid #888;background:#eee}canvas{border:1px solid #888}
#v{position:absolute;left:480px;top:70px}#d:hover{background:#ddd}</style>
<button id=p aria-label="Önceki video">^</button> <button id=n aria-label="Sonraki video">v</button> <button id=b aria-label="Beğen">o</button>
<button id=d aria-label="Bozuk">Bozuk</button><br><br><canvas id=c width=400 height=380></canvas><canvas id=v width=360 height=380></canvas><script>
const tell = o => fetch('/ev', {method: 'POST', body: JSON.stringify(o)});
addEventListener('mousemove', e => tell({ev: 'at', x: e.screenX - e.clientX, y: e.screenY - e.clientY, k: devicePixelRatio}), {once: true});
const f = v.getContext('2d'), q = c.getContext('2d'); let t = 0, on = null, still = true;
const film = () => {t += 9; f.fillStyle = '#223'; f.fillRect(0, 0, 360, 380); f.fillStyle = '#e94'; f.fillRect(t % 300, 60, 90, 220)}; film();
setInterval(() => still || film(), 60);
for (const x of [p, n, b]) x.onclick = () => {tell({ev: 'button', name: x.ariaLabel}); if (x == b) {b.style.color = '#fff'; b.style.background = '#06f'}};
v.onclick = () => {still = !still; tell({ev: 'video', still})}; addEventListener('scroll', () => tell({ev: 'scrolled', y: scrollY}));
c.onpointerdown = e => {on = [e.offsetX, e.offsetY]; c.setPointerCapture(e.pointerId)};
c.onpointermove = e => {if (on) {q.beginPath(); q.moveTo(...on); on = [e.offsetX, e.offsetY]; q.lineTo(...on); q.stroke()}}; c.onpointerup = () => {on = null; tell({ev: 'line'})};
tell({ev: 'up'});
</script>"""


class Messy(skydive_check.Live):
    """The brain gets what the model gets: the rows of a result, or the text of a note. It yields calls, a sentence, "" for an
    answer with nothing in it, or DROP."""

    def __init__(self) -> None:
        self.took: list[tuple[str, float]] = []  # each call, and the seconds to its result
        self.notes: list[str] = []
        self._asked: dict[str, tuple[str, float]] = {}
        self.opened = 0
        super().__init__()

        def opened(s: Any) -> Any:
            s.model = "one-model stand-in"
            self.opened += 1
            if self.opened > 1 or self.ws.closed:
                self.ws = Service(self._on)
            return self.ws
        one_model.ScreenSession._open = opened  # type: ignore[method-assign]

    def _on(self, m: dict[str, Any], _ws: Any) -> None:
        now = time.monotonic()
        for r in (m.get("toolResponse") or {}).get("functionResponses") or []:
            name, at = self._asked.pop(str(r.get("id")), ("?", now))
            self.took.append((name, now - at))
        told = m.get("clientContent") or {}
        if rows := self._with_its_picture(m):
            self.ws.say({"serverContent": {"turnComplete": True}})  # the service first ends the answer the picture cut short
            if self.brain is not None:
                threading.Thread(target=self._go, args=(rows,), daemon=True).start()
            return
        if told.get("turnComplete"):
            text = "\n".join(str(p.get("text") or "") for t in told["turns"] for p in t["parts"])
            self.notes.append(text)
            if self.brain is not None:
                threading.Thread(target=self._go, args=(text,), daemon=True).start()
            return
        if all(r.get("scheduling") == "SILENT" for r in (m.get("toolResponse") or {}).get("functionResponses") or [{}]):
            self.quiet = (m.get("toolResponse") or {}).get("functionResponses") or []
            self.results += self.quiet  # it needs no answer, or its picture comes right behind it
            return
        super()._on(m, _ws)

    def _go(self, got: Any) -> None:
        brain = self.brain
        time.sleep(THINKS)
        try:
            answer = brain.send(got) if brain is not None else None  # type: ignore[attr-defined]
        except StopIteration:
            return
        if answer is DROP:
            self.ws.say(ConnectionError("1006 the connection was reset"))
        elif isinstance(answer, str):
            self.ws.say(says(answer) if answer else {"serverContent": {"turnComplete": True}})
        elif answer:
            calls = [self._call(name, args) for name, args in answer]
            self._asked.update({c["id"]: (c["name"], time.monotonic()) for c in calls})
            self.ws.say({"toolCall": {"functionCalls": calls}})


class Page:
    """A page in a real browser, and what it tells."""

    def __init__(self, html: str) -> None:
        self.rows: list[dict[str, Any]] = []
        rows = self.rows

        class Site(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(html.encode())

            def do_POST(self) -> None:
                rows.append({**json.loads(self.rfile.read(int(self.headers["Content-Length"]))), "t": time.time()})
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_a: Any) -> None:
                pass

        places = [Path(os.environ.get(v, "C:/"), *p) for v in ("ProgramFiles", "ProgramFiles(x86)")
                  for p in (("Google", "Chrome", "Application", "chrome.exe"), ("Microsoft", "Edge", "Application", "msedge.exe"))]
        exe = next((p for p in places if p.exists()), None)
        if exe is None:
            raise SystemExit("no Chrome or Edge here")
        self.site = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=self.site.serve_forever, daemon=True).start()
        self.p = subprocess.Popen([str(exe), f"--app=http://127.0.0.1:{self.site.server_port}/", f"--user-data-dir={script_folder('alice-check-')}",
                                   "--no-first-run", "--no-default-browser-check", "--window-position=40,30", "--window-size=900,640"])
        if not self.got("up", wait=40):
            raise SystemExit("the page did not open")
        time.sleep(2)
        from alice.tools.computer import _pyautogui

        for n in range(8):
            _pyautogui().moveTo(400 + n * 5, 300)
            if self.got("at", wait=1):
                break
        at = self.got("at")[0]
        self.left, self.top, self.k = at["x"], at["y"], at["k"]
        _pyautogui().click(round((self.left + 700) * self.k), round((self.top + 14) * self.k))  # the user was just in this window
        time.sleep(0.3)

    def got(self, ev: str, n: int = 1, wait: float = 0.0) -> list[dict[str, Any]]:
        end = time.monotonic() + wait
        while len(found := [r for r in list(self.rows) if r["ev"] == ev]) < n and time.monotonic() < end:
            time.sleep(0.05)
        return found

    def at(self, screen: Any, x: float, y: float) -> list[float]:
        return [round(((self.top + y) * self.k - screen.top) / screen.height * 1000, 1), round(((self.left + x) * self.k - screen.left) / screen.width * 1000, 1)]

    def close(self) -> None:
        self.p.kill()
        self.site.shutdown()


def insist(goal: str, at: list[float]) -> Iterator[Any]:
    """A click on something that is called otherwise there: ALICE shows it from near first, and the model says that it is meant."""
    call = ("reflex", {"goal": goal, "at": at})
    if "nothing was clicked yet" in json.dumps((yield [call]), ensure_ascii=False):
        yield [call]


def plane(at: Any, x: float, y: float, k: float = 1.0) -> list[dict[str, Any]]:
    """A simple plane from its lines, written as the live model writes them: one flat list of numbers, and a duration each."""
    body = [(-150, 0), (110, 0), (160, 18), (110, 36), (-150, 36), (-150, 0)]
    parts = [body, [(20, 0), (-60, -90), (-20, -90), (70, 0)], [(20, 36), (-60, 120), (-20, 120), (70, 36)],
             [(-150, 0), (-190, -55), (-160, -55), (-110, 0)], [(118, 6), (100, 6), (100, 16), (140, 16)]]
    return [{"do": "drag", "points": [n for p in part for n in at(x + p[0] * k, y + p[1] * k)], "seconds": 0.5} for part in parts]


def main(out: Path) -> int:
    from alice.config import alice_home
    from alice.tools import hands
    from alice.tools.imaging import screen_capture

    out.mkdir(parents=True, exist_ok=True)
    screen, _n = hands.the_screen()
    live = Messy()
    bad: list[str] = []

    def check(name: str, ok: bool, what: str) -> None:
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {what}", flush=True)
        if not ok:
            bad.append(name)
            for r in live.results[-4:]:
                print("     ", str(r.get("response"))[:400], flush=True)
            log = alice_home() / "voice.log"
            print("\n".join("      " + line[:200] for line in (log.read_text(encoding="utf-8").splitlines()[-14:] if log.exists() else [])), flush=True)

    def shot(name: str) -> Any:
        from PIL import Image

        with screen_capture() as sct:
            raw = sct.grab({"left": screen.left, "top": screen.top, "width": screen.width, "height": screen.height})
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        img.save(out / f"{name}.png")
        return img

    def times() -> str:
        by: dict[str, list[float]] = {}
        for name, s in live.took:
            by.setdefault(name, []).append(s)
        return ", ".join(f"{name}: {len(s)} calls, {statistics.median(s):.2f} s (longest {max(s):.2f})" for name, s in by.items())

    # ------------------------------------------------------------------ 2048
    page = Page(GAME)

    def player() -> Iterator[Any]:
        yield "Tamam, hemen oynamaya başlıyorum!"  # and no call
        talk = ["İki hamle yaptım, devam edeyim mi?", "Oynamaya devam ediyorum.", "", "Güzel gidiyor!"]
        n = 0
        while True:
            n += 1
            last = (page.got("move") or [{}])[-1]
            if last.get("over") and page.got("new")[-1]["t"] < last["t"]:
                yield [("reflex", {"goal": '"Yeniden oyna" düğmesine tıkla', "at": page.at(screen, 75, 470)})]  # it says "Tekrar dene"
            elif n == 14:
                yield DROP
            elif n % 3 == 0:
                yield talk[n // 3 % len(talk)]
            elif n % 4 == 0:
                yield [("reflex", {"goal": "aşağı ok tuşuna bas", "keys": ["down", "left"]})]
            elif n % 5 == 0:
                yield [("hands", {"steps": [{"do": "key", "keys": "right", "seconds": 1}, {"do": "key", "keys": "down", "seconds": 1}]})]
            else:
                yield [("hands", {"steps": [{"do": "key", "keys": "down left down right"}]})]

    long = 40.0
    live.start("2048 oyna, ben dur diyene kadar devam et", player)
    time.sleep(long)
    going = live.chat.busy
    shot("2048")
    stopped = time.time()
    live.say("dur")
    try:
        live.settle(6)
        ended = time.time() - stopped
    except TimeoutError:
        ended = 99.0
    time.sleep(1.5)
    live.brain = None
    moves = [r["t"] for r in page.got("move")]
    gaps = [b - a for a, b in zip([live.told, *moves], moves)]
    late = [t for t in moves if t > stopped + 0.6]
    print("     ", times(), f"; {live.opened} connections, {len(live.notes)} times told to go on or do it", flush=True)
    check("2048: starts though the model only said so", bool(moves) and moves[0] - live.told < 4, f"first move {gaps[0] if gaps else 99:.1f} s after the words")
    check("2048: goes on until dur", going and len(moves) > 80 and max(gaps, default=99) < 4 and moves[-1] > stopped - 4,
          f"{len(moves)} moves in {long:.0f} s, the longest pause {max(gaps, default=99):.1f} s, up to {max((r['top'] for r in page.got('move')), default=0)}")
    check("2048: dur ends it", ended < 1.5 and not late, f"over {ended:.2f} s after it, {len(late)} moves later")
    check("2048: through a broken connection", live.opened >= 2 and "main model was asked" not in json.dumps(live.chat.agent.messages, default=str),
          f"{live.opened} connections")
    page.close()

    # ------------------------------------------------------------------ the paint page
    page = Page(PAINT)

    def at(x: float, y: float) -> list[float]:
        return page.at(screen, x, y)

    def swatch(i: int, off: float = 0) -> list[float]:
        return at(10 + 16 + 46 * i + off, 57 + off)

    def painter() -> Iterator[Any]:
        yield "Yeni tuval açıyorum."  # and no call
        yield from insist('"Yeni tuval" düğmesine tıkla', at(50, 20))  # the page says "New canvas"
        yield [("reflex", {"goal": '"Siyah" rengini seç', "at": swatch(3, 26)})]  # beside it: nothing happens
        yield "Siyahı seçtim, şimdi uçağı çiziyorum."
        yield from insist('"Siyah" rengini seç', swatch(3))
        yield [("hands", {"steps": plane(at, 400, 290)})]
        yield "Uçağı çizdim."

    live.took.clear()
    live.notes.clear()
    took = live.ask("yeni bir tuval aç, siyah rengi seç, basit bir uçak çiz", painter, 60)
    page.got("line", 5, 2)
    shot("paint-page")
    lines = page.got("line")
    print("     ", times(), flush=True)
    check("paint page: canvas, black, plane", bool(page.got("new")) and [r["name"] for r in page.got("colour")] == ["Black"] and len(lines) == 5
          and all(r["colour"] == "#000" for r in lines), f"{len(lines)} of 5 lines, colours {[r['name'] for r in page.got('colour')]}, {took:.1f} s in all")
    check("paint page: said only when it was so", live.said() == "Uçağı çizdim." and any("NOT CONFIRMED" in n for n in live.notes),
          f"{live.said()!r}; sent back {len(live.notes)} times")
    check("paint page: no click takes seconds", max((s for n, s in live.took if n == "reflex"), default=99) < 3, times())

    def near() -> Iterator[Any]:
        yield [("reflex", {"goal": '"Kaydet" düğmesine tıkla', "at": at(174, 20)})]  # over the edge, on "Vazgeç"
        yield "Kaydettim."
    page.rows[:] = [r for r in page.rows if r["ev"] == "at"]
    from alice.tools import pointed

    x, y = round((page.left + 174) * page.k), round((page.top + 20) * page.k)
    print("     ", pointed.under(x, y), flush=True)
    live.took.clear()
    took = live.ask("kaydet düğmesine tıkla", near)
    pressed = [r["name"] for r in page.got("button", wait=1)]
    check("paint page: the one named, not the one beside it", pressed == ["Kaydet"], f"{pressed}, {took:.1f} s; {times()}")
    page.close()

    # ------------------------------------------------------------------ is what it is told true?
    page = Page(SHORTS)

    def told(name: str, **args: Any) -> str:
        """One step, and what the live model hears of it."""
        def one() -> Iterator[Any]:
            yield [(name, args)]
            yield "Bak."
        live.results.clear()
        live.ask("şunu bir yap", one, 20)
        return str(((live.results or [{}])[-1].get("response") or {}).get("result"))

    line = {"do": "drag", "points": [at(120, 200), at(138, 190)]}
    text = told("hands", steps=[line])
    check("truth: a hairline that was drawn", bool(page.got("line", wait=1)) and hands.NOT_SEEN not in text, text)
    text = told("hands", steps=[{"do": "drag", "points": [at(120, 500), at(160, 520)]}])
    check("truth: a drag over an empty place", hands.NOT_SEEN in text, text)
    text = told("reflex", goal='"Bozuk" düğmesine tıkla', at=at(454, 26))
    check("truth: a button that does nothing", hands.NOT_SEEN in text or "whether" in text or "decides" in text, text)
    told("reflex", goal="videoyu oynat", at=at(660, 260))
    page.got("video", wait=1)
    text = told("reflex", goal='"Beğen" düğmesine tıkla', at=at(328, 26))
    check("truth: a like beside a video that plays", [r["name"] for r in page.got("button", wait=1)] == ["Beğen"] and hands.NOT_SEEN not in text
          and "moves by itself" not in text, text)
    page.rows[:] = [r for r in page.rows if r["ev"] != "button"]
    text = told("reflex", goal="Sonraki videoya geç", at=at(70, 26))
    check("truth: the arrow that was meant, not its opposite", [r["name"] for r in page.got("button", wait=1)] == ["Sonraki video"], text)
    videos = len(page.got("video"))
    text = told("reflex", goal="aşağı kaydır", at=at(660, 260), keys=["down"])
    check("truth: scrolling over a video doesn't stop it", bool(page.got("scrolled", wait=1)) and len(page.got("video")) == videos, text)
    told("reflex", goal="yukarı kaydır", at=at(660, 260), keys=["up"])  # back to where the buttons are
    time.sleep(1)
    page.rows[:] = [r for r in page.rows if r["ev"] != "button"]
    text = told("reflex", goal='"Arşivle" düğmesine tıkla', at=at(328, 26), expect="arşivlendi yazısı")
    picture = next((p["inlineData"]["data"] for r in live.results for p in r.get("parts") or []), "")
    (out / "what-the-model-sees.jpg").write_bytes(base64.b64decode(picture))
    check("truth: another name there is looked at first", not page.got("button", wait=0.5) and "'Beğen'" in text and bool(picture), text)
    text = told("reflex", goal='"Beğen" düğmesine tıkla', at=at(328, 26), expect="düğme mavi olur")
    check("truth: the result is held against what was expected", 'You expected: "düğme mavi olur"' in text, text)
    shot("shorts")
    pace(page, live, at)
    page.close()

    # ------------------------------------------------------------------ Windows' own Paint
    paint(live, check, screen, shot, times)

    log = alice_home() / "logs" / "tools.log"
    said = [json.loads(line).get("said") for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    check("the log tells what came of each step", bool(said) and sum(bool(s) for s in said) > 5, f"{sum(bool(s) for s in said)} of {len(said)} lines")
    print("\nfailed: " + ", ".join(bad) if bad else "\nall of it works on this desktop")
    return 1 if bad else 0


def pace(page: Page, live: Messy, at: Any) -> None:
    """How long a step that is clear takes, from the model's call to its result."""
    kinds = {
        "a click by its name": [("reflex", {"goal": '"Bozuk" düğmesine tıkla', "at": at(454, 26)})],
        "a key": [("reflex", {"goal": "aşağı ok tuşuna bas", "keys": ["down"]})],
        "a key with hands": [("hands", {"steps": [{"do": "key", "keys": "up"}]})],
        "a line": [("hands", {"steps": [{"do": "drag", "points": [at(120, 200), at(260, 240)]}]})]}
    for what, call in kinds.items():
        def often(call: Any = call) -> Iterator[Any]:
            for _ in range(7):
                yield call
            yield "Bak."
        live.took.clear()
        live.ask("şunları bir yap", often, 40)
        s = sorted(t for _n, t in live.took)
        print(f"pace {what}: {statistics.median(s):.2f} s, {s[0]:.2f} to {s[-1]:.2f}, {len(s)} times", flush=True)


def paint(live: Messy, check: Any, screen: Any, shot: Any, times: Any) -> None:
    """The user's own request in the real app, opened by ALICE."""
    exe = Path(os.environ.get("SystemRoot", "C:/Windows"), "System32", "mspaint.exe")
    store = Path(os.environ.get("LOCALAPPDATA", "C:/"), "Microsoft", "WindowsApps", "mspaint.exe")
    if not exe.exists() and not store.exists():
        print("skip Paint: it is not on this computer", flush=True)
        return
    import pygetwindow as gw
    from pywinauto import Desktop

    def window() -> Any:
        found = [w for w in gw.getAllWindows() if "Paint" in w.title and w.width > 200]
        return found[0] if found else None

    seen: dict[str, Any] = {}

    def black() -> tuple[int, int] | None:
        """Where the black colour is: the stand-in's eyes."""
        win = Desktop(backend="uia").window(handle=window()._hWnd)
        for el in win.descendants():
            name = str(el.element_info.name or "")
            if name in ("Black", "Siyah") and el.element_info.control_type in ("Button", "ListItem", "RadioButton", "DataItem"):
                r = el.rectangle()
                return (r.left + r.right) // 2, (r.top + r.bottom) // 2
        return None

    def pt(x: float, y: float) -> list[float]:
        return [round((y - screen.top) / screen.height * 1000, 1), round((x - screen.left) / screen.width * 1000, 1)]

    def painter() -> Iterator[Any]:
        yield "Paint'i açıyorum."
        yield [("windows", {"action": "open", "target": "paint"})]
        end = time.monotonic() + 15
        while window() is None and time.monotonic() < end:
            time.sleep(0.2)
        time.sleep(2)
        seen["black"] = black() if window() is not None else None
        if window() is None:
            yield "Paint açılmadı."
            return
        shot("paint-open")
        if seen["black"]:
            yield from insist('"Siyah" rengini seç', pt(*seen["black"]))
        w = window()
        seen["mid"] = (w.left + min(w.width, 1000) * 0.42, w.top + 160 + (min(w.height, 760) - 160) * 0.45)
        for _ in range(3):  # Paint came up after the last picture was taken: refused, and to be done again from the newest one
            if "NOT RUN" not in json.dumps((yield [("hands", {"steps": plane(pt, *seen["mid"], k=0.8)})]), ensure_ascii=False):
                break
        yield "Uçağı çizdim."

    live.took.clear()
    live.notes.clear()
    try:
        took = live.ask("Paint'i aç, siyah rengi seç, basit bir uçak çiz", painter, 60)
    except TimeoutError:
        took = 60.0
    time.sleep(0.5)
    img = shot("paint")
    if window() is None or "mid" not in seen:
        check("Paint: opened", False, "no window came up")
        return
    x, y = round(seen["mid"][0] - screen.left), round(seen["mid"][1] - screen.top)
    box = img.crop((x - 160, y - 80, x + 140, y + 110))
    dark = sum(max(p) < 70 for p in box.getdata())
    print("     ", times(), f"; black at {seen['black']}", flush=True)
    check("Paint: a black plane", dark > 300 and live.said() == "Uçağı çizdim.", f"{dark} black pixels where it was drawn, {took:.1f} s in all; {live.said()!r}")
    subprocess.run(["taskkill", "/f", "/im", "mspaint.exe"], capture_output=True, check=False)


if __name__ == "__main__":
    code = main(Path(sys.argv[1] if len(sys.argv) > 1 else "jobs"))
    sys.stdout.flush()
    clear()
    os._exit(code)
