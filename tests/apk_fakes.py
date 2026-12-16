"""Small fake APKs with a real APK Signature Scheme v2 block, for the phone app update tests (#1102)."""

from __future__ import annotations

import io
import struct
import zipfile

from alice.app import apk_cert


def _lp(b: bytes) -> bytes:
    return struct.pack("<I", len(b)) + b


def signed_apk(cert: bytes, body: bytes = b"classes", block_id: int = apk_cert.V2) -> bytes:
    """A zip with an APK signing block between its entries and its central directory, signed by `cert`."""
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as z:
        z.writestr("AndroidManifest.xml", b"manifest")
        z.writestr("classes.dex", body)
    data = raw.getvalue()
    eocd = data.rfind(b"PK\x05\x06")
    cd = struct.unpack_from("<I", data, eocd + 16)[0]
    signed = _lp(_lp(b"digest")) + _lp(_lp(cert)) + _lp(b"")
    value = _lp(_lp(_lp(signed) + _lp(b"sigs") + _lp(b"pubkey")))
    pair = struct.pack("<QI", 4 + len(value), block_id) + value
    size = len(pair) + 8 + 16
    block = struct.pack("<Q", size) + pair + struct.pack("<Q", size) + apk_cert.MAGIC
    out = bytearray(data[:cd] + block + data[cd:])
    struct.pack_into("<I", out, eocd + len(block) + 16, cd + len(block))
    return bytes(out)
