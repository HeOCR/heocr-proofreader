from types import SimpleNamespace
from xml.etree import ElementTree
from zipfile import ZipFile

from heocr_proofreader.intake import create_book
from heocr_proofreader.model import PageText, TextLine, Token
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from heocr_proofreader.workflow import Session
from support import SCANS, parts


def test_first_line_can_continue_or_begin_a_word_paragraph(tmp_path):
    store = create_book(SCANS, tmp_path, "ספר לדוגמה")
    first, second, *_ = store.book().pages
    store.save_text(PageText(first, [TextLine("line", [Token("word", "רוח שקטה")])]))
    store.save_text(PageText(second, [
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
            assert view["text"]["lines"][0]["starts"] is start
            target = tmp_path / f"{name}.docx"
            session.export(target)
            with ZipFile(target) as doc:
                root = ElementTree.fromstring(doc.read("word/document.xml"))
            return ["".join(node.text for node in p.findall(".//{*}t")) for p in root.findall(".//{*}p")]

        assert "רוח שקטה על המים. עבר ענן." in choose(False, "continued")
        separated = choose(True, "separate")
        assert "רוח שקטה" in separated and "על המים. עבר ענן." in separated
    finally:
        session.close()
