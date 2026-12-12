"""design_check: the file walk, the per-rule counters, the Turkish case folding and the vision helpers."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import design_check as dc


def _site(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def _rules(root: Path) -> dict[str, dc.Hit]:
    return {h.rule: h for h in dc.lint(root)}


# ------------------------------------------------------------------------------- file walk
@pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symlinks")
def test_linked_folder_back_up_the_tree_is_not_walked(tmp_path):
    _site(tmp_path, {"index.html": "<p>x</p>"})
    try:
        os.symlink(".", tmp_path / "self", target_is_directory=True)
    except OSError:
        pytest.skip("symlinks not allowed here")
    # Before: index.html came back once per level ("self/self/.../index.html"), about 40 times.
    assert dc._files(tmp_path) == [tmp_path / "index.html"]


def test_file_limit_holds_inside_one_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(dc, "MAX_FILES", 5)
    for i in range(12):
        (tmp_path / f"p{i:02}.css").write_text("a{}", encoding="utf-8")
    assert len(dc._files(tmp_path)) == 5


def test_walk_keeps_site_files_and_skips_the_rest(tmp_path):
    _site(tmp_path, {"a.html": "", "b.CSS": "", "c.svelte": "", "notes.txt": "", "img.png": "",
                     "src/d.tsx": "", "build/e.html": "", ".cache/f.css": ""})
    names = sorted(p.relative_to(tmp_path).as_posix() for p in dc._files(tmp_path))
    assert names == ["a.html", "b.CSS", "c.svelte", "src/d.tsx"]


def test_unreadable_folder_is_skipped(tmp_path, monkeypatch):
    _site(tmp_path, {"a.html": "", "locked/b.html": ""})
    real = Path.iterdir

    def iterdir(self):
        if self.name == "locked":
            raise PermissionError("no")
        return real(self)

    monkeypatch.setattr(Path, "iterdir", iterdir)
    assert dc._files(tmp_path) == [tmp_path / "a.html"]


def test_missing_root_gives_nothing(tmp_path):
    assert dc._files(tmp_path / "nope") == [] and dc.lint(tmp_path / "nope") == []


# ------------------------------------------------------------------------------- Turkish case folding
def test_upper_case_turkish_slogans_are_counted(tmp_path):
    _site(tmp_path, {"index.html": "<h1>GELECEĞİ ŞEKİLLENDİRİYORUZ</h1><p>YENİ NESİL</p><p>İNOVASYON</p>"
                                   "<p>SINIRLARI ZORLA</p>"})
    hit = _rules(tmp_path)["buzzwords"]
    # Before: str.lower() made "İ" two characters, so none of these matched.
    assert hit.count == 4
    assert any("YENİ NESİL" in e for e in hit.examples)


def test_examples_come_from_the_right_place_after_dotted_capitals(tmp_path):
    _site(tmp_path, {"index.html": "<p>" + "İ" * 20 + " alpha</p><p>eşsiz bir</p><p>kusursuz iki</p>"
                                   "<p>vizyoner üç</p>"})
    hit = _rules(tmp_path)["buzzwords"]
    assert hit.count == 3
    # Before: every example after the capitals was cut 20 characters too late, so the words lost the text before
    # them ("kusursuz iki vizyoner üç") and their own context drifted towards the next word.
    for word, example in zip(("kusursuz", "eşsiz", "vizyoner"), hit.examples):  # BUZZWORDS order
        assert example.index(word) > len("index.html: ") + 5, example


def test_fold_keeps_length_and_matches_both_i_letters():
    text = "İSTANBUL ıIiİ ẞtraße Ǆ"
    out = dc._fold(text)
    assert len(out) == len(text)
    assert out.startswith("istanbul iiii")
    assert dc._fold("SEAMLESS cutting-edge") == "seamless cutting-edge"


# ------------------------------------------------------------------------------- rules
def test_style_rules_counted_in_css_and_inline_styles(tmp_path):
    css = ("h1{background-clip:text} .card{backdrop-filter: blur(8px)} .n{backdrop-filter:blur(2px)}"
           "body{background:repeating-linear-gradient(0deg,#000,#111)} .s{background:url(scanline.png)}")
    page = '<style>.a{box-shadow:0 0 30px #0ff} .b{text-shadow: 0px 0px 12px red}</style><div style="x:1"></div>'
    _site(tmp_path, {"site.css": css, "index.html": page})
    rules = _rules(tmp_path)
    assert {"gradient_text", "glass", "techno_bg", "glow"} <= set(rules)
    assert rules["glass"].count == 2 and rules["glow"].count == 2


def test_js_files_do_not_count_as_styles(tmp_path):
    js = "el.style.cssText = 'backdrop-filter: blur(4px)'; x = 'backdrop-filter: blur(1px)';"
    _site(tmp_path, {"app.js": js})
    assert "glass" not in _rules(tmp_path)


def test_counter_animation_makes_two_stats_a_pattern(tmp_path):
    _site(tmp_path, {"index.html": "<p>640+ sistem</p><p>120+ ülke</p>"})
    assert "stat_counters" not in _rules(tmp_path)  # two numbers alone are under the threshold
    _site(tmp_path, {"count.js": "document.querySelectorAll('[data-count]').forEach(animateCount)"})
    hit = _rules(tmp_path)["stat_counters"]
    assert hit.count == 4


def test_counter_script_without_numbers_adds_nothing(tmp_path):
    _site(tmp_path, {"count.js": "countUp()", "index.html": "<p>plain</p>"})
    assert "stat_counters" not in _rules(tmp_path)


def test_emoji_and_ticker(tmp_path):
    _site(tmp_path, {"index.html": '<p>🚀 hızlı</p><p>⚡ güçlü</p><div class="ticker">x</div><marquee>y</marquee>'})
    rules = _rules(tmp_path)
    assert rules["emoji"].count == 2 and rules["ticker"].count == 2


def test_uppercase_and_mono_need_many_places(tmp_path):
    css = "".join(f".u{i}{{text-transform:uppercase}}" for i in range(9)) + \
        "".join(f".m{i}{{font-family:'JetBrains Mono', monospace}}" for i in range(5))
    _site(tmp_path, {"a.css": css})
    rules = _rules(tmp_path)
    assert "uppercase" not in rules and rules["mono_font"].count == 5


def test_big_and_unreadable_files_are_skipped(tmp_path, monkeypatch):
    _site(tmp_path, {"big.css": "h1{background-clip:text}" * 3, "ok.css": "h1{background-clip:text}",
                     "bad.css": "h1{background-clip:text}"})
    monkeypatch.setattr(dc, "MAX_BYTES", 40)
    real = Path.read_text

    def read_text(self, *a, **k):
        if self.name == "bad.css":
            raise OSError("gone")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read_text)
    hit = _rules(tmp_path)["gradient_text"]
    assert hit.count == 1 and hit.examples[0].startswith("ok.css")


def test_results_sorted_by_count_and_as_dicts(tmp_path):
    _site(tmp_path, {"a.css": "h1{background-clip:text}" + ".g{backdrop-filter:blur(1px)}" * 3})
    hits = dc.lint(tmp_path)
    assert [h.rule for h in hits] == ["glass", "gradient_text"]
    rows = dc.as_dicts(hits)
    assert rows[0]["rule"] == "glass" and rows[0]["count"] == 3 and rows[0]["fix"] == dc.RULES["glass"][1]
    assert set(rows[1]) == {"rule", "title", "count", "examples", "fix"}


def test_hit_keeps_four_unique_examples():
    h = dc.Hit("r", "t", "f")
    for s in ["a", "a", "b  \n c", "d", "e", "f"]:
        h.add("x.html", s)
    h.add("y.css", "   ")
    assert h.count == 7 and h.examples == ["x.html: a", "x.html: b c", "x.html: d", "x.html: e"]
    assert dc.report([]) == "" and dc.report([h], limit=0) == ""


# ------------------------------------------------------------------------------- vision helpers
class Router:
    def __init__(self, text="ok", fail=False):
        self.role_overrides: dict = {}
        self.text, self.fail, self.calls = text, fail, []

    def chat(self, role, messages, **kw):
        self.calls.append((role, self.role_overrides.get(role), messages, kw))
        if self.fail:
            raise RuntimeError("no vision")
        return SimpleNamespace(text=self.text)


@pytest.fixture
def chain(monkeypatch):
    from alice.providers import picker

    box = {"chain": ["g:v"]}

    def chain_for(router, domain, fallback="brain"):
        if isinstance(box["chain"], Exception):
            raise box["chain"]
        return box["chain"]

    monkeypatch.setattr(picker, "chain_for", chain_for)
    return box


def test_vision_chat_needs_images_and_a_router(chain):
    r = Router()
    assert dc._vision_chat(r, "t", []) == "" and dc._vision_chat(None, "t", ["AA"]) == ""
    assert r.calls == []


def test_vision_chat_without_a_chain(chain):
    r = Router()
    chain["chain"] = []
    assert dc._vision_chat(r, "t", ["AA"]) == ""
    chain["chain"] = RuntimeError("bad config")
    assert dc._vision_chat(r, "t", ["AA"]) == ""
    assert r.calls == [] and r.role_overrides == {}


def test_vision_chat_error_leaves_no_override(chain):
    r = Router(fail=True)
    assert dc._vision_chat(r, "t", ["AA"]) == ""
    assert len(r.calls) == 1 and r.calls[0][1] == ["g:v"] and r.role_overrides == {}


def test_vision_chat_strips_and_tolerates_empty_text(chain):
    assert dc._vision_chat(Router(text="  fine \n"), "t", ["AA"]) == "fine"
    assert dc._vision_chat(Router(text=None), "t", ["AA"]) == ""


def test_study_sends_url_goal_note_and_all_shots(chain):
    r = Router(text="1. Sakin")
    out = dc.study(r, {"masaüstü": "AA", "uzun": "BB"}, "https://example.org", "x" * 900, note="başlıklar")
    role, _chain, messages, kw = r.calls[0]
    parts = messages[0]["content"]
    assert out == "1. Sakin" and kw["max_tokens"] == 1800
    # The whole prompt is compared, so the address, the views, the goal cut at 600 and the note are all checked.
    assert parts[0]["text"] == dc.STUDY_PROMPT.format(url="https://example.org", views="masaüstü, uzun", goal="x" * 600,
                                                      note="Look especially at: başlıklar\n")
    assert [p["image_url"]["url"] for p in parts[1:]] == ["data:image/png;base64,AA", "data:image/png;base64,BB"]
    dc.study(r, {"m": "AA"}, "u", "g", note="  ")
    assert "Look especially" not in r.calls[1][2][0]["content"][0]["text"]


def test_critique_compares_with_two_references_at_most(chain):
    r = Router(text="İlk izlenim")
    out = dc.critique(r, {"masaüstü": "AA"}, "g", refs={"ref1": "R1", "ref2": "R2", "ref3": "R3"})
    parts = r.calls[0][2][0]["content"]
    assert out == "İlk izlenim"
    assert "(ref1, ref2)" in parts[0]["text"] and "ref3" not in parts[0]["text"]
    assert len(parts) == 4 and parts[-1]["image_url"]["url"].endswith("R2")
    assert "Summary of the design direction" not in parts[0]["text"]
