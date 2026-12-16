"""The scheduled task's "When" line and cron errors follow the interface language (#1167).

Cron.describe() and the cron field errors used Turkish weekday names (pazartesi), Turkish field names (dakika) and
raw forms like "dakika=*/15 saat=*" even in English mode.
"""

import pytest

from alice import i18n
from alice.core.schedule import Cron


@pytest.mark.parametrize("expr, text", [
    ("0 9 * * 1", "Monday 09:00"),
    ("0 9 * * 1-5", "Monday, Tuesday, Wednesday, Thursday, Friday 09:00"),
    ("30 7 * * *", "every day 07:30"),
    ("*/15 * * * *", "every 15 minutes"),
    ("* * * * *", "every minute"),
    ("5 * * * *", "every hour at minute 5"),
    ("0 */2 * * *", "every 2 hours at minute 0"),
    ("0 9-17 * * *", "minute 0, hour 9-17"),
    ("0 8 1 * *", "day 1 of the month 08:00"),
    ("30 7 15 6 *", "day 15 of the month / in June 07:30"),
    ("0 12 * 1,7 *", "in January, July 12:00"),
    ("*/10 * * * 0", "Sunday every 10 minutes"),
])
def test_describe_reads_english_in_english_mode(expr, text):
    assert Cron(expr).describe() == text


def test_describe_reads_turkish_in_turkish_mode(monkeypatch):
    monkeypatch.setenv("ALICE_LANG", "tr")
    i18n.set_language(None)
    assert Cron("0 9 * * 1").describe() == "Pazartesi 09:00"
    assert Cron("*/15 * * * *").describe() == "15 dakikada bir"
    assert Cron("30 7 * * *").describe() == "her gün 07:30"


def test_no_turkish_left_in_english_mode():
    for expr in ("0 9 * * 0-6", "*/15 * * * *", "0 9 * 1-12 *", "0 */3 * * *", "0 9-17 * * 1"):
        text = Cron(expr).describe().lower()
        for word in ("dakika", "saat", "ay=", "pazar", "salı", "cuma"):
            assert word not in text, (expr, text)


@pytest.mark.parametrize("expr, field", [
    ("61 * * * *", "minute"), ("0 24 * * *", "hour"), ("0 0 32 * *", "day of the month"),
    ("0 0 * 13 *", "month"), ("0 0 * * 8", "day of the week"),
])
def test_cron_errors_name_the_field_in_english(expr, field):
    with pytest.raises(ValueError, match=f"the {field} field must be in"):
        Cron(expr)


def test_cron_errors_name_the_field_in_turkish(monkeypatch):
    monkeypatch.setenv("ALICE_LANG", "tr")
    i18n.set_language(None)
    with pytest.raises(ValueError, match="dakika alanı 0-59 aralığında olmalı"):
        Cron("61 * * * *")
    with pytest.raises(ValueError, match="saat: adım pozitif olmalı"):
        Cron("0 */0 * * *")
