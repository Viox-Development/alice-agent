"""Allow and Deny in a phone call: one answer goes out per question."""

from __future__ import annotations

from tests.test_phone_live_stream import page


def test_a_second_tap_sends_no_second_answer():
    page(r"""
      await open();
      p.eval('var box = callPermission({ id: "q1", name: "x", summary: "s" }); document.body.appendChild(box)');
      const [deny, allow] = p.$$(".c-perm button");
      allow.click(); allow.click(); deny.click(); await p.settle();
      eq(count("/api/permission"), 1);
    """)


def test_an_answer_that_did_not_arrive_can_be_given_again():
    page(r"""
      await open();
      p.eval('document.body.appendChild(callPermission({ id: "q1", name: "x", summary: "s" }))');
      const allow = p.$$(".c-perm button")[1];
      down = true; allow.click(); await p.settle();
      down = false; allow.click(); await p.settle();
      eq(count("/api/permission"), 2);
    """)
