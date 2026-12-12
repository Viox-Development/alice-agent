"""Reflex perception: merging OCR into controls, the OCR engines (Windows OCR and Tesseract) and image change.

Windows OCR runs everywhere through fake winrt modules, and Tesseract through a fake command runner, so no OCR
engine, screen or real image of the user's desktop is involved."""

from __future__ import annotations

import asyncio
import sys
import types
from types import SimpleNamespace

import pytest
from PIL import Image

from alice.reflex import perceive
from alice.reflex.perceive import Item, TesseractEngine, build_items


def ax(role, label, rect, editable=False):
    return Item("", "ax", role, label, rect, "", editable)


# ------------------------------------------------------------------ build_items


def test_ocr_text_inside_an_unnamed_control_becomes_its_label():
    field = ax("Edit", "", (0.1, 0.1, 0.5, 0.2), editable=True)
    items = build_items([field], [("hello world", (0.12, 0.12, 0.3, 0.18))], goal="")
    assert [(i.label, i.source) for i in items] == [("hello world", "ax+ocr")]


def test_a_repeated_name_without_a_position_gets_no_row_context():
    items = build_items([ax("Button", "Delete", None), ax("Button", "Delete", (0.1, 0.5, 0.2, 0.55)),
                         ax("Text", "Invoice 14", (0.3, 0.5, 0.5, 0.55))], [], goal="")
    by_rect = {i.rect: i.context for i in items if i.label == "Delete"}
    assert by_rect == {None: "", (0.1, 0.5, 0.2, 0.55): "in the row of 'Invoice 14'"}


# ------------------------------------------------------------------ OCR engines


@pytest.fixture
def fresh_engine(monkeypatch):
    """No engine chosen yet (the module caches the engine and its failure)."""
    monkeypatch.setattr(perceive, "_ocr_engine", None)
    monkeypatch.setattr(perceive, "_ocr_error", "")


class WinRect:
    def __init__(self, x, y, w, h):
        self.x, self.y, self.width, self.height = x, y, w, h


class FakeOcrEngine:
    max_image_dimension = 0  # set by the test
    made: object = "engine"
    seen: list = []

    @classmethod
    def try_create_from_user_profile_languages(cls):
        return None if cls.made is None else cls()

    def recognize_async(self, bmp):
        FakeOcrEngine.seen.append(bmp)

        async def run():
            word = SimpleNamespace(text="Save", bounding_rect=WinRect(10, 20, 30, 8))
            word2 = SimpleNamespace(text="As", bounding_rect=WinRect(45, 18, 12, 10))
            return SimpleNamespace(lines=[SimpleNamespace(text="Save As", words=[word, word2]),
                                          SimpleNamespace(text="", words=[])])

        return run()


@pytest.fixture
def winrt(monkeypatch, fresh_engine):
    """Fake winrt modules on a faked Windows."""
    monkeypatch.setattr(sys, "platform", "win32")
    FakeOcrEngine.made, FakeOcrEngine.max_image_dimension, FakeOcrEngine.seen = "engine", 0, []

    class DataWriter:
        def write_bytes(self, data):
            self.data = data

        def detach_buffer(self):
            return self.data

    class SoftwareBitmap:
        @staticmethod
        def create_copy_from_buffer(buf, fmt, w, h, alpha):
            assert len(buf) == w * h * 4 and fmt == "RGBA8" and alpha == "PREMULTIPLIED"
            return SimpleNamespace(size=(w, h))

    mods = {
        "winrt": types.ModuleType("winrt"),
        "winrt.windows": types.ModuleType("winrt.windows"),
        "winrt.windows.media": types.ModuleType("winrt.windows.media"),
        "winrt.windows.media.ocr": types.ModuleType("winrt.windows.media.ocr"),
        "winrt.windows.graphics": types.ModuleType("winrt.windows.graphics"),
        "winrt.windows.graphics.imaging": types.ModuleType("winrt.windows.graphics.imaging"),
        "winrt.windows.storage": types.ModuleType("winrt.windows.storage"),
        "winrt.windows.storage.streams": types.ModuleType("winrt.windows.storage.streams"),
    }
    mods["winrt.windows.media.ocr"].OcrEngine = FakeOcrEngine
    imaging = mods["winrt.windows.graphics.imaging"]
    imaging.SoftwareBitmap = SoftwareBitmap
    imaging.BitmapPixelFormat = SimpleNamespace(RGBA8="RGBA8")
    imaging.BitmapAlphaMode = SimpleNamespace(PREMULTIPLIED="PREMULTIPLIED")
    mods["winrt.windows.storage.streams"].DataWriter = DataWriter
    for name, mod in mods.items():
        monkeypatch.setitem(sys.modules, name, mod)
    return FakeOcrEngine


def test_windows_ocr_reads_lines_with_their_boxes(winrt):
    assert perceive.ocr_available() == (True, "")
    lines = perceive.ocr_image(Image.new("RGB", (100, 50)))
    assert lines == [("Save As", (0.1, 0.36, 0.57, 0.56))]  # the empty line is skipped
    assert perceive.ocr_words(Image.new("RGB", (100, 50))) == [("Save", (10, 20, 30, 8)), ("As", (45, 18, 12, 10))]


def test_windows_ocr_shrinks_a_wide_window_and_scales_the_boxes_back(winrt):
    winrt.max_image_dimension = 50  # the engine reads at most 50 px: the 200 px window is read at half size
    out = perceive._recognize_windows(Image.new("RGB", (200, 100)))
    assert winrt.seen[0].size == (50, 25)
    assert out == [("Save As", (40, 72, 188, 40))]  # x 10/0.25: boxes are in the window's own pixels again


def test_windows_without_an_ocr_language_says_how_to_add_one(winrt):
    winrt.made = None
    ok, why = perceive.ocr_available()
    assert not ok and "OCR language" in why
    with pytest.raises(RuntimeError, match="OCR language"):  # the failure is remembered, not retried
        perceive._engine()


def test_windows_without_the_ocr_package_names_the_install_command(monkeypatch, fresh_engine):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winrt.windows.media.ocr", None)  # import fails
    from alice import deps

    monkeypatch.setattr(deps, "install_command", lambda extra: "pip install winrt-Windows.Media.Ocr")
    ok, why = perceive.ocr_available()
    assert not ok and why.endswith("pip install winrt-Windows.Media.Ocr")


def test_wait_inside_a_running_event_loop_uses_a_thread():
    async def answer():
        return 42

    async def caller():
        return perceive._wait(answer())

    assert asyncio.run(caller()) == 42
    assert perceive._wait(answer()) == 42


TSV = ("level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
       "5\t1\t1\t1\t1\t1\t10\t20\t30\t8\t96\tSave\n"
       "5\t1\t1\t1\t1\t2\t45\t18\t12\t10\t95\tAs\n")


class Run:
    def __init__(self, langs="List of available languages (2):\neng\ntur\n", rc=0, fail_langs=False):
        self.langs, self.rc, self.fail_langs, self.calls = langs, rc, fail_langs, []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        if "--list-langs" in cmd:
            if self.fail_langs:
                raise OSError("tesseract crashed")
            return SimpleNamespace(stdout=self.langs, returncode=0)
        return SimpleNamespace(stdout=TSV.encode(), stderr=b"Error opening data file", returncode=self.rc)


def test_tesseract_uses_english_when_it_cannot_list_its_languages():
    run = Run(fail_langs=True)
    eng = TesseractEngine("tesseract", run=run)
    assert eng.langs() == "eng"
    assert eng.words(Image.new("RGB", (100, 50))) == [("Save", (10, 20, 30, 8)), ("As", (45, 18, 12, 10))]
    assert run.calls[-1][-3:] == ["-l", "eng", "tsv"]


def test_tesseract_failure_carries_its_message():
    eng = TesseractEngine("tesseract", run=Run(rc=1))
    with pytest.raises(RuntimeError, match="tesseract failed: Error opening data file"):
        eng.lines(Image.new("RGB", (10, 10)))


def test_ocr_off_windows_uses_tesseract(monkeypatch, fresh_engine):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/tesseract")
    assert perceive.ocr_available() == (True, "")
    eng = perceive._engine()
    assert isinstance(eng, TesseractEngine) and eng.exe == "/usr/bin/tesseract"
    eng.run = Run()
    assert perceive.ocr_words(Image.new("RGB", (100, 50)))[0] == ("Save", (10, 20, 30, 8))
    assert perceive._recognize_windows(Image.new("RGB", (100, 50))) == [("Save As", (10, 18, 47, 10))]


# ------------------------------------------------------------------ image change


def test_image_of_another_size_counts_as_changed():
    assert perceive.image_changed(Image.new("RGB", (10, 10)), Image.new("RGB", (20, 10))) is True
    assert perceive.image_changed(None, Image.new("RGB", (10, 10))) is False
