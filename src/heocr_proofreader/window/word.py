"""Read the body text of a Word file chosen for Gemini paste."""

from pathlib import Path
from xml.etree.ElementTree import Element, ParseError
from zipfile import BadZipFile, ZipFile

from defusedxml.ElementTree import parse
from defusedxml.common import DefusedXmlException

from heocr_proofreader.parts import PartError

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
BREAKS = {W + "tab": "\t", W + "cr": "\n", W + "noBreakHyphen": "\u2011", W + "softHyphen": "\u00ad"}


def _paragraph(node: Element) -> str:
    words = []
    for run in node.iter():
        if run.tag == W + "t":
            words.append(run.text or "")
        elif run.tag == W + "br":
            words.append("\f" if run.get(W + "type") == "page" else "\n")
        elif run.tag in BREAKS:
            words.append(BREAKS[run.tag])
    return "".join(words)


def read_word(path: Path) -> str:
    """Read printed text without extracting files or altering spelling and niqqud."""
    if path.suffix.lower() != ".docx":
        raise PartError("not_supported")
    try:
        with ZipFile(path) as archive:
            document = archive.getinfo("word/document.xml")
            if document.flag_bits & 1:
                raise PartError("encrypted")
            with archive.open(document) as content:
                body = parse(content).getroot().find(W + "body")
    except (BadZipFile, KeyError, OSError, ParseError, DefusedXmlException) as error:
        raise PartError("unreadable") from error
    if body is None:
        raise PartError("unreadable")
    text = "\n\n".join(_paragraph(node) for node in body.iter(W + "p"))
    if not text.strip():
        raise PartError("no_pages")
    return text


def read_word_anchors(path: Path) -> list[str]:
    """The first words of each page as a typist marked them: runs highlighted light blue (cyan). Empty when there are none."""
    from heocr_proofreader.imported import anchors_in

    try:
        with ZipFile(path) as archive:
            with archive.open("word/document.xml") as content:
                body = parse(content).getroot().find(W + "body")
    except (BadZipFile, KeyError, OSError, ParseError, DefusedXmlException):
        return []
    runs: list[tuple[str, bool]] = []
    for run in (body.iter(W + "r") if body is not None else ()):
        shade = run.find(f"{W}rPr/{W}highlight")
        text = "".join(t.text or "" for t in run.iter(W + "t"))
        if text:
            runs.append((text, shade is not None and shade.get(W + "val") == "cyan"))
    return anchors_in(runs)
