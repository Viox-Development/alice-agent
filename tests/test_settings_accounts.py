"""#1095: sign-ins sit with the other keys and accounts. The ChatGPT account moved from Settings > Setup to
Settings > Keys, and Setup's last untranslated texts are translated."""

import re

from alice.app.server import STATIC

UI = (STATIC / "ui.js").read_text(encoding="utf-8")


def body(name: str) -> str:
    i = UI.index(f"function {name}(")
    j = re.compile(r"\n(?:async )?function \w+\(").search(UI, i + 10)
    return UI[i : j.start() if j else len(UI)]


def test_the_chatgpt_sign_in_is_on_keys_not_on_setup():
    assert "chatgpt_login" not in body("setupPane")
    assert "chatgpt" not in body("setupPane").lower()
    assert "chatgptSection(pane)" in body("keysPane")
    assert 'act("chatgpt_login")' in body("chatgptCard")
    # it still refreshes itself while the sign-in or the model list is on its way
    sec = body("chatgptSection")
    assert 'api("/api/setup")' in sec and 'cg.state === "running"' in sec and 'cg.models_state === "loading"' in sec


def test_setup_and_keys_share_one_set_of_helpers():
    assert "setupKit(" in body("setupPane") and "setupKit(" in body("chatgptSection")
    assert body("setupPane").count("const card = ") == 0


def test_no_turkish_left_in_the_setup_and_keys_pages():
    for fn in ("setupKit", "chatgptCard", "chatgptSection", "setupPane"):
        code = re.sub(r"//.*", "", body(fn))
        assert not re.search(r"[çğışöüÇĞİŞÖÜ]|saatlik|Eklentiler", code), fn
    assert 'placeholder = "Client secret"' not in UI
