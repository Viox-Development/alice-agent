"""How the terminal chat looks: the first screen, the input with its command menu, and the status line under it.

PromptSession draws its toolbar at the bottom of the window and stretches the input up to it, so in a tall terminal the
two were a screen apart. `lay_out` keeps the session (history, keys, editing) and gives it a layout of its own: input,
menu and status line stay together, right under the last answer.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.utils import get_cwidth
from rich.spinner import SPINNERS

from alice.commands import catalog
from alice.i18n import _

if TYPE_CHECKING:
    from prompt_toolkit import PromptSession
    from rich.console import Console, RenderableType
    from rich.table import Table
    from rich.text import Text

Fragments = list[tuple[str, str]]

# In the catalog for the app's screens; the terminal has nothing to do for them.
APP_ONLY = frozenset({"btw", "stop", "permissions", "tasks", "theme"})
DIM = "class:hint"
SEP = " · "

# The app's tints (--at-tint-* in app/static/atelier.css). As there, a screen is ink and thin gray lines; orange, ALICE's
# own color in the app's sidebar, marks where you are, and the others say a state.
ORANGE, BLUE, GREEN = "#ee8748", "#4c8dff", "#3cb46c"
VIOLET, GOLD, RED = "#9a7cff", "#d9a62c", "#e2594a"
LINE = "bright_black"
MODE_COLORS = {"plan": BLUE, "ask": GOLD, "auto": GREEN, "yolo": RED}
# Lumière's light says how she is: it twinkles while she works, is gold when she waits for you and red after an error.
LIGHT = "✦"
SPINNERS["alice"] = {"interval": 160, "frames": ["·", "✧", LIGHT, "✧"]}
SWEEP_SECONDS, SWEEP_STEPS = 0.45, 15
LOGO = (
    " █████╗ ██╗     ██╗ ██████╗███████╗",
    "██╔══██╗██║     ██║██╔════╝██╔════╝",
    "███████║██║     ██║██║     █████╗  ",
    "██╔══██║██║     ██║██║     ██╔══╝  ",
    "██║  ██║███████╗██║╚██████╗███████╗",
    "╚═╝  ╚═╝╚══════╝╚═╝ ╚═════╝╚══════╝",
)

STYLE = {
    "rule": "ansibrightblack",
    "arrow": f"{ORANGE} bold",
    "hint": "ansibrightblack",
    "completion-menu": "bg:default fg:default",
    "completion-menu.completion": "bg:default fg:default",
    "completion-menu.completion.current": f"noreverse bg:default {ORANGE} bold",
    "completion-menu.meta.completion": "bg:default ansibrightblack",
    "completion-menu.meta.completion.current": "bg:default fg:default",
}


class SlashCompleter(Completer):
    """The commands that match while the first word of a message is being typed and starts with "/"."""

    def __init__(self, cwd: Callable[[], Path]):
        self.cwd = cwd

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        if not text.startswith("/") or any(c.isspace() for c in text):
            return
        typed = text[1:].lower()
        items = [(c["name"], c["description"]) for c in catalog(self.cwd())
                 if c["kind"] == "custom" or c["name"] not in APP_ONLY]
        items.append(("exit", _("Quit")))
        for name, description in sorted(items):
            if name.startswith(typed):
                yield Completion("/" + name, start_position=-len(text), display_meta=description)


def fit(parts: list[Fragments], width: int) -> Fragments:
    """The parts that fit in `width`, joined with dots. They come in order of importance: the last ones go first."""
    out: Fragments = [("", " ")]
    used = 1
    for i, part in enumerate(parts):
        need = sum(get_cwidth(text) for _style, text in part) + (len(SEP) if i else 0)
        if i and used + need > width:
            break
        if i:
            out.append((DIM, SEP))
        out += part
        used += need
    return out


def logo(lit: float = 1.0) -> Text:
    """The name in the terminal's own text color, as the app writes it. `lit` is how far the light has come from the
    left: what it hasn't reached yet is dark, and its edge is gold."""
    from rich.text import Text

    front = lit * len(LOGO[0])
    out = Text(no_wrap=True)
    for i, row in enumerate(LOGO):
        for x, char in enumerate(row):
            out.append(char, style="bold" if lit >= 1 or x < front - 3 else GOLD if x < front else LINE)
        if i < len(LOGO) - 1:
            out.append("\n")
    return out


def since(then: float, now: float | None = None) -> str:
    minutes = max(1, int(((now or time.time()) - then) / 60))
    if minutes < 60:
        return _("{n} min ago", n=minutes)
    if minutes < 24 * 60:
        return _("{n} h ago", n=minutes // 60)
    return _("{n} days ago", n=minutes // (24 * 60))


@dataclass
class Welcome:
    """What the first screen of a chat says. It follows the situation: a first start gets the first steps, later ones
    the last chats, and a model that can't answer is said before the first message is written."""

    version: str
    model: str
    mode: str
    cwd: Path
    answers: bool = True  # is there a model, and is it reachable
    first: bool = False
    chats: list[tuple[str, str]] = field(default_factory=list)  # (when, what it was about)
    branch: str = ""
    changes: int | None = None  # uncommitted files; None: not known

    def _news(self) -> Table:
        from rich.markup import escape
        from rich.table import Table

        t = Table.grid(padding=(0, 1))
        t.add_column(no_wrap=True, overflow="ellipsis")

        def block(title: str, rows: list[tuple[str, str]]) -> None:
            if t.row_count:
                t.add_row("")
            t.add_row(f"[bold]{title}[/]")
            wide = max((get_cwidth(left) for left, _right in rows), default=0)
            for left, right in rows:
                gap = " " * (wide - get_cwidth(left) + 2)
                t.add_row(f" {escape(left)}{gap}[dim]{escape(right)}[/]" if right else f" {escape(left)}")

        if not self.answers:
            block(f"[{GOLD}]{LIGHT}[/] " + _("No model can answer yet"),
                  [("alice app", _("connect one")), ("/doctor", _("see what is missing"))])
        if self.first:
            block(_("First steps"), [("/init", _("introduce this project")), ("/model", _("pick a model")),
                                     ("/", _("all commands"))])
        else:
            if self.chats:
                block(_("Last chats"), self.chats)
            if self.branch:
                changed = "" if self.changes is None else SEP + _("{n} changes", n=self.changes)
                block(_("This folder"), [(self.branch + changed, "")])
            block(_("Go on"), [("/resume", _("the last chat"))] * bool(self.chats) + [("/", _("all commands"))])
        return t

    def render(self, width: int, lit: float = 1.0) -> RenderableType:
        """Side by side, below each other, or without the logo: whatever fits."""
        from rich import box
        from rich.console import Group
        from rich.markup import escape
        from rich.panel import Panel
        from rich.table import Table
        from rich.text import Text

        name = Text.from_markup(f"[{GOLD}]{LIGHT}[/] [bold]ALICE[/] [dim]Lumière v{self.version}[/]")
        where = Text.from_markup(f"[dim]{escape(self.model or _('no model'))}{SEP}{escape(self.mode)}{SEP}"
                                 f"{escape(str(self.cwd))}[/]", overflow="fold")
        news = self._news()
        wide = len(LOGO[0])
        if width >= 2 * wide + 8:
            t = Table(box=box.ROUNDED, show_header=False, border_style=LINE, padding=(0, 2), width=min(width, 96))
            t.add_column(width=wide, vertical="middle")
            t.add_column(ratio=1)
            t.add_row(Group(logo(lit), "", name), news)
            return Group(t, Text("  ").append_text(where))
        if width >= wide + 6:
            return Group(Panel(Group(logo(lit), "", name, "", news), border_style=LINE, padding=(0, 2), expand=False),
                         where)
        return Group(name, where, "", news)


def show_welcome(console: Console, info: Welcome) -> None:
    """Print the first screen. On the very first start the light goes over the name once."""
    from rich.live import Live

    if info.first and console.is_terminal and not console.is_dumb_terminal:
        with Live(info.render(console.width, 0), console=console, auto_refresh=False, transient=True) as live:
            for step in range(1, SWEEP_STEPS + 1):
                live.update(info.render(console.width, step / SWEEP_STEPS), refresh=True)
                time.sleep(SWEEP_SECONDS / SWEEP_STEPS)
    console.print(info.render(console.width))


def lay_out(session: PromptSession, status: Callable[[], Fragments]) -> None:
    """Give the prompt session the chat's layout. What was typed stays on the screen after Enter, the rest goes."""
    from prompt_toolkit.application.current import get_app
    from prompt_toolkit.filters import Condition, is_done
    from prompt_toolkit.formatted_text import fragment_list_width, to_formatted_text
    from prompt_toolkit.layout import (BufferControl, ConditionalContainer, FormattedTextControl, HSplit, Layout,
                                       VerticalAlign, Window)
    from prompt_toolkit.layout.menus import CompletionsMenu
    from prompt_toolkit.layout.processors import (AfterInput, ConditionalProcessor, DisplayMultipleCursors,
                                                  HighlightIncrementalSearchProcessor, HighlightSelectionProcessor)
    from prompt_toolkit.widgets import SearchToolbar

    buf = session.default_buffer
    search = SearchToolbar(session.search_buffer)
    empty = Condition(lambda: not buf.text and not get_app().is_done)

    def arrow(line: int, wrap: int) -> Fragments:
        shown = to_formatted_text(session.message, style="class:arrow")
        return list(shown) if line == wrap == 0 else [("", " " * fragment_list_width(shown))]

    def rule() -> ConditionalContainer:
        return ConditionalContainer(Window(height=1, char="─", style="class:rule"), filter=~is_done)

    entry = Window(
        BufferControl(buf, search_buffer_control=search.control, preview_search=True, input_processors=[
            HighlightIncrementalSearchProcessor(), HighlightSelectionProcessor(), DisplayMultipleCursors(),
            ConditionalProcessor(AfterInput(lambda: _("Write what you need, or / for the commands"), style=DIM), empty)]),
        get_line_prefix=arrow, wrap_lines=True, dont_extend_height=True)
    line = Window(FormattedTextControl(status), height=1, dont_extend_height=True)
    menu = CompletionsMenu(max_height=8, scroll_offset=1)
    if isinstance(menu.content, Window):  # as tall as its list: it would take all 8 rows for two commands
        menu.content.dont_extend_height = Condition(lambda: True)
    session.app.layout = Layout(HSplit([
        rule(), entry, rule(), search, menu,
        ConditionalContainer(line, filter=~is_done),
    ], align=VerticalAlign.TOP), focused_element=entry)
