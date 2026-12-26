"""An empty library says where it looked, and a chosen folder that is not there is told of: its books are not lost."""

import os
import time

import pytest

from heocr_proofreader.intake import create_book
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from support import SCANS


def listed(api):
    found = api.library()
    until = time.monotonic() + 5
    while isinstance(found, dict) and found.get("loading") and time.monotonic() < until:
        time.sleep(.02)
        found = api.library(False)
    return found


def test_a_chosen_folder_that_is_not_there_is_told_of_and_lists_its_books_when_it_is_back(tmp_path):
    folder, away = tmp_path / "ספרים", tmp_path / "הועבר"
    create_book(SCANS, folder, "ספר לדוגמה")
    api = Api(Settings(library=str(folder)), position_file=tmp_path / "positions.json")
    folder.rename(away)
    assert listed(api) == {"missing": str(folder), "loading": False, "books": []}
    away.rename(folder)
    assert [book["title"] for book in listed(api)] == ["ספר לדוגמה"]


def test_an_empty_folder_and_a_first_start_are_no_error(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    assert listed(Api(Settings(library=str(tmp_path)), position_file=tmp_path / "positions.json")) == []
    first = Api(Settings(), position_file=tmp_path / "positions.json")
    assert not (tmp_path / "Documents").exists() and listed(first) == []
    assert first.library_folder() == {"path": str(tmp_path / "Documents" / "HeOCR Proofreader"), "default": True}


@pytest.mark.skipif(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, reason="folder rights as on a Mac")
@pytest.mark.parametrize("chosen", [True, False])
def test_a_folder_the_app_may_not_read_is_not_called_empty(tmp_path, monkeypatch, chosen):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    folder = tmp_path / "ספרים" if chosen else tmp_path / "Documents" / "HeOCR Proofreader"
    create_book(SCANS, folder, "ספר לדוגמה")
    api = Api(Settings(library=str(folder)) if chosen else Settings(), position_file=tmp_path / "positions.json")
    folder.chmod(0)
    try:
        assert listed(api) == {"error": "unreadable"}
    finally:
        folder.chmod(0o755)
    assert [book["title"] for book in listed(api)] == ["ספר לדוגמה"]
