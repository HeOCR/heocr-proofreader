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
            with ZipFile(target) as doc:
                root = ElementTree.fromstring(doc.read("word/document.xml"))
            return ["".join(node.text for node in p.findall(".//{*}t")) for p in root.findall(".//{*}p")]

        assert session.page_view(second)["continuation"] == {"line": "line", "joins": False, "enabled": True}
        label = "[7] " if folio else ""
        assert f"רוח שקטה {label}על המים. עבר ענן." in choose(False, "continued")
        separated = choose(True, "separate")
        assert "רוח שקטה" in separated and f"{label}על המים. עבר ענן." in separated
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
        with ZipFile(target) as doc:
            root = ElementTree.fromstring(doc.read("word/document.xml"))
        paragraphs = ["".join(t.text for t in p.findall(".//{*}t")) for p in root.findall(".//{*}p")]
        assert paragraphs == ["ליד החלון עמד ילד והביט", "[7] בעננים הלבנים. הוא שמע קול."]
    finally:
        reopened.close()
