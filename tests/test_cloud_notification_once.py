"""#1284: a cloud turn's reply is notified once on the phone, when the turn is done, not after each model step."""

from __future__ import annotations

import re
from pathlib import Path

JAVA = Path(__file__).resolve().parents[1] / "android/app/src/main/java/com/hayatexe/alice/EventService.java"


def _cloud_branch() -> str:
    src = JAVA.read_text(encoding="utf-8")
    return src[src.index("if (Prefs.cloud(this)) {"):src.index('if ("permission".equals(type))')]


def test_stream_end_only_keeps_the_text_and_turn_done_notifies():
    branch = _cloud_branch()
    stream_end = branch[branch.index('"stream_end".equals(type)'):branch.index('"turn_done".equals(type)')]
    assert "notifyAlert" not in stream_end and "cloudReply.put(sid" in stream_end
    turn_done = branch[branch.index('"turn_done".equals(type)'):branch.index('"error".equals(type)')]
    assert "cloudReply.remove(sid)" in turn_done and "cloudFailed.remove(sid)" in turn_done
    assert '!"stopped".equals(ev.optString("outcome"))' in turn_done and "!MainActivity.visible" in turn_done
    assert len(re.findall(r"notifyAlert\(", turn_done)) == 1


def test_a_failed_turn_keeps_its_error_notification():
    branch = _cloud_branch()
    error = branch[branch.index('"error".equals(type)'):]
    assert "cloudFailed.add(sid)" in error and "R.string.cloud_turn_failed" in error
    # the error and the reply share one tag, so the error takes the reply's place instead of adding one
    assert error.count('"reply-" + sid') == 1 and '"reply-" + sid' in _cloud_branch().split('"error"')[0]


def test_allow_needs_an_unlocked_phone_and_deny_does_not():
    src = JAVA.read_text(encoding="utf-8")
    buttons = src[src.index("if (permId != null) {"):src.index("nm.notify(id, b.build());")]
    allow, deny = buttons.split("b.addAction(yes.build());")
    assert ">= 31) yes.setAuthenticationRequired(true);" in allow and 'permId, "y", id' in allow
    assert "setAuthenticationRequired" not in deny and 'permId, "n", id' in deny
