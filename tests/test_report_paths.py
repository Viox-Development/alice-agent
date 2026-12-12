"""alice/extras/report.py and the shared install time check: the text's edge cases, flights, bad install times."""

from __future__ import annotations

import os
import time

import pytest

from alice.core.store import Store
from alice.extras import brief, parse_hhmm, report
from alice.extras import cli as extras_cli


def _empty(**over) -> dict:
    r = {"days": 7, "since": 0.0, "until": time.time(), "rows": [], "procs": [], "disks": [], "alerts": [],
         "flights": 0}
    r.update(over)
    return r


def test_text_with_no_data_at_all_asks_whether_the_core_runs():
    assert report.text(_empty()).splitlines() == ["Last 7 days:", "- No alerts",
                                                  "- Not enough data (is the core running?)"]


@pytest.mark.parametrize("over", [{"alerts": [("GPU hot", 3)]}, {"flights": 2}, {"disks": [("C", 50.0, 52.0)]},
                                  {"procs": [("chrome", 2048.0, 4096.0, 10)]}])
def test_text_does_not_claim_missing_data_when_something_was_recorded(over):
    out = report.text(_empty(**over))
    assert "Not enough data" not in out  # alerts alone used to get "is the core running?" too


def test_text_lists_flights_alerts_disks_and_memory_users():
    out = report.text(_empty(rows=[("CPU", "avg 50°C")], flights=3, alerts=[("GPU hot", 2), ("Disk", 1)],
                             disks=[("C", 50.0, 52.5)], procs=[("chrome", 2048.0, 4096.0, 10)]))
    assert out.splitlines() == ["Last 7 days:", "- CPU: avg 50°C", "- Disk C: 52% full (+2.5 points)",
                                "- Using the most memory: chrome (avg 2.0 GB)", "- Alerts: GPU hot ×2; Disk ×1",
                                "- Flights: 3"]


def test_build_counts_this_weeks_flights_compares_weeks_and_ranks_memory_users(monkeypatch, tmp_path):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    now = 10 * 86400.0 * 7
    flights = tmp_path / "flights"
    flights.mkdir()
    for name, age in (("a.json", 1), ("b.json", 3), ("old.json", 9)):
        p = flights / name
        p.write_text("{}", encoding="utf-8")
        os.utime(p, (now - age * 86400, now - age * 86400))
    (flights / "notes.txt").write_text("", encoding="utf-8")
    st = Store(":memory:")
    for ts, v in ((now - 9 * 86400, 40), (now - 86400, 60), (now - 3600, 70)):
        st.add("pc.cpu.temp", v, ts=ts)
    for i in range(3):
        st.add("pc.proc.chrome.mem_mb", 2048, ts=now - 3600 * (i + 1))
        st.add("pc.proc.code.mem_mb", 512, ts=now - 3600 * (i + 1))
    st.add("pc.proc.once.mem_mb", 9999, ts=now - 3600)  # under 3 samples: not ranked
    st.add("pc.disk.C.percent", 50, ts=now - 6 * 86400)
    st.add("pc.disk.C.percent", 55, ts=now - 3600)
    st.add_event("alert", "GPU hot", ts=now - 100)
    st.add_event("alert", "GPU hot", ts=now - 50)
    st.add_event("notify", "Mail", ts=now - 50)
    r = report.build(st, 7, now=now)
    assert r["flights"] == 2
    assert r["rows"][0][0] == "Processor temperature" and "(avg +25.0 vs. the previous week)" in r["rows"][0][1]
    assert [p[0] for p in r["procs"]] == ["chrome", "code"]
    assert r["disks"] == [("C", 50.0, 55.0)] and r["alerts"] == [("GPU hot", 2)]


def test_build_without_a_flights_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    r = report.build(Store(":memory:"), 7)
    assert r["flights"] == 0 and r["rows"] == [] and r["disks"] == []


def test_save_html_escapes_names_and_writes_the_week_file(tmp_path):
    r = _empty(until=time.time(), rows=[("<CPU>", "a&b")], disks=[("C<", 50.0, 60.0)],
               procs=[("<x>", 1024.0, 2048.0, 3)], alerts=[("<b>hot</b>", 2)])
    page = report.save_html(r, tmp_path / "out")
    html = page.read_text(encoding="utf-8")
    assert page.parent == tmp_path / "out" and page.name.startswith("hafta-")
    assert "&lt;CPU&gt;" in html and "a&amp;b" in html and "&lt;b&gt;hot&lt;/b&gt;" in html and "<b>hot" not in html
    assert "width:60%" in html and "×2" in html
    assert "No alerts" in report.save_html(_empty(), tmp_path).read_text(encoding="utf-8")


@pytest.mark.parametrize("at, expected", [("20:30", (20, 30)), (" 7:05 ", (7, 5)), ("00:00", (0, 0)),
                                          ("23:59", (23, 59))])
def test_parse_hhmm_accepts_clock_times(at, expected):
    assert parse_hhmm(at) == expected


@pytest.mark.parametrize("at", ["25:00", "12:60", "-1:00", "8:x", "20", "1:2:3", ""])
def test_parse_hhmm_rejects_what_cron_cannot_use(at):
    with pytest.raises(ValueError, match="time"):
        parse_hhmm(at)


def test_install_rejects_bad_times_before_saving_anything():
    from alice.core.schedule import TaskStore

    with pytest.raises(ValueError):
        report.install("25:00")
    with pytest.raises(ValueError):
        brief.install("8:x")
    assert TaskStore().get("weekly-report") is None and TaskStore().get("brief") is None
    assert report.install("6:05", weekday=1).cron == "5 6 * * 1"


@pytest.mark.parametrize("cmd, argv", [(extras_cli.report_cmd, ["--install", "25:00"]),
                                       (extras_cli.report_cmd, ["--install", "8:x"]),
                                       (extras_cli.brief_cmd, ["--install", "24:30"]),
                                       (extras_cli.brief_cmd, ["--install", "7:aa", "--weekdays"])])
def test_cli_install_with_a_bad_time_explains_instead_of_a_traceback(monkeypatch, cmd, argv):
    printed = []
    monkeypatch.setattr(extras_cli.console, "print", lambda *a, **k: printed.append(" ".join(map(str, a))))
    assert cmd(argv) == 2
    assert argv[1] in printed[-1] and "time" in printed[-1]


def test_build_finds_the_weeks_alerts_under_a_flood_of_newer_notifications(monkeypatch, tmp_path):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    now = 100 * 86400.0
    st = Store(":memory:")
    st.add_event("alert", "GPU hot", body="GPU 92 °C", ts=now - 3 * 86400)
    st.add_event("alert", "Disk full", ts=now - 2 * 86400)  # no body: the title is counted
    for i in range(1200):  # newer than both alerts: the old query's limit of 1000 kept only these
        st.add_event("notify", f"Mail {i}", ts=now - 86400 + i)
    r = report.build(st, 7, now=now)
    assert sorted(r["alerts"]) == [("Disk full", 1), ("GPU 92 °C", 1)]


def test_save_html_writes_the_disk_percent_the_way_the_language_does(monkeypatch, tmp_path):
    r = _empty(disks=[("C", 50.0, 60.0)])
    assert "60% (+10.0)" in report.save_html(r, tmp_path / "en").read_text(encoding="utf-8")  # was "%60" in English
    monkeypatch.setenv("ALICE_LANG", "tr")
    assert "%60 (+10.0)" in report.save_html(r, tmp_path / "tr").read_text(encoding="utf-8")
