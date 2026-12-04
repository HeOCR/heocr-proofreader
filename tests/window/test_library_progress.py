from heocr_proofreader.intake import create_book
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from support import SCANS


def test_library_progress_uses_the_saved_states_and_position(tmp_path):
    started = create_book(SCANS, tmp_path, "מגדלור")
    unused = create_book(SCANS, tmp_path, "מפרץ")
    complete = create_book(SCANS, tmp_path, "שירים")
    first, second, _ = started.book().pages
    started.change_page(first, state="done")
    started.change_page(second, state="open")
    for page in complete.book().pages:
        complete.change_page(page, state="done")
    api = Api(Settings(library=str(tmp_path)), position_file=tmp_path / "positions.json")
    api._positions[started.book().id] = {"page": second, "token": "invented", "opened": "2026-12-04T08:00:00Z"}

    entries = api.library()
    assert entries[0]["title"] == "מגדלור"
    assert (entries[0]["page"], entries[0]["done"], entries[0]["total"], entries[0]["started"]) == (2, 1, 3, True)
    by_title = {item["title"]: item for item in entries}
    assert by_title[unused.book().title]["started"] is False
    assert by_title[complete.book().title]["done"] == by_title[complete.book().title]["total"] == 3


def test_import_reports_completed_page_counts(tmp_path):
    api = Api(Settings())
    counts = []

    def progress(count):
        api._import_progress(count)
        counts.append(count)

    create_book(SCANS, tmp_path, on_pages=progress)
    assert counts == [2, 3]
    assert api.updates() == [{"name": "import_progress", "count": 3}]
    assert api.updates() == []
