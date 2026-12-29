"""Tools say what really happened and what they left out."""

from __future__ import annotations

from alice.tools import patch


def test_a_hunk_of_only_new_lines_without_an_anchor_goes_to_the_end():
    ops = patch.parse_patch("*** Begin Patch\n*** Update File: a.py\n@@\n+last = 3\n*** End Patch")
    assert patch.apply_chunks("first = 1\nsecond = 2\n", ops[0].chunks, "a.py") == "first = 1\nsecond = 2\nlast = 3\n"


def test_new_lines_at_the_end_do_not_hide_the_lines_a_later_hunk_changes():
    ops = patch.parse_patch("*** Begin Patch\n*** Update File: a.py\n@@\n+last = 3\n@@\n-first = 1\n+first = 0\n*** End Patch")
    assert patch.apply_chunks("first = 1\nsecond = 2\n", ops[0].chunks, "a.py") == "first = 0\nsecond = 2\nlast = 3\n"
