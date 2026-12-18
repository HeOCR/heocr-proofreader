"""Word import and split safety at the window bridge."""

import sys
import zipfile
from types import SimpleNamespace
from unittest.mock import Mock

from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api


def test_paste_word_uses_native_selection_and_current_scope(tmp_path, monkeypatch):
    document = tmp_path / "fixture.docx"
    with zipfile.ZipFile(document, "w") as archive:
        archive.writestr("word/document.xml", """<w:document
          xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          <w:body>
            <w:p><w:r><w:t>דּ</w:t></w:r><w:r><w:t>לת</w:t><w:tab/><w:t>קטנה</w:t></w:r></w:p>
            <w:p><w:r><w:br w:type="page"/><w:t>מנעול</w:t></w:r></w:p>
          </w:body></w:document>""")
    api = Api(Settings())
    result = {"pages": ["p0001"], "left": [], "unsure": []}
    api._session = Mock()
    api._session.paste.return_value = result
    api._window = SimpleNamespace(create_file_dialog=Mock(side_effect=[(str(document),), str(document), None]))
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(OPEN=10)))

    assert api.paste_word("p0001") == result
    api._session.paste.assert_called_with("דּלת\tקטנה\n\n\fמנעול", "p0001")
    assert api.paste_word() == result
    api._session.paste.assert_called_with("דּלת\tקטנה\n\n\fמנעול", None)
    assert api.paste_word("p0001") is None
    assert api._session.paste.call_count == 2


def test_paste_word_rejects_unreadable_document(tmp_path, monkeypatch):
    document = tmp_path / "unreadable.docx"
    document.write_bytes(b"broken")
    api = Api(Settings())
    api._session = Mock()
    monkeypatch.setattr(api, "_pick_pasted_word", lambda: document)

    assert api.paste_word() == {"error": "unreadable"}
    api._session.paste.assert_not_called()


def test_recut_is_delegated_to_the_session_even_when_a_reader_is_busy():
    api = Api(Settings())
    api._session = Mock()
    api._session.book_view.return_value = {"pages": [{"id": "p0001r", "source_index": 0, "state": "reading"}]}
    api._session.page_view.return_value = {"busy": ["heocr"]}

    api._session.set_split.return_value = ["p0001r", "p0001l"]
    assert api.call("set_split", 0, .4, 0) == ["p0001r", "p0001l"]
    api._session.set_split.assert_called_once_with(0, .4, 0)
    api._session.page_view.assert_not_called()


def test_a_reference_file_is_read_as_utf8_or_windows_hebrew(tmp_path):
    import pytest

    from heocr_proofreader.window import read_reference

    utf8, legacy, empty = tmp_path / "a.txt", tmp_path / "b.txt", tmp_path / "c.txt"
    utf8.write_bytes("﻿בבוקר יום".encode("utf-8"))
    legacy.write_bytes("בבוקר יום".encode("cp1255"))
    empty.write_bytes(b"  \n")
    assert read_reference(utf8) == read_reference(legacy) == "בבוקר יום"
    with pytest.raises(ValueError):
        read_reference(empty)


def test_reference_reads_a_word_file(tmp_path):
    import pytest
    from heocr_proofreader.window import read_reference

    document = tmp_path / "ref.docx"
    with zipfile.ZipFile(document, "w") as archive:
        archive.writestr("word/document.xml", """<w:document
          xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          <w:body><w:p><w:r><w:t>בבוקר</w:t></w:r></w:p><w:p><w:r><w:t>יום</w:t></w:r></w:p></w:body></w:document>""")
    assert read_reference(document) == "בבוקר\n\nיום"
    broken = tmp_path / "broken.docx"
    broken.write_bytes(b"broken")
    with pytest.raises(ValueError):
        read_reference(broken)
