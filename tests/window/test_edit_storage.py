"""An edit can fail before replacing page text or after it, while appending history."""
import errno
from types import SimpleNamespace

import pytest

from heocr_proofreader.parts import PartError
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.window import Api
from heocr_proofreader.model import PageText, TextLine, Token


@pytest.mark.parametrize("number, expected", [(errno.ENOSPC, "edit_full"), (errno.EACCES, "edit_denied"),
                                               (errno.EROFS, "edit_denied"), (errno.EIO, "unreadable")])
def test_failed_edit_keeps_previous_word(tmp_path, monkeypatch, number, expected):
    store, api = book(tmp_path)

    def fail(*args, **kwargs):
        raise OSError(number, "write failed")

    monkeypatch.setattr(store, "_write", fail)
    assert api.call("edit", "p1", {"do": "type"}) == {"error": expected}
    assert next(store.text("p1").tokens()).text == "גשר"


def book(tmp_path):
    store = Store.create(tmp_path, "ספר")
    store.save_text(PageText("p1", [TextLine("l1", [Token("t1", "גשר")])]))
    api = Api(Settings(), position_file=tmp_path / "positions.json")

    def edit(page, change):
        text = store.text(page)
        if text is None:
            raise PartError("not_read_yet")
        next(text.tokens()).text = "נחל"
        store.save_text(text, change, check_revision=True)

    api._session = SimpleNamespace(store=store, edit=edit)
    return store, api


def test_missing_folder_is_not_an_unread_page(tmp_path):
    store, api = book(tmp_path)
    assert api.call("edit", "p2", {"do": "type"}) == {"error": "not_read_yet"}
    store.folder.rename(tmp_path / "elsewhere")
    assert api.call("edit", "p1", {"do": "type"}) == {"error": "book_missing"}
    assert not store.folder.exists()


def test_history_failure_warns_against_a_duplicate_edit(tmp_path, monkeypatch):
    store, api = book(tmp_path)

    def full(*args):
        raise OSError(errno.ENOSPC, "no space for history")

    monkeypatch.setattr(store, "_append", full)
    assert api.call("edit", "p1", {"do": "type"}) == {"error": "edit_partial"}
    assert next(store.text("p1").tokens()).text == "נחל"
