"""Small phone layout bugs (#1031): markdown outside the chat, the Tasks segment row, long channel names."""

from __future__ import annotations

import re

from alice.app.server import STATIC


def _js() -> str:
    return (STATIC / "dm.js").read_text(encoding="utf-8")


def test_markdown_outside_the_chat_gets_the_chat_prose_look():
    js = _js()
    css = (STATIC / "dm.css").read_text(encoding="utf-8")
    fn = js[js.index("function dmProse(cls)"):]
    fn = fn[:fn.index("\n}\n")]
    assert '" dm-prose"' in fn
    # the same rules draw the chat's text and this one: list bullets and table lines too
    assert re.search(r"body\.dm :is\(\.dm-a, \.dm-prose\) :is\(ul, ol\) \{[^}]*list-style: revert", css)
    # every md() drawn outside the chat goes through it: task answer, suggestion, brief card
    assert 'dmProse("prose")' in js[js.index("function dmBrief(card)"):js.index("function dmTryCard(")]
    # the task answer and the suggestion's prompt live in dm-work.js since #1094, both through dmwAnswer
    work = (STATIC / "dm-work.js").read_text(encoding="utf-8")
    assert re.search(r'function dmwAnswer\(text\) \{\n  const a = dmProse\("dmw-answer"\)', work)
    assert 'el("div", "dmw-answer")' not in work
    assert len(re.findall(r"dmwAnswer\(", work)) >= 3
    # wide code and tables scroll inside the box instead of pushing the page
    # (not the chat's .dm-a class: the chat strips its box's padding and background with !important)
    assert re.search(r"body\.dm \.dm-prose pre \{[^}]*overflow-x: auto", css)
    assert re.search(r"body\.dm \.dm-prose table \{[^}]*overflow-x: auto", css)
    assert re.search(r"body\.dm :is\(\.dm-a, \.dm-prose\) :is\(td, th\) \{[^}]*border-bottom: 1px solid", css)
    assert re.search(r"body\.dm \.dm-prose \{[^}]*min-width: 0", css)


def test_the_picked_tasks_segment_is_scrolled_into_view():
    js = _js()
    seg = js[js.index("function dmSeg("):js.index("function dmProse(")]
    assert "requestAnimationFrame" in seg and '.dm-seg-o.on' in seg
    assert 'scrollIntoView({ block: "nearest", inline: "nearest" })' in seg


def test_long_channel_names_stay_on_one_line_in_the_drawer():
    js = _js()
    fn = js[js.index("function dmDrawChannels()"):js.index("async function dmEverything()")]
    assert 'el("span", "lu-cut", c.title' in fn
    parts = (STATIC / "parts.css").read_text(encoding="utf-8")
    assert re.search(r"\.lu-cut \{[^}]*text-overflow: ellipsis; white-space: nowrap", parts)


def test_alices_reply_bubble_is_as_wide_as_its_text_and_never_spills():
    """#1109: without a rule the reply sheet stretched across the column and "Buradayım, söyle." sat in a screen-wide
    bubble. Like the desktop, it fits the text up to the column."""
    js = _js()
    css = (STATIC / "dm.css").read_text(encoding="utf-8")
    agent = js[js.index("function dmAgent()"):js.index("const _dmAddNode")]
    assert '"lu-turn turn-ai dm-turn"' in agent and '"lu-hers"' in agent
    # a long link, word or `code` breaks inside the bubble instead of running past it; table cells keep whole words
    assert re.search(r"body\.dm \.dm-a \{[^}]*overflow-wrap: anywhere", css)
    assert re.search(r"body\.dm \.dm-a :is\(td, th\) \{[^}]*overflow-wrap: break-word", css)
    # code blocks and tables scroll sideways in their own box
    assert re.search(r"body\.dm \.dm-a pre, body\.dm \.dm-prose pre \{[^}]*overflow-x: auto", css)
    assert re.search(r"body\.dm \.dm-a table, body\.dm \.dm-prose table \{[^}]*overflow-x: auto", css)
    # one rule for both pages
    desk = (STATIC / "parts.css").read_text(encoding="utf-8")
    assert re.search(r"\.lu-turn \{[^}]*align-items: flex-start", desk)
    assert re.search(r"\.lu-hers \{[^}]*max-width: 100%", desk)
