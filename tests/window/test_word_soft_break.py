"""A yellow mark over the end of one paragraph and the start of the next is a wrong soft break, not text."""

import zipfile

from heocr_proofreader.window.word import read_word

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
Y = '<w:rPr><w:highlight w:val="yellow"/></w:rPr>'


def _doc(tmp_path, body):
    path = tmp_path / "t.docx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", f"<w:document {NS}><w:body>{body}</w:body></w:document>")
    return path


def test_yellow_across_paragraphs_joins_them(tmp_path):
    body = (
        f"<w:p><w:r><w:t>אחד שניים </w:t></w:r><w:r>{Y}<w:t>שלו</w:t></w:r></w:p>"
        f"<w:p><w:r>{Y}<w:t>שה</w:t></w:r><w:r><w:t> ארבעה</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>פסקה אחרת</w:t></w:r></w:p>"
    )
    assert read_word(_doc(tmp_path, body)) == "אחד שניים שלו שה ארבעה\n\nפסקה אחרת"


def test_plain_paragraphs_stay_apart(tmp_path):
    body = "<w:p><w:r><w:t>אחד</w:t></w:r></w:p><w:p><w:r><w:t>שניים</w:t></w:r></w:p>"
    assert read_word(_doc(tmp_path, body)) == "אחד\n\nשניים"
