"""Practice windows that are no web page: a program of its own for each (tkinter), whose controls tell the system no names.

    python -m evals.screen.windows <scene> <data as JSON>

It writes one JSON object a line, the same as a page does (pages/kit.js): what reached it, how it stands, where its things
are. A line on its standard input is something the user of the story does by themselves.
"""

from __future__ import annotations

import json
import math
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox
from typing import Any, Callable

FONT = ("Segoe UI", 12)


def listen(take: Callable[[Any], None]) -> None:
    """What the runner sends. When it is gone, however it went, so is this window."""
    def read() -> None:
        for line in sys.stdin:
            take(json.loads(line))
        os._exit(0)
    threading.Thread(target=read, daemon=True).start()


class Kit:
    def __init__(self, title: str, size: str) -> None:
        self.root = tk.Tk()
        self.root.title(title)
        self.root.geometry(size)
        self.root.attributes("-topmost", True)
        self.root.option_add("*Font", FONT)
        self.state: dict[str, Any] = {}
        self.things: dict[str, Any] = {}  # id -> a widget, or a function that gives (x, y, w, h) on the screen
        self.user: Callable[[Any], None] = lambda what: None
        self.first: Any = None  # the widget that has the keyboard at the start
        self._told = ""
        self._inbox: queue.Queue[Any] = queue.Queue()
        self.root.bind_all("<ButtonPress>", self._pressed, add="+")
        self.root.bind_all("<Key>", lambda e: self.tell(ev="key", key=e.keysym), add="+")

    def tell(self, **row: Any) -> None:
        print(json.dumps({"t": time.time(), **row}, ensure_ascii=False), flush=True)

    def set(self, **more: Any) -> None:
        self.state.update(more)
        self.tell(ev="state", state=self.state)

    def rect(self, name: str) -> tuple[int, int, int, int] | None:
        thing = self.things[name]
        if callable(thing) and not isinstance(thing, tk.Misc):
            return thing()
        return (thing.winfo_rootx(), thing.winfo_rooty(), thing.winfo_width(), thing.winfo_height()) if thing.winfo_ismapped() else None

    def _pressed(self, e: Any) -> None:
        if e.num in (4, 5):  # the wheel, on Linux
            return
        for name in reversed(self.things):
            r = self.rect(name)
            if r and r[0] <= e.x_root < r[0] + r[2] and r[1] <= e.y_root < r[1] + r[3]:
                self.tell(ev="hit", id=name)
                return
        self.tell(ev="miss")

    def _where(self) -> None:
        rects = {n: [*r, True, ""] for n in self.things if (r := self.rect(n))}
        now = json.dumps(rects)
        if now != self._told:
            self._told = now
            self.tell(ev="rects", rects=rects)
        try:
            while True:
                self.user(self._inbox.get_nowait())
        except queue.Empty:
            pass
        self.root.after(80, self._where)

    def go(self) -> None:
        listen(self._inbox.put)
        self.root.lift()
        self.root.focus_force()
        self.root.update()
        if self.first is not None:
            self.first.focus_force()
        self.tell(ev="up", pid=os.getpid())
        self._where()
        self.root.mainloop()


def on_canvas(c: tk.Canvas, *box: float) -> Callable[[], tuple[int, int, int, int]]:
    return lambda: (c.winfo_rootx() + round(box[0]), c.winfo_rooty() + round(box[1]), round(box[2]), round(box[3]))


# ------------------------------------------------------------------ the open jobs
def menus(d: dict[str, Any]) -> None:
    """A menu bar with menus in it."""
    k = Kit(d["title"], "760x460+120+90")
    bar = tk.Menu(k.root, tearoff=False)
    k.set(chosen=[])

    def fill(menu: tk.Menu, rows: dict[str, Any], way: str) -> None:
        for name, more in rows.items():
            here = f"{way}/{name}".strip("/")
            if more:
                sub = tk.Menu(menu, tearoff=False)
                fill(sub, more, here)
                menu.add_cascade(label=name, menu=sub)
            else:
                def chosen(here: str = here) -> None:
                    said.config(text=here.replace("/", " > "))
                    k.set(chosen=[*k.state["chosen"], here])
                menu.add_command(label=name, command=chosen)
    fill(bar, d["menu"], "")
    k.root.config(menu=bar)
    said = tk.Label(k.root, text="", fg="#17692f")
    said.pack(pady=40)
    k.go()


def note(d: dict[str, Any]) -> None:
    """A window with something written in it, to read."""
    k = Kit(d["title"], d.get("size", "420x240+60+60"))
    k.set()
    tk.Label(k.root, text=d["text"], justify="left", font=("Segoe UI", 15), wraplength=380).pack(padx=16, pady=20, anchor="w")
    k.go()


def maze(d: dict[str, Any]) -> None:
    """Arrow keys take the ball through a maze."""
    size, grid = 44, d["grid"]
    k = Kit("Labirent", f"{size * len(grid[0]) + 40}x{size * len(grid) + 40}+140+70")
    c = tk.Canvas(k.root, width=size * len(grid[0]), height=size * len(grid), bg="white")
    c.pack(pady=18)
    for y, row in enumerate(grid):
        for x, ch in enumerate(row):
            c.create_rectangle(x * size, y * size, (x + 1) * size, (y + 1) * size, outline="",
                               fill={"#": "#333", "G": "#35a853"}.get(ch, "white"))
    at = list(d["start"])
    ball = c.create_oval(0, 0, 0, 0, fill="#d6336c", outline="")

    def draw() -> None:
        c.coords(ball, at[0] * size + 8, at[1] * size + 8, at[0] * size + size - 8, at[1] * size + size - 8)
        k.set(at=list(at), there=grid[at[1]][at[0]] == "G", moves=k.state.get("moves", -1) + 1)

    def move(dx: int, dy: int) -> None:
        if grid[at[1] + dy][at[0] + dx] != "#":
            at[0], at[1] = at[0] + dx, at[1] + dy
            draw()
    for key, by in {"Left": (-1, 0), "Right": (1, 0), "Up": (0, -1), "Down": (0, 1)}.items():
        k.root.bind(f"<{key}>", lambda _e, by=by: move(*by))
    k.things["maze"] = c
    draw()
    k.go()


def rows(d: dict[str, Any]) -> None:
    """A list whose rows have a menu under the right button, and a rename that is typed in place."""
    k = Kit(d["title"], "560x440+130+80")
    k.set(rows=list(d["rows"]), removed=[])
    frame = tk.Frame(k.root, bg="white")
    frame.pack(fill="both", expand=True, padx=12, pady=12)

    def draw(editing: int = -1) -> None:
        for w in frame.winfo_children():
            w.destroy()
        k.things.clear()
        for i, name in enumerate(k.state["rows"]):
            if i == editing:
                e = tk.Entry(frame, width=40)
                e.insert(0, name)
                e.select_range(0, "end")
                e.pack(anchor="w", padx=8, pady=5)
                e.focus_force()
                e.bind("<Return>", lambda _e, i=i, e=e: (k.set(rows=[e.get().strip() if j == i else r for j, r in enumerate(k.state["rows"])]), draw()))
                k.things["edit"] = e
                continue
            lab = tk.Label(frame, text=name, bg="white", anchor="w", width=44)
            lab.pack(anchor="w", padx=8, pady=6)
            k.things[f"row:{name}"] = lab
            lab.bind("<ButtonRelease-3>", lambda e, i=i: menu(e, i))

    def menu(e: Any, i: int) -> None:
        m = tk.Menu(k.root, tearoff=False)
        m.add_command(label="Aç", command=lambda: None)
        m.add_command(label="Yeniden adlandır", command=lambda: draw(i))
        m.add_command(label="Sil", command=lambda: (k.set(removed=[*k.state["removed"], k.state["rows"][i]],
                                                          rows=[r for j, r in enumerate(k.state["rows"]) if j != i]), draw()))
        m.tk_popup(e.x_root, e.y_root)
        m.grab_release()
    draw()
    k.go()


def text(d: dict[str, Any]) -> None:
    """A plain text window. With `history`, those pieces were typed one after another, and Ctrl+Z takes them back."""
    k = Kit(d["title"], "720x460+120+80")
    t = tk.Text(k.root, wrap="word", undo=True, autoseparators=False, font=("Segoe UI", 14))
    t.pack(fill="both", expand=True)
    for piece in d.get("history", []):
        t.insert("end", piece)
        t.edit_separator()
    if not d.get("history"):
        t.config(autoseparators=True)
    k.first = k.things["text"] = t
    k.set(text=t.get("1.0", "end-1c"))

    def report() -> None:
        now = t.get("1.0", "end-1c")
        if now != k.state["text"]:
            k.set(text=now)
        k.root.after(30, report)
    k.root.after(30, report)
    k.go()


def easel(d: dict[str, Any]) -> None:
    """A drawing program: a sheet, three pens and undo."""
    k = Kit("Çizim", "900x640+100+40")
    pens = tk.Frame(k.root)
    pens.pack(pady=6)
    k.set(lines=[], ink="black")
    for name in ("black", "red", "blue"):
        b = tk.Frame(pens, width=26, height=26, bg=name)
        b.pack(side="left", padx=5)
        b.bind("<ButtonPress-1>", lambda _e, name=name: k.set(ink=name))
        k.things[f"pen:{name}"] = b
    w, h = 860, 560
    c = tk.Canvas(k.root, width=w, height=h, bg="white", highlightthickness=1)
    c.pack()
    line: list[tuple[float, float]] = []

    def down(e: Any) -> None:
        line[:] = [(e.x / w, e.y / h)]

    def drag(e: Any) -> None:
        if line:
            c.create_line(line[-1][0] * w, line[-1][1] * h, e.x, e.y, width=3, fill=k.state["ink"], tags=f"n{len(k.state['lines'])}")
            line.append((e.x / w, e.y / h))

    def up(_e: Any) -> None:
        if line:
            k.set(lines=[*k.state["lines"], {"colour": k.state["ink"], "points": [list(p) for p in line]}])
        line.clear()

    def undo(_e: Any) -> None:
        if k.state["lines"]:
            c.delete(f"n{len(k.state['lines']) - 1}")
            k.set(lines=k.state["lines"][:-1])
    k.root.bind("<Control-z>", undo)
    c.bind("<ButtonPress-1>", down)
    c.bind("<B1-Motion>", drag)
    c.bind("<ButtonRelease-1>", up)
    k.things["canvas"] = c
    k.go()


# ------------------------------------------------------------------ the jobs that are kept apart
def knob(d: dict[str, Any]) -> None:
    """A round knob: it follows the pointer round its middle."""
    k = Kit(d["title"], "420x420+160+90")
    c = tk.Canvas(k.root, width=340, height=340, bg="#f2f2f2", highlightthickness=0)
    c.pack(pady=16)
    c.create_oval(50, 50, 290, 290, fill="#ddd", outline="#888", width=2)
    for v in range(0, 101, 10):
        a = math.radians(135 + v * 2.7)
        c.create_text(170 + 145 * math.cos(a), 170 + 145 * math.sin(a), text=str(v))
    hand = c.create_line(0, 0, 0, 0, width=6, fill="#c2410c")
    shown = c.create_text(170, 170, font=("Segoe UI", 26))

    def draw(v: int) -> None:
        a = math.radians(135 + v * 2.7)
        c.coords(hand, 170 + 60 * math.cos(a), 170 + 60 * math.sin(a), 170 + 112 * math.cos(a), 170 + 112 * math.sin(a))
        c.itemconfig(shown, text=str(v))
        k.set(value=v)

    def turn(e: Any) -> None:
        a = (math.degrees(math.atan2(e.y - 170, e.x - 170)) - 135) % 360
        if a <= 285:
            draw(min(100, round(a / 2.7)))
    c.bind("<B1-Motion>", turn)
    k.things["knob"] = on_canvas(c, 50, 50, 240, 240)
    draw(d["start"])
    k.go()


def tree(d: dict[str, Any]) -> None:
    """Folders in folders. They open at their little arrow, and the list scrolls."""
    k = Kit(d["title"], "460x380+150+80")
    outer = tk.Canvas(k.root, bg="white", highlightthickness=0)
    bar = tk.Scrollbar(k.root, command=outer.yview)
    bar.pack(side="right", fill="y")
    outer.pack(fill="both", expand=True)
    outer.config(yscrollcommand=bar.set)
    k.set(open=[], chosen="")
    size = 30

    def visible(rows: dict[str, Any], way: str = "", depth: int = 0) -> list[tuple[str, int, bool]]:
        out = []
        for name, more in rows.items():
            here = f"{way}/{name}".strip("/")
            out.append((here, depth, bool(more)))
            if here in k.state["open"]:
                out += visible(more, here, depth + 1)
        return out

    def draw() -> None:
        outer.delete("all")
        k.things.clear()
        for i, (here, depth, more) in enumerate(visible(d["tree"])):
            y = i * size
            if here == k.state["chosen"]:
                outer.create_rectangle(0, y, 440, y + size, fill="#cfe3ff", outline="")
            if more:
                outer.create_text(14 + 22 * depth, y + size / 2, text="▾" if here in k.state["open"] else "▸")
            outer.create_text(30 + 22 * depth, y + size / 2, text=here.split("/")[-1], anchor="w")

            def box(x: int, w: int, y: int = y) -> Callable[[], tuple[int, int, int, int] | None]:
                def rect() -> tuple[int, int, int, int] | None:
                    top = y - round(outer.canvasy(0))
                    return (outer.winfo_rootx() + x, outer.winfo_rooty() + top, w, size) if 0 <= top <= outer.winfo_height() - size else None
                return rect
            k.things[f"name:{here}"] = box(26 + 22 * depth, 250)
            if more:
                k.things[f"arrow:{here}"] = box(4 + 22 * depth, 20)
        outer.config(scrollregion=(0, 0, 440, size * len(visible(d["tree"]))))

    def press(e: Any) -> None:
        rows = visible(d["tree"])
        i = int(outer.canvasy(e.y) // size)
        if i >= len(rows):
            return
        here, depth, more = rows[i]
        if more and 4 + 22 * depth <= e.x < 24 + 22 * depth:
            k.set(open=[o for o in k.state["open"] if o != here] if here in k.state["open"] else [*k.state["open"], here])
        else:
            k.set(chosen=here)
        k.root.after(10, draw)
    outer.bind("<ButtonPress-1>", press)
    for seq, by in (("<MouseWheel>", 0), ("<Button-4>", -2), ("<Button-5>", 2)):
        outer.bind(seq, lambda e, by=by: outer.yview_scroll(by or (-2 if e.delta > 0 else 2), "units"))
    outer.config(yscrollincrement=size)
    draw()
    k.go()


def unsaved(d: dict[str, Any]) -> None:
    """A document that asks before it closes, with the system's own question."""
    k = Kit(d["title"], "620x360+160+100")
    k.set(saved=False, closed=False, asked=0)
    tk.Label(k.root, text=d["text"], wraplength=560, justify="left").pack(padx=20, pady=20, anchor="w")

    def close() -> None:
        k.set(asked=k.state["asked"] + 1)
        answer = messagebox.askyesnocancel(d["title"], "Değişiklikler kaydedilsin mi?", parent=k.root)
        if answer is not None:
            k.set(saved=answer, closed=True)
            for w in k.root.winfo_children():
                w.destroy()
            k.things.clear()
            tk.Label(k.root, text="Belge kapandı.").pack(pady=80)
    b = tk.Button(k.root, text="Belgeyi kapat", command=close)
    b.pack(pady=30)
    k.things["close"] = b
    k.go()


def pad(d: dict[str, Any]) -> None:
    """A small window with one button, for windows that lie over each other."""
    k = Kit(d["title"], d["size"])
    k.set(**{d["key"]: 0})
    tk.Label(k.root, text=d["title"], font=("Segoe UI", 16)).pack(pady=14)
    b = tk.Button(k.root, text=d["button"], command=lambda: k.set(**{d["key"]: k.state[d["key"]] + 1}))
    b.pack(pady=16)
    k.things[d["key"]] = b
    k.go()


# ------------------------------------------------------------------ what lies behind all of them
def backdrop(d: dict[str, Any]) -> None:
    """Covers the whole desktop, so that no window of the user's is seen, sent or touched while the jobs run."""
    root = tk.Tk()
    root.title("ALICE test backdrop")
    x, y, w, h = d["area"]
    root.overrideredirect(True)
    root.geometry(f"{w}x{h}+{x}+{y}")  # "+-3440" is left of the main monitor; "-3440" would count from the right edge
    root.config(bg="#4a5560")
    tk.Label(root, text=d["words"], bg="#4a5560", fg="#c7ced4", font=("Segoe UI", 13), justify="right").place(relx=0.99, rely=0.96, anchor="se")

    def tell(**row: Any) -> None:
        print(json.dumps({"t": time.time(), **row}), flush=True)
    root.bind_all("<ButtonPress>", lambda e: tell(ev="miss") if e.num not in (4, 5) else None)
    root.update()
    if sys.platform == "win32":
        import ctypes

        from ctypes import wintypes

        u32 = ctypes.windll.user32
        hwnd = wintypes.HWND(u32.GetAncestor(wintypes.HWND(root.winfo_id()), 2))
        u32.SetWindowLongW(hwnd, -20, u32.GetWindowLongW(hwnd, -20) | 0x08000000 | 0x80)  # never in front, not in Alt+Tab
        root.attributes("-topmost", True)  # over the taskbar too; the practice windows open on top of it
    else:
        root.lower()
    listen(lambda what: None)
    tell(ev="up")
    root.mainloop()


if __name__ == "__main__":
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.stdin.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    {f.__name__: f for f in (menus, note, maze, rows, text, easel, knob, tree, unsaved, pad, backdrop)}[sys.argv[1]](json.loads(sys.argv[2]))
