from __future__ import annotations

from datetime import datetime

from alice import health_report as hr
from alice.core.store import Store
from alice.doctor import Check


def _now(hour=10, day=20):
    return datetime(2026, 10, day, hour).timestamp()


def test_report_says_new_problems_once_then_fixed(tmp_path):
    store = Store(":memory:")
    now = _now()
    for i in range(4):
        store.add_event("error", "takvim takibi hata verdi", "HTTP 404", ts=now - 100 * i)
    store.add("pc.disk.c.percent", 95.0, ts=now - 60)
    usage = {"2026-10-20": {"nvidia:glm": {"requests": 1, "errors": 9}, "gemini:ok": {"requests": 50, "errors": 2}}}
    checks = [Check("Gmail", "fail", "token yenilenemedi", "tekrar bağla"), Check("OCR", "off", "kapalı")]
    sent = []
    send = lambda t, b: sent.append((t, b)) or True  # noqa: E731
    path = tmp_path / "st.json"
    kw = dict(doctor_checks=lambda: checks, usage=usage, path=path)

    body = hr.report(None, store, send, now=now, **kw)
    assert sent[0][0] == "ALICE health report: 4 problems"
    assert "Gmail: token yenilenemedi (fix: tekrar bağla)" in body and "OCR" not in body
    assert "takvim takibi hata verdi (4 times" in body and "C: the disk is 95% full" in body
    assert "nvidia:glm" in body and "gemini:ok" not in body

    assert hr.report(None, store, send, now=now + 3600, **kw) is None  # not checked before the day is over
    store.add("pc.disk.c.percent", 40.0, ts=now + 86400 - 60)  # space was freed
    body = hr.report(None, store, send, now=now + 86400, **kw)  # the ongoing problem (Gmail) is not repeated
    assert body == "Fixed: takvim takibi hata verdi, C"  # errors older than 24 hours and disk space that was freed
    checks.clear()
    body = hr.report(None, store, send, now=now + 2 * 86400, **kw)
    assert body == "Fixed: Gmail, nvidia:glm" and len(sent) == 3


def test_report_waits_for_morning_and_retries_when_muted(tmp_path):
    store = Store(":memory:")
    kw = dict(doctor_checks=lambda: [Check("Takvim", "fail", "404")], usage={}, path=tmp_path / "st.json")
    sent = []
    assert hr.report(None, store, lambda t, b: True, now=_now(hour=7), **kw) is None
    assert hr.report(None, store, lambda t, b: False, now=_now(), **kw)  # flight mode: muted
    hr.report(None, store, lambda t, b: sent.append(b) or True, now=_now() + 600, **kw)
    assert sent and "Takvim: 404" in sent[0]  # the same report goes out without repeating the check
    got = hr.report(None, store, lambda t, b: sent.append(b) or True, now=_now() + 1200, **kw)
    assert got is None


def test_summary_now_when_all_good():
    assert hr.summary_now(None, Store(":memory:"), doctor_checks=lambda: [], usage={}).startswith("Everything works")


# ------------------------------------------------------------------------------------------- remaining paths
class FakeStore:
    """events/keys/last of the core store, and a path whose size is checked."""

    def __init__(self, path):
        self.path = path

    def events(self, since=None, kind=None, limit=50):
        return []

    def keys(self, pattern, since=None):
        return []

    def last(self, key):
        return None


def test_a_big_database_is_a_problem(tmp_path):
    db = tmp_path / "core.db"
    with open(db, "wb") as fh:
        fh.truncate(501 * 2**20)  # sparse: takes no real disk space
    found = hr.collect(None, FakeStore(db), now=_now(), doctor_checks=lambda: [], usage={})
    assert found == {"db": "core.db has grown to 501 MB"}
    db.unlink()
    assert hr.collect(None, FakeStore(db), now=_now(), doctor_checks=lambda: [], usage={}) == {}  # no file: no size


def test_report_lines_follow_the_interface_language(tmp_path):
    from alice import i18n

    store = Store(":memory:")
    now = _now()
    for i in range(3):
        store.add_event("error", "calendar sync failed", "HTTP 404", ts=now - 10 * i)
    store.add("pc.disk.d.percent", 91.4, ts=now - 60)
    i18n.set_language("tr")
    try:
        found = hr.collect(None, store, now=now, doctor_checks=lambda: [], usage={})
    finally:
        i18n.set_language(None)
    assert found == {"error:calendar sync failed": "calendar sync failed (3 kez, son: HTTP 404)",
                     "disk:D": "D: diski %91 dolu"}


def test_collect_runs_alices_own_checks_and_reads_usage_json(monkeypatch):
    from alice import doctor
    from alice.config import alice_home
    from alice.doctor import Check

    seen = {}

    def run_all(cfg, network=True):
        seen["network"] = network
        return [Check("Calendar", "fail", "HTTP 404", "")]

    monkeypatch.setattr(doctor, "run_all", run_all)
    home = alice_home()
    home.mkdir(parents=True, exist_ok=True)
    (home / "usage.json").write_text('{"2026-10-20": {"a:m": {"requests": 0, "errors": 6}}}', encoding="utf-8")
    found = hr.collect(None, None, now=_now(), network=False)
    assert seen["network"] is False
    assert found["doctor:Calendar"] == "Calendar: HTTP 404"
    assert found["model:a:m"].startswith("a:m: 6 of 6 requests failed")
    (home / "usage.json").write_text("{broken", encoding="utf-8")
    assert "model:a:m" not in hr.collect(None, None, now=_now(), network=False)


def test_a_check_with_nothing_new_or_fixed_says_nothing_but_remembers_the_run(tmp_path):
    path = tmp_path / "st.json"
    sent = []
    kw = dict(doctor_checks=lambda: [], usage={}, path=path)
    got = hr.report(None, None, lambda t, b: sent.append(t) or True, now=_now(), **kw)
    assert got is None
    assert sent == [] and hr._load(path) == {"last_run": _now(), "said": {}}


def test_state_is_kept_in_alice_home_and_a_failed_save_is_ignored(tmp_path):
    from alice.config import alice_home

    assert hr.state_path() == alice_home() / "health-report.json"
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    hr._save(blocker / "st.json", {"a": 1})  # the parent is a file: OSError, swallowed
    assert hr._load(blocker / "st.json") == {}


def test_summary_now_lists_the_current_problems():
    from alice.doctor import Check

    out = hr.summary_now(None, None, doctor_checks=lambda: [Check("Gmail", "fail", "token expired", "reconnect")],
                         usage={})
    assert out == "1 problem:\n• Gmail: token expired (fix: reconnect)"
