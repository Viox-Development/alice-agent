"""Updates of an install from ALICE-Setup.exe (alice/pkgupdate.py): release packages instead of git."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from alice import pkgupdate, updater


def make_install(root: Path, tag: str = "v0.5.0", lock: str = "aaa") -> Path:
    (root / "alice").mkdir(parents=True)
    (root / "alice" / "__init__.py").write_text("OLD = True\n", encoding="utf-8")
    (root / "alice" / "gone.py").write_text("", encoding="utf-8")
    (root / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (root / ".venv").mkdir()
    (root / ".venv" / "keep.txt").write_text("packages", encoding="utf-8")
    (root / pkgupdate.PACKAGED_FILE).write_text(json.dumps({"tag": tag, "lock": lock}), encoding="utf-8")
    return root


def source_zip(path: Path, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return path


NEW = {"alice/__init__.py": "NEW = True\n", "pyproject.toml": "[project]\nname='x'\n", "README.md": "new"}


def release(tag: str = "v0.6.0") -> dict:
    return {"tag": tag, "notes": "- faster start\n- fixes", "assets": {
        n: {"url": f"https://example.invalid/{n}", "size": 1, "digest": ""}
        for n in (pkgupdate.MANIFEST, pkgupdate.SOURCE_ZIP, pkgupdate.SETUP_EXE)}}


@pytest.fixture
def fake_net(monkeypatch, tmp_path):
    """Release assets served from local files; records what was downloaded."""
    files: dict[str, bytes] = {}
    got: list[str] = []

    def download(asset, dest, limit, sha256="", timeout=600.0):
        name = asset["url"].rsplit("/", 1)[-1]
        data = files[name]
        if sha256 and hashlib.sha256(data).hexdigest() != sha256:
            return "checksum"
        got.append(name)
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(data)
        return ""

    def manifest(rel, work):
        return json.loads(files[pkgupdate.MANIFEST]), ""

    monkeypatch.setattr(pkgupdate, "_download", download)
    monkeypatch.setattr(pkgupdate, "manifest", manifest)

    def serve(src: dict[str, str] | None = None, lock: str = "aaa", tag: str = "v0.6.0"):
        z = source_zip(tmp_path / "src.zip", src or NEW).read_bytes()
        files[pkgupdate.SOURCE_ZIP] = z
        files[pkgupdate.SETUP_EXE] = b"MZ setup"
        files[pkgupdate.MANIFEST] = json.dumps({"tag": tag, "lock": lock, "src_sha256": hashlib.sha256(z).hexdigest(),
                                                "setup_sha256": hashlib.sha256(b"MZ setup").hexdigest()}).encode()
    serve.got = got  # type: ignore[attr-defined]
    return serve


def test_same_packages_swap_only_the_source(tmp_path, fake_net):
    root = make_install(tmp_path / "ALICE")
    fake_net()
    outcome, msg = pkgupdate.apply(root, release(), tmp_path / "work", smoke=lambda r: "")
    assert (outcome, msg) == ("updated", "v0.6.0")
    assert fake_net.got == [pkgupdate.SOURCE_ZIP]  # no installer for a source-only release
    assert (root / "alice" / "__init__.py").read_text(encoding="utf-8") == "NEW = True\n"
    assert not (root / "alice" / "gone.py").exists()  # removed modules don't linger
    assert (root / ".venv" / "keep.txt").exists()  # packages untouched
    assert pkgupdate.stamp(root) == {"tag": "v0.6.0", "lock": "aaa"}


def test_a_new_version_that_cannot_start_is_rolled_back(tmp_path, fake_net):
    root = make_install(tmp_path / "ALICE")
    fake_net()
    outcome, msg = pkgupdate.apply(root, release(), tmp_path / "work", smoke=lambda r: "SyntaxError: boom")
    assert outcome == "rolled" and "boom" in msg
    assert (root / "alice" / "__init__.py").read_text(encoding="utf-8") == "OLD = True\n"
    assert (root / "alice" / "gone.py").exists()
    assert not (root / "README.md").exists()  # added by the failed update, taken away again
    assert pkgupdate.stamp(root)["tag"] == "v0.5.0"


def test_changed_packages_run_the_full_installer(tmp_path, fake_net, monkeypatch):
    monkeypatch.setattr(pkgupdate.sys, "platform", "win32")
    root = make_install(tmp_path / "ALICE")
    fake_net(lock="bbb")
    started = []
    outcome, _msg = pkgupdate.apply(root, release(), tmp_path / "work", smoke=lambda r: "", start_setup=started.append)
    assert outcome == "setup"
    assert started and started[0].read_bytes() == b"MZ setup"
    assert (root / "alice" / "__init__.py").read_text(encoding="utf-8") == "OLD = True\n"  # the installer does it


def test_a_download_that_does_not_match_its_checksum_installs_nothing(tmp_path, fake_net, monkeypatch):
    root = make_install(tmp_path / "ALICE")
    fake_net()
    wrong = {**pkgupdate.manifest(release(), tmp_path)[0], "src_sha256": "0" * 64}
    monkeypatch.setattr(pkgupdate, "manifest", lambda rel, work: (wrong, ""))
    outcome, msg = pkgupdate.apply(root, release(), tmp_path / "work", smoke=lambda r: "")
    assert outcome == "" and msg == "checksum"
    assert (root / "alice" / "__init__.py").read_text(encoding="utf-8") == "OLD = True\n"


@pytest.mark.parametrize("bad", ["../evil.py", "/abs.py", "C:/x.py", ".venv/Lib/site.py", "python/python.exe",
                                 ".alice-packaged"])
def test_the_source_zip_cannot_write_outside_or_over_python(tmp_path, bad):
    z = source_zip(tmp_path / "s.zip", {**NEW, bad: "x"})
    with pytest.raises(ValueError):
        pkgupdate.unpack(z, tmp_path / "out")


def test_a_zip_without_alice_is_refused(tmp_path):
    z = source_zip(tmp_path / "s.zip", {"README.md": "x"})
    with pytest.raises(ValueError):
        pkgupdate.unpack(z, tmp_path / "out")


def test_restore_after_crashing_boots_puts_the_old_source_back(tmp_path, fake_net, monkeypatch):
    root = make_install(tmp_path / "ALICE")
    fake_net()
    pkgupdate.apply(root, release(), tmp_path / "work", smoke=lambda r: "")
    monkeypatch.setattr(updater, "write_state", lambda **k: None)
    monkeypatch.setattr(updater, "read_state", lambda: {})
    assert updater.rollback(root, "v0.5.0", "v0.6.0", "2 starts in a row crashed")
    assert (root / "alice" / "__init__.py").read_text(encoding="utf-8") == "OLD = True\n"
    assert pkgupdate.stamp(root)["tag"] == "v0.5.0"


class FakeStream:
    def __init__(self, data: bytes, status: int = 200):
        self.data, self.status_code = data, status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_bytes(self, n):
        for i in range(0, len(self.data), n):
            yield self.data[i:i + n]


def test_download_checks_size_and_checksum(tmp_path, monkeypatch):
    import httpx

    data = b"x" * 1000
    monkeypatch.setattr(httpx, "stream", lambda *a, **k: FakeStream(data))
    good = hashlib.sha256(data).hexdigest()
    asset = {"url": "https://example.invalid/a", "digest": f"sha256:{good}"}
    assert pkgupdate._download(asset, tmp_path / "a", 10_000, good) == ""
    assert (tmp_path / "a").read_bytes() == data
    assert "checksum" in pkgupdate._download({**asset, "digest": ""}, tmp_path / "b", 10_000, "0" * 64)
    assert not (tmp_path / "b").exists()
    assert pkgupdate._download(asset, tmp_path / "c", 10, good)  # too big
    assert "disagree" in pkgupdate._download(asset, tmp_path / "d", 10_000, "0" * 64)
    assert pkgupdate._download({"url": "http://example.invalid/a"}, tmp_path / "e", 10_000, good)
    assert pkgupdate._download({"url": "https://example.invalid/a"}, tmp_path / "f", 10_000)  # no checksum at all


def test_updater_follows_releases_for_a_packaged_install(tmp_path, monkeypatch, fake_net):
    root = make_install(tmp_path / "ALICE")
    monkeypatch.setattr(updater, "install_root", lambda: root)
    monkeypatch.setattr(pkgupdate, "latest", lambda repo, timeout=12.0: (release("v0.6.0"), ""))
    state: dict = {}
    monkeypatch.setattr(updater, "write_state", lambda **k: state.update(k))
    monkeypatch.setattr(updater, "read_state", lambda: dict(state))
    monkeypatch.setattr(updater, "alice_home", lambda: tmp_path / "home")
    monkeypatch.setattr(updater, "smoke_test", lambda r: "")
    monkeypatch.setattr(updater, "_git", lambda *a, **k: pytest.fail("a packaged install must not run git"))
    info = updater.check(details=True)
    assert (info.local, info.remote, info.available, info.blocked) == ("v0.5.0", "v0.6.0", True, "")
    assert info.commits == ["faster start", "fixes"]
    fake_net()
    ok, msg = updater.apply_update(info)
    assert ok and "v0.6.0" in msg
    assert state["pending_health"] == "v0.6.0" and updater.local_commit(root) == "v0.6.0"
    again = updater.check(details=False)
    assert not again.available


def test_an_older_or_same_release_is_not_an_update(tmp_path, monkeypatch):
    root = make_install(tmp_path / "ALICE", tag="v0.6.0")
    monkeypatch.setattr(updater, "install_root", lambda: root)
    monkeypatch.setattr(updater, "write_state", lambda **k: None)
    monkeypatch.setattr(updater, "read_state", lambda: {})
    for tag in ("v0.6.0", "v0.5.9"):
        monkeypatch.setattr(pkgupdate, "latest", lambda repo, timeout=12.0, tag=tag: (release(tag), ""))
        assert not updater.check(details=False).available


def test_features_added_later_use_the_bundled_pins(tmp_path, monkeypatch):
    from alice import features

    monkeypatch.setattr(features, "ROOT", tmp_path)
    (tmp_path / "pyproject.toml").write_text("", encoding="utf-8")
    assert "-c" not in features.pip_command(["voice-local"])
    (tmp_path / "constraints.txt").write_text("numpy==2.0\n", encoding="utf-8")
    cmd = features.pip_command(["voice-local"])
    assert cmd[cmd.index("-c") + 1] == str(tmp_path / "constraints.txt")


def test_version_orders_pre_release_tags():
    v = pkgupdate.version
    assert v("v0.5.1-beta.1") < v("v0.5.1-beta.2") < v("v0.5.1-rc.1") < v("v0.5.1") < v("v0.5.2-alpha.1")
    assert v("v0.5.1-alpha.3") < v("v0.5.1-beta.1")
    assert v("v1.0.0") > v("v0.99.99")
    for bad in ("", "0.5.1", "v0.5", "v0.5.1-beta", "v0.5.1-dev.1", "v0.5.1 ", "v0.5.1-beta.1x"):
        assert v(bad) == (), bad


def test_release_workflows_accept_pre_release_tags():
    import re
    root = Path(__file__).resolve().parents[1] / ".github" / "workflows"
    for name in ("windows.yml", "android.yml"):
        text = (root / name).read_text(encoding="utf-8")
        rx = re.search(r'=~ (\^v\S+\$) \]\]', text).group(1)
        rx = rx.replace("[0-9]", "\\d")
        for tag in ("v0.5.1", "v0.5.1-beta.1", "v0.5.1-rc.12", "v0.5.1-alpha.2"):
            assert re.fullmatch(rx, tag), (name, tag)
        for tag in ("0.5.1", "v0.5.1-dev.1", "v0.5.1-beta", "windows"):
            assert not re.fullmatch(rx, tag), (name, tag)


def test_a_quit_during_the_smoke_test_leaves_the_way_back(tmp_path, monkeypatch, fake_net):
    root = make_install(tmp_path / "ALICE")
    fake_net()
    state: dict = {}
    monkeypatch.setattr(updater, "write_state", lambda **k: state.update(k))
    monkeypatch.setattr(updater, "read_state", lambda: dict(state))
    monkeypatch.setitem(updater._RELEASES, "v0.6.0", release())

    def quit_here(_root):
        raise KeyboardInterrupt

    monkeypatch.setattr(updater, "smoke_test", quit_here)
    info = updater.UpdateInfo(repo=root, branch="release", local="v0.5.0", remote="v0.6.0", tag="v0.6.0")
    with pytest.raises(KeyboardInterrupt):
        updater._apply_packaged(info, root, lambda _m: None)
    # the new source is in place: the next start must know it, count its boots and be able to go back
    assert updater.local_commit(root) == "v0.6.0"
    assert (state["pending_health"], state["update_from"]) == ("v0.6.0", "v0.5.0")


def test_a_failed_smoke_test_leaves_the_old_stamp_and_nothing_pending(tmp_path, monkeypatch, fake_net):
    root = make_install(tmp_path / "ALICE")
    fake_net()
    state: dict = {}
    monkeypatch.setattr(updater, "write_state", lambda **k: state.update(k))
    monkeypatch.setattr(updater, "read_state", lambda: dict(state))
    monkeypatch.setitem(updater._RELEASES, "v0.6.0", release())
    monkeypatch.setattr(updater, "smoke_test", lambda _r: "SyntaxError: boom")
    info = updater.UpdateInfo(repo=root, branch="release", local="v0.5.0", remote="v0.6.0", tag="v0.6.0")
    assert not updater._apply_packaged(info, root, lambda _m: None)[0]
    assert updater.local_commit(root) == "v0.5.0"
    assert state["pending_health"] == "" and state["bad"] == ["v0.6.0"]
