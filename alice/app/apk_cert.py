"""Which key signed an APK: the SHA-256 of the signer's certificate, read from the APK Signature Scheme v2/v3 block.

Android only installs an update over the app on the phone when both are signed by the same key. A release signed by
another key makes every phone update fail with a signature conflict, so the release workflow
(.github/workflows/android.yml) compares the new APK's signer with the one phones already have before publishing it,
and the PC (alice/app/phone_apk.py) refuses to hand a phone an APK whose signer changed.

Standard library only: CI runs it with a bare `python3 -m alice.app.apk_cert a.apk [b.apk]`.
"""

from __future__ import annotations

import hashlib
import struct
import sys
from pathlib import Path

MAGIC = b"APK Sig Block 42"
V2 = 0x7109871A
V3 = 0xF05368C0
_EOCD_SIG = b"PK\x05\x06"


class NotSigned(ValueError):
    """The file is not an APK with a v2/v3 signature."""


def _eocd(data: bytes) -> int:
    # The End of Central Directory record is 22 bytes plus an optional comment of up to 64 KiB.
    start = max(0, len(data) - 22 - 0xFFFF)
    at = data.rfind(_EOCD_SIG, start)
    if at < 0 or at + 22 > len(data):
        raise NotSigned("not a zip file")
    return at


def _pairs(data: bytes) -> dict[int, bytes]:
    cd = struct.unpack_from("<I", data, _eocd(data) + 16)[0]
    if cd < 32 or cd > len(data) or data[cd - 16:cd] != MAGIC:
        raise NotSigned("no APK signing block (v1-only or unsigned)")
    size = struct.unpack_from("<Q", data, cd - 24)[0]
    begin = cd - size - 8
    if begin < 0 or struct.unpack_from("<Q", data, begin)[0] != size:
        raise NotSigned("damaged APK signing block")
    out: dict[int, bytes] = {}
    at, end = begin + 8, cd - 24
    while at + 12 <= end:
        n = struct.unpack_from("<Q", data, at)[0]
        if n < 4 or at + 8 + n > end:
            raise NotSigned("damaged APK signing block")
        out[struct.unpack_from("<I", data, at + 8)[0]] = data[at + 12:at + 8 + n]
        at += 8 + n
    return out


def _seq(buf: bytes, at: int = 0) -> tuple[bytes, int]:
    """A uint32 length-prefixed value at `at`: (value, position after it)."""
    if at + 4 > len(buf):
        raise NotSigned("damaged signature")
    n = struct.unpack_from("<I", buf, at)[0]
    if at + 4 + n > len(buf):
        raise NotSigned("damaged signature")
    return buf[at + 4:at + 4 + n], at + 4 + n


def signer_sha256(apk: bytes | str | Path) -> str:
    """Hex SHA-256 of the first signer's certificate (what `apksigner verify --print-certs` calls the SHA-256 digest)."""
    data = apk if isinstance(apk, bytes) else Path(apk).read_bytes()
    pairs = _pairs(data)
    block = pairs.get(V3) or pairs.get(V2)
    if block is None:
        raise NotSigned("no v2/v3 signature")
    signers, _ = _seq(block)
    signer, _ = _seq(signers)
    signed, _ = _seq(signer)
    _digests, at = _seq(signed)
    certs, _ = _seq(signed, at)
    cert, _ = _seq(certs)
    if not cert:
        raise NotSigned("no certificate in the signature")
    return hashlib.sha256(cert).hexdigest()


def same_signer(a: bytes | str | Path, b: bytes | str | Path) -> bool:
    return signer_sha256(a) == signer_sha256(b)


def main(argv: list[str]) -> int:
    """`apk_cert NEW.apk` prints the signer; `apk_cert NEW.apk OLD.apk` also exits 1 when the signers differ."""
    if not 1 <= len(argv) <= 2:
        print("usage: python -m alice.app.apk_cert NEW.apk [OLD.apk]", file=sys.stderr)
        return 2
    try:
        new = signer_sha256(argv[0])
        print(f"{argv[0]}: {new}")
        if len(argv) == 2:
            old = signer_sha256(argv[1])
            print(f"{argv[1]}: {old}")
            if new != old:
                print("signers differ: phones with the old app would refuse this update", file=sys.stderr)
                return 1
    except (OSError, NotSigned) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
