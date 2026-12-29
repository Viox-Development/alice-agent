"""Word, Excel and PowerPoint files as HTML for the in-app preview, with the standard library only.

An .docx/.xlsx/.pptx file is a zip of XML parts: the text, its headings, bold/italic, lists and tables are read from
them and written as plain HTML (every piece of text escaped). Pictures, charts and layout are left out: this is for
reading a file ALICE made on a computer that has no Office, not for editing it. The client sanitizes the HTML again.
"""

from __future__ import annotations

import html
import re
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET

from alice.i18n import _

OFFICE_EXT = {".docx", ".xlsx", ".pptx"}
MAX_PART = 30_000_000  # uncompressed bytes of one XML part: a zip bomb stops here
MAX_ROWS, MAX_COLS = 300, 40  # per sheet
MAX_HTML = 2_000_000

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"


class OfficeError(Exception):
    """The file is not a readable Office file (damaged, encrypted or an old binary .doc)."""


def _part(z: zipfile.ZipFile, name: str) -> ET.Element | None:
    try:
        info = z.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_PART:
        raise OfficeError("part too large")
    try:
        return ET.fromstring(z.read(info))
    except ET.ParseError as e:
        raise OfficeError(str(e)) from None


def _esc(text: str) -> str:
    return html.escape(text, quote=False)


# ----------------------------------------------------------------------- Word
def _inside(e: ET.Element):
    """The children of e, with those of a content control (a form field, a contents list) in its place."""
    for c in e:
        if c.tag in (W + "sdt", W + "sdtContent", W + "customXml"):
            yield from _inside(c)
        else:
            yield c


def _run_html(r: ET.Element) -> str:
    out = []
    for c in r:
        if c.tag == W + "t":
            out.append(_esc(c.text or ""))
        elif c.tag == W + "tab":
            out.append("&emsp;")
        elif c.tag in (W + "br", W + "cr"):
            out.append("<br>")
    text = "".join(out)
    if not text:
        return ""
    rpr = r.find(W + "rPr")
    if rpr is not None:
        def on(tag: str) -> bool:
            e = rpr.find(W + tag)
            return e is not None and e.get(W + "val", "true") not in ("0", "false", "none")
        if on("b"):
            text = f"<strong>{text}</strong>"
        if on("i"):
            text = f"<em>{text}</em>"
        if on("u"):
            text = f"<u>{text}</u>"
        if on("strike"):
            text = f"<s>{text}</s>"
    return text


def _para_html(p: ET.Element) -> str:
    parts = []
    for c in _inside(p):
        if c.tag == W + "r":
            parts.append(_run_html(c))
        elif c.tag in (W + "hyperlink", W + "ins", W + "smartTag", W + "fldSimple"):
            parts.extend(_run_html(r) for r in c.iter(W + "r"))
    return "".join(parts)


def _para_kind(p: ET.Element) -> tuple[str, int]:
    """("h1".."h6" | "li" | "p", list level)."""
    ppr = p.find(W + "pPr")
    if ppr is None:
        return "p", 0
    style = ppr.find(W + "pStyle")
    val = (style.get(W + "val") or "") if style is not None else ""
    m = re.match(r"(?i)(?:heading|başlık|baslik)\s*(\d)", val)
    if m:
        return f"h{min(6, max(1, int(m.group(1))))}", 0
    if val.lower() == "title":
        return "h1", 0
    if val.lower() == "subtitle":
        return "h2", 0
    num = ppr.find(W + "numPr")
    if num is not None or val.lower().startswith(("list", "liste")):
        lvl = num.find(W + "ilvl") if num is not None else None
        return "li", int(lvl.get(W + "val") or 0) if lvl is not None else 0
    return "p", 0


def _table_html(t: ET.Element) -> str:
    rows = []
    for tr in (x for x in _inside(t) if x.tag == W + "tr"):
        cells = []
        for tc in (x for x in _inside(tr) if x.tag == W + "tc"):
            inner = "<br>".join(x for x in (_para_html(p) for p in tc.iter(W + "p")) if x)
            cells.append(f"<td>{inner}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return "<table>" + "".join(rows) + "</table>"


def docx_html(z: zipfile.ZipFile) -> str:
    doc = _part(z, "word/document.xml")
    body = doc.find(W + "body") if doc is not None else None
    if body is None:
        raise OfficeError("no document body")
    out: list[str] = []
    in_list = False
    for block in _inside(body):
        if block.tag == W + "p":
            kind, level = _para_kind(block)
            inner = _para_html(block)
            if kind == "li":
                if not in_list:
                    out.append("<ul>")
                    in_list = True
                pad = f' style="margin-left:{level * 1.5}em"' if level else ""
                out.append(f"<li{pad}>{inner}</li>")
                continue
            if in_list:
                out.append("</ul>")
                in_list = False
            if inner:
                out.append(f"<{kind}>{inner}</{kind}>")
        elif block.tag == W + "tbl":
            if in_list:
                out.append("</ul>")
                in_list = False
            out.append(_table_html(block))
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


# ----------------------------------------------------------------------- Excel
def _col_index(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]*", ref).group(0):  # type: ignore[union-attr]
        n = n * 26 + ord(ch) - 64
    return max(n - 1, 0)


# The built-in number formats that are dates or times; a workbook's own formats start at 164.
DATE_FORMATS = {*range(14, 23), *range(27, 37), *range(45, 48), *range(50, 59)}


def is_date_format(code: str) -> bool:
    # quoted text, escapes and [Red] or [$-41F] are not part of the pattern; [h]:mm is
    code = re.sub(r'"[^"]*"|\\.|\[(?!h+\]|m+\]|s+\])[^\]]*\]', "", code, flags=re.I)
    return bool(re.search(r"[ymdhs]", code.split(";")[0], re.I)) and "general" not in code.lower()


def _date_styles(z: zipfile.ZipFile) -> set[int]:
    """The cell styles (index into cellXfs) that show their number as a date or time: a date is stored as a day count."""
    root = _part(z, "xl/styles.xml")
    if root is None:
        return set()
    own = {}
    for f in root.iter(S + "numFmt"):
        own[f.get("numFmtId")] = is_date_format(f.get("formatCode") or "")
    xfs = root.find(S + "cellXfs")
    out = set()
    for i, xf in enumerate(xfs if xfs is not None else []):
        fmt = xf.get("numFmtId") or "0"
        if own.get(fmt, fmt.isdigit() and int(fmt) in DATE_FORMATS):
            out.add(i)
    return out


def as_date(value: str, epoch: datetime) -> str:
    try:
        n = float(value)
        at = epoch + timedelta(seconds=round(n * 86400))
    except (ValueError, OverflowError):
        return value
    if 0 <= n < 1:
        return f"{at:%H:%M:%S}".removesuffix(":00")
    return f"{at:%Y-%m-%d}" if n == int(n) else f"{at:%Y-%m-%d %H:%M}"


def _filled(e: ET.Element) -> bool:
    return any(x.tag in (S + "v", S + "t") and x.text for x in e.iter())


def xlsx_html(z: zipfile.ZipFile, max_rows: int = MAX_ROWS, max_cols: int = MAX_COLS,
              left: list[str] | None = None) -> str:
    """left: gets the name of each sheet that has more than is shown."""
    shared: list[str] = []
    sst = _part(z, "xl/sharedStrings.xml")
    if sst is not None:
        shared = ["".join(t.text or "" for t in si.iter(S + "t")) for si in sst.findall(S + "si")]
    wb = _part(z, "xl/workbook.xml")
    rels = _part(z, "xl/_rels/workbook.xml.rels")
    dates = _date_styles(z)
    pr = wb.find(S + "workbookPr") if wb is not None else None
    epoch = datetime(1904, 1, 1) if pr is not None and pr.get("date1904") in ("1", "true") else datetime(1899, 12, 30)
    targets = {r.get("Id"): r.get("Target", "") for r in (rels if rels is not None else [])}
    sheets = []
    for sh in (wb.iter(S + "sheet") if wb is not None else []):
        target = targets.get(sh.get(R + "id"), "")
        path = target.lstrip("/") if target.startswith("/") else "xl/" + target
        sheets.append((sh.get("name") or "", path))
    out = []
    for name, path in sheets:
        root = _part(z, path)
        if root is None:
            continue
        rows = []
        more = False
        for row in root.iter(S + "row"):
            if len(rows) >= max_rows:
                if _filled(row):
                    more = True
                    break
                continue
            cells: dict[int, str] = {}
            col = -1
            for c in row.findall(S + "c"):
                # "r" (e.g. "C7") is optional: a cell without it is the one after the previous cell
                ref = c.get("r")
                col = _col_index(ref) if ref else col + 1
                if col >= max_cols:
                    more = more or _filled(c)
                    continue
                t, v = c.get("t"), c.find(S + "v")
                if t == "s" and v is not None and (v.text or "").isdigit() and int(v.text) < len(shared):
                    val = shared[int(v.text)]
                elif t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(S + "t"))
                else:
                    val = (v.text or "") if v is not None else ""
                    if t == "b":
                        val = {"1": "TRUE", "0": "FALSE"}.get(val, val)
                    elif t in (None, "n") and val and (c.get("s") or "0").isdigit() and int(c.get("s") or 0) in dates:
                        val = as_date(val, epoch)
                cells[col] = val
            if cells:
                width = max(cells) + 1
                rows.append("<tr>" + "".join(f"<td>{_esc(cells.get(i, ''))}</td>" for i in range(width)) + "</tr>")
        out.append(f"<h3>{_esc(name)}</h3>" + ("<table>" + "".join(rows) + "</table>" if rows else "<p>—</p>"))
        if more:
            out.append("<p>…</p>")
            if left is not None:
                left.append(name)
    if not out:
        raise OfficeError("no sheets")
    return "\n".join(out)


# ----------------------------------------------------------------------- PowerPoint
def _slide_order(z: zipfile.ZipFile, names: list[str]) -> list[str]:
    """The slides as the presentation shows them: moving one there does not rename its file."""
    root, rels = _part(z, "ppt/presentation.xml"), _part(z, "ppt/_rels/presentation.xml.rels")
    if root is None or rels is None:
        return names
    targets = {r.get("Id"): r.get("Target", "") for r in rels}
    listed = [targets.get(s.get(R + "id"), "") for s in root.iter(P + "sldId")]
    order = [t.lstrip("/") if t.startswith("/") else "ppt/" + t for t in listed]
    order = [n for n in order if n in names]
    return order or names


def pptx_html(z: zipfile.ZipFile, slide_label: str = "Slide") -> str:
    names = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                   key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)))  # type: ignore[union-attr]
    out = []
    for i, n in enumerate(_slide_order(z, names), 1):
        root = _part(z, n)
        if root is None:
            continue
        paras = []
        for p in root.iter(A + "p"):
            text = "".join(t.text or "" for t in p.iter(A + "t")).strip()
            if text:
                paras.append(_esc(text))
        body = "".join(f"<p>{x}</p>" for x in paras[1:])
        title = paras[0] if paras else ""
        out.append(f'<section class="slide"><h3>{_esc(slide_label)} {i}' + (f" · {title}" if title else "")
                   + f"</h3>{body}</section>")
    if not out:
        raise OfficeError("no slides")
    return "\n".join(out)


def office_html(path: Path, slide_label: str = "Slide") -> str:
    ext = path.suffix.lower()
    try:
        with zipfile.ZipFile(path) as z:
            if ext == ".docx":
                out = docx_html(z)
            elif ext == ".xlsx":
                out = xlsx_html(z)
            elif ext == ".pptx":
                out = pptx_html(z, slide_label)
            else:
                raise OfficeError("not an Office file")
    except (zipfile.BadZipFile, OSError, KeyError, ValueError) as e:
        raise OfficeError(str(e)) from None
    if len(out) <= MAX_HTML:
        return out
    # cut after a whole tag, and said at the top, where an unclosed table can't swallow it
    note = _("This file is too long to show whole: only its beginning is here. Use Open to see the rest.")
    return f"<p><em>{_esc(note)}</em></p>\n" + out[:out.rfind(">", 0, MAX_HTML) + 1]
