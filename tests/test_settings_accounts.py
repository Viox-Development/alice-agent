"""Settings > Account (ALICE's own account and the gateway) and the sign-in helpers the Keys page shares with it."""

import re

from alice.app.server import STATIC

CONNECT = (STATIC / "settings-connect.js").read_text(encoding="utf-8")


def test_the_two_factor_code_is_a_picture_not_injected_markup():
    acct = CONNECT[CONNECT.index("SX_DRAW.account = async") :]
    assert "innerHTML" not in acct
    assert 'el("img", "sx-qr")' in acct


def test_one_time_codes_are_shown_large_and_whole():
    cloud = (STATIC / "settings-cloud.js").read_text(encoding="utf-8")
    fn = cloud[cloud.index("function acctShowCode(") :]
    fn = fn[: fn.index("\n}\n")]
    assert '"sx-code is-big"' in fn


def test_no_placeholder_is_left_in_english_only():
    assert 'placeholder = "Client secret"' not in CONNECT
    assert not re.search(r'placeholder = "[A-Z][a-z]', CONNECT)
