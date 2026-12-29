"""Android: notifications, the status line and calls. Java isn't built here, so this reads the source."""

from __future__ import annotations

from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "android/app/src/main/java/com/hayatexe/alice"


def read(name: str) -> str:
    return (APP / name).read_text(encoding="utf-8")


def method(name: str, start: str) -> str:
    return read(name).split(start)[1].split("\n    }")[0]


def test_the_questions_seen_outlive_the_service():
    poll = method("EventService.java", "private void pollLoop() {")
    assert "Prefs.seenQuestions(this)" in poll and "Prefs.setSeenQuestions(this, open);" in poll
    assert "putStringSet(\"seen_questions\"" in read("Prefs.java")
    assert "Set<String> seenQuestions" not in read("EventService.java")


def test_a_closed_stream_no_longer_says_connected():
    loop = method("EventService.java", "private void sseLoop() {")
    after = loop.split('handle(line.substring(5).trim());')[1].split("} catch")[0]
    assert "setStatus(getString(R.string.connecting));" in after


def test_the_app_stops_showing_over_the_lock_screen():
    main = read("MainActivity.java")
    assert "overLockScreen(false);" in method("MainActivity.java", "protected void onStop() {")
    keep = main.split("public void keepScreen(boolean on) {")[1].split("public void setBadge")[0]
    assert "overLockScreen(false);" in keep.split("else {")[1]
    assert main.count("setShowWhenLocked(") == 1


def test_a_call_opens_from_alices_own_notification_once():
    load = method("MainActivity.java", "private void load(Intent i) {")
    assert load.index('Calls.takeOnce(this, i.getStringExtra("call_once"))') < load.index("overLockScreen(true)")
    take = method("Calls.java", "static boolean takeOnce(Context c, String once) {")
    assert "!once.equals(Prefs.callOnce(c))" in take and "Prefs.setCallOnce(c, null);" in take
    ring = method("Calls.java", "static void notifyIncoming(")
    assert "UUID.randomUUID()" in ring and ring.count(", once), flags)") == 2


def test_the_microphone_is_for_alices_own_origins():
    ask = read("MainActivity.java").split("public void onPermissionRequest(PermissionRequest r) {")[1].split("r.grant(")[0]
    assert "r.getOrigin()" in ask and "Origins.same(PhoneUi.ORIGIN, from)" in ask
    assert "Origins.same(Prefs.base(MainActivity.this), from)" in ask and "r.deny();" in ask


def test_a_notification_button_finishes_in_time_and_keeps_a_failed_answer():
    java = read("ActionReceiver.java")
    assert "postDelayed(finish, LIMIT_MS)" in java and "LIMIT_MS = 8500" in java
    assert java.count("finishOnce(goAsync())") == 2 and java.count("pr.finish()") == 1
    assert java.count('if ((ok || !r.has("error")) && nm != null) nm.cancel(notif);') == 2
    assert 'optBoolean("ok", true)' not in java


def test_full_screen_calls_are_offered_once_where_android_withholds_them():
    offer = method("MainActivity.java", "private void offerFullScreenCalls() {")
    assert offer.index("SDK_INT < 34") < offer.index("canUseFullScreenIntent()")
    assert "Prefs.fullScreenOffered(this)" in offer and "Prefs.setFullScreenOffered(this);" in offer
    assert "ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT" in offer
    res = APP.parents[3] / "res"
    for lang in ("values", "values-tr"):
        text = (res / lang / "strings.xml").read_text(encoding="utf-8")
        assert all(f'name="{key}"' in text for key in ("fsi_title", "fsi_text", "fsi_open")), lang
