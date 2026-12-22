"""One file that cannot be read or written for a moment (still in iCloud, held by another program, a full disk) does not end reading."""

import threading

import pytest

from heocr_proofreader import workflow
from support import all_read, open_madeup, wait_for


@pytest.fixture(autouse=True)
def soon(monkeypatch):
    monkeypatch.setattr(workflow, "RETRY", .02, raising=False)
    monkeypatch.setattr(threading, "excepthook", lambda _args: None)  # on a lost thread the assertion speaks, not a warning


def test_reading_goes_on_after_the_book_file_could_not_be_read_once(tmp_path, monkeypatch):
    session = open_madeup(tmp_path, services=False)
    choose, failed = session._next_job, set()

    def next_job(readers):  # reading book.json fails once for each reader
        if readers and readers[0].id not in failed:
            failed.add(readers[0].id)
            raise OSError("not now")
        return choose(readers)

    monkeypatch.setattr(session, "_next_job", next_job)
    try:
        session.read_all()
        wait_for(lambda: len(failed) == 2)
        wait_for(lambda: all_read(session, 2), 8)
    finally:
        session.close()


def test_reading_goes_on_after_a_reading_could_not_be_saved(tmp_path, monkeypatch):
    session = open_madeup(tmp_path, services=False)
    whole, failures = session.store.save_reading, []

    def save(page, reading):  # for each reader the disk is full for its reading and for the note that it failed
        if failures.count(reading.reader) < 2:
            failures.append(reading.reader)
            raise OSError("no space")
        return whole(page, reading)

    monkeypatch.setattr(session.store, "save_reading", save)
    try:
        session.read_all()
        wait_for(lambda: len(failures) == 4)
        wait_for(lambda: all_read(session, 2), 8)
    finally:
        session.close()
