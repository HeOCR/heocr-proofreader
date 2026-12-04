from types import SimpleNamespace
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

from heocr_proofreader.intake import create_book
from heocr_proofreader.model import PageText, TextLine, Token
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from heocr_proofreader.workflow import Session
from support import SCANS, parts


def _word_paragraphs(target):
    with ZipFile(target) as doc:
        root = ElementTree.fromstring(doc.read("word/document.xml"))
    return ["".join((node.text or "") if node.tag.endswith("}t") else "\n" if node.tag.endswith("}br") else ""
                    for node in p.iter())
            for p in root.findall(".//{*}p")]


@pytest.mark.parametrize('folio', [False, True])
def test_first_line_can_continue_or_begin_a_word_paragraph(tmp_path, folio):
    store = create_book(SCANS, tmp_path, "ספר לדוגמה")
    first, second, *_ = store.book().pages
    store.save_text(PageText(first, [TextLine("line", [Token("word", "רוח שקטה")])]))
    margins = [TextLine("folio", [Token("folio", "7")], kind="page_number")] if folio else []
    store.save_text(PageText(second, [
        *margins,
        TextLine("line", [Token("word", "על המים.")], box=(.1, .1, .9, .14)),
        TextLine("next", [Token("next", "עבר ענן.")], box=(.1, .16, .9, .2)),
    ]))
    fixture = parts(services=False, reading=SimpleNamespace(local_readers=lambda: []))
    settings = Settings()
    session = Session(store, settings, parts=fixture)
    api = Api(settings)
    api._session = session
    try:
        def choose(start, name):
            view = api.call("edit", second, {"do": "paragraph", "line": "line", "start": start})
            assert view["text"]["lines"][len(margins)]["starts"] is start
            assert view["continuation"] == {"line": "line", "joins": not start, "enabled": True}
            target = tmp_path / f"{name}.docx"
            session.export(target)
            return _word_paragraphs(target)

        assert session.page_view(second)["continuation"] == {"line": "line", "joins": False, "enabled": True}
        boundary = "\n7\n" if folio else " "
        assert choose(False, "continued") == [f"רוח שקטה{boundary}על המים. עבר ענן."]
        assert choose(True, "separate") == ["רוח שקטה", *(["7"] if folio else []), "על המים. עבר ענן."]
    finally:
        session.close()


def test_default_continuation_is_visible_and_an_explicit_break_survives_reopening(tmp_path):
    store = create_book(SCANS, tmp_path, "ספר לדוגמה")
    first, second, *_ = store.book().pages
    store.save_text(PageText(first, [
        TextLine("lead", [Token("lead", "ליד החלון")], box=(.1, .68, .9, .71)),
        TextLine("end", [Token("end", "עמד ילד והביט")], box=(.1, .72, .9, .75)),
    ]))
    store.save_text(PageText(second, [
        TextLine("head", [Token("head", "פתקים")], kind="running_head"),
        TextLine("folio", [Token("folio", "7")], kind="page_number"),
        TextLine("line", [Token("word", "בעננים הלבנים.")], box=(.1, .15, .9, .18)),
        TextLine("next", [Token("next", "הוא שמע קול.")], box=(.1, .19, .9, .22)),
    ]))
    fixture = parts(services=False, reading=SimpleNamespace(local_readers=lambda: []))
    settings = Settings()
    session = Session(store, settings, parts=fixture)
    try:
        assert session.show(second)["continuation"] == {"line": "line", "joins": True, "enabled": True}
        session.edit(second, {"do": "paragraph", "line": "line", "start": True})
        assert session.page_view(second)["continuation"] == {"line": "line", "joins": False, "enabled": True}
    finally:
        session.close()

    reopened = Session(store, settings, parts=fixture)
    try:
        assert reopened.show(second)["continuation"] == {"line": "line", "joins": False, "enabled": True}
        target = tmp_path / "separate.docx"
        reopened.export(target)
        assert _word_paragraphs(target) == [
            "ליד החלון עמד ילד והביט", "פתקים", "7", "בעננים הלבנים. הוא שמע קול.",
        ]
    finally:
        reopened.close()


def test_explicit_continuation_survives_an_anchored_footnote(tmp_path):
    store = create_book(SCANS, tmp_path, "ספר לדוגמה")
    first, second, *_ = store.book().pages
    store.save_text(PageText(first, [
        TextLine("body", [Token("word", "הלך¹) בכפר")]),
        TextLine("foot", [Token("foot", "1) הערה קצרה")], kind="footnote"),
    ]))
    store.save_text(PageText(second, [
        TextLine("body", [Token("word", "ושם פגש חבר.")], starts=False),
    ]))
    fixture = parts(services=False, reading=SimpleNamespace(local_readers=lambda: []))
    session = Session(store, Settings(), parts=fixture)
    try:
        assert session.page_view(second)["continuation"] == {"line": "body", "joins": True, "enabled": True}
        target = tmp_path / "continued.docx"
        session.export(target)
        with ZipFile(target) as doc:
            root = ElementTree.fromstring(doc.read("word/document.xml"))
            notes = ElementTree.fromstring(doc.read("word/footnotes.xml"))
        assert len(root.findall(".//{*}p")) == len(root.findall(".//{*}footnoteReference")) == len(notes) == 1
        assert _word_paragraphs(target) == ["הלך\u200b¹) בכפר ושם פגש חבר."]
    finally:
        session.close()
