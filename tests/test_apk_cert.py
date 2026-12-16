"""Reading which key signed an APK (#1102): the release workflow and the PC refuse an APK signed by another key."""

from __future__ import annotations

import hashlib
import io
import zipfile

import pytest

from alice.app import apk_cert
from tests.apk_fakes import signed_apk


def test_signer_is_the_sha256_of_the_certificate():
    assert apk_cert.signer_sha256(signed_apk(b"cert-A")) == hashlib.sha256(b"cert-A").hexdigest()


def test_v3_block_is_read_too():
    assert apk_cert.signer_sha256(signed_apk(b"cert-B", block_id=apk_cert.V3)) == hashlib.sha256(b"cert-B").hexdigest()


def test_same_signer_compares_keys_not_contents(tmp_path):
    a1, a2 = tmp_path / "a1.apk", tmp_path / "a2.apk"
    a1.write_bytes(signed_apk(b"cert-A", b"v1"))
    a2.write_bytes(signed_apk(b"cert-A", b"v2"))
    assert apk_cert.same_signer(a1, a2)
    assert not apk_cert.same_signer(a1, signed_apk(b"cert-B"))


def _plain_zip() -> bytes:
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as z:
        z.writestr("AndroidManifest.xml", b"m")
    return raw.getvalue()


# Named ids: the zip carries the time it was built, and a raw-bytes id made pytest-xdist workers that collected a
# second apart see different tests and stop the run (#1168).
@pytest.mark.parametrize("data", [b"", b"not a zip at all", _plain_zip()], ids=["empty", "not-a-zip", "unsigned-zip"])
def test_unsigned_or_garbage_is_not_signed(data):
    with pytest.raises(apk_cert.NotSigned):
        apk_cert.signer_sha256(data)


def test_a_cut_signing_block_is_reported_not_crashed():
    apk = bytearray(signed_apk(b"cert-A"))
    at = apk.find(apk_cert.MAGIC)
    apk[at - 8:at] = (10**9).to_bytes(8, "little")  # a block size that runs off the file
    with pytest.raises(apk_cert.NotSigned):
        apk_cert.signer_sha256(bytes(apk))


def test_command_line_fails_when_signers_differ(tmp_path, capsys):
    new, same, other = tmp_path / "new.apk", tmp_path / "same.apk", tmp_path / "other.apk"
    new.write_bytes(signed_apk(b"cert-A", b"new"))
    same.write_bytes(signed_apk(b"cert-A", b"old"))
    other.write_bytes(signed_apk(b"cert-B"))
    assert apk_cert.main([str(new)]) == 0
    assert apk_cert.main([str(new), str(same)]) == 0
    assert apk_cert.main([str(new), str(other)]) == 1
    assert "signers differ" in capsys.readouterr().err
    assert apk_cert.main([str(tmp_path / "missing.apk")]) == 1
    assert apk_cert.main([]) == 2
