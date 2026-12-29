"""Renaming a note on the Memory page (alice/kasa.py), without installing a vault."""

from __future__ import annotations

from alice import kasa


def test_a_note_can_be_renamed_to_change_only_its_capitals(monkeypatch):
    monkeypatch.setattr(kasa, "cli", lambda *a, **k: (0, ""))
    kasa.vault_dir().mkdir(parents=True, exist_ok=True)
    (kasa.vault_dir() / "plan.md").write_text("x", encoding="utf-8")
    assert kasa.rename_note("plan.md", "Plan.md")["path"] == "Plan.md"
    assert [p.name for p in kasa.vault_dir().glob("*.md")] == ["Plan.md"]
