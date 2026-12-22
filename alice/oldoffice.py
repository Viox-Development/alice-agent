"""The text of files from before 2007: Word .doc, Excel .xls, PowerPoint .ppt, and Outlook .msg.

All four are OLE compound files: a small file system (sectors chained in a table) with the document's parts as streams.
Only the text is read, by the formats' published layouts ([MS-CFB], [MS-DOC], [MS-XLS], [MS-PPT], [MS-OXMSG]); no
Office is needed, nothing is run, macros and embedded objects are not looked at. alice/docread.py calls this in its own
process, so a damaged file can at worst end that process."""

from __future__ import annotations

import re
import struct
from collections.abc import Iterator
from datetime import datetime

MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
END = 0xFFFFFFFA  # sector numbers from here on are not sectors


class OldOfficeError(Exception):
    """Not a file this module reads: damaged, protected with a password, or another program's OLE file."""


# ------------------------------------------------------------------------------------------------ the compound file
class Ole:
    def __init__(self, raw: bytes) -> None:
        if not raw.startswith(MAGIC) or len(raw) < 512:
            raise OldOfficeError("not an OLE file")
        self.raw = raw
        self.shift, mini = struct.unpack_from("<HH", raw, 30)
        if self.shift not in (9, 12) or mini != 6:
            raise OldOfficeError("damaged")
        n_fat, dir_at, _sig, self.cutoff, mini_at, _n_mini, difat_at, _n = struct.unpack_from("<I4xII", raw, 44)[:1] + (
            struct.unpack_from("<7I", raw, 48))
        per = (1 << self.shift) // 4
        sectors = [s for s in struct.unpack_from("<109I", raw, 76) if s < END]
        seen: set[int] = set()
        while difat_at < END and difat_at not in seen:
            seen.add(difat_at)
            block = self._numbers(self._sector(difat_at))
            sectors += [s for s in block[: per - 1] if s < END]
            difat_at = block[per - 1] if len(block) == per else END
        self.fat: list[int] = []
        for s in sectors[: n_fat or len(sectors)]:
            self.fat += self._numbers(self._sector(s))
        self.entries: list[tuple[str, int, int, int, int, int, int]] = []
        for d in range(0, len(table := self._chain(dir_at)) - 127, 128):
            size = struct.unpack_from("<H", table, d + 64)[0]
            name = table[d: d + max(min(size, 64) - 2, 0)].decode("utf-16-le", "replace")
            left, right, child = struct.unpack_from("<3I", table, d + 68)
            start, length = struct.unpack_from("<II", table, d + 116)
            self.entries.append((name, table[d + 66], left, right, child, start, length))
        if not self.entries:
            raise OldOfficeError("damaged")
        self.mini_fat = self._numbers(self._chain(mini_at)) if mini_at < END else []
        self.mini = self._chain(self.entries[0][5]) if self.entries[0][5] < END else b""
        self.streams: dict[str, int] = {}
        self._walk(self.entries[0][4], "")

    @staticmethod
    def _numbers(b: bytes) -> list[int]:
        return list(struct.unpack(f"<{len(b) // 4}I", b[: len(b) // 4 * 4]))

    def _sector(self, n: int) -> bytes:
        at = (n + 1) << self.shift
        return self.raw[at: at + (1 << self.shift)]

    def _chain(self, n: int) -> bytes:
        out, seen = [], set()
        while n < END and n < len(self.fat) and n not in seen:
            seen.add(n)
            out.append(self._sector(n))
            n = self.fat[n]
        return b"".join(out)

    def _walk(self, root: int, path: str) -> None:
        todo, seen = [(root, path)], set()
        while todo:
            i, base = todo.pop()
            if i >= len(self.entries) or i in seen:
                continue
            seen.add(i)
            name, kind, left, right, child, _start, _length = self.entries[i]
            todo += [(left, base), (right, base)]
            if kind == 1:
                todo.append((child, f"{base}{name}/"))
            elif kind == 2:
                self.streams[base + name] = i

    def stream(self, name: str) -> bytes | None:
        i = self.streams.get(name)
        if i is None:
            return None
        n, length = self.entries[i][5], self.entries[i][6]
        if length >= self.cutoff:
            return self._chain(n)[:length]
        out, seen = [], set()
        while n < END and n < len(self.mini_fat) and n not in seen:
            seen.add(n)
            out.append(self.mini[n * 64: n * 64 + 64])
            n = self.mini_fat[n]
        return b"".join(out)[:length]


# ------------------------------------------------------------------------------------------------------------- Word
def doc_text(ole: Ole) -> str:
    word = ole.stream("WordDocument") or b""
    if len(word) < 0x1AA:
        raise OldOfficeError("damaged")
    flags = struct.unpack_from("<H", word, 10)[0]
    if flags & 0x0100:
        raise OldOfficeError("it is protected with a password")
    table = ole.stream("1Table" if flags & 0x0200 else "0Table") or b""
    at, size = struct.unpack_from("<II", word, 0x1A2)
    clx = table[at: at + size]
    i = 0
    while i + 3 <= len(clx) and clx[i] == 1:  # formatting that comes before the table of pieces
        i += 3 + struct.unpack_from("<H", clx, i + 1)[0]
    if i + 5 > len(clx) or clx[i] != 2:
        raise OldOfficeError("damaged")
    plc = clx[i + 5: i + 5 + struct.unpack_from("<I", clx, i + 1)[0]]
    n = (len(plc) - 4) // 12
    ends = struct.unpack_from(f"<{n + 1}I", plc, 0)
    out = []
    for k in range(n):
        fc = struct.unpack_from("<I", plc, 4 * (n + 1) + 8 * k + 2)[0]
        count = max(ends[k + 1] - ends[k], 0)
        if fc & 0x40000000:
            start = (fc & 0x3FFFFFFF) // 2
            out.append(word[start: start + count].decode("cp1252", "replace"))
        else:
            out.append(word[fc: fc + 2 * count].decode("utf-16-le", "replace"))
    text = "".join(out)
    # a field is its code, then what it shows: only that is text
    text = re.sub(r"\x13[^\x13\x14\x15]*\x14|\x13[^\x13\x14\x15]*\x15|\x15", "", text)
    text = text.replace("\x07\x07", "\n").translate(
        {7: "\t", 13: "\n", 11: "\n", 12: "\n\n", 30: "-", 31: None, **dict.fromkeys((0, 1, 2, 3, 4, 5, 6, 8, 19, 20, 21))})
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ------------------------------------------------------------------------------------------------------------ Excel
def _records(b: bytes) -> Iterator[tuple[int, int, list[bytes]]]:
    """(record type, position, [its data, then the data of the CONTINUE records after it])"""
    i = 0
    while i + 4 <= len(b):
        kind, size = struct.unpack_from("<HH", b, i)
        at, parts = i, [b[i + 4: i + 4 + size]]
        i += 4 + size
        while i + 4 <= len(b) and struct.unpack_from("<H", b, i)[0] == 0x3C:
            size = struct.unpack_from("<H", b, i + 2)[0]
            parts.append(b[i + 4: i + 4 + size])
            i += 4 + size
        yield kind, at, parts


def _shared(parts: list[bytes]) -> list[str]:
    """The shared strings. One can go on in the next CONTINUE record, which then says again how wide its letters are."""
    k, i = 0, 8
    out: list[str] = []

    def more() -> bool:
        nonlocal k, i
        while i >= len(parts[k]):
            if k + 1 >= len(parts):
                return False
            k, i = k + 1, i - len(parts[k])
        return True

    total = struct.unpack_from("<I", parts[0], 4)[0] if len(parts[0]) >= 8 else 0
    while len(out) < total and more() and i + 3 <= len(parts[k]):
        left, flags = struct.unpack_from("<HB", parts[k], i)
        i += 3
        skip = 0
        if flags & 8:
            skip += 4 * struct.unpack_from("<H", parts[k], i)[0]
            i += 2
        if flags & 4:
            skip += struct.unpack_from("<I", parts[k], i)[0]
            i += 4
        text = []
        while left > 0:
            if i >= len(parts[k]):
                if k + 1 >= len(parts) or not parts[k + 1]:
                    break
                k, i = k + 1, 1
                flags = parts[k][0]
            wide = 2 if flags & 1 else 1
            take = min(left, (len(parts[k]) - i) // wide)
            if take <= 0:
                break
            text.append(parts[k][i: i + take * wide].decode("utf-16-le" if wide == 2 else "latin-1", "replace"))
            i += take * wide
            left -= take
        i += skip
        out.append("".join(text))
    return out


def _short(b: bytes, at: int, wide_len: bool) -> str:
    n = struct.unpack_from("<H", b, at)[0] if wide_len else b[at]
    at += 2 if wide_len else 1
    if b[at] & 1:
        return b[at + 1: at + 1 + 2 * n].decode("utf-16-le", "replace")
    return b[at + 1: at + 1 + n].decode("latin-1")


def _rk(v: int) -> float:
    x = float((v >> 2) - (1 << 30 if v & 0x80000000 else 0)) if v & 2 else struct.unpack("<d", struct.pack("<Q", (v & ~3) << 32))[0]
    return x / 100 if v & 1 else x


def xls_text(ole: Ole, max_rows: int = 20_000) -> str:
    from alice.app.office_preview import DATE_FORMATS, as_date, is_date_format

    book = ole.stream("Workbook")
    if book is None:
        raise OldOfficeError("it is from before Excel 97")
    shared: list[str] = []
    sheets: list[tuple[int, str]] = []
    formats: dict[int, bool] = {}
    styles: list[int] = []
    epoch = datetime(1899, 12, 30)
    cells: dict[int, dict[int, str]] = {}
    out: list[str] = []
    names: dict[int, str] = {}
    open_at, waiting = 0, None

    def number(x: float, xf: int) -> str:
        fmt = styles[xf] if xf < len(styles) else 0
        text = f"{x:.15g}"
        return as_date(text, epoch) if formats.get(fmt, fmt in DATE_FORMATS) else text

    def put(r: int, c: int, text: str) -> None:
        if len(cells) < max_rows or r in cells:
            cells.setdefault(r, {})[c] = text

    def close() -> None:
        if open_at in names:
            rows = ["\t".join(cells[r].get(c, "") for c in range(max(cells[r]) + 1)) for r in sorted(cells)]
            out.append(f"### {names[open_at]}\n" + "\n".join(rows))
        cells.clear()

    for kind, at, parts in _records(book):
        b = parts[0]
        try:
            if kind == 0x809:  # the start of the workbook, or of a sheet
                names = dict(sheets)
                open_at = at
            elif kind == 0x0A:
                close()
            elif kind == 0x2F:
                raise OldOfficeError("it is protected with a password")
            elif kind == 0x22 and b[:1] == b"\1":
                epoch = datetime(1904, 1, 1)
            elif kind == 0x85:
                sheets.append((struct.unpack_from("<I", b, 0)[0], _short(b, 6, False)))
            elif kind == 0xFC:
                shared = _shared(parts)
            elif kind == 0x41E:
                formats[struct.unpack_from("<H", b, 0)[0]] = is_date_format(_short(b, 2, True))
            elif kind == 0xE0:
                styles.append(struct.unpack_from("<H", b, 2)[0])
            elif kind in (0xFD, 0x203, 0x27E, 0x204, 0x205, 0x06):
                r, c, xf = struct.unpack_from("<HHH", b, 0)
                if kind == 0xFD:
                    i = struct.unpack_from("<I", b, 6)[0]
                    put(r, c, shared[i] if i < len(shared) else "")
                elif kind == 0x203:
                    put(r, c, number(struct.unpack_from("<d", b, 6)[0], xf))
                elif kind == 0x27E:
                    put(r, c, number(_rk(struct.unpack_from("<I", b, 6)[0]), xf))
                elif kind == 0x204:
                    put(r, c, _short(b, 6, True))
                elif kind == 0x205:
                    put(r, c, "#ERROR" if b[7] else ("FALSE", "TRUE")[b[6] & 1])
                elif b[12:14] != b"\xff\xff":
                    put(r, c, number(struct.unpack_from("<d", b, 6)[0], xf))
                elif b[6] == 0:
                    waiting = (r, c)  # its text is the next STRING record
                else:
                    put(r, c, ("FALSE", "TRUE")[b[8] & 1] if b[6] == 1 else "#ERROR" if b[6] == 2 else "")
            elif kind == 0x207 and waiting:
                put(*waiting, _short(b, 0, True))
                waiting = None
            elif kind == 0xBD:
                r, c = struct.unpack_from("<HH", b, 0)
                for k in range((len(b) - 6) // 6):
                    xf, v = struct.unpack_from("<HI", b, 4 + 6 * k)
                    put(r, c + k, number(_rk(v), xf))
        except (struct.error, IndexError):
            continue  # one damaged record doesn't cost the others
    return "\n\n".join(out).strip()


# ------------------------------------------------------------------------------------------------------- PowerPoint
def ppt_text(ole: Ole) -> str:
    b = ole.stream("PowerPoint Document")
    if b is None:
        raise OldOfficeError("damaged")
    out: list[str] = []
    todo = [(0, len(b))]
    while todo:
        i, end = todo.pop()
        while i + 8 <= end:
            head, kind, size = struct.unpack_from("<HHI", b, i)
            i += 8
            if kind in (0x03F8, 0x0FC9):  # the master slide's "Click to edit", the handout
                pass
            elif head & 0xF == 0xF:
                todo.append((i + size, end))
                end = min(i + size, end)
                continue
            elif kind in (0x0FA0, 0x0FA8):
                text = b[i: i + size].decode("utf-16-le" if kind == 0x0FA0 else "latin-1", "replace")
                text = text.replace("\r", "\n").replace("\x0b", "\n").strip()
                if text and text != "*" and text not in out:
                    out.append(text)
            i += size
    return "\n\n".join(out)


# ---------------------------------------------------------------------------------------------------------- Outlook
def msg_text(ole: Ole) -> str:
    def said(prop: str, base: str = "") -> str:
        wide = ole.stream(f"{base}__substg1.0_{prop}001F")
        if wide is not None:
            return wide.decode("utf-16-le", "replace").strip("\0 ")
        return (ole.stream(f"{base}__substg1.0_{prop}001E") or b"").decode("cp1254", "replace").strip("\0 ")

    lines = [f"{k}: {v}" for k, v in (("From", said("0C1A")), ("To", said("0E04")), ("Cc", said("0E03")),
                                      ("Subject", said("0037"))) if v]
    folders = sorted({n.split("/")[0] for n in ole.streams if n.startswith("__attach")})
    files = [said("3707", f + "/") or said("3704", f + "/") for f in folders]
    if any(files):
        lines.append("Attachments (not read): " + ", ".join(f for f in files if f))
    body = said("1000")
    if not body:
        from alice.docread import decode, html_text

        body = html_text(decode(ole.stream("__substg1.0_10130102") or b"") or "")
    return "\n".join(lines) + "\n\n" + body


def read(raw: bytes) -> tuple[str, str]:
    """(kind, text) of an old Office file, by what is in it and not by its name; ("", "") for another OLE file."""
    ole = Ole(raw)
    for part, kind, text in (("WordDocument", "old Word document", doc_text), ("Workbook", "old Excel workbook", xls_text),
                             ("Book", "old Excel workbook", xls_text),
                             ("PowerPoint Document", "old PowerPoint presentation", ppt_text),
                             ("__properties_version1.0", "Outlook message", msg_text)):
        if part in ole.streams:
            return kind, text(ole)
    if "EncryptedPackage" in ole.streams:  # a .docx or .xlsx with a password is an OLE file around the real one
        raise OldOfficeError("it is protected with a password")
    return "", ""
