"""The list of what review changed in a typed file: one row a place, as a Word table, a CSV sheet or plain text."""

from __future__ import annotations

import csv
import io
import os
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from heocr_proofreader.parts import PartError

FORMATS = ("word", "csv", "text")
HEADERS = {"page": "עמוד", "line": "שורה", "typed": "בקובץ המוקלד", "text": "אחרי ההגהה", "by": "הוכרע",
           "proofreader": "המגיה", "heocr": "HeOCR", "untyped": "העמוד לא היה בקובץ", "added": "הטקסט שלו נוסף לקובץ",
           "marked": "הטקסט שלו לא נוסף; שורה בקובץ מסמנת את מקומו", "read": "הטקסט שבקובץ נקרא מהסריקה ולא נבדק",
           "absent": "העמוד לא נקרא, ואין לו טקסט בקובץ"}
_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_P = "http://schemas.openxmlformats.org/package/2006/relationships"
_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_COLUMNS = ("page", "line", "typed", "text", "by")


def write_file(target: Path, data: bytes) -> None:
    """``data`` at ``target``, written beside it and moved over it; refused while a word processor has the file open."""
    owners = (f".~lock.{target.name}#", f"~${target.name}", f"~${target.name[2:]}")
    if target.exists() and any(target.with_name(name).exists() for name in owners):
        raise PartError("file_open")
    fd, temp = tempfile.mkstemp(prefix="." + target.name + ".", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.replace(temp, target)
        except PermissionError as error:
            raise PartError("file_open") from error
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _cells(row: dict, labels: dict) -> list[str]:
    if "untyped" in row:  # a whole page, or pages in a row, that the typist left out
        return [str(row["page"]), "", labels["untyped"], labels[row["untyped"]], ""]
    return [str(row["page"]), str(row["line"]), row["typed"], row["text"], labels.get(row["by"], row["by"])]


def _cell(text: str, header: bool) -> str:
    bold = "<w:b/><w:bCs/>" if header else ""
    run = f'<w:r><w:rPr>{bold}<w:rtl/></w:rPr><w:t xml:space="preserve">{escape(text)}</w:t></w:r>' if text else ""
    return f'<w:tc><w:p><w:pPr><w:bidi/></w:pPr>{run}</w:p></w:tc>'


def _word(rows: list[dict], labels: dict, title: str) -> bytes:
    head = "<w:tr><w:trPr><w:tblHeader/></w:trPr>" + "".join(_cell(labels[c], True) for c in _COLUMNS) + "</w:tr>"
    body = "".join("<w:tr>" + "".join(_cell(cell, False) for cell in _cells(row, labels)) + "</w:tr>" for row in rows)
    borders = "".join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
                      for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
    grid = "<w:gridCol/>" * len(_COLUMNS)
    table = (f'<w:tbl><w:tblPr><w:bidiVisual/><w:tblW w:w="5000" w:type="pct"/><w:tblBorders>{borders}</w:tblBorders></w:tblPr>'
             f'<w:tblGrid>{grid}</w:tblGrid>{head}{body}</w:tbl>')
    heading = f'<w:p><w:pPr><w:bidi/></w:pPr><w:r><w:rPr><w:b/><w:bCs/><w:rtl/></w:rPr><w:t xml:space="preserve">{escape(title)}</w:t></w:r></w:p>'
    files = {
        "[Content_Types].xml": f'{_XML}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                               '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                               '<Default Extension="xml" ContentType="application/xml"/>'
                               '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                               '</Types>',
        "_rels/.rels": f'{_XML}<Relationships xmlns="{_P}"><Relationship Id="r1" Type="{_R}/officeDocument" Target="word/document.xml"/></Relationships>',
        "word/document.xml": f'{_XML}<w:document xmlns:w="{_W}"><w:body>{heading}{table}<w:p/>'
                             '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1080" w:bottom="1440" '
                             'w:left="1080" w:header="720" w:footer="720" w:gutter="0"/><w:bidi/></w:sectPr></w:body></w:document>',
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return out.getvalue()


def export_changes(rows: list[dict], target: Path, list_format: str = "word", *, title: str = "",
                   labels: dict | None = None) -> dict:
    """``rows`` ({"page", "line", "typed", "text", "by"}, or {"page", "untyped"} for pages that were not typed) at ``target`` as ``list_format``: "word", "csv" (UTF-8 with a
    byte-order mark, so a spreadsheet reads Hebrew) or "text" (one row a line, tab apart)."""
    if list_format not in FORMATS:
        raise PartError("bad_change")
    labels = {**HEADERS, **(labels or {})}
    if list_format == "word":
        data = _word(rows, labels, title)
    else:
        out = io.StringIO(newline="")
        if list_format == "csv":
            writer = csv.writer(out, lineterminator="\r\n")
            writer.writerow([labels[c] for c in _COLUMNS])
            writer.writerows(_cells(row, labels) for row in rows)
        else:
            out.write("\t".join(labels[c] for c in _COLUMNS) + "\n")
            for row in rows:
                out.write("\t".join(cell.replace("\t", " ") for cell in _cells(row, labels)) + "\n")
        data = ("\ufeff" if list_format == "csv" else "").encode("utf-8") + out.getvalue().encode("utf-8")
    write_file(target, data)
    return {"rows": len(rows)}
