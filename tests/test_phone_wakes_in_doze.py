"""The phone looks for ALICE's questions also while Android's Doze holds the network back."""

from tests.test_phone_call_listens_on import MAIN, _java


def test_the_alarm_is_one_doze_lets_through_and_needs_no_permission():
    wake, manifest = _java("WakeReceiver.java"), (MAIN / "AndroidManifest.xml").read_text(encoding="utf-8")
    assert "setAndAllowWhileIdle(" in wake and "setExact" not in wake and "SCHEDULE_EXACT_ALARM" not in manifest
    assert '<receiver android:name=".WakeReceiver" android:exported="false" />' in manifest
    assert "goAsync()" in wake and "r.finish()" in wake


def test_the_service_plans_it_and_takes_it_back():
    service = _java("EventService.java")
    assert "WakeReceiver.plan(this)" in service and "WakeReceiver.cancel(this)" in service
    assert "Thread.sleep" not in service  # every rest ends when the phone is woken


def test_the_phone_waits_longer_than_the_sign_of_life_it_asked_for():
    service = _java("EventService.java")
    assert "/api/events?every=40" in service and ".idle(100)" in service and "setReadTimeout(100_000)" in service
