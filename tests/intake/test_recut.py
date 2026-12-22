"""Cutting a page again, when the disk is full half-way: the book still opens, with the pages it had."""

import pytest

from heocr_proofreader import intake
from heocr_proofreader.store import Store
from support import PAGES, SCANS, canned


@pytest.mark.parametrize("at, fails", [(None, 1), (0.4, 1), (0.4, 2)])  # one page of the spread; the cut moved: first half, second half
def test_a_full_disk_while_a_page_is_cut_again_leaves_a_book_that_opens(tmp_path, monkeypatch, at, fails):
    store = intake.create_book(SCANS, tmp_path, "ספר לדוגמה")
    for page in PAGES:
        store.save_reading(page, canned("heocr", page))
    save, calls = Store.save_page, []

    def full(self, page):
        calls.append(page.id)
        if len(calls) == fails:
            raise OSError(28, "No space left on device")
        save(self, page)
    monkeypatch.setattr(Store, "save_page", full)
    with pytest.raises(OSError):
        intake.set_split(store, 0, at)
    monkeypatch.undo()
    again = Store(store.folder)
    assert again.book().pages == PAGES
    assert [again.page(page).id for page in PAGES] == PAGES
    intake.set_split(again, 0, at)  # and it can be cut once there is room
    assert again.book().pages == (["p0001", "p0002"] if at is None else PAGES)


def test_a_new_cut_keeps_nothing_made_from_the_old_one(tmp_path):
    store = intake.create_book(SCANS, tmp_path, "ספר לדוגמה")
    for page in PAGES:
        store.save_reading(page, canned("heocr", page))
        intake.prepare_scan(store, page)
    assert intake.set_split(store, 0, 0.4) == PAGES[:2]
    for page, crop in ((PAGES[0], (0.4, 0.0, 1.0, 1.0)), (PAGES[1], (0.0, 0.0, 0.4, 1.0))):
        assert store.page(page).crop == crop and store.readings(page) == {}
        assert [path.name for path in store.page_folder(page).iterdir()] == ["page.json"]
    intake.set_split(store, 0, None)
    assert sorted(path.name for path in (store.folder / "pages").iterdir()) == ["p0001", "p0002"]
