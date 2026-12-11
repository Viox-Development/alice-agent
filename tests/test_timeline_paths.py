"""Paths of alice/timeline.py the main tests leave out: DPAPI, the Windows foreground and screen grab, the default
OCR, the recorder loop and shutdown. Windows APIs are faked, so these run on every platform."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from PIL import Image

from alice import timeline
from alice.timeline import Recorder, Timeline


def fake_enc(b: bytes) -> bytes:
    return bytes(x ^ 0x5A for x in b)


@pytest.fixture
def tl(tmp_path):
    t = Timeline(tmp_path / "timeline.db", enc=fake_enc, dec=fake_enc)
    yield t
    t.close()


# ----------------------------------------------------------------------------------------------- DPAPI
class FakeCrypt32:
    """CryptProtectData/CryptUnprotectData that XOR the input and hand back a buffer like Windows does."""

    def __init__(self, ok=True):
        self.ok = ok
        self.calls: list[tuple[str, int]] = []
        self.keep: list = []  # buffers must stay alive until string_at reads them

    def _run(self, name, src_ref, flags, dst_ref):
        self.calls.append((name, flags))
        if not self.ok:
            return 0
        src, dst = src_ref._obj, dst_ref._obj
        data = fake_enc(ctypes.string_at(src.pbData, src.cbData))
        buf = ctypes.create_string_buffer(data, len(data))
        self.keep.append(buf)
        dst.cbData = len(data)
        dst.pbData = ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))
        return 1

    def CryptProtectData(self, src, _desc, _entropy, _res, _prompt, flags, dst):
        return self._run("protect", src, flags, dst)

    def CryptUnprotectData(self, src, _desc, _entropy, _res, _prompt, flags, dst):
        return self._run("unprotect", src, flags, dst)


@pytest.fixture
def dpapi(monkeypatch):
    crypt = FakeCrypt32()
    freed: list = []
    windll = SimpleNamespace(crypt32=crypt, kernel32=SimpleNamespace(LocalFree=freed.append))
    monkeypatch.setattr(ctypes, "windll", windll, raising=False)
    monkeypatch.setattr(timeline.sys, "platform", "win32")
    crypt.freed = freed
    return crypt


def test_blob_has_size_and_pointer_fields():
    blob = timeline._blob_cls()
    assert [name for name, _ in blob._fields_] == ["cbData", "pbData"]
    b = blob(3)
    assert b.cbData == 3 and not b.pbData


def test_dpapi_protect_and_unprotect_roundtrip(dpapi):
    data = "Discord: https://örnek.link/abc".encode()
    enc = timeline.protect(data)
    assert enc == fake_enc(data) and enc != data
    assert timeline.unprotect(enc) == data
    assert dpapi.calls == [("protect", 0x1), ("unprotect", 0x1)]  # CRYPTPROTECT_UI_FORBIDDEN, never a prompt
    assert len(dpapi.freed) == 2  # every Windows buffer is handed back with LocalFree


@pytest.mark.parametrize(
    "fn, msg", [(timeline.protect, "CryptProtectData"), (timeline.unprotect, "CryptUnprotectData")]
)
def test_dpapi_failure_raises_and_frees_nothing(dpapi, fn, msg):
    dpapi.ok = False
    with pytest.raises(OSError, match=msg):
        fn(b"x")
    assert dpapi.freed == []


def test_dpapi_empty_data(dpapi):
    assert timeline.unprotect(timeline.protect(b"")) == b""


def test_timeline_uses_dpapi_on_windows(dpapi, tmp_path):
    t = Timeline(tmp_path / "timeline.db")
    try:
        t.add("discord.exe", "Discord", "link https://example.com/x", ts=1000.0)
        assert t.search("example", now=1100.0)[0]["title"] == "Discord"
    finally:
        t.close()


# --------------------------------------------------------------------------------------------- search
def test_search_skips_rows_it_cannot_decrypt(tmp_path):
    def picky_dec(b: bytes) -> bytes:
        plain = fake_enc(b)
        if b"bozuk" in plain:
            raise ValueError("written under another account")
        return plain

    t = Timeline(tmp_path / "timeline.db", enc=fake_enc, dec=picky_dec)
    try:
        t.add("a.exe", "bozuk", "link", ts=1.0)
        t.add("a.exe", "sağlam", "link", ts=2.0)
        assert [r["title"] for r in t.search("link", now=10.0)] == ["sağlam"]
    finally:
        t.close()


def test_search_stops_at_limit(tl):
    for i in range(5):
        tl.add("a.exe", f"t{i}", "ortak kelime", ts=float(i))
    rows = tl.search("ortak", limit=2, now=10.0)
    assert [r["title"] for r in rows] == ["t4", "t3"]


def test_search_matches_words_in_the_title_only(tl):
    tl.add("a.exe", "Fatura Mart", "metin", ts=1.0)
    rows = tl.search("fatura", now=10.0)
    assert rows and rows[0]["snippet"] == "metin"


def test_search_with_empty_query_lists_newest(tl):
    tl.add("a.exe", "eski", "x", ts=1.0)
    tl.add("a.exe", "yeni", "y", ts=2.0)
    assert [r["title"] for r in tl.search("   ", now=10.0)] == ["yeni", "eski"]


def test_add_cuts_text_at_max(tl):
    tl.add("a.exe", "t", "a" * (timeline.MAX_TEXT + 500), ts=1.0)
    raw = tl._db.execute("SELECT text FROM shots").fetchone()[0]
    assert len(fake_enc(raw)) == timeline.MAX_TEXT


def test_prune_after_close_is_a_no_op(tmp_path):
    t = Timeline(tmp_path / "timeline.db", enc=fake_enc, dec=fake_enc)
    t.close()
    t.close()  # twice is fine
    assert t.prune(1, now=1e9) == 0


@pytest.mark.parametrize(
    "text, words, out",
    [
        ("kısa metin", ["metin"], "kısa metin"),
        ("x " * 200 + "hedef", ["hedef"], None),
        ("satır\n  bir\tiki", [], "satır bir iki"),
    ],
)
def test_snippet_shapes(text, words, out):
    s = timeline.snippet(text, words, width=40)
    if out is not None:
        assert s == out
    else:
        assert s.startswith("…") and "hedef" in s


# ----------------------------------------------------------------------------------------- foreground
class FakeUser32:
    def __init__(self, title="Discord - #genel", rect=(10, 20, 810, 620), ok=True):
        self.title, self.rect, self.ok = title, rect, ok

    def GetForegroundWindow(self):
        return 42

    def GetWindowTextW(self, hwnd, buf, n):
        assert hwnd == 42 and n == 512
        buf.value = self.title
        return len(self.title)

    def GetWindowRect(self, hwnd, ref):
        r = ref._obj
        r.left, r.top, r.right, r.bottom = self.rect
        return 1 if self.ok else 0


@pytest.fixture
def user32(monkeypatch):
    fake = FakeUser32()
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=fake), raising=False)
    monkeypatch.setattr("alice.core.monitors.foreground_process", lambda: "discord.exe")
    return fake


def test_foreground_reads_program_title_and_box(user32):
    assert timeline._foreground() == ("discord.exe", "Discord - #genel", (10, 20, 800, 600))


@pytest.mark.parametrize("rect", [(0, 0, 40, 600), (0, 0, 600, 40)])
def test_foreground_tiny_window_has_no_box(user32, rect):
    user32.rect = rect
    assert timeline._foreground()[2] is None


def test_foreground_rect_failure_has_no_box(user32):
    user32.ok = False
    assert timeline._foreground()[2] is None


def test_foreground_without_process_name(user32, monkeypatch):
    monkeypatch.setattr("alice.core.monitors.foreground_process", lambda: None)
    assert timeline._foreground()[0] == ""


def test_rect_struct_is_the_windows_one():
    r = wintypes.RECT()
    assert (r.left, r.top, r.right, r.bottom) == (0, 0, 0, 0)


# ----------------------------------------------------------------------------------------------- grab
def test_grab_captures_the_window_box(monkeypatch):
    seen: dict = {}

    class Sct:
        def grab(self, area):
            seen["area"] = area
            return SimpleNamespace(size=(2, 1), rgb=b"\xff\x00\x00\x00\xff\x00")

    @contextmanager
    def capture():
        seen["opened"] = True
        yield Sct()
        seen["closed"] = True

    monkeypatch.setattr("alice.tools.imaging.screen_capture", capture)
    monkeypatch.setattr("alice.tools.computer._dpi_aware", lambda: seen.setdefault("dpi", True))
    img = timeline._grab((5, 6, 2, 1))
    assert seen == {"dpi": True, "opened": True, "closed": True, "area": {"left": 5, "top": 6, "width": 2, "height": 1}}
    assert img.size == (2, 1) and img.getpixel((0, 0)) == (255, 0, 0) and img.getpixel((1, 0)) == (0, 255, 0)


# -------------------------------------------------------------------------------------------- recorder
def solid(v: int) -> Image.Image:
    return Image.new("RGB", (128, 72), (v, v, v))


def make_rec(tl, **kw):
    kw.setdefault("foreground", lambda: ("notepad.exe", "Not", (0, 0, 128, 72)))
    kw.setdefault("ocr", lambda img: [("metin", None)])
    cfg = kw.pop("cfg", {})
    return Recorder(tl, cfg, **kw)


def test_step_prunes_once_an_hour(tl):
    tl.add("a.exe", "t", "eski", ts=0.0)
    rec = make_rec(tl, cfg={"keep_days": 1}, grab=lambda box: solid(0))
    day = 86400.0
    rec.step(now=day * 3)
    assert tl.count() == 1  # the old row went, the new frame was saved
    tl.add("a.exe", "t", "eski2", ts=0.0)
    rec.step(now=day * 3 + 60)
    assert tl.count() == 2  # within the hour: not pruned again
    rec.step(now=day * 3 + 3601)
    assert tl.count() == 1


def test_step_uses_default_keep_days(tl):
    tl.add("a.exe", "t", "eski", ts=0.0)
    tl.add("a.exe", "t", "yakın", ts=86400 * 29.0)
    make_rec(tl, grab=lambda box: solid(0), ocr=lambda img: []).step(now=86400 * 31.0)
    assert tl.count() == 1


def test_step_falls_back_to_reflex_ocr(tl, monkeypatch):
    seen = []
    monkeypatch.setattr("alice.reflex.perceive.ocr_image", lambda img: seen.append(img.size) or [("ekran", (0, 0))])
    rec = make_rec(tl, grab=lambda box: solid(10), ocr=None)
    assert rec.step(now=10.0) is True and seen == [(128, 72)]
    assert tl.search("ekran", now=20.0)[0]["app"] == "notepad.exe"


def test_step_skips_quiet_mode(tl):
    rec = make_rec(tl, mode=lambda: "quiet", grab=lambda box: pytest.fail("no grab in quiet mode"))
    assert rec.step(now=10.0) is False


def test_step_skips_same_text_on_a_changed_screen(tl):
    frames = iter([solid(0), solid(255)])
    rec = make_rec(tl, grab=lambda box: next(frames))
    assert rec.step(now=10.0) is True
    assert rec.step(now=20.0) is False and rec.saved == 1


def test_step_skips_empty_ocr(tl):
    rec = make_rec(tl, grab=lambda box: solid(0), ocr=lambda img: [("  ", None)])
    assert rec.step(now=10.0) is False and tl.count() == 0


def test_run_keeps_going_after_a_bad_frame(tl, monkeypatch):
    calls = []
    rec = make_rec(tl, cfg={"every": 1})

    class Stop:
        def __init__(self):
            self.waits = []

        def wait(self, every):
            self.waits.append(every)
            return len(self.waits) > 3

        def set(self):
            pass

    def step():
        calls.append(1)
        raise RuntimeError("screen locked")

    rec._stop = Stop()
    monkeypatch.setattr(rec, "step", step)
    rec.run()
    assert calls == [1, 1, 1]
    assert rec._stop.waits == [5.0] * 4  # never faster than every 5 seconds


def test_run_uses_configured_interval(tl):
    rec = make_rec(tl, cfg={"every": 45})
    waits = []
    rec._stop = SimpleNamespace(wait=lambda s: waits.append(s) or True, set=lambda: None)
    rec.run()
    assert waits == [45.0]


def test_start_and_stop_real_thread(tl):
    rec = make_rec(tl, cfg={"every": 3600})
    assert rec.start() is rec and rec._thread is not None and rec._thread.name == "alice-timeline"
    rec.stop(timeout=5)
    assert not rec._thread.is_alive() and tl._closed


def test_stop_without_start_closes_timeline(tl):
    rec = make_rec(tl)
    rec.stop()
    assert tl._closed


def test_stop_from_the_recorder_thread_does_not_join_itself(tl):
    rec = make_rec(tl)
    rec._thread = threading.current_thread()
    rec.stop(timeout=0.01)
    assert tl._closed


def test_stop_survives_a_close_error(tl):
    class Broken:
        def close(self):
            raise RuntimeError("disk gone")

    make_rec(tl).__class__(Broken(), {}).stop()  # no exception


# -------------------------------------------------------------------------------------------- fmt
def test_fmt_cuts_long_titles():
    out = timeline.fmt([{"ts": 0.0, "app": "app", "title": "x" * 100, "snippet": "s"}])
    assert out.count("x") == 60 and out.endswith("\n  s")
