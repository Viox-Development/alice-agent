"""Regression tests for the local PR watch list: describe, unwatch and save/load (#539).

Only ~/.alice-independent state is used: store_path is pointed at tmp_path and nothing calls GitHub.
"""

from alice import prwatch
from alice.prwatch import Watch


def test_describe_with_no_watches(tmp_path, monkeypatch):
    monkeypatch.setattr(prwatch, "store_path", lambda: tmp_path / "prwatch.json")
    assert "no PRs are watched" in prwatch.describe()


def test_describe_lists_two_watches_with_flags_and_history(tmp_path, monkeypatch):
    monkeypatch.setattr(prwatch, "store_path", lambda: tmp_path / "prwatch.json")
    first = Watch("org/one", 11, auto_fix=True, auto_merge=False, session="chat-1")
    first.log("ci: red")
    first.log("applied the review comment")
    second = Watch("org/two", 22, auto_fix=False, address_comments=False, auto_review=False, auto_merge=True)
    second.log("comment needs a look")
    prwatch.save([first, second])

    out = prwatch.describe()
    assert "org/one#11 [FCR]" in out
    assert "org/two#22 [M]" in out
    assert "(linked to a chat)" in out
    assert "ci: red" in out and "applied the review comment" in out
    assert "comment needs a look" in out
    assert "F: fixes CI" in out


def test_unwatch_removes_a_watched_pr_and_reports_a_missing_one(tmp_path, monkeypatch):
    monkeypatch.setattr(prwatch, "store_path", lambda: tmp_path / "prwatch.json")
    prwatch.save([Watch("org/one", 11), Watch("org/two", 22)])

    assert "no longer watched" in prwatch.unwatch("org/one", 11)
    assert [w.key for w in prwatch.load()] == ["org/two#22"]
    assert "was not being watched" in prwatch.unwatch("org/one", 11)
    assert [w.key for w in prwatch.load()] == ["org/two#22"]


def test_save_then_load_round_trips_the_watch_list(tmp_path, monkeypatch):
    path = tmp_path / "prwatch.json"
    monkeypatch.setattr(prwatch, "store_path", lambda: path)
    original = Watch("org/repo", 7, path="/tmp/checkout", auto_fix=False, auto_merge=True,
                     session="chat-7", sha="abc1234", attempts=1, handled=["ci:abc1234"],
                     seen=[42], reviewed=["abc1234"], finished=False)
    original.log("first note")
    original.log("second note")

    prwatch.save([original])
    restored = prwatch.load()

    assert len(restored) == 1
    w = restored[0]
    assert w.key == "org/repo#7" and w.path == "/tmp/checkout"
    assert (w.auto_fix, w.address_comments, w.auto_review, w.auto_merge) == (False, True, True, True)
    assert w.session == "chat-7" and w.sha == "abc1234" and w.attempts == 1
    assert w.handled == ["ci:abc1234"] and w.seen == [42] and w.reviewed == ["abc1234"]
    assert w.finished is False and w.history == original.history
    assert w.status == "second note"
