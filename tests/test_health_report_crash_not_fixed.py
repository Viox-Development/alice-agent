"""When the doctor checks crash for one run, the problems they found before are unknown, not fixed. The health
report used to announce every earlier doctor problem as "Fixed" and then report them all again as new next time."""

from __future__ import annotations

from datetime import datetime

from alice import health_report as hr
from alice.doctor import Check


def _now(hour=10, day=20):
    return datetime(2026, 10, day, hour).timestamp()


def test_a_crashed_check_run_does_not_mark_doctor_problems_fixed(tmp_path):
    path = tmp_path / "st.json"
    checks = {"fn": lambda: [Check("Gmail", "fail", "token"), Check("Takvim", "fail", "404")]}
    kw = dict(doctor_checks=lambda: checks["fn"](), usage={}, path=path)
    sent = []
    send = lambda t, b: sent.append(b) or True  # noqa: E731
    now = _now()
    hr.report(None, None, send, now=now, **kw)

    def boom():
        raise RuntimeError("network down")

    checks["fn"] = boom
    body = hr.report(None, None, send, now=now + 86400, **kw)
    assert body == "• the checks did not run: network down"
    assert "Fixed" not in body
    assert {"doctor:Gmail", "doctor:Takvim", "doctor"} <= set(hr._load(path)["said"])

    checks["fn"] = lambda: [Check("Gmail", "fail", "token"), Check("Takvim", "fail", "404")]
    body = hr.report(None, None, send, now=now + 2 * 86400, **kw)
    assert body == "Fixed: doctor"  # the checks run again; Gmail and Takvim were never "fixed", so not new either


def test_a_crashed_check_run_still_reports_other_fixed_problems(tmp_path):
    path = tmp_path / "st.json"
    usage = {"fn": {"2026-10-20": {"m": {"requests": 0, "errors": 9}}}}
    checks = {"fn": lambda: [Check("Gmail", "fail", "token")]}
    kw = dict(doctor_checks=lambda: checks["fn"](), path=path)
    now = _now()
    hr.report(None, None, lambda t, b: True, now=now, usage=usage["fn"], **kw)

    def boom():
        raise RuntimeError("x")

    checks["fn"] = boom
    body = hr.report(None, None, lambda t, b: True, now=now + 3 * 86400, usage={}, **kw)
    assert body.endswith("Fixed: m") and "Gmail" not in body
