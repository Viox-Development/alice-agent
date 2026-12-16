"""#1095: the numbers on Settings > Assistant take a value of your own as well as the presets. The server keeps
accepting only what it knows: the presets, or a whole number inside the setting's range."""

import json
import re
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from alice.app.server import STATIC, AppState


@pytest.fixture
def state(monkeypatch):
    written: list[tuple] = []
    monkeypatch.setattr("alice.config.set_config_value", lambda *a: written.append(a))
    fake = SimpleNamespace(
        cfg=SimpleNamespace(data={}),
        ASSISTANT_SETTINGS=AppState.ASSISTANT_SETTINGS,
        ASSISTANT_RANGES=AppState.ASSISTANT_RANGES,
        written=written,
    )
    return fake


def put(state, section, key, value):
    return AppState.assistant_set(state, section, key, value)  # type: ignore[arg-type]


def test_presets_still_go_through(state):
    assert put(state, "agent", "max_steps", 150)
    assert put(state, "agent", "turn_token_budget", 0)
    assert put(state, "agent", "sandbox", "auto")
    assert put(state, "buddy", "enabled", False)
    assert state.cfg.data["agent"]["max_steps"] == 150


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("agent", "max_steps", 120),
        ("agent", "session_max_steps", 1000),
        ("agent", "turn_token_budget", 750_000),
        ("greeting", "away_minutes", 45),
    ],
)
def test_a_whole_number_inside_the_range_is_saved(state, section, key, value):
    assert put(state, section, key, value)
    assert state.cfg.data[section][key] == value
    assert state.written[-1] == (section, key, value)


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("agent", "max_steps", 5),
        ("agent", "max_steps", 100_000),
        ("agent", "max_steps", 120.5),
        ("agent", "max_steps", "120"),
        ("agent", "max_steps", True),
        ("greeting", "away_minutes", 0),
        ("agent", "turn_token_budget", 1),
        ("agent", "sandbox", "maybe"),
        ("buddy", "enabled", 1),
        ("nope", "x", 1),
    ],
)
def test_anything_else_is_refused(state, section, key, value):
    assert not put(state, section, key, value)
    assert not state.written


def test_every_range_belongs_to_a_number_setting_and_holds_its_presets():
    for (section, key), (low, high) in AppState.ASSISTANT_RANGES.items():
        presets = AppState.ASSISTANT_SETTINGS[(section, key)]
        assert all(type(p) is int for p in presets)
        assert all(p == 0 or low <= p <= high for p in presets), (section, key)


# every settings page: the numbers are on the page they belong to (notifications, KAIROS, the core)
PAGE = "\n".join(p.read_text(encoding="utf-8") for p in sorted(STATIC.glob("settings-*.js")))
KIT = (STATIC / "settings.js").read_text(encoding="utf-8")


def test_the_page_offers_the_same_ranges_as_the_server():
    # the numbers are on the pages they belong to (#1154): the limits on Permissions and safety, the time away on Voice
    for (section, key), (low, high) in AppState.ASSISTANT_RANGES.items():
        m = re.search(rf'sxOwn\(\w+, "{section}", "{key}", .*?\]\], (\d+), (\d+), (\d+)\)', PAGE, re.S)
        assert m, key
        assert (int(m.group(2)), int(m.group(3))) == (low, high), key
        # every preset the page offers is one the server takes
        presets = re.findall(r'\["(\d+)", ', m.group(0))
        allowed = AppState.ASSISTANT_SETTINGS[(section, key)]
        assert presets and all(int(x) in allowed for x in presets), key


NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_a_value_of_your_own_is_saved_only_when_it_fits():
    def part(start, end):
        i = KIT.index(start)
        return KIT[i : KIT.index(end, i) + len(end)]

    code = (
        """
class El {
  constructor(tag, cls, text) { this.tag = tag; this.className = cls || ""; this.attrs = {}; this.children = []; this.listeners = {};
    this.textContent = text || ""; this.hidden = false; this.value = ""; this.dataset = {}; this.tabIndex = 0; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  removeAttribute(k) { delete this.attrs[k]; }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k in this.attrs; }
  addEventListener(t, f) { this.listeners[t] = f; }
  appendChild(c) { this.children.push(c); return c; }
  append(...c) { this.children.push(...c); }
  focus() {}
}
function el(tag, cls, text) { return new El(tag, cls, text); }
function _(s, v) { return v ? s.replace(/\\{(\\w+)\\}/g, (m, k) => v[k]) : s; }
"""
        + part("function sxText(", "\n")
        + part("function sxOptions(options, value, onPick, label, o) {", "\n  return g;\n}")
        + part("function sxNumber(presets, value, onPick, o) {", "\n  return wrap;\n}")
        + """
const got = [];
const w = sxNumber([["80", "80"], ["150", "150"]], "120", (v) => got.push(v), { label: "Step limit", min: 10, max: 2000 });
const [opts, field] = w.children;
const radios = opts.children;
const out = { startOwn: radios.map((r) => r.attrs["aria-checked"]), shown: !field.hidden, value: field.value,
  label: opts.attrs["aria-label"], fieldLabel: field.attrs["aria-label"] };
field.value = "5"; field.listeners.change();
out.bad = field.attrs["aria-invalid"];
field.value = "12.5"; field.listeners.change();
field.value = "300"; field.listeners.change();
out.ok = field.attrs["aria-invalid"] || "none";
radios[1].listeners.click();
out.afterPreset = field.hidden;
const w2 = sxNumber([["80", "80"], ["150", "150"]], "80", (v) => got.push(v), { label: "x", min: 10, max: 2000 });
out.presetHidden = w2.children[1].hidden;
w2.children[0].children[2].listeners.click();
out.ownOpens = !w2.children[1].hidden;
out.got = got;
console.log(JSON.stringify(out));
"""
    )
    r = subprocess.run([str(NODE), "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    o = json.loads(r.stdout)
    assert o["startOwn"] == ["false", "false", "true"] and o["shown"] and o["value"] == "120"
    assert o["label"] == "Step limit" and o["fieldLabel"] == "Step limit: a value of your own"
    assert o["bad"] == "true" and o["ok"] == "none"
    assert o["afterPreset"] is True and o["presetHidden"] is True and o["ownOpens"] is True
    # 5 and 12.5 are refused, 300 is saved, then the preset 150
    assert o["got"] == ["300", "150"]


def test_kairos_codes_are_put_in_words():
    # alice/kairos.py view() returns codes; the page turns each one into words
    reason = PAGE[PAGE.index("function kairosReason(") : PAGE.index("function kairosWake(")]
    for code in ("quiet_hours", "daily_limit", "token_limit", "mode:"):
        assert f'"{code}"' in reason, code
    wake = PAGE[PAGE.index("function kairosWake(") : PAGE.index("function kairosBlock(")]
    for code in ("scheduled", "signal", "forced", "timeout", "token_limit", "stuck", "error:"):
        assert code in wake, code
    block = PAGE[PAGE.index("function kairosBlock(") : PAGE.index("SX_DRAW.kairos = async")]
    for field in ("k.core_running", "k.running", "k.last", "k.daily_wakes", "k.daily_tokens", 'r.reason === "off"',
                  "k.forced"):
        assert field in block, field
    # where it looks is a switch per source now, saved in [kairos] sources (#1158)
    page = PAGE[PAGE.index("SX_DRAW.kairos = async") : PAGE.index("SX_DRAW.permissions = async")]
    assert 'sxSubset(v, "kairos", "sources"' in page


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_a_quiet_kairos_look_reads_as_words_not_a_blank_row():
    fn = PAGE[PAGE.index("function kairosWake(") :]
    fn = fn[: fn.index("\n}\n") + 3]
    code = (
        'function _(s, v) { return v ? s.replace(/\\{(\\w+)\\}/g, (m, k) => v[k]) : s; }\n'
        'const decimal = (n) => String(n);\n'
        + KIT[KIT.index("const sxTok = ") : KIT.index("\n", KIT.index("const sxTok = "))] + "\n" + fn + """
console.log(JSON.stringify([
  kairosWake({ reason: "scheduled", summary: "", error: null, signals: 0, tokens: 420, sleep: 30, notified: [] }),
  kairosWake({ reason: "signal", summary: "", error: null, signals: 3, notified: [] }),
  kairosWake({ reason: "forced", summary: "PR merged", notified: [{ key: "a", title: "PR merged", delivered: true },
    { key: "b", title: "Mail", delivered: false }], tokens: 12000 }),
  kairosWake({ reason: "", summary: "", error: "stuck", notified: [] }),
]));
"""
    )
    r = subprocess.run([str(NODE), "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    quiet, signals, told, stuck = json.loads(r.stdout)
    assert quiet == "on schedule · looked around, nothing worth telling · 420 tokens · chose to wake in 30 min"
    assert signals == "something changed · looked at 3 new things, nothing worth telling"
    assert told == "woken by hand · PR merged · told you: PR merged · couldn't tell you: Mail · 12K tokens"
    assert stuck == "got stuck"
