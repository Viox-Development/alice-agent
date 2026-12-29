"""What is inside a file, as text: for a file attached to a chat (alice/app/attachments.py) and for read_file.

PDF, Word, Excel, PowerPoint, OpenDocument, RTF, EPUB, notebooks, e-mail, web pages and text in any encoding give their
text; an archive gives its list of files (it is never unpacked); anything else gives only what kind of file it is.

A file from outside can be made to break its reader (a zip bomb, a PDF that never ends), so read() does the work in a
process of its own (`python -m alice.docread`), with a time and a memory limit and without ALICE's keys in its
environment. Whatever goes wrong there, the caller gets a Doc that says so, never an exception. Nothing here runs or
opens the file, or follows a link in it.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import struct
import subprocess
import sys
import tarfile
import time
import zipfile
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from alice import oldoffice

TIMEOUT = 60.0  # seconds for one file, in its own process
PDF_SECONDS = 40.0  # pages read until then are given, and the rest is said to be left
MEMORY = 2 * 1024**3
MAX_PART = 60_000_000  # uncompressed bytes of one part of a zipped document: a zip bomb stops here
MAX_UNPACKED = 400_000_000  # bytes read through a compressed tar to list it
MAX_ENTRIES = 300  # names listed from an archive
SHEET_ROWS, SHEET_COLS = 20_000, 200
PAGE_IMAGES = 6  # pictures taken from a PDF that is only scanned pages
PAGE_WIDTH = 1600
HEAD = 65_536

AUDIO_EXT = {".mp3", ".m4a", ".wav", ".ogg", ".oga", ".opus", ".flac", ".aac", ".wma", ".amr", ".aiff", ".aif", ".mid"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".mpg", ".mpeg", ".3gp", ".ts"}
PROGRAM_EXT = {".exe", ".msi", ".dll", ".com", ".scr", ".apk", ".appx", ".msix", ".dmg", ".pkg", ".deb", ".rpm",
               ".appimage", ".jar", ".so", ".dylib", ".sys", ".lnk"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".heic", ".heif", ".avif", ".tif", ".tiff", ".psd",
             ".ico", ".raw", ".cr2", ".nef", ".arw", ".dng", ".xcf"}
KIND_BY_EXT = {".doc": "old Word document", ".xls": "old Excel workbook", ".ppt": "old PowerPoint presentation",
               ".msg": "Outlook message", ".pub": "Publisher document", ".one": "OneNote section",
               ".rar": "RAR archive", ".7z": "7-Zip archive", ".gz": "gzip archive", ".xz": "xz archive",
               ".bz2": "bzip2 archive", ".zst": "Zstandard archive", ".iso": "disk image", ".img": "disk image",
               ".db": "database", ".sqlite": "SQLite database", ".sqlite3": "SQLite database",
               ".mdb": "Access database", ".accdb": "Access database", ".parquet": "Parquet table",
               ".mobi": "e-book", ".azw3": "e-book", ".djvu": "DjVu document", ".fig": "Figma file",
               ".sketch": "Sketch file", ".blend": "Blender scene", ".fbx": "3D model", ".glb": "3D model",
               ".stl": "3D model", ".dwg": "CAD drawing", ".ttf": "font", ".otf": "font", ".woff": "font",
               ".woff2": "font", ".gguf": "language model weights", ".safetensors": "model weights", ".pt": "model weights",
               ".onnx": "model weights", ".unitypackage": "Unity package"}


@dataclass
class Doc:
    """kind: what the file is, in English, for the model. text: what is inside ("" when it can't be read as text).
    cut: there is more than text holds. note: what the reader has to say about it (a password, no text in it).
    pages: of a PDF. images: base64 pictures of a scanned PDF's pages, or of a picture the page couldn't show."""
    kind: str
    text: str = ""
    cut: bool = False
    note: str = ""
    pages: int = 0
    images: list[str] = field(default_factory=list)


class Unreadable(Exception):
    """This file's text can't be read; the message says why."""


# --------------------------------------------------------------------------------------------------- HTML to text
_BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "article", "ul", "ol",
          "blockquote", "pre", "hr", "title"}


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in ("script", "style", "template"):
            self.skip += 1
        elif tag in ("td", "th"):
            self.out.append("\t")
        elif tag in _BLOCK:
            self.out.append("\n")
            if re.fullmatch(r"h[1-6]", tag):
                self.out.append("#" * int(tag[1]) + " ")
            elif tag == "li":
                self.out.append("- ")

    def handle_startendtag(self, tag: str, attrs: Any) -> None:
        if tag in _BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "template"):
            self.skip = max(0, self.skip - 1)
        elif tag in _BLOCK and tag not in ("br", "tr", "li"):
            self.out.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.out.append(data)


def html_text(source: str) -> str:
    p = _Text()
    p.feed(source)
    p.close()
    lines = [re.sub(r"[ \xa0\u2003]+", " ", ln).strip(" ").removeprefix("\t").rstrip() for ln in "".join(p.out).split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


# ---------------------------------------------------------------------------------------------------- plain text
def decode(raw: bytes) -> str | None:
    """Text in the encoding it is in, or None when these bytes are not text."""
    if raw.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return raw.decode("utf-32", errors="replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    head = raw[:HEAD]
    if b"\0" in head:
        return None
    if sum(b < 32 and b not in (8, 9, 10, 12, 13, 27) for b in head) > len(head) / 100:
        return None
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        if len(raw) - e.start < 4 and e.reason == "unexpected end of data":  # read up to a limit, inside a letter
            return raw[:e.start].decode("utf-8-sig")
    try:
        return raw.decode("cp1254")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


# ----------------------------------------------------------------------------------------------------------- PDF
def _pdf(p: Path, limit: int) -> Doc:
    try:
        from pypdf import PdfReader
    except ImportError:
        return Doc("PDF", note="its text can't be read here (pypdf is not installed)")
    try:
        reader = PdfReader(str(p))
        if reader.is_encrypted and not reader.decrypt(""):
            return Doc("PDF", note="it is protected with a password, so its text can't be read; ask the user for an "
                                   "unlocked copy if it is needed")
        total = len(reader.pages)
    except Exception as e:  # noqa: BLE001 - damaged, or an encryption pypdf doesn't know
        return Doc("PDF", note=f"it could not be read ({type(e).__name__})")
    end = time.monotonic() + PDF_SECONDS
    parts: list[str] = []
    size = words = done = 0
    for i in range(total):
        if size > limit or time.monotonic() > end:
            break
        try:
            text = (reader.pages[i].extract_text() or "").strip()
        except Exception:  # noqa: BLE001 - one broken page doesn't cost the others
            text = "[this page could not be read]"
        parts.append(f"--- page {i + 1}/{total} ---\n{text}")
        size += len(parts[-1]) + 2
        words += len(text)
        done += 1
    doc = Doc("PDF", pages=total)
    if words < 20 * done:  # scanned pages: a page number or a stamp is all the text there is
        doc.images = _pdf_pictures(reader, total, end)
        shown = f"; pictures of the first {len(doc.images)} pages with one are with the message" if doc.images else ""
        doc.note = f"its pages are pictures (a scan), with hardly any text in them{shown}"
        doc.text = "\n\n".join(parts) if words else ""
        return doc
    doc.text = "\n\n".join(parts)
    if done < total:
        doc.cut, doc.note = True, f"pages 1-{done} of {total} are here"
    return doc


def _pdf_pictures(reader: Any, total: int, end: float) -> list[str]:
    out: list[str] = []
    for i in range(min(total, 30)):
        if len(out) >= PAGE_IMAGES or time.monotonic() > end:
            break
        try:
            found = [im.image for im in reader.pages[i].images if im.image is not None]
            if found:
                out.append(picture(max(found, key=lambda im: im.width * im.height)))
        except Exception:  # noqa: BLE001 - a picture in a format Pillow doesn't have, or a damaged one
            continue
    return out


def picture(img: Any) -> str:
    """A PIL image as a base64 JPEG of a size a model reads well."""
    if img.width > PAGE_WIDTH or img.height > PAGE_WIDTH:
        img.thumbnail((PAGE_WIDTH, PAGE_WIDTH))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("ascii")


# ----------------------------------------------------------------------------- zipped documents and archives
def _member(z: zipfile.ZipFile, name: str) -> bytes:
    """One part of a zipped document. The size in the listing can lie, so the read itself stops at the limit too."""
    try:
        info = z.getinfo(name)
    except KeyError:
        raise Unreadable(f"{name} is missing in it") from None
    if info.flag_bits & 1:
        raise Unreadable("it is protected with a password")
    if info.file_size > MAX_PART:
        raise Unreadable("it is too large once unpacked")
    with z.open(info) as f:
        raw = f.read(MAX_PART + 1)
    if len(raw) > MAX_PART:
        raise Unreadable("it is too large once unpacked")
    return raw


def _xml(raw: bytes) -> ET.Element:
    if b"<!ENTITY" in raw[:HEAD]:  # no document of these kinds declares entities; one that does is a trap
        raise Unreadable("its XML declares entities")
    try:
        return ET.fromstring(raw)
    except ET.ParseError as e:
        raise Unreadable(f"its XML is damaged ({e})") from None


def _local(tag: Any) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _attr(e: ET.Element, name: str) -> str:
    return next((v for k, v in e.attrib.items() if _local(k) == name), "")


def _odf(z: zipfile.ZipFile) -> str:
    """OpenDocument text, spreadsheet or presentation (LibreOffice, Google's export)."""
    root = _xml(_member(z, "content.xml"))

    def words(e: ET.Element) -> str:
        out = [e.text or ""]
        for c in e:
            name = _local(c.tag)
            if name == "s":
                out.append(" " * min(int(_attr(c, "c") or 1), 100))
            elif name == "tab":
                out.append("\t")
            elif name == "line-break":
                out.append("\n")
            elif name not in ("annotation", "tracked-changes"):
                out.append(words(c))
            out.append(c.tail or "")
        return "".join(out)

    lines: list[str] = []

    def walk(e: ET.Element) -> None:
        for c in e:
            name = _local(c.tag)
            if name in ("tracked-changes", "forms", "annotation"):
                continue
            if name == "h":
                lines.append("#" * min(max(int(_attr(c, "outline-level") or 1), 1), 6) + " " + words(c))
            elif name == "p":
                lines.append(words(c))
            elif name == "table":
                lines.append(f"\n### {_attr(c, 'name')}")
                walk(c)
            elif name == "table-row":
                cells: list[str] = []
                for cell in c:
                    if _local(cell.tag) not in ("table-cell", "covered-table-cell"):
                        continue
                    said = " ".join(words(p) for p in cell if _local(p.tag) == "p")
                    # a cell can stand for thousands of equal ones: the empty ones only keep their place
                    again = min(int(_attr(cell, "number-columns-repeated") or 1), SHEET_COLS - len(cells))
                    cells += [said] * max(again, 0)
                row = "\t".join(cells).rstrip()
                if row:
                    lines.append(row)
            elif name == "page":
                lines.append(f"\n--- slide {_attr(c, 'name')} ---")
                walk(c)
            else:
                walk(c)

    walk(root)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _epub(z: zipfile.ZipFile, limit: int) -> str:
    """The book's chapters in reading order (the spine of its .opf), or by file name when that can't be read."""
    names = set(z.namelist())
    order: list[str] = []
    try:
        opf = next(_attr(e, "full-path") for e in _xml(_member(z, "META-INF/container.xml")).iter()
                   if _local(e.tag) == "rootfile")
        root, base = _xml(_member(z, opf)), opf.rpartition("/")[0]
        files = {_attr(e, "id"): _attr(e, "href") for e in root.iter() if _local(e.tag) == "item"}
        for ref in (e for e in root.iter() if _local(e.tag) == "itemref"):
            from urllib.parse import unquote

            href = unquote(files.get(_attr(ref, "idref"), ""))
            order.append(f"{base}/{href}" if base else href)
    except (Unreadable, StopIteration):
        pass
    order = [n for n in order if n in names] or sorted(n for n in names if n.lower().endswith((".xhtml", ".html", ".htm")))
    out: list[str] = []
    size = 0
    for n in order:
        text = html_text(decode(_member(z, n)) or "")
        if text:
            out.append(text)
            size += len(text)
        if size > limit:
            break
    return "\n\n".join(out)


def _size(n: int) -> str:
    x = float(n)
    for unit in ("B", "KB", "MB"):
        if x < 1000:
            return f"{x:.0f} {unit}" if unit == "B" or x >= 10 else f"{x:.1f} {unit}"
        x /= 1000
    return f"{x:.1f} GB"


def _listing(rows: list[tuple[str, int]], total: int, more: bool = False) -> str:
    plain = re.compile("[^ -~\u00a1-\u061b\u061d-\u200d\u2010-\u2029\u202f-\u2065\u206a-\uffff]")  # no control or direction marks
    lines = [f"{_size(size):>9}  {plain.sub('?', name)[:300]}" for name, size in rows]
    left = total - len(rows)
    if left > 0 or more:
        lines.append(f"... and {left} more" if not more else "... and more")
    return "\n".join(lines)


def _word_extras(z: zipfile.ZipFile) -> str:
    """What a Word file holds beside its body, each part under its own mark."""
    from alice.app import office_preview as office

    out: list[str] = []
    seen: set[tuple[str, str]] = set()  # each section of a document can have its own copy of the same header
    for mark, pattern in (("header", r"header\d*"), ("footer", r"footer\d*"), ("footnotes", "footnotes"),
                          ("endnotes", "endnotes"), ("comments", "comments")):
        lines = []
        for n in sorted(n for n in z.namelist() if re.fullmatch(f"word/{pattern}\\.xml", n)):
            text = "\n".join(x for x in (html_text(office._para_html(e)) for e in _xml(_member(z, n)).iter(office.W + "p")) if x)
            if text and (mark, text) not in seen:
                seen.add((mark, text))
                lines.append(text)
        if lines:
            out.append(f"--- {mark} ---\n" + "\n".join(lines))
    return "\n\n".join(out)


def _speaker_notes(z: zipfile.ZipFile) -> str:
    """The notes under each slide, with the number the slide has in the presentation."""
    from alice.app import office_preview as office

    names = z.namelist()
    slides = sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: (len(n), n))
    out: list[str] = []
    for i, slide in enumerate(office._slide_order(z, slides), 1):
        rels = slide.replace("slides/", "slides/_rels/") + ".rels"
        if rels not in names:
            continue
        for r in _xml(_member(z, rels)):
            if not r.get("Type", "").endswith("/notesSlide"):
                continue
            target = r.get("Target", "")
            part = target.lstrip("/") if target.startswith("/") else "ppt/" + target.removeprefix("../")
            said = []
            for shape in _xml(_member(z, part)).iter(office.P + "sp"):
                # the notes page also repeats the slide's number, date and footer
                if any(e.get("type") in ("sldNum", "dt", "hdr", "ftr") for e in shape.iter(office.P + "ph")):
                    continue
                for para in shape.iter(office.A + "p"):
                    said.append("".join(t.text or "" for t in para.iter(office.A + "t")).strip())
            if any(said):
                out.append(f"--- speaker notes, slide {i} ---\n" + "\n".join(x for x in said if x))
    return "\n\n".join(out)


def _zipped(p: Path, limit: int) -> Doc:
    from alice.app import office_preview as office

    with zipfile.ZipFile(p) as z:
        infos = z.infolist()
        names = {i.filename for i in infos}
        kind, read = "", None
        left: list[str] = []  # sheets with more rows or columns than are read
        if "word/document.xml" in names:
            kind = "Word document"
            read = lambda: "\n\n".join(filter(None, (html_text(office.docx_html(z)), _word_extras(z))))  # noqa: E731
        elif "xl/workbook.xml" in names:
            kind, read = "Excel workbook", lambda: html_text(office.xlsx_html(z, SHEET_ROWS, SHEET_COLS, left))
        elif "ppt/presentation.xml" in names:
            kind = "PowerPoint presentation"
            read = lambda: "\n\n".join(filter(None, (html_text(office.pptx_html(z)), _speaker_notes(z))))  # noqa: E731
        elif "mimetype" in names and "content.xml" in names:
            what = _member(z, "mimetype")[:100].decode("ascii", "replace")
            kind = ("OpenDocument spreadsheet" if "spreadsheet" in what else "OpenDocument presentation"
                    if "presentation" in what else "OpenDocument text")
            read = lambda: _odf(z)  # noqa: E731
        elif "META-INF/container.xml" in names:
            kind, read = "EPUB book", lambda: _epub(z, limit)
        if read is not None:
            try:
                for i in infos:  # the office readers trust the sizes in the listing, so a lie there is caught here
                    if i.filename.endswith((".xml", ".rels")) and i.file_size > MAX_PART:
                        raise Unreadable("it is too large once unpacked")
                text = read()
            except (Unreadable, office.OfficeError) as e:
                return Doc(kind, note=f"it could not be read ({e})")
            note = "" if text else "there is no text in it"
            if left:
                note = f"only the first {SHEET_ROWS} rows and {SHEET_COLS} columns of a sheet are read; {len(left)} sheet(s) have more"
            return Doc(kind, text, cut=bool(left), note=note)
        files = [i for i in infos if not i.is_dir()]
        locked = any(i.flag_bits & 1 for i in files)
        kind = "Java archive" if p.suffix.lower() == ".jar" else "Android app" if p.suffix.lower() == ".apk" else "ZIP archive"
        return Doc(kind, _listing([(i.filename, i.file_size) for i in files[:MAX_ENTRIES]], len(files)),
                   cut=len(files) > MAX_ENTRIES,
                   note=f"{len(files)} files, {_size(sum(i.file_size for i in files))} once unpacked"
                        + (", protected with a password" if locked else "") + "; this is the list of what is in it")


class _Limited(io.RawIOBase):
    """A compressed stream that ends the listing after MAX_UNPACKED bytes: a tar has no index, so listing one unpacks
    it into nowhere, and a few KB can hold terabytes."""

    def __init__(self, f: Any) -> None:
        self.f, self.left = f, MAX_UNPACKED

    def readable(self) -> bool:
        return True

    def read(self, n: int = -1) -> bytes:
        if self.left <= 0:
            raise Unreadable("too large")
        b = self.f.read(min(n if n >= 0 else 65536, self.left, 1 << 20))
        self.left -= len(b)
        return b


def _tar(p: Path) -> Doc | None:
    import bz2
    import gzip
    import lzma

    with p.open("rb") as f:
        head = f.read(6)
    opener: Any = (gzip.open if head.startswith(b"\x1f\x8b") else bz2.open if head.startswith(b"BZh")
                   else lzma.open if head.startswith(b"\xfd7zXZ") else open)
    rows: list[tuple[str, int]] = []
    more = False
    try:
        with opener(p, "rb") as raw, tarfile.open(fileobj=_Limited(raw), mode="r|") as t:  # type: ignore[call-overload]
            for m in t:
                if m.isfile():
                    if len(rows) >= MAX_ENTRIES:
                        more = True
                        break
                    rows.append((m.name, m.size))
    except (tarfile.TarError, Unreadable, OSError, EOFError, lzma.LZMAError, ValueError):
        if not rows:
            return None  # one compressed file, or not a tar at all
        more = True
    if not rows:
        return None
    return Doc("tar archive", _listing(rows, len(rows), more), cut=more, note="this is the list of what is in it")


# ----------------------------------------------------------------------------------------------- RTF, mail, others
_RTF = re.compile(r"\\([a-z]{1,32})(-?\d{1,10})?[ ]?|\\'([0-9a-f]{2})|\\([^a-z])|([{}])|[\r\n]+|(.)", re.I | re.S)
_RTF_SKIP = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "header", "footer", "headerl", "headerr", "footerl",
             "footerr", "generator", "object", "objdata", "themedata", "colorschememapping", "latentstyles", "datastore",
             "xmlnstbl", "listtable", "listoverridetable", "rsidtbl", "mmathpr", "fldinst"}
_RTF_SAYS = {"par": "\n", "sect": "\n", "page": "\n\n", "line": "\n", "tab": "\t", "cell": "\t", "row": "\n",
             "emdash": "\u2014", "endash": "\u2013", "bullet": "\u2022", "lquote": "\u2018", "rquote": "\u2019",
             "ldblquote": "\u201c", "rdblquote": "\u201d"}


def rtf_text(source: str) -> str:
    m = re.search(r"\\ansicpg(\d+)", source)
    page = "cp" + m.group(1) if m else "cp1252"
    try:
        b"".decode(page)
    except LookupError:
        page = "cp1252"
    out: list[str] = []
    stack: list[tuple[int, bool]] = []
    skip, uc, left = False, 1, 0  # left: the plain characters after \uN that only old readers show
    for t in _RTF.finditer(source):
        word, num, hexa, sign, brace, char = t.groups()
        if brace:
            left = 0
            if brace == "{":
                stack.append((uc, skip))
            elif stack:
                uc, skip = stack.pop()
        elif sign:
            left = 0
            if sign == "*":
                skip = True
            elif not skip:
                out.append({"~": "\xa0", "_": "-", "\n": "\n", "\r": "\n"}.get(sign, sign if sign in "{}\\" else ""))
        elif word:
            left = 0
            w = word.lower()
            if w in _RTF_SKIP:
                skip = True
            elif w == "uc":
                uc = max(int(num or 1), 0)
            elif w == "bin":
                skip = True  # raw bytes follow: nothing to read in this group
            elif skip:
                continue
            elif w == "u" and num:
                out.append(chr(int(num) % 65536))
                left = uc
            elif w in _RTF_SAYS:
                out.append(_RTF_SAYS[w])
        elif left:
            left -= 1
        elif not skip and hexa:
            out.append(bytes.fromhex(hexa).decode(page, "replace"))
        elif not skip and char:
            out.append(char)
    # \uN gives a letter above U+FFFF as two halves
    text = "".join(out).encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _mail(raw: bytes) -> Doc:
    from email import message_from_bytes, policy

    m = message_from_bytes(raw, policy=policy.default)
    head = [f"{k}: {m[k]}" for k in ("From", "To", "Cc", "Date", "Subject") if m[k]]
    body = m.get_body(preferencelist=("plain", "html"))  # type: ignore[attr-defined]
    text = ""
    if body is not None:
        text = str(body.get_content())
        if body.get_content_type() == "text/html":
            text = html_text(text)
    files = [a.get_filename() or a.get_content_type() for a in m.iter_attachments()]  # type: ignore[attr-defined]
    if files:
        head.append("Attachments (not read): " + ", ".join(files))
    return Doc("e-mail", "\n".join(head) + "\n\n" + text.strip())


def notebook_text(raw: bytes | str) -> str:
    """A notebook cell by cell: the source and the text of its outputs."""
    try:
        nb = json.loads(raw)
        cells = nb.get("cells") or []
    except (ValueError, AttributeError):
        raise Unreadable("it is not a notebook") from None
    flat = lambda x: "".join(map(str, x)) if isinstance(x, list) else str(x or "")  # noqa: E731
    out: list[str] = []
    for i, c in enumerate(cells):  # from 0, as notebook_edit counts them
        if not isinstance(c, dict):
            continue
        out.append(f"# %% cell {i} [{c.get('cell_type', '?')}]")
        out += flat(c.get("source")).splitlines()
        for o in (o for o in c.get("outputs") or [] if isinstance(o, dict)):
            said = flat(o.get("text") or (o.get("data") or {}).get("text/plain") or o.get("evalue"))
            if said.strip():
                out.append("# output:")
                out += [f"# {ln}" for ln in said.splitlines()[:30]]
    return "\n".join(out)


def _image(p: Path) -> Doc:
    """A picture the page couldn't show (TIFF, an odd BMP): given as one the model can see, when Pillow reads it."""
    try:
        from PIL import Image

        with Image.open(p) as img:
            return Doc(f"{img.format or 'picture'} picture, {img.width}x{img.height}", images=[picture(img)],
                       note="the picture is with the message")
    except Exception:  # noqa: BLE001 - HEIC without its plugin, RAW, damaged, or a decompression bomb
        return Doc("picture", note="this picture format can't be shown to you directly")


def _old(p: Path) -> Doc:
    if p.stat().st_size > MAX_PART:
        return Doc(kind_of(p), note="it is too large to read as text")
    try:
        kind, text = oldoffice.read(p.read_bytes())
    except (oldoffice.OldOfficeError, struct.error, IndexError) as e:
        return Doc(kind_of(p), note=f"it could not be read ({e})")
    return Doc(kind or kind_of(p), text, note="" if text or not kind else "there is no text in it")


def kind_of(p: Path) -> str:
    """What a file that isn't read is, from its first bytes and its extension."""
    ext = p.suffix.lower()
    try:
        with p.open("rb") as f:
            head = f.read(16)
    except OSError:
        head = b""
    if head.startswith(b"MZ"):
        return "Windows program"
    if head.startswith(b"\x7fELF"):
        return "Linux program"
    if head[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
        return "compiled program"
    if head.startswith(b"SQLite format 3"):
        return "SQLite database"
    if head.startswith(b"Rar!"):
        return "RAR archive"
    if head.startswith(b"7z\xbc\xaf"):
        return "7-Zip archive"
    if ext in KIND_BY_EXT:
        return KIND_BY_EXT[ext]
    if ext in VIDEO_EXT:
        return "video"
    if ext in AUDIO_EXT:
        return "audio"
    if ext in PROGRAM_EXT:
        return "program"
    if ext in IMAGE_EXT:
        return "picture"
    return f"{ext[1:]} file" if re.fullmatch(r"\.[a-z0-9]{1,10}", ext) else "file"


def extract(path: str | Path, limit: int) -> Doc:
    """The file's Doc, with at most limit characters of text. In this process: use read() for a file from outside."""
    p = Path(path)
    ext = p.suffix.lower()
    with p.open("rb") as f:
        head = f.read(1024)
    if not head:
        return Doc(kind_of(p), note="the file is empty")
    if b"%PDF-" in head:
        doc = _pdf(p, limit)
    elif head.startswith((b"PK\x03\x04", b"PK\x05\x06")) and zipfile.is_zipfile(p):
        doc = _zipped(p, limit)
    elif head.startswith((b"\x1f\x8b", b"BZh", b"\xfd7zXZ")) or ext == ".tar":
        doc = _tar(p) or Doc(kind_of(p))
    elif ext in IMAGE_EXT:
        doc = _image(p)
    elif head.startswith(oldoffice.MAGIC):
        doc = _old(p)
    else:
        with p.open("rb") as f:  # a log of gigabytes is not read into memory
            raw = f.read(min(max(limit * 4, HEAD), MAX_PART))
            more = bool(f.read(1))
        text = None if ext in AUDIO_EXT | VIDEO_EXT | PROGRAM_EXT and b"\0" in raw[:HEAD] else decode(raw)
        if text is None:
            return Doc(kind_of(p))
        try:
            if text.startswith("{\\rtf"):
                doc = Doc("RTF document", rtf_text(text))
            elif ext == ".ipynb" and not more:
                doc = Doc("notebook", notebook_text(raw))
            elif ext == ".eml":
                doc = _mail(raw)
            else:
                doc = Doc("text", text)
        except (Unreadable, ValueError, LookupError):
            doc = Doc("text", text)
        if more:
            doc.cut = True
    if len(doc.text) > limit:
        doc.text, doc.cut = doc.text[:limit], True
    doc.text = doc.text.replace("\0", "")
    return doc


# ------------------------------------------------------------------------------------------ in a process of its own
def read(path: str | Path, limit: int, timeout: float = TIMEOUT, run: Any = None, pages: str | None = None) -> Doc:
    """extract() in its own process: a file made to hang or to eat the memory ends that process, not ALICE.
    pages: these pages of a PDF ("3", "1-5", "" for all), read as read_file does."""
    from alice.runtime import console_python
    from alice.sandbox import scrub_env

    p = Path(path).resolve()
    # Started in ALICE's own folder: `-m` looks for modules in the current one first, and the working folder of a chat
    # can hold a json.py of somebody else's.
    home = str(Path(__file__).resolve().parents[1])
    env = {**scrub_env(dict(os.environ)), "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    cmd = [str(console_python()), "-m", "alice.docread", str(p), str(int(limit)), *([] if pages is None else ["--pages=" + pages])]
    try:
        r = (run or subprocess.run)(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout, cwd=home, env=env,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        d = json.loads(r.stdout)
        return Doc(**d)
    except subprocess.TimeoutExpired:
        return Doc(kind_of(p), note="reading it took too long, so its text is not here")
    except (OSError, ValueError, TypeError):
        return Doc(kind_of(p), note="it could not be read")


def _pages(p: Path, pages: str, limit: int) -> Doc:
    from alice.tools.base import ToolError
    from alice.tools.files import read_pdf

    try:
        return Doc("PDF", read_pdf(p, pages or None, limit))
    except ToolError as e:
        return Doc("PDF", note=str(e))


def main(argv: list[str]) -> int:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    except (ImportError, ValueError, OSError):
        pass  # Windows has no such limit, and macOS may refuse it: the time limit still holds
    p = Path(argv[0])
    try:
        doc = extract(p, int(argv[1])) if len(argv) < 3 else _pages(p, argv[2].removeprefix("--pages="), int(argv[1]))
    except Unreadable as e:
        doc = Doc(kind_of(p), note=f"it could not be read ({e})")
    except (Exception, MemoryError, RecursionError) as e:  # noqa: BLE001 - whatever is in the file, the answer is a Doc
        doc = Doc(kind_of(p), note=f"it could not be read ({type(e).__name__})")
    sys.stdout.buffer.write(json.dumps(asdict(doc)).encode("ascii"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
