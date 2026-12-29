"""The phone page says so when an effort setting could not be changed."""

from __future__ import annotations

import pytest

from tests.test_phone_live_stream import page


@pytest.mark.parametrize("choice", ["ultracode", "detect", "high"])
def test_an_effort_change_that_did_not_arrive_says_so(choice):
    page(r"""
      await open();
      down = true;
      p.eval('pickSheet = async () => "CHOICE"; thinkSheet()'); await p.settle();
      eq(p.$("#toast").textContent, p.eval('_("could not reach the computer")'));
    """.replace("CHOICE", choice))
