"""Android: the event stream drops a line of an account or computer the phone has left, and a sign-in the phone itself
takes back clears what it kept. Java isn't built here, so this reads the source."""

from __future__ import annotations

from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "android/app/src/main/java/com/hayatexe/alice"


def read(name: str) -> str:
    return (APP / name).read_text(encoding="utf-8")


def test_the_place_is_checked_before_a_line_is_handled():
    loop = read("EventService.java").split("while (running && (line = r.readLine()) != null) {")[1]
    assert loop.index("!at.equals(place())") < loop.index("handle(")


def test_the_place_changes_with_the_account_and_the_key():
    body = read("EventService.java").split("private String place() {")[1].split("\n    }")[0]
    assert ".account()" in body and "AccountHome.pc(this)" in body
    assert body.count("Prefs.token(this)") == body.count("Prefs.token(this).hashCode()") == 1


def test_a_sign_in_to_another_account_leaves_nothing_behind():
    branch = read("AccountActivity.java").split('if ("other_account".equals(code)) {')[1].split("\n        }")[0]
    assert "PhoneUi.forgetPageData();" in branch and "EventService.cancelAlerts(this);" in branch
