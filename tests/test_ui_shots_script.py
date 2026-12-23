"""The UI shots job can't stay green with pictures missing (#1173).

A CSP refusal of Playwright's polling skipped every desktop picture and the job still ended green.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (ROOT / "scripts" / "ui_shots.mjs").read_text(encoding="utf-8")


def test_both_pages_are_opened_past_the_csp():
    contexts = re.findall(r"browser\.newContext\(\{.*?\}\)", SCRIPT, re.S)
    # the desktop, the phone, the phone on the cloud (#1214 step 2), the desktop with the cloud's chats (#1050 step 11),
    # Settings → Cloud and phone in each state of the account, the account server's sign-in page, ALICE Live's bar
    # (#1538), what opens over Settings, the question on the Memory page
    assert len(contexts) == 9
    assert all("bypassCSP: true" in c for c in contexts)


def test_an_error_fails_the_run():
    tail = SCRIPT[SCRIPT.index("} finally {"):]
    assert 'writeFileSync(join(out, "errors.txt")' in tail
    assert "if (errors.length) process.exitCode = 1;" in tail
