"""alice/extras/brief.py: the morning brief's weather lookup, with every HTTP call faked."""

from __future__ import annotations

import httpx
import pytest

from alice.extras import brief

REAL_CLIENT = httpx.Client  # kept before tests swap brief.httpx.Client
TODAY = {"mintempC": "9", "maxtempC": "18", "hourly": [{"chanceofrain": "10"}, {"chanceofrain": "65"}]}


def wttr(data=None, status=200, error: Exception | None = None, seen: list | None = None) -> httpx.Client:
    """A client whose transport plays wttr.in: returns data as JSON, or raises error, and records each request."""

    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if error is not None:
            raise error
        return httpx.Response(status, json=data)

    return REAL_CLIENT(transport=httpx.MockTransport(handle))


def test_given_city_is_asked_for_by_name():
    seen: list[httpx.Request] = []
    data = {"current_condition": [{"temp_C": "14", "weatherDesc": [{"value": "Partly cloudy"}]}], "weather": [TODAY]}
    out = brief.weather("Ankara", wttr(data, seen=seen))
    assert out == "Ankara: now 14°C, partly cloudy; today low 9°C, high 18°C, chance of rain up to 65%"
    (req,) = seen
    assert req.url.host == "wttr.in" and req.url.path == "/Ankara"
    assert req.url.params["format"] == "j1"


# wttr.in answers with the English description in weatherDesc and, for lang=xx, a translation in lang_xx (#1765).
BOTH = {"current_condition": [{"temp_C": "14", "weatherDesc": [{"value": "Partly cloudy"}],
                               "lang_tr": [{"value": "Parçalı Bulutlu"}]}], "weather": [TODAY]}


def test_description_follows_the_interface_language_in_turkish(monkeypatch):
    monkeypatch.setenv("ALICE_LANG", "tr")
    seen: list[httpx.Request] = []
    out = brief.weather("Ankara", wttr(BOTH, seen=seen))
    assert seen[0].url.params["lang"] == "tr"
    assert "parçalı bulutlu" in out and "partly cloudy" not in out


def test_description_follows_the_interface_language_in_english():
    seen: list[httpx.Request] = []
    out = brief.weather("Ankara", wttr(BOTH, seen=seen))
    assert seen[0].url.params["lang"] == "en"
    assert out == "Ankara: now 14°C, partly cloudy; today low 9°C, high 18°C, chance of rain up to 65%"


def test_description_falls_back_to_english_without_the_translated_field(monkeypatch):
    monkeypatch.setenv("ALICE_LANG", "tr")
    data = {"current_condition": [{"temp_C": "14", "weatherDesc": [{"value": "Partly cloudy"}]}], "weather": [TODAY]}
    out = brief.weather("Ankara", wttr(data))
    assert "partly cloudy" in out


def test_given_city_is_kept_even_when_auto_is_on():
    data = {"current_condition": [{"temp_C": "3", "weatherDesc": [{"value": "Snow"}]}], "weather": [TODAY],
            "nearest_area": [{"areaName": [{"value": "Somewhere else"}]}]}
    assert brief.weather("Ankara", wttr(data), auto=True).startswith("Ankara: now 3°C, snow;")


def test_no_city_and_no_auto_asks_for_the_setting_without_a_request():
    seen: list[httpx.Request] = []
    assert "set [brief] city" in brief.weather("", wttr({}, seen=seen))
    assert seen == []


def test_auto_without_city_uses_the_location_from_the_ip():
    seen: list[httpx.Request] = []
    data = {"current_condition": [{"temp_C": "21", "weatherDesc": [{"value": "Sunny"}]}], "weather": [TODAY],
            "nearest_area": [{"areaName": [{"value": "Çankaya"}]}]}
    out = brief.weather("", wttr(data, seen=seen), auto=True)
    assert out == "Çankaya: now 21°C, sunny; today low 9°C, high 18°C, chance of rain up to 65%"
    assert seen[0].url.path == "/"  # wttr.in finds the place from the caller's IP


def test_auto_without_a_nearest_area_still_answers():
    data = {"current_condition": [{"temp_C": "21", "weatherDesc": [{"value": "Sunny"}]}], "weather": [TODAY]}
    out = brief.weather("", wttr(data), auto=True)
    assert out == "around here: now 21°C, sunny; today low 9°C, high 18°C, chance of rain up to 65%"


def test_auto_without_a_nearest_area_in_turkish(monkeypatch):
    monkeypatch.setenv("ALICE_LANG", "tr")
    data = {"current_condition": [{"temp_C": "21", "weatherDesc": [{"value": "Sunny"}]}], "weather": [TODAY]}
    assert brief.weather("", wttr(data), auto=True).startswith("buralar: ")


@pytest.mark.parametrize("error", [httpx.ConnectError("no network"), httpx.ReadTimeout("slow")])
def test_failing_request(error):
    out = brief.weather("Ankara", wttr(error=error))
    assert out == f"could not get the weather ({error.__class__.__name__})"


def test_answer_that_is_not_json():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503, text="Service Unavailable")))
    assert brief.weather("Ankara", client).startswith("could not get the weather (")


def test_answer_with_missing_fields():
    assert brief.weather("Ankara", wttr({"current_condition": []})) == "could not read the weather"
    assert brief.weather("Ankara", wttr({"current_condition": [{"temp_C": "5"}], "weather": [{}]})) == \
        "could not read the weather"


def test_own_client_is_closed_and_a_given_one_is_not(monkeypatch):
    data = {"current_condition": [{"temp_C": "14", "weatherDesc": [{"value": "Clear"}]}], "weather": [TODAY]}
    made: list[httpx.Client] = []

    def fake_client(**kwargs):
        made.append(wttr(data))
        return made[-1]

    monkeypatch.setattr(brief.httpx, "Client", fake_client)
    assert brief.weather("Ankara").startswith("Ankara: now 14°C")
    assert made and made[0].is_closed
    given = wttr(data)
    brief.weather("Ankara", given)
    assert not given.is_closed


def test_own_client_is_closed_after_a_failure(monkeypatch):
    made: list[httpx.Client] = []

    def fake_client(**kwargs):
        made.append(wttr(error=httpx.ConnectError("no network")))
        return made[-1]

    monkeypatch.setattr(brief.httpx, "Client", fake_client)
    assert brief.weather("Ankara") == "could not get the weather (ConnectError)"
    assert made[0].is_closed
