"""Passwords (Argon2id with a pepper) and TOTP second factors of the ALICE account (#1054)."""

from __future__ import annotations

import pytest

from alice.account import passwords as pw

PEPPER = b"p" * 32


@pytest.fixture(autouse=True)
def fast_argon(monkeypatch):
    # The real settings take ~0.1 s per hash; tests check behaviour, not cost (one test below checks the settings).
    monkeypatch.setattr(pw, "MEMORY_KIB", 64)
    monkeypatch.setattr(pw, "ITERATIONS", 1)
    monkeypatch.setattr(pw, "LANES", 1)


def test_a_password_verifies_and_a_wrong_one_does_not():
    stored = pw.hash_password("correct horse battery", PEPPER)
    assert stored.startswith("$argon2id$v=19$m=64,t=1,p=1$")
    assert "correct" not in stored
    assert pw.verify_password("correct horse battery", stored, PEPPER)
    assert not pw.verify_password("correct horse batterY", stored, PEPPER)
    assert not pw.verify_password("", stored, PEPPER)


def test_the_pepper_is_needed_to_verify():
    stored = pw.hash_password("correct horse battery", PEPPER)
    assert not pw.verify_password("correct horse battery", stored, None)
    assert not pw.verify_password("correct horse battery", stored, b"q" * 32)


def test_the_same_password_hashes_differently_each_time():
    assert pw.hash_password("correct horse battery", PEPPER) != pw.hash_password("correct horse battery", PEPPER)


def test_no_account_and_a_broken_hash_are_simply_false():
    assert not pw.verify_password("anything at all", None, PEPPER)
    assert not pw.verify_password("anything at all", "plain-text", PEPPER)
    assert not pw.verify_password("anything at all", "$argon2id$v=19$m=1,t=1,p=1$AAAA$AAAA", PEPPER)


def test_no_account_costs_the_same_argon_run(monkeypatch):
    runs = []
    real = pw.Argon2id

    def counting(**kw):
        runs.append(kw["memory_cost"])
        return real(**kw)

    monkeypatch.setattr(pw, "Argon2id", counting)
    pw.verify_password("anything at all", None, PEPPER)
    assert runs == [pw.MEMORY_KIB]


def test_real_settings_are_strong(monkeypatch):
    monkeypatch.undo()
    assert pw.MEMORY_KIB >= 64 * 1024 and pw.ITERATIONS >= 3
    assert pw.needs_rehash("$argon2id$v=19$m=19456,t=2,p=1$AAAAAAAAAAAAAAAAAAAAAA$" + "A" * 43)


def test_an_old_hash_still_verifies_and_asks_for_a_rehash():
    old = pw.hash_password("correct horse battery", PEPPER)
    assert not pw.needs_rehash(old)
    pw.MEMORY_KIB = 128
    assert pw.needs_rehash(old)
    assert pw.verify_password("correct horse battery", old, PEPPER)
    assert pw.needs_rehash("garbage")


@pytest.mark.parametrize("bad,why", [("short", "at least"), ("a" * 2000, "at most"), ("aaaaabbbbbaaaaa", "different"),
                                     ("hayat-is-the-best-1", "account name")])
def test_weak_new_passwords_are_refused(bad, why):
    with pytest.raises(pw.PasswordError, match=why):
        pw.check_new(bad, user="hayat")


def test_a_good_new_password_passes():
    pw.check_new("tuzlu kahve 2026!", user="hayat")
    pw.check_new("dragon tiger teapot", user="hayat")  # common words are fine as part of a longer phrase
    pw.check_new("alice reads by candlelight", user="hayat")


@pytest.mark.parametrize("bad", ["1q2w3e4r5t", "QWERTYUIOP", "Password2026!", "basketball99", "abcdeabcde", "abc1abc1abc1",
                                 "ALICE-Lumière-1", "alice12345"])
def test_a_password_everybody_uses_is_refused(bad):
    with pytest.raises(pw.PasswordError, match="easy to guess"):
        pw.check_new(bad, user="hayat")


def test_the_same_letters_from_another_keyboard_are_the_same_password():
    composed, decomposed = "g\u00fcvenli \u015feker kutusu", "gu\u0308venli s\u0327eker kutusu"
    assert composed != decomposed
    assert pw.verify_password(decomposed, pw.hash_password(composed, PEPPER), PEPPER)
    assert pw.verify_password(composed, pw.hash_password(decomposed, PEPPER), PEPPER)


def test_a_hash_from_before_normalization_still_verifies(monkeypatch):
    typed = "gu\u0308venli kutu 12"
    with monkeypatch.context() as m:
        m.setattr(pw, "_plain", lambda password: password)
        old = pw.hash_password(typed, PEPPER)
    assert pw.verify_password(typed, old, PEPPER)
    assert not pw.verify_password("guvenli kutu 12", old, PEPPER)


def test_hashing_refuses_huge_input():
    with pytest.raises(pw.PasswordError):
        pw.hash_password("x" * 5000, PEPPER)
    assert not pw.verify_password("x" * 5000, pw.hash_password("y" * 20, PEPPER), PEPPER)


# ------------------------------------------------------------------------------------------------------------ TOTP
RFC_SECRET = b"12345678901234567890"


@pytest.mark.parametrize("t,code", [(59, "287082"), (1111111109, "081804"), (1111111111, "050471"),
                                    (1234567890, "005924"), (2000000000, "279037")])
def test_totp_matches_the_rfc_6238_vectors(t, code):
    assert pw.totp_at(RFC_SECRET, t // 30) == code


def test_a_code_is_accepted_once_with_a_little_clock_drift():
    now = 1_700_000_000.0
    step = int(now // 30)
    code = pw.totp_at(RFC_SECRET, step)
    used = pw.check_totp(RFC_SECRET, code, now=now)
    assert used == step
    assert pw.check_totp(RFC_SECRET, code, last_step=used, now=now) is None  # replay
    assert pw.check_totp(RFC_SECRET, pw.totp_at(RFC_SECRET, step - 1), now=now) == step - 1
    assert pw.check_totp(RFC_SECRET, pw.totp_at(RFC_SECRET, step + 1), now=now) == step + 1
    assert pw.check_totp(RFC_SECRET, pw.totp_at(RFC_SECRET, step - 2), now=now) is None
    assert pw.check_totp(RFC_SECRET, pw.totp_at(RFC_SECRET, step - 1), last_step=step, now=now) is None


@pytest.mark.parametrize("bad", ["", "12345", "1234567", "abcdef", "12 34 5"])
def test_malformed_codes_are_refused(bad):
    assert pw.check_totp(RFC_SECRET, bad, now=1_700_000_000.0) is None


def test_spaces_in_a_typed_code_are_fine():
    now = 1_700_000_000.0
    code = pw.totp_at(RFC_SECRET, int(now // 30))
    assert pw.check_totp(RFC_SECRET, code[:3] + " " + code[3:], now=now) is not None


def test_the_qr_link_carries_the_secret_and_issuer():
    secret = pw.new_totp_secret()
    assert len(secret) == 20
    uri = pw.totp_uri(secret, "hayat")
    assert uri.startswith("otpauth://totp/ALICE%3Ahayat?")
    assert f"secret={pw.totp_secret_text(secret)}" in uri and "issuer=ALICE" in uri and "period=30" in uri
