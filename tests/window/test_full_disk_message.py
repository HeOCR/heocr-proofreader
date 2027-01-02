"""A full disk is named as such: the person can free up space, and "the file could not be read or saved" doesn't say so."""

import errno
import json
import os
from pathlib import Path

import pytest

from heocr_proofreader import window
from heocr_proofreader.parts import file_problem
from heocr_proofreader.settings import Settings
from support import PAGES, all_read, open_madeup, wait_for


@pytest.fixture
def api(tmp_path):
    session = open_madeup(tmp_path, services=False)
    wait_for(lambda: all_read(session, 2) and all(session.store.text(p) for p in PAGES))
    api = window.Api(Settings())
    api._session = session
    yield api
    session.close(wait=.2)


@pytest.mark.parametrize("number, code", [(errno.ENOSPC, "disk_full"), (errno.EACCES, "unreadable")])
def test_a_cut_that_could_not_be_saved_says_why(api, monkeypatch, number, code):
    pages, replace = api._session.store.book().pages, os.replace

    def refused(new, path):
        if Path(path).name == "book.json":
            raise OSError(number, "refused")
        replace(new, path)

    with monkeypatch.context() as full:
        full.setattr(os, "replace", refused)
        assert api.call("set_split", 0, None, 0) == {"error": code}
    assert api._session.store.book().pages == pages
    assert len(api.call("set_split", 0, None, 0)) == 1


def test_the_window_has_words_for_it_in_both_languages():
    strings = json.loads((window.UI / "strings.json").read_text("utf-8"))
    assert all(strings[language]["disk_full"] for language in ("he", "en"))
    assert '"disk_full"' in (window.UI / "proofreader.js").read_text("utf-8")
    assert file_problem(ValueError()) == "unreadable"
