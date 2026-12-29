"""The phone page says so when the permission mode could not be changed."""

from __future__ import annotations

from tests.test_phone_live_stream import page


def test_a_mode_change_that_did_not_arrive_says_so():
    page(r"""
      await open();
      down = true;
      p.eval('pickSheet = async () => "ask"; modeSheet()'); await p.settle();
      eq(p.$("#toast").textContent, p.eval('_("could not reach the computer")'));
    """)
