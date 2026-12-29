"""Lists cut at a page or a limit, and things left behind after a failure, in the account tools."""

import json
from types import SimpleNamespace

import pytest

from alice import mcp
from alice.connect import google_mcp, runner
from alice.connect.manifest import BUILTIN_DIR, load_file as load
from alice.tools import github as gh
from alice.tools import gmail


def test_mail_still_matching_is_not_announced_twice_after_the_seen_list_fills(monkeypatch):
    stays = [f"old{n}" for n in range(9)]
    gmail.seen_path().parent.mkdir(parents=True, exist_ok=True)
    gmail.seen_path().write_text(json.dumps({"a": stays + [f"x{n}" for n in range(191)]}), encoding="utf-8")
    monkeypatch.setattr(gmail, "accounts", lambda: ["a"])
    rounds = [[{"id": i} for i in [f"new{n}", *stays]] for n in range(2)]
    monkeypatch.setattr(gmail, "search", lambda *a, **k: rounds.pop(0))
    assert len(gmail.new_important()) == 1
    kept = json.loads(gmail.seen_path().read_text(encoding="utf-8"))["a"]
    assert kept[-10:] == ["new0", *stays] and kept[0] == "x1"  # the oldest goes, never one that still matches
    assert len(gmail.new_important()) == 1


def test_a_server_that_fails_to_wake_is_not_left_running(monkeypatch):
    srv = mcp.MCPServer("x", "nothing")
    stopped = []
    monkeypatch.setattr(srv, "_stop", lambda: stopped.append(True))

    def fail():
        raise mcp.MCPError("initialize timed out")

    monkeypatch.setattr(srv, "start", fail)
    srv.asleep = True
    with pytest.raises(mcp.MCPError):
        srv.wake()
    assert stopped and srv.asleep


def _manifest(name):
    return load(BUILTIN_DIR / f"{name}.toml")


def test_a_cut_calendar_page_says_so_and_shows_where_whole_days_end():
    act = _manifest("google_calendar").actions["upcoming"]
    event = {"summary": "Trip", "start": {"date": "2027-03-01"}, "end": {"date": "2027-03-04"}, "id": "e"}
    text = runner.render({"items": [event], "nextPageToken": "t"}, act)
    assert "end.date=2027-03-04" in text and "more results" in text
    assert "more results" not in runner.render({"items": [event]}, act)
    read = google_mcp.ACTIONS["google_calendar", "upcoming"][1]
    assert "more results" in runner.render(read({"events": [event], "nextPageToken": "t"}), act)


def test_a_cut_drive_search_says_so():
    act = _manifest("google_workspace").actions["drive_search"]
    assert "nextPageToken" in act.query["fields"]
    read = google_mcp.ACTIONS["google_workspace", "drive_search"][1]
    assert "more results" in runner.render(read({"files": [{"title": "a", "id": "1"}], "nextPageToken": "t"}), act)


def test_a_failed_check_on_the_second_page_is_not_green():
    class API(gh.GitHubAPI):
        def get(self, path, **params):
            if path.endswith("/status"):
                return {"statuses": []}
            page = params.get("page", 1)
            rows = [{"name": "ok", "conclusion": "success"}] * 100 if page == 1 else [{"name": "bad", "conclusion": "failure"}]
            return {"total_count": 101, "check_runs": rows}

    assert API("t").checks("o/r", "abc")["state"] == "failure"


def test_the_newest_review_comments_are_asked_for():
    assert "first: 50" not in gh.THREADS_QUERY and "reviewThreads(last:" in gh.THREADS_QUERY


def test_a_refused_key_is_looked_up_again_in_the_same_chat(monkeypatch):
    keys = iter(["old", "new"])
    monkeypatch.setattr(gh, "github_token", lambda cfg=None: next(keys))
    ctx = SimpleNamespace(state={}, config=None)
    api = gh._api(ctx)
    api._client = SimpleNamespace(request=lambda *a, **k: SimpleNamespace(status_code=401, json=lambda: {}, text=""))
    with pytest.raises(gh.ToolError):
        api.get("/user")
    assert gh._api(ctx).token == "new"
