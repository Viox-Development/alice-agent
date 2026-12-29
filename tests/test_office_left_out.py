"""Office text that was dropped or misordered without a word."""

import zipfile

from alice import docread

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def _zip(path, parts):
    with zipfile.ZipFile(path, "w") as z:
        for name, text in parts.items():
            z.writestr(name, text)
    return path


def test_word_content_controls_are_read(tmp_path):
    def p(t):
        return f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>"

    def sdt(x):
        return f"<w:sdt><w:sdtContent>{x}</w:sdtContent></w:sdt>"

    cell = f"<w:tc>{p('in a cell')}</w:tc>"
    body = (sdt(p("whole block")) + f"<w:p>{sdt('<w:r><w:t>inline field</w:t></w:r>')}</w:p>"
            + f"<w:tbl>{sdt('<w:tr>' + sdt(cell) + '</w:tr>')}</w:tbl>")
    f = _zip(tmp_path / "a.docx", {"word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>"})
    text = docread.extract(f, 10_000).text
    assert "whole block" in text and "inline field" in text and "in a cell" in text


def _book(path, rows):
    return _zip(path, {
        "xl/workbook.xml": f'<workbook {S} {R}><sheets><sheet name="One" r:id="a"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                      '<Relationship Id="a" Target="s.xml"/></Relationships>',
        "xl/s.xml": f"<worksheet {S}><sheetData>{rows}</sheetData></worksheet>"})


def test_sheet_rows_and_columns_left_out_are_said(tmp_path, monkeypatch):
    monkeypatch.setattr(docread, "SHEET_ROWS", 2)
    monkeypatch.setattr(docread, "SHEET_COLS", 2)
    row = '<row><c><v>1</v></c></row>'
    assert docread.extract(_book(tmp_path / "rows.xlsx", row * 3), 10_000).cut
    assert docread.extract(_book(tmp_path / "cols.xlsx", "<row>" + "<c><v>1</v></c>" * 3 + "</row>"), 10_000).cut
    assert not docread.extract(_book(tmp_path / "all.xlsx", row * 2), 10_000).cut


def test_slides_come_in_the_order_of_the_presentation(tmp_path):
    ns = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
    a = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'

    def slide(t):
        return f"<p:sld {ns} {a}><a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:sld>"

    f = _zip(tmp_path / "a.pptx", {
        "ppt/presentation.xml": f'<p:presentation {ns} {R}><p:sldIdLst><p:sldId id="256" r:id="b"/>'
                                '<p:sldId id="257" r:id="a"/></p:sldIdLst></p:presentation>',
        "ppt/_rels/presentation.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                           '<Relationship Id="a" Target="slides/slide1.xml"/>'
                                           '<Relationship Id="b" Target="slides/slide2.xml"/></Relationships>',
        "ppt/slides/slide1.xml": slide("Closing"), "ppt/slides/slide2.xml": slide("Opening")})
    text = docread.extract(f, 10_000).text
    assert text.index("Opening") < text.index("Closing")
