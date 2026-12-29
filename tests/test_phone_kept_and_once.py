"""The phone page keeps what it knew, sends an answer once and loses no message."""

from __future__ import annotations

import json
import subprocess

import pytest

from tests.test_phone_live_stream import NODE, PAGE

WORLD = r"""
const { phone } = require(%s);
const eq = (a, b, why) => { if (JSON.stringify(a) !== JSON.stringify(b)) throw new Error((why || "") + ": " + JSON.stringify(a) + " is not " + JSON.stringify(b)); };
let down = false, state = { session: "A", busy: false, main: "A" };
const routes = {};
const answer = (m, path, body) => {
  if (down) return "down";
  for (const k of Object.keys(routes).sort((a, b) => b.length - a.length)) if (path.startsWith(k)) return typeof routes[k] === "function" ? routes[k](body) : routes[k];
  if (path.startsWith("/api/state")) return state;
  if (path.startsWith("/api/history")) return [];
  return { ok: true };
};
(async () => {
  const p = await phone({ answer, place: "" });
  const es = () => p.streams[p.streams.length - 1];
  const open = async () => { es().readyState = 1; es().onopen && es().onopen(); await p.settle(); };
  const say = async (ev) => { es().onmessage({ data: JSON.stringify(ev) }); await p.settle(); };
  const sent = (path) => p.asked.filter((a) => a[1] === path).map((a) => a[2]);
  const team = { id: "p1", title: "T", status: "running", members: [], questions: [{ id: "q1", text: "Which one?" }] };
  routes["/api/projects"] = [{ id: "p1", title: "T", questions: 1, members: [] }];
  routes["/api/project?id=p1"] = team;
  %s
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
"""


def page(script: str) -> None:
    if NODE is None:
        pytest.skip("node is not installed")
    r = subprocess.run([NODE, "-e", WORLD % (json.dumps(str(PAGE)), script)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-3000:]


def test_waiting_questions_stay_while_the_computer_is_out_of_reach():
    page(r"""
      await open();
      await p.win.loadProjects(); await p.settle();
      eq(p.$("#projBadge").hidden, false);
      down = true;
      await p.win.loadProjects(); await p.settle();
      eq([p.$("#projBadge").hidden, p.eval("S.projects.length")], [false, 1]);
    """)
