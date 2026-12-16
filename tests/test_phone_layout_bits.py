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
    # the chat's prose classes plus Duet's Prose marker, which brings list bullets and table lines back
    assert '" dm-prose"' in fn and 'dataset.cds = "Prose"' in fn
    # every md() drawn outside the chat goes through it: task answer, suggestion, brief card
    assert re.search(r'dmProse\("dm-brief-prose"\)', js)
    assert 'el("div", "dm-brief-prose")' not in js
    # the task answer and the suggestion's prompt live in dm-work.js since #1094, both through dmwAnswer
    work = (STATIC / "dm-work.js").read_text(encoding="utf-8")
    assert re.search(r'function dmwAnswer\(text\) \{\n  const a = dmProse\("dmw-answer"\)', work)
    assert 'el("div", "dmw-answer")' not in work
    assert len(re.findall(r"dmwAnswer\(", work)) >= 3
    # wide code and tables scroll inside the box instead of pushing the page
    # (not the chat's .dm-a class: the chat strips its box's padding and background with !important)
    assert re.search(r"body\.dm \.dm-prose pre \{[^}]*overflow-x: auto", css)
    assert re.search(r"body\.dm \.dm-prose table \{[^}]*overflow-x: auto", css)
    assert re.search(r"body\.dm \.dm-prose th \{[^}]*border: 1px solid", css)
    assert re.search(r"body\.dm \.dm-prose \{[^}]*min-width: 0", css)


def test_the_picked_tasks_segment_is_scrolled_into_view():
    js = _js()
    seg = js[js.index("function dmSeg("):js.index("function dmProse(")]
    assert "requestAnimationFrame" in seg and '.dm-seg-o.on' in seg
    assert 'scrollIntoView({ block: "nearest", inline: "nearest" })' in seg


def test_long_channel_names_stay_on_one_line_in_the_drawer():
    js = _js()
    fn = js[js.index("function dmDrawChannels()"):js.index("async function dmEverything()")]
    assert 'txt.classList.add("min-w-0", "truncate")' in fn
