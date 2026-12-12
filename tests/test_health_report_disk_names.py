"""Disk keys are pc.disk.<mount>.percent, and a mount segment may hold dots on Linux and macOS
(/mnt/data.vol becomes mnt_data.vol). The health report cut the name at the first dot, so it showed the wrong disk
and two such disks collapsed into one problem."""

from __future__ import annotations

from datetime import datetime

from alice import health_report as hr
from alice.core.store import Store


def _collect(store):
    now = datetime(2026, 10, 20, 10).timestamp()
    return hr.collect(None, store, now=now, doctor_checks=lambda: [], usage={}), now


def test_disk_name_keeps_dots_and_two_disks_stay_apart():
    store = Store(":memory:")
    _, now = _collect(store)
    store.add("pc.disk.media_usb.1.percent", 95.0, ts=now - 60)
    store.add("pc.disk.media_usb.2.percent", 97.0, ts=now - 60)
    found, _ = _collect(store)
    assert found == {"disk:MEDIA_USB.1": "MEDIA_USB.1: the disk is 95% full",
                     "disk:MEDIA_USB.2": "MEDIA_USB.2: the disk is 97% full"}


def test_plain_drive_letter_is_unchanged():
    store = Store(":memory:")
    _, now = _collect(store)
    store.add("pc.disk.c.percent", 92.0, ts=now - 60)
    found, _ = _collect(store)
    assert found == {"disk:C": "C: the disk is 92% full"}
