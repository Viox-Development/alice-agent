"""Android: signing out of the account and pairing another PC take ALICE's notifications down with the page data.
Java isn't built here, so this reads the source."""

from __future__ import annotations

from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "android/app/src/main/java/com/hayatexe/alice"


def read(name: str) -> str:
    return (APP / name).read_text(encoding="utf-8")


def test_wherever_the_page_data_goes_the_notifications_go_too():
    for name, ctx in (("AccountHome.java", "c"), ("SetupActivity.java", "this")):
        after = read(name).split("PhoneUi.forgetPageData();")[1:]
        assert after and all(part.lstrip().startswith(f"EventService.cancelAlerts({ctx});") for part in after), name


def test_the_status_line_and_the_update_notice_stay():
    body = read("EventService.java").split("static void cancelAlerts(Context c) {")[1].split("\n    }")[0]
    assert "getActiveNotifications()" in body
    assert "n.getId() != ID_STATUS && n.getId() != Updater.ID_UPDATE" in body
