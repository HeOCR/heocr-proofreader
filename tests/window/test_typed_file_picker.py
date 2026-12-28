"""The picker of a typed file takes Word and text files at once: with a filter for each, the files of the other kind are greyed out."""
from types import SimpleNamespace

import pytest

from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api

webview = pytest.importorskip("webview")


@pytest.mark.parametrize("language", ["he", "en"])
def test_word_and_text_files_can_be_chosen_at_once(tmp_path, language):
    from webview.util import parse_file_type

    asked = {}
    api = Api(Settings(language=language, library=str(tmp_path)))
    api._window = SimpleNamespace(create_file_dialog=lambda kind, **more: asked.update(more) or [str(tmp_path / "book.docx")])
    assert api._pick_reference() == tmp_path / "book.docx"
    only, = asked["file_types"]
    label, kinds = parse_file_type(only)
    assert label and set(kinds.split(";")) == {"*.docx", "*.txt"}
