"""What is inside a file, as text (alice/docread.py, alice/oldoffice.py): each kind, and files made to do harm."""

from __future__ import annotations

import io
import json
import struct
import subprocess
import tarfile
import time
import zipfile

import pytest

from alice import docread, oldoffice
from alice.app import office_preview
from tests.test_attach_any_file import make_pdf


def _zip(path, parts: dict[str, str | bytes]):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return path


def _x(path, limit=100_000):
    return docread.extract(path, limit)


# ----------------------------------------------------------------------------------------------------- plain text
@pytest.mark.parametrize("raw, text", [
    ("Şule ğı".encode("cp1254"), "Şule ğı"), ("Şule".encode("utf-16"), "Şule"), (b"\xef\xbb\xbfa", "a"), ("ş".encode("utf-32"), "ş"),
    ("aş".encode()[:-1], "a"), (b"\x81\x8d ok ok ok", "\x81\x8d ok ok ok"), (b"PK\0\1", None), (bytes(range(1, 32)) * 9, None)])
def test_text_in_any_encoding(raw, text):
    assert docread.decode(raw) == text


def test_a_huge_text_is_not_read_whole(tmp_path):
    p = tmp_path / "a.log"
    p.write_bytes(b"x" * 5_000_000)
    d = _x(p, 1000)
    assert d.kind == "text" and len(d.text) == 1000 and d.cut


def test_unknown_bytes_and_programs_only_say_what_they_are(tmp_path):
    for name, raw, kind in (("a.exe", b"MZ\0\0", "Windows program"), ("resim.pdf.scr", b"MZ\0\0", "Windows program"),
                            ("a", b"\x7fELF\0", "Linux program"), ("k.mp3", b"ID3\0", "audio"), ("v.mkv", b"\x1aE\0", "video"),
                            ("d.db", b"SQLite format 3\0", "SQLite database"), ("a.rar", b"Rar!\x1a\x07\0", "RAR archive"),
                            ("x.q1z", b"\0\1", "q1z file"), ("noext", b"\0", "file"), ("f.heic", b"\0\0\0\x18ftypheic", "picture")):
        p = tmp_path / name
        p.write_bytes(raw)
        d = _x(p)
        assert d.kind == kind and not d.text, name
    (tmp_path / "empty.docx").write_bytes(b"")
    assert _x(tmp_path / "empty.docx").note == "the file is empty"
    (tmp_path / "app.ts").write_text("const a = 1;")  # TypeScript, not a video
    assert _x(tmp_path / "app.ts").text == "const a = 1;"


# ------------------------------------------------------------------------------------------------------------- PDF
def test_pdf_pages_limit_and_time(tmp_path, monkeypatch):
    p = tmp_path / "a.pdf"
    p.write_bytes(make_pdf(*[f"This is the text of page number {i}" for i in range(1, 6)]))
    d = _x(p)
    assert d.pages == 5 and "--- page 5/5 ---\nThis is the text of page number 5" in d.text and not d.cut
    d = _x(p, 60)
    assert d.cut and len(d.text) <= 60 and "of 5 are here" in d.note
    monkeypatch.setattr(docread, "PDF_SECONDS", -1)
    assert _x(p).cut
    p.write_bytes(b"%PDF-1.4 broken")
    assert _x(p).kind == "PDF" and "could not be read" in _x(p).note


def test_a_pdf_with_a_password_says_so(tmp_path):
    from pypdf import PdfReader, PdfWriter

    w = PdfWriter(clone_from=PdfReader(io.BytesIO(make_pdf("secret"))))
    w.encrypt("pw", algorithm="RC4-128")
    w.write(tmp_path / "a.pdf")
    d = _x(tmp_path / "a.pdf")
    assert "password" in d.note and not d.text


# ---------------------------------------------------------------------------------------------- zipped documents
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def test_word_is_known_by_its_parts_not_its_name(tmp_path):
    body = "<w:p><w:r><w:t>Merhaba</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>a</w:t></w:r></w:p></w:tc>" \
           "<w:tc><w:p><w:r><w:t>b</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
    p = _zip(tmp_path / "belge.docm", {"word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>"})
    d = _x(p)
    assert d.kind == "Word document" and d.text == "Merhaba\n\na\tb"


def test_excel_shows_dates_and_booleans_as_written(tmp_path):
    styles = f'<styleSheet {S}><numFmts><numFmt numFmtId="164" formatCode="[$-41F]dd\\.mm\\.yyyy;@"/>' \
             '<numFmt numFmtId="165" formatCode="0.0 &quot;days&quot;"/></numFmts>' \
             '<cellXfs><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="164"/><xf numFmtId="165"/><xf numFmtId="20"/></cellXfs></styleSheet>'
    cells = "".join(f'<c r="{c}1" s="{s}"><v>{v}</v></c>' for c, s, v in (
        ("A", 0, 46378), ("B", 1, 46378), ("C", 2, 46378.5), ("D", 3, 2), ("E", 4, 0.25))) + '<c r="F1" t="b"><v>1</v></c>'
    p = _zip(tmp_path / "a.xlsx", {
        "xl/workbook.xml": f'<workbook {S} {R}><sheets><sheet name="Gider" r:id="r1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                      '<Relationship Id="r1" Target="worksheets/s.xml"/></Relationships>',
        "xl/styles.xml": styles, "xl/worksheets/s.xml": f"<worksheet {S}><sheetData><row>{cells}</row></sheetData></worksheet>"})
    d = _x(p)
    assert d.text == "### Gider\n\n46378\t2026-12-22\t2026-12-22 12:00\t2\t06:00\tTRUE"
    assert not office_preview.is_date_format("General") and office_preview.is_date_format("[h]:mm") \
        and not office_preview.is_date_format('[Red]0" m"')
    assert office_preview.as_date("1e99", office_preview.datetime(1899, 12, 30)) == "1e99"


O = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
     'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"')


def test_opendocument(tmp_path):
    body = ('<text:h text:outline-level="2">Başlık</text:h><text:p>bir<text:s text:c="2"/>iki<text:tab/>üç<text:line-break/>dört</text:p>'
            '<table:table table:name="T"><table:table-row><table:table-cell><text:p>x</text:p></table:table-cell>'
            '<table:table-cell table:number-columns-repeated="16000"/></table:table-row></table:table>'
            '<draw:page draw:name="s1"><text:p>slayt</text:p></draw:page>')
    p = _zip(tmp_path / "a.odt", {"mimetype": "application/vnd.oasis.opendocument.text",
                                  "content.xml": f"<office:document-content {O}>{body}</office:document-content>"})
    d = _x(p)
    assert d.kind == "OpenDocument text"
    assert d.text == "## Başlık\nbir  iki\tüç\ndört\n\n### T\nx\n\n--- slide s1 ---\nslayt"


def test_epub_reads_the_chapters_in_the_books_order(tmp_path):
    p = _zip(tmp_path / "a.epub", {
        "mimetype": "application/epub+zip", "META-INF/container.xml": '<c><rootfile full-path="OPS/b.opf"/></c>',
        "OPS/b.opf": '<p><item id="i1" href="z.xhtml"/><item id="i2" href="a%20b.xhtml"/><itemref idref="i1"/><itemref idref="i2"/></p>',
        "OPS/z.xhtml": "<h1>Bir</h1><script>no</script>", "OPS/a b.xhtml": "<p>İki</p>"})
    assert _x(p).kind == "EPUB book" and _x(p).text == "# Bir\n\nİki"
    assert _x(p, 3).cut


# ------------------------------------------------------------------------------------------------------ archives
def test_archives_are_listed_and_never_unpacked(tmp_path):
    z = _zip(tmp_path / "a.zip", {"src/a.py": "x" * 2000, "../../evil\u202e\n.txt": "y"})
    before = sorted(tmp_path.iterdir())
    d = _x(z)
    assert d.kind == "ZIP archive" and "2.0 KB  src/a.py" in d.text and "../../evil??.txt" in d.text and "2 files" in d.note
    assert sorted(tmp_path.iterdir()) == before
    many = _zip(tmp_path / "b.zip", {f"{i}.txt": "" for i in range(docread.MAX_ENTRIES + 5)})
    assert _x(many).cut and _x(many).text.endswith("... and 5 more")
    for mode in ("gz", "bz2", "xz", ""):
        t = tmp_path / f"a.tar{'.' + mode if mode else ''}"
        with tarfile.open(t, "w:" + mode) as f:
            info = tarfile.TarInfo("k/n.txt")
            info.size = 3
            f.addfile(info, io.BytesIO(b"abc"))
        assert _x(t).kind == "tar archive" and _x(t).text.strip() == "3 B  k/n.txt", mode


def test_a_bomb_ends_at_the_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(docread, "MAX_PART", 1000)
    monkeypatch.setattr(docread, "MAX_UNPACKED", 100_000)
    for name, parts in (("a.docx", {"word/document.xml": b" " * 5000}), ("a.odt", {"mimetype": b"x", "content.xml": b" " * 5000})):
        assert "too large once unpacked" in _x(_zip(tmp_path / name, parts)).note, name
    t = tmp_path / "b.tar.gz"
    with tarfile.open(t, "w:gz") as f:
        for i in range(3):
            info = tarfile.TarInfo(f"{i}.bin")
            info.size = 80_000
            f.addfile(info, io.BytesIO(bytes(80_000)))
    d = _x(t)
    assert d.cut and "0.bin" in d.text and "2.bin" not in d.text


def test_xml_that_declares_entities_is_not_read(tmp_path):
    bomb = '<!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>'
    assert "entities" in _x(_zip(tmp_path / "a.odt", {"mimetype": "x", "content.xml": bomb})).note


# ------------------------------------------------------------------------------------------------ RTF, mail, notebook
def test_rtf(tmp_path):
    p = tmp_path / "a.rtf"
    p.write_bytes(rb"{\rtf1\ansi\ansicpg1254\uc1{\fonttbl{\f0 Arial;}}{\*\generator x;}\f0 \b Ba\'fel\'fdk\b0\par "
                  rb"\u351?ule \u-10179?\u-8704?\tab \{x\}\line son{\pict 0102}}")
    assert _x(p).kind == "RTF document" and _x(p).text == "Başlık\nşule \U0001f600\t{x}\nson"


def test_mail(tmp_path):
    from email.message import EmailMessage

    m = EmailMessage()
    m["From"], m["Subject"] = "a@example.com", "Çağrı"
    m.set_content("<p>Selam <b>dünya</b></p>", subtype="html")
    m.add_attachment(b"x", maintype="application", subtype="pdf", filename="teklif.pdf")
    (tmp_path / "a.eml").write_bytes(bytes(m))
    d = _x(tmp_path / "a.eml")
    assert d.kind == "e-mail" and "Subject: Çağrı" in d.text and d.text.endswith("Selam dünya") and "teklif.pdf" in d.text


def test_notebook(tmp_path):
    p = tmp_path / "a.ipynb"
    p.write_text(json.dumps({"cells": [{"cell_type": "code", "source": ["a=1\n", "a"], "outputs": [{"data": {"text/plain": "1"}}]}]}))
    assert _x(p).kind == "notebook" and _x(p).text == "# %% cell 0 [code]\na=1\na\n# output:\n# 1"
    p.write_text("not json")
    assert _x(p).text == "not json"


def test_a_picture_the_browser_does_not_show(tmp_path):
    from PIL import Image

    Image.new("RGB", (4000, 100)).save(tmp_path / "a.tiff")
    d = _x(tmp_path / "a.tiff")
    assert d.kind == "TIFF picture, 4000x100" and len(d.images) == 1


# ------------------------------------------------------------------------------------------------ files before 2007
def make_ole(streams: dict[str, bytes]) -> bytes:
    """A compound file with these streams (a "folder/name" goes into a storage), all outside the mini stream."""
    sectors: list[bytes] = []
    fat: list[int] = []

    def put(data: bytes) -> int:
        first = len(sectors)
        parts = [data[i: i + 512].ljust(512, b"\0") for i in range(0, max(len(data), 1), 512)]
        sectors.extend(parts)
        fat.extend([*range(first + 1, first + len(parts)), 0xFFFFFFFE])
        return first

    none = 0xFFFFFFFF
    rows = [["Root Entry", 5, none, none, none, 0xFFFFFFFE, 0]]

    def link(parent: int, i: int) -> None:  # the children hang from each other's right side, which is a valid tree
        if rows[parent][4] == none:
            rows[parent][4] = i
        else:
            j = rows[parent][4]
            while rows[j][3] != none:
                j = rows[j][3]
            rows[j][3] = i

    folders: dict[str, int] = {}
    for path, data in streams.items():
        base, _slash, name = path.rpartition("/")
        parent = 0
        if base:
            if base not in folders:
                rows.append([base, 1, none, none, none, 0, 0])
                folders[base] = len(rows) - 1
                link(0, folders[base])
            parent = folders[base]
        rows.append([name, 2, none, none, none, put(data), len(data)])
        link(parent, len(rows) - 1)
    table = b""
    for name, kind, left, right, child, start, size in rows:
        raw = name.encode("utf-16-le") + b"\0\0"
        table += raw.ljust(64, b"\0") + struct.pack("<HBB3I", len(raw), kind, 1, left, right, child) + bytes(36) + struct.pack("<IQ", start, size)
    directory = put(table)
    fat_at = len(sectors)
    n = 1
    while (len(sectors) + n) > n * 128:
        n += 1
    fat += [0xFFFFFFFD] * n
    raw = struct.pack(f"<{n * 128}I", *fat, *[none] * (n * 128 - len(fat)))
    sectors += [raw[i: i + 512] for i in range(0, len(raw), 512)]
    head = oldoffice.MAGIC + bytes(16) + struct.pack("<HHHHH", 62, 3, 0xFFFE, 9, 6) + bytes(10)
    head += struct.pack("<9I", n, directory, 0, 0, 0xFFFFFFFE, 0, 0xFFFFFFFE, 0, fat_at)
    return head + struct.pack("<108I", *range(fat_at + 1, fat_at + n), *[none] * (109 - n)) + b"".join(sectors)


def _doc(text: str, flags: int = 0x0200) -> bytes:
    """The first half of the text as one-byte letters, the rest as two-byte ones, as Word mixes them."""
    plain, wide = text.split("|")
    word = bytearray(0x400)
    struct.pack_into("<H", word, 10, flags)
    at = len(word)
    word += plain.encode("cp1252")
    at2 = len(word)
    word += wide.encode("utf-16-le")
    plc = struct.pack("<3I", 0, len(plain), len(text) - 1) + struct.pack("<HIH", 0, at * 2 | 0x40000000, 0) + struct.pack("<HIH", 0, at2, 0)
    clx = b"\x01" + struct.pack("<H", 2) + b"zz" + b"\x02" + struct.pack("<I", len(plc)) + plc
    struct.pack_into("<II", word, 0x1A2, 8, len(clx))
    return make_ole({"WordDocument": bytes(word), "1Table": bytes(8) + clx})


def test_old_word(tmp_path):
    p = tmp_path / "dilekce.doc"
    p.write_bytes(_doc("Say\xfdn \x13HYPERLINK \"x\"\x14m\xfcd\xfcr\x15|ş ğı\ra\x07b\x07\x07son\r"))
    d = _x(p)
    assert d.kind == "old Word document" and d.text == "Say\xfdn m\xfcd\xfcrş ğı\na\tb\nson"
    p.write_bytes(_doc("a|b", 0x0300))
    assert "password" in _x(p).note
    p.write_bytes(oldoffice.MAGIC + b"broken")
    assert _x(p).kind == "old Word document" and "could not be read" in _x(p).note


def test_old_excel(tmp_path):
    def rec(kind: int, data: bytes) -> bytes:
        return struct.pack("<HH", kind, len(data)) + data

    def cell(kind: int, c: int, rest: bytes, xf: int = 0) -> bytes:
        return rec(kind, struct.pack("<HHH", 0, c, xf) + rest)

    first = struct.pack("<IIHB", 2, 2, 5, 0) + b"ab"  # "abcşe": its letters go on in the next record, two bytes each
    sst = rec(0xFC, first) + rec(0x3C, b"\x01" + "cşe".encode("utf-16-le") + struct.pack("<HBH", 1, 8, 1) + b"Z" + bytes(4))
    fmt = rec(0x41E, struct.pack("<HHB", 164, 10, 0) + b"dd.mm.yyyy")
    xfs = rec(0xE0, struct.pack("<HH", 0, 0)) + rec(0xE0, struct.pack("<HH", 0, 164))
    sheet = (rec(0x809, bytes(8)) + cell(0xFD, 0, struct.pack("<I", 0)) + cell(0xFD, 1, struct.pack("<I", 1))
             + cell(0x203, 2, struct.pack("<d", 46378.0), 1) + cell(0x27E, 3, struct.pack("<I", (1250 << 2) | 3))
             + rec(0xBD, struct.pack("<HHHIHIH", 0, 4, 0, (7 << 2) | 2, 0, ((-3 & 0x3FFFFFFF) << 2) | 2, 5))
             + cell(0x06, 6, b"\0\0\0\0\0\0\xff\xff" + bytes(8)) + rec(0x207, struct.pack("<HB", 2, 0) + b"ok")
             + cell(0x205, 7, b"\1\0") + cell(0x204, 8, struct.pack("<HB", 1, 0) + b"L") + cell(0x06, 9, struct.pack("<d", 2.5) + bytes(8))
             + rec(0x0A, b""))

    def book(at: int) -> bytes:
        return rec(0x809, bytes(8)) + rec(0x85, struct.pack("<IBBBB", at, 0, 0, 5, 0) + b"Gider") + sst + fmt + xfs + rec(0x0A, b"")

    (tmp_path / "a.xls").write_bytes(make_ole({"Workbook": book(len(book(0))) + sheet}))
    d = _x(tmp_path / "a.xls")
    assert d.kind == "old Excel workbook"
    assert d.text == "### Gider\nabcşe\tZ\t2026-12-22\t12.5\t7\t-3\tok\tTRUE\tL\t2.5"
    (tmp_path / "b.xls").write_bytes(make_ole({"Workbook": rec(0x809, bytes(8)) + rec(0x2F, bytes(6))}))
    assert "password" in _x(tmp_path / "b.xls").note
    (tmp_path / "c.xls").write_bytes(make_ole({"Book": bytes(8)}))
    assert "before Excel 97" in _x(tmp_path / "c.xls").note


def test_old_powerpoint_and_outlook(tmp_path):
    def atom(kind: int, data: bytes, box: bool = False) -> bytes:
        return struct.pack("<HHI", 0xF if box else 0, kind, len(data)) + data

    slide = atom(0x03EE, atom(0x0FA0, "Başlık\rsatır".encode("utf-16-le")) + atom(0x0FA8, b"metin"), True)
    (tmp_path / "a.ppt").write_bytes(make_ole({"PowerPoint Document": atom(0x03F8, atom(0x0FA8, b"Click to edit"), True) + slide + slide}))
    d = _x(tmp_path / "a.ppt")
    assert d.kind == "old PowerPoint presentation" and d.text == "Başlık\nsatır\n\nmetin"
    u = lambda s: s.encode("utf-16-le")  # noqa: E731
    (tmp_path / "a.msg").write_bytes(make_ole({
        "__properties_version1.0": bytes(32), "__substg1.0_0037001F": u("Teklif"), "__substg1.0_1000001E": "gövde şu".encode("cp1254"),
        "__attach_version1.0_#00000000/__substg1.0_3707001F": u("ek.pdf")}))
    d = _x(tmp_path / "a.msg")
    assert d.kind == "Outlook message" and d.text == "Subject: Teklif\nAttachments (not read): ek.pdf\n\ngövde şu"
    (tmp_path / "locked.docx").write_bytes(make_ole({"EncryptedPackage": b"x"}))
    assert "password" in _x(tmp_path / "locked.docx").note


def test_an_old_file_with_a_chain_that_never_ends_ends():
    raw = bytearray(make_ole({"WordDocument": bytes(2000)}))
    at = 512 + struct.unpack_from("<I", raw, 76)[0] * 512
    for i in range(128):
        struct.pack_into("<I", raw, at + 4 * i, 0)
    began = time.monotonic()
    with pytest.raises((oldoffice.OldOfficeError, struct.error)):
        oldoffice.read(bytes(raw))
    assert time.monotonic() - began < 5


# ------------------------------------------------------------------------------------------ in a process of its own
def test_read_uses_its_own_process_without_the_keys(tmp_path, monkeypatch):
    p = tmp_path / "a.pdf"
    p.write_bytes(make_pdf("Merhaba from the other process"))
    (tmp_path / "json.py").write_text("raise SystemExit('planted')")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-0000")
    seen = {}

    def run(cmd, **k):
        seen.update(k, cmd=cmd)
        return subprocess.run(cmd, **k)

    d = docread.read(p, 1000, run=run)
    assert "Merhaba from the other process" in d.text
    assert "OPENAI_API_KEY" not in seen["env"] and seen["cwd"] != str(tmp_path) and seen["timeout"] == docread.TIMEOUT


def test_a_reader_that_hangs_or_dies_gives_a_note(tmp_path):
    p = tmp_path / "a.pdf"
    p.write_bytes(b"%PDF")

    def slow(cmd, **k):
        raise subprocess.TimeoutExpired(cmd, 1)

    assert "took too long" in docread.read(p, 10, run=slow).note
    dead = subprocess.CompletedProcess([], 1, stdout=b"", stderr=b"killed")
    assert docread.read(p, 10, run=lambda cmd, **k: dead) == docread.Doc("pdf file", note="it could not be read")


def test_whatever_the_reader_meets_it_answers(tmp_path, monkeypatch, capfdbinary):
    def boom(*a):
        raise MemoryError

    monkeypatch.setattr(docread, "extract", boom)
    monkeypatch.setattr(docread, "MEMORY", -1)  # no limit for the test's own process
    assert docread.main([str(tmp_path / "a.zip"), "10"]) == 0
    assert json.loads(capfdbinary.readouterr().out)["note"] == "it could not be read (MemoryError)"


def test_word_notes_headers_and_comments_are_read_and_marked(tmp_path):
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    part = lambda tag, text: f"<w:{tag} {w}><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:{tag}>"  # noqa: E731
    p = _zip(tmp_path / "a.docx", {
        "word/document.xml": f"<w:document {w}><w:body><w:p><w:r><w:t>Body</w:t></w:r></w:p></w:body></w:document>",
        "word/header1.xml": part("hdr", "Draft"), "word/header2.xml": part("hdr", "Draft"),
        "word/footer1.xml": part("ftr", "Foot line"), "word/footnotes.xml": part("footnotes", "A source"),
        "word/comments.xml": part("comments", "Check this figure")})
    text = _x(p).text
    assert text.startswith("Body") and text.count("Draft") == 1
    for mark, said in (("header", "Draft"), ("footer", "Foot line"), ("footnotes", "A source"), ("comments", "Check this figure")):
        assert f"--- {mark} ---\n{said}" in text


def test_powerpoint_speaker_notes_are_read_with_their_slide(tmp_path):
    ns = ('xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
          'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"')
    sp = lambda ph, t: (f'<p:sp><p:nvSpPr><p:nvPr><p:ph type="{ph}"/></p:nvPr></p:nvSpPr>'  # noqa: E731
                        f"<p:txBody><a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:txBody></p:sp>")
    p = _zip(tmp_path / "a.pptx", {
        "ppt/presentation.xml": f"<p:presentation {ns}/>",
        "ppt/slides/slide1.xml": f"<p:sld {ns}>{sp('title', 'Plan')}</p:sld>",
        "ppt/slides/_rels/slide1.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" '
        'Target="../notesSlides/notesSlide1.xml"/></Relationships>',
        "ppt/notesSlides/notesSlide1.xml": f"<p:notes {ns}>{sp('body', 'Say the date')}{sp('sldNum', '77')}</p:notes>"})
    text = _x(p).text
    assert "--- speaker notes, slide 1 ---\nSay the date" in text and "77" not in text
