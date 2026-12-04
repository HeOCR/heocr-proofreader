from types import SimpleNamespace

from heocr_proofreader import intake
from heocr_proofreader.settings import Settings
from heocr_proofreader.workflow import Session
from support import PAGES, SCANS, parts, wait_for


def test_one_following_scan_is_prepared_before_it_has_a_reading(tmp_path):
    store = intake.create_book(SCANS, tmp_path)
    session = Session(store, Settings(), parts=parts(False, reading=SimpleNamespace(local_readers=lambda: [])))
    try:
        first, second, third = PAGES
        session.show(first)
        session.scan(first)
        wait_for(lambda: store.scan(second).is_file())
        assert not store.readings(second)
        assert not store.scan(third).exists()

        session.show(second)
        wait_for(lambda: store.scan(third).is_file())
    finally:
        session.close()
