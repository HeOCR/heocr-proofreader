import base64
import hashlib
import inspect
import json
import os
import re
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.window import UI, Api, page_html


def test_only_expected_bridge_methods_are_public():
    assert {name for name, _ in inspect.getmembers(Api) if not name.startswith("_")} == {
        "library", "open_book", "new_book", "new_review", "delete_books", "unsent_pages", "library_folder", "call", "scan", "updates", "key", "preferences", "preference",
        "donation_status", "send_finished", "retry_donation", "donation_pages", "consent_seen", "import_reference", "import_transcription", "cancel_export",
        "export_word", "export_text", "export_typed", "reveal_export", "credits", "open_credit_link", "paste_word", "remember", "page_summaries", "search",
        "new_version", "open_updates", "report_problem", "send_report", "book_download", "unsaved", "match_typed", "load_typed_again",
    }


def test_open_scan_edit_and_close_without_calling_js(tmp_path, monkeypatch):
    from support import SCANS, all_read, parts, wait_for
    from heocr_proofreader.workflow import Session

    monkeypatch.setattr("heocr_proofreader.window.Session",
                        lambda store, settings, notify: Session(store, settings, notify, parts(services=False)))
    api = Api(Settings(library=str(tmp_path)))
    target = tmp_path / "fixture.docx"
    commands = []
    monkeypatch.setattr("heocr_proofreader.window.subprocess.Popen", lambda command, **_kwargs: commands.append(command))
    api._window = SimpleNamespace(create_file_dialog=lambda mode, **_kwargs: str(target) if mode == 30 else tuple(map(str, SCANS)))
    # A fake desktop window with no JavaScript evaluation or native dependency.
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(OPEN=10, FOLDER=20, SAVE=30)))
    try:
        book = api.new_book()
        page = book["pages"][0]["id"]
        entry, = api.library()
        assert api.open_book("../elsewhere") == {"error": "unreadable"}
        assert api.open_book(entry["id"])["id"] == book["id"]
        wait_for(lambda: all_read(api._session, 2))
        assert api.call("set_book", {"instructions": "נוסח לדוגמה", "print": "old"})["print"] == "old"
        assert api.call("set_book", {"pages": []}) == {"error": "bad_change"}
        assert api.call("set_book", {"cap_usd": -1}) == {"error": "bad_change"}
        assert api.call("set_book", {"families": ["gemini"], "cap_usd": 3, "rights_ok": True})["families"] == ["heocr", "gemini"]
        assert api.call("read_again", page, "../../elsewhere") == {"error": "bad_change"}
        assert api.key("unrecognised", "status") == {"error": "bad_change"}
        assert api.call("show", page)["page"]["id"] == page
        assert api.scan(page).startswith("data:image/jpeg;base64,")
        assert api.call("close") == {"error": "bad_change"}
        assert api.call("export", "outside.docx") == {"error": "bad_change"}
        assert api.call("show", "unknown") == {"error": "bad_change"}
        assert api.call("set_split", 0, .4, 0) == ["p0001r", "p0001l"]
        wait_for(lambda: all_read(api._session, 2))
        view = api.call("edit", page, {"do": "note", "token": None, "text": "הערה לדוגמה"})
        assert view["undo"] and view["text"]["notes"][0]["text"] == "הערה לדוגמה"
        assert api.call("done", page) == "p0001l"
        assert api.call("completion") == {"pages": 3, "donated": 0}
        assert api.reveal_export() == {"error": "file_missing"}
        report = api.export_word()
        assert report["path"] == str(target)
        assert api.reveal_export() is None
        said = commands.pop()
        assert not commands and str(target if sys.platform in ("darwin", "win32") else target.parent) in (said if isinstance(said, str) else said[-1])
        with monkeypatch.context() as on_windows:  # the quotes round the path alone: a folder with spaces opened the wrong window
            on_windows.setattr("heocr_proofreader.window.sys.platform", "win32")
            assert api.reveal_export() is None and commands.pop() == f'explorer /select,"{target}"'
        assert report["pages"] == 3
        assert report["undone"] == ["p0001l", "p0002"]
        assert isinstance(report["strong"], int)
        with zipfile.ZipFile(target) as saved:
            assert "word/document.xml" in saved.namelist()
        target.unlink()
        by = api.export_word(False, True)  # the Ben-Yehuda export through the window, with the book's scans (it once had no way to reach them)
        assert by["path"] == str(target) and by["pages"] == 3
        with zipfile.ZipFile(target) as saved:
            assert "word/document.xml" in saved.namelist()
        target.unlink()
        # only some pages: from the second to the third, in the Ben-Yehuda file, the layout file and the text
        assert api.export_word(False, True, 2, 3)["pages"] == 2
        assert api.export_word(True, False, 3, 3)["pages"] == 1
        word_dialog = api._window
        api._window = SimpleNamespace(create_file_dialog=lambda mode, **_kwargs: str(tmp_path / "fixture.txt"))
        assert api.export_text(True, False, 1, 2)["pages"] == 2
        by_text = api.export_text(True, False, None, None, True)  # the Ben-Yehuda text
        assert by_text["pages"] == 3 and by_text["marks"] is True
        saved_text = (tmp_path / "fixture.txt").read_text("utf-8")
        assert saved_text.strip() and saved_text.endswith("\n") and "\r" not in saved_text
        assert api.export_text(True, False, None, None, "yes") == {"error": "bad_change"}
        api._window = word_dialog
        assert api.export_word(False, True, 0, 99)["pages"] == 3  # the range is kept inside the book
        assert api.export_word(False, True, 3, 2) == {"error": "bad_change"}
        assert api.export_word(False, True, 2) == {"error": "bad_change"}
        # an unexpected failure is named, with a code and details to copy, and the details hold no folder names
        def broken(*_args, **_kwargs):
            raise KeyError(str(tmp_path / "private-book" / "p1"))
        real_export = api._session.export
        monkeypatch.setattr(api._session, "export", broken)
        failed = api.export_word(False, True)
        assert failed["error"] == "failed" and re.fullmatch(r"E-[0-9a-f]{6}", failed["code"])
        assert failed["code"] in failed["details"] and "export to Word (Ben-Yehuda)" in failed["details"]
        assert str(tmp_path) not in failed["details"] and "private-book" in failed["details"]
        assert failed == api.export_word(False, True)  # the same failure, the same code
        monkeypatch.setattr(api._session, "export", real_export)
        api._last_export = target
        target.unlink(missing_ok=True)
        assert api.reveal_export() == {"error": "file_missing"}
        api._event(api._generation, "page", {"page": page})
        api._event(api._generation, "page", {"page": page})
        assert api.updates().count({"name": "page", "page": page}) == 1
    finally:
        api._stop()
    api._event(api._generation - 1, "page", {"page": page})
    assert api.updates() == []


def test_consent_stays_unasked_until_an_explicit_choice(tmp_path, monkeypatch):
    monkeypatch.setenv("HEOCR_PROOFREADER_HOME", str(tmp_path))
    settings = Settings.read()
    api = Api(settings)
    assert api.preferences()["consent"] == "unasked"
    api._begin_close()
    api._stop()
    assert not (tmp_path / "settings.json").exists()
    assert Settings.read().consent == "unasked"

    api = Api(settings)
    assert api.preference("consent", True) == {"error": "bad_change"}
    assert api.preference("consent", "no")["consent"] == "no"
    assert Settings.read().consent == "no"
    assert api.preference("consent", "yes")["consent"] == "yes"
    assert Settings.read().consent == settings.consent == "yes"


def test_window_restores_layout_preferences(tmp_path, monkeypatch):
    monkeypatch.setenv("HEOCR_PROOFREADER_HOME", str(tmp_path))
    Settings(language="en", text_size=34).save()
    api = Api(Settings.read())
    assert api.preferences()["scan_share"] == 46
    assert api.preference("scan_share", 76) == {"error": "bad_change"}
    assert api.preference("scan_share", 63)["scan_share"] == 63
    assert api.preference("text_size", 36)["text_size"] == 36
    reopened = Api(Settings.read())
    assert reopened.preferences() == {
        "language": "en", "text_size": 36, "consent": "unasked", "reask_consent": False, "offer_after_save": True, "scan_share": 63,
        "text_face": "frank", "updates": "unasked", "review_file": "typed", "by_pictures": "mark", "review_list": "word", "review_small": "after", "review_niqqud": "auto",
    }


def test_html_is_self_contained():
    html = page_html()
    script, = re.findall(r"<script>(.*?)</script>", html, re.S)
    script_hash = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert "default-src 'none'" in html
    assert "connect-src" not in html
    assert f"'sha256-{script_hash}'" in html
    fonts = list((UI / "fonts").glob("*.woff2"))
    assert fonts
    assert html.count("data:font/woff2;base64,") == len(fonts)
    for family in ("Noto Sans Hebrew", "JetBrains Mono", "Frank Ruhl Libre", "Noto Serif Hebrew"):
        assert f'font-family: "{family}"' in html
    assert '<symbol id="icon-undo"' in html
    assert '<use href="#icon-undo"/>' in html


def test_strings_cover_ui_and_architecture_codes_in_both_languages():
    he, en = (json.loads((UI / "strings.json").read_text(encoding="utf-8"))[lang] for lang in ("he", "en"))
    assert he.keys() == en.keys()
    for key in he:
        assert he[key].strip() and en[key].strip()
        assert set(re.findall(r"\{\w+\}", he[key])) == set(re.findall(r"\{\w+\}", en[key]))
    arch = Path(__file__).resolve().parents[2] / "docs" / "ARCHITECTURE.md"
    codes = arch.read_text(encoding="utf-8").split("### Codes", 1)[1].split("## The network", 1)[0]
    for row in codes.splitlines():
        if row.startswith("|"):
            assert set(re.findall(r"`([a-z_]+)`", row.split("|")[1])) <= he.keys()
    template = (UI / "index.html").read_text(encoding="utf-8")
    script = (UI / "proofreader.js").read_text(encoding="utf-8")
    assert set(re.findall(r'data-(?:t|title|label|alt)="(\w+)"', template)) <= he.keys()
    assert set(re.findall(r'\b(?:t|status)\("(\w+)"', script)) <= he.keys()


def test_no_string_is_written_twice():
    """JSON keeps the last of two: the text pane was called by the reason a word is marked."""
    def once(pairs):
        names = [name for name, _ in pairs]
        assert len(names) == len(set(names)), sorted({name for name in names if names.count(name) > 1})
        return dict(pairs)

    strings = json.loads((UI / "strings.json").read_text(encoding="utf-8"), object_pairs_hook=once)
    assert strings["he"]["textPane"] == "תמלול"


def test_delete_books_removes_only_the_books_asked_for(tmp_path):
    api = Api(Settings(library=str(tmp_path)))
    try:
        for name in ("a", "b", "c"):
            folder = tmp_path / f"{name}.heocrbook"
            (folder / "pages").mkdir(parents=True)
            (folder / "book.json").write_text(json.dumps({"id": name, "title": name, "pages": []}), "utf-8")
        outside = tmp_path / "keep"
        outside.mkdir()
        (tmp_path / "export.docx").write_bytes(b"x")
        assert api.delete_books([]) == {"error": "bad_change"}
        assert api.delete_books("a.heocrbook") == {"error": "bad_change"}
        assert api.delete_books(["../keep"]) == {"error": "unreadable"}
        assert api.delete_books(["keep"]) == {"error": "unreadable"}
        assert api.delete_books(["a.heocrbook", "b.heocrbook"]) == {"removed": 2}
        assert sorted(p.name for p in tmp_path.iterdir()) == ["c.heocrbook", "export.docx", "keep"]
    finally:
        api._stop()


def _small_book(library, name):
    folder = library / f"{name}.heocrbook"
    for part in ("pages/p0001", "source"):
        (folder / part).mkdir(parents=True)
    (folder / "book.json").write_text(json.dumps({"id": name, "title": name, "pages": []}), "utf-8")
    (folder / "pages/p0001/scan.jpg").write_bytes(b"x")
    (folder / "source/scan.pdf").write_bytes(b"x")
    return folder


def test_a_book_with_a_read_only_scan_is_removed(tmp_path):
    folder = _small_book(tmp_path, "a")
    (folder / "source/scan.pdf").chmod(0o444)  # on Windows such a file cannot be deleted as it is
    api = Api(Settings(library=str(tmp_path)))
    try:
        assert api.delete_books([folder.name]) == {"removed": 1}
        assert not folder.exists()
    finally:
        api._stop()


def test_a_file_in_use_does_not_keep_a_removed_book_in_the_library(tmp_path, monkeypatch):
    held, other = _small_book(tmp_path, "a"), _small_book(tmp_path, "b")
    unlink = os.unlink

    def in_use(path, *args, **more):
        if os.path.basename(path) == "scan.pdf" and held.exists() and (held / "source/scan.pdf").exists():
            raise PermissionError(13, "in use", str(path))
        return unlink(path, *args, **more)

    api = Api(Settings(library=str(tmp_path)))
    try:
        with monkeypatch.context() as patch, open(held / "source/scan.pdf", "rb"):
            patch.setattr(os, "unlink", in_use)
            assert api.delete_books([held.name]) == {"removed": 1}
            assert (held / "source/scan.pdf").exists()
            assert Store.books(tmp_path) == [other]
            Store.clear_removed(tmp_path)
            assert Store.books(tmp_path) == [other]
        assert api.delete_books([held.name, other.name]) == {"removed": 1}  # one that is gone does not stop the other
        Store.clear_removed(tmp_path)
        assert not held.exists() and not other.exists()
    finally:
        api._stop()


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to delete a file that is open")
def test_a_scan_open_in_another_program_on_windows(tmp_path):
    folder = _small_book(tmp_path, "a")
    api = Api(Settings(library=str(tmp_path)))
    try:
        with open(folder / "source/scan.pdf", "rb"):
            assert api.delete_books([folder.name]) == {"removed": 1}
            assert folder.exists() and Store.books(tmp_path) == []
        Store.clear_removed(tmp_path)
        assert not folder.exists()
    finally:
        api._stop()


def test_library_folder_is_chosen_saved_and_restored(tmp_path, monkeypatch):
    monkeypatch.setenv("HEOCR_PROOFREADER_HOME", str(tmp_path / "app"))
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(OPEN=10, FOLDER=20, SAVE=30)))
    elsewhere = tmp_path / "other drive" / "books"
    elsewhere.mkdir(parents=True)
    picked = [str(elsewhere)]
    api = Api(Settings())
    api._window = SimpleNamespace(create_file_dialog=lambda mode, **_kwargs: picked.pop() if picked else ())
    try:
        assert api.library_folder("bad") == {"error": "bad_change"}
        assert api.library_folder()["default"] is True
        assert api.library_folder("choose") == {"path": str(elsewhere), "default": False}
        assert Settings.read().library == str(elsewhere)  # kept for the next start
        assert api.library_folder("choose") is None  # the person closed the picker
        assert api.library_folder()["path"] == str(elsewhere)
        assert api.library_folder("default")["default"] is True
        assert Settings.read().library == ""
    finally:
        api._stop()
