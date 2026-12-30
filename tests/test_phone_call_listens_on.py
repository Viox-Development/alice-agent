"""A live call keeps the phone's microphone when the screen goes off: Android asks for a running service of the microphone type."""

import re
from pathlib import Path

MAIN = Path(__file__).parents[1] / "android/app/src/main"


def _java(name):
    return (MAIN / "java/com/hayatexe/alice" / name).read_text(encoding="utf-8")


def test_the_service_is_allowed_to_hold_the_microphone():
    manifest = (MAIN / "AndroidManifest.xml").read_text(encoding="utf-8")
    assert "android.permission.FOREGROUND_SERVICE_MICROPHONE" in manifest
    service = re.search(r'<service\s+android:name="\.CallService".*?/>', manifest, re.S).group()
    assert 'foregroundServiceType="microphone"' in service and 'exported="false"' in service and 'stopWithTask="true"' in service


def test_it_runs_exactly_while_the_microphone_does():
    mic = _java("NativeMic.java")
    assert mic.index("on = true;") < mic.index("CallService.start(ctx)") < mic.index("t.start();")
    assert mic.count("CallService.stop(ctx)") == 2  # hung up, or another app took the microphone


def test_its_notification_has_a_number_of_its_own():
    numbers = [n for f in ("CallService.java", "EventService.java", "Updater.java", "Calls.java")
               for line in re.findall(r"static final int (ID_[^;]+);", _java(f)) for n in re.findall(r"= (\d+)", line)]
    assert len(numbers) == len(set(numbers)) == 6
