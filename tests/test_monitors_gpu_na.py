"""nvidia-smi prints "[N/A]" or "[Not Supported]" for single fields on laptop and older cards: only that row may go missing."""

from __future__ import annotations

import pytest

from alice.core import monitors


@pytest.fixture
def gpu(monkeypatch):
    out = {}
    monkeypatch.setattr(monitors, "_run", lambda cmd, timeout=5: out.get("text"))
    monkeypatch.setattr(monitors.shutil, "which", lambda name: None)
    mon = monitors.PCMonitor()
    mon._nvidia = "nvidia-smi"

    def read(text):
        out["text"] = text
        return dict((name, value) for name, value, _ in mon._gpu())

    return read


def test_missing_temperature_keeps_util_and_memory(gpu):
    assert gpu("[N/A], 12, 1024, 4096\n") == {"pc.gpu.util": 12.0, "pc.gpu.mem_percent": 25.0}


def test_unsupported_utilization_keeps_the_rest(gpu):
    assert gpu("55, [Not Supported], 1024, 4096\n") == {"pc.gpu.temp": 55.0, "pc.gpu.mem_percent": 25.0}


@pytest.mark.parametrize("line", ["55, 12, [N/A], 4096", "55, 12, 1024, [N/A]"])
def test_memory_percent_needs_both_used_and_total(gpu, line):
    assert gpu(line) == {"pc.gpu.temp": 55.0, "pc.gpu.util": 12.0}


def test_all_fields_missing_gives_no_rows(gpu):
    assert gpu("[N/A], [N/A], [N/A], [N/A]") == {}


@pytest.mark.parametrize("bad", ["nan", "inf", "", "abc"])
def test_non_numbers_count_as_missing(gpu, bad):
    assert gpu(f"{bad}, 12, 1024, 4096") == {"pc.gpu.util": 12.0, "pc.gpu.mem_percent": 25.0}


def test_full_output_still_parses(gpu):
    assert gpu("65, 37, 2048, 8192\n") == {"pc.gpu.temp": 65.0, "pc.gpu.util": 37.0, "pc.gpu.mem_percent": 25.0}


@pytest.mark.parametrize("text", [None, "", "1, 2, 3", "1, 2, 3, 4, 5"])
def test_wrong_shape_still_gives_nothing(gpu, text):
    assert gpu(text) == {}


def test_zero_total_memory_still_reads_zero(gpu):
    assert gpu("[N/A], 0, 0, 0")["pc.gpu.mem_percent"] == 0.0
