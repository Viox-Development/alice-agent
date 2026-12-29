"""In-app preview of Word / Excel / PowerPoint files (alice/app/office_preview.py), read with the standard library."""

import zipfile

import pytest

from alice.app.office_preview import OfficeError, office_html

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _zip(path, parts):
    with zipfile.ZipFile(path, "w") as z:
        for name, text in parts.items():
            z.writestr(name, text)
    return path


def test_docx_headings_runs_lists_tables_and_escaping(tmp_path):
    body = f"""<w:document {W}><w:body>
      <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>F-16 &lt;Viper&gt;</w:t></w:r></w:p>
      <w:p><w:r><w:rPr><w:b/></w:rPr><w:t>Bold</w:t></w:r><w:r><w:t xml:space="preserve"> and plain</w:t></w:r></w:p>
      <w:p><w:pPr><w:numPr><w:ilvl w:val="0"/></w:numPr></w:pPr><w:r><w:t>one</w:t></w:r></w:p>
      <w:p><w:pPr><w:numPr><w:ilvl w:val="1"/></w:numPr></w:pPr><w:r><w:t>two</w:t></w:r></w:p>
      <w:tbl><w:tr><w:tc><w:p><w:r><w:t>Speed</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Mach 2</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
    </w:body></w:document>"""
    out = office_html(_zip(tmp_path / "a.docx", {"word/document.xml": body}))
    assert "<h1>F-16 &lt;Viper&gt;</h1>" in out
    assert "<p><strong>Bold</strong> and plain</p>" in out
    assert "<ul><li>one</li>" in out.replace("\n", "") and 'margin-left:1.5em">two' in out
    assert "<td>Speed</td><td>Mach 2</td>" in out


def test_xlsx_sheets_shared_strings_and_numbers(tmp_path):
    s = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    r = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    parts = {
        "xl/workbook.xml": f'<workbook {s} {r}><sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                      '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/sharedStrings.xml": f"<sst {s}><si><t>Name</t></si><si><t>F-16</t></si></sst>",
        "xl/worksheets/sheet1.xml": f'<worksheet {s}><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c>'
                                    f'<c r="C1"><v>42</v></c></row><row r="2"><c r="A2" t="s"><v>1</v></c></row>'
                                    "</sheetData></worksheet>",
    }
    out = office_html(_zip(tmp_path / "b.xlsx", parts))
    assert "<h3>Data</h3>" in out
    assert "<tr><td>Name</td><td></td><td>42</td></tr>" in out and "<td>F-16</td>" in out


def test_xlsx_cells_without_reference_follow_the_previous_cell(tmp_path):
    # "r" is optional in a cell: some writers leave it out, and each cell is then the one after the previous
    s = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    r = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    parts = {
        "xl/workbook.xml": f'<workbook {s} {r}><sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                      '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": f'<worksheet {s}><sheetData><row><c><v>1</v></c><c><v>2</v></c>'
                                    '<c r="E1"><v>5</v></c><c><v>6</v></c></row></sheetData></worksheet>',
    }
    out = office_html(_zip(tmp_path / "c.xlsx", parts))
    assert "<tr><td>1</td><td>2</td><td></td><td></td><td>5</td><td>6</td></tr>" in out


def test_pptx_slides_in_order(tmp_path):
    a = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'

    def slide(*texts):
        return f"<sld {a}>" + "".join(f"<a:p><a:r><a:t>{t}</a:t></a:r></a:p>" for t in texts) + "</sld>"

    out = office_html(_zip(tmp_path / "c.pptx", {"ppt/slides/slide10.xml": slide("Last"),
                                                  "ppt/slides/slide2.xml": slide("Intro", "Body text")}), "Slayt")
    assert out.index("Intro") < out.index("Last")
    assert "<h3>Slayt 1 · Intro</h3><p>Body text</p>" in out


def test_broken_or_foreign_files_raise(tmp_path):
    bad = tmp_path / "x.docx"
    bad.write_bytes(b"not a zip")
    with pytest.raises(OfficeError):
        office_html(bad)
    with pytest.raises(OfficeError):
        office_html(_zip(tmp_path / "y.docx", {"other.xml": "<a/>"}))


def test_a_cut_preview_says_so(tmp_path, monkeypatch):
    from alice.app import office_preview

    body = f"<w:document {W}><w:body>" + "<w:p><w:r><w:t>line</w:t></w:r></w:p>" * 50 + "</w:body></w:document>"
    p = _zip(tmp_path / "long.docx", {"word/document.xml": body})
    assert "too long" not in office_html(p)
    monkeypatch.setattr(office_preview, "MAX_HTML", 100)
    out = office_html(p)
    assert out.startswith("<p><em>This file is too long") and out.endswith(">")
