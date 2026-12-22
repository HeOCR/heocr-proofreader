"""A second typed file (or reference text) takes the place of the first one whole, or not at all."""

import pytest

from heocr_proofreader.store import Store

FIRST = dict(text="אחד שניים", pages={"p0001": "אחד", "p0002": "שניים"}, places={"p0001": [[[1], None]]}, typed=b"first")
SECOND = dict(text="שלוש ארבע", pages={"p0001": "שלוש"}, integrity=True, places={"p0001": [[[2], None]]}, typed=b"second")


def _laid(store):
    return (store.typed_file(), store.transcription("p0001"), store.transcription("p0002"), store.transcription_places("p0001"))


def _save(store, what):
    what = dict(what)
    store.save_transcription(what.pop("text"), what.pop("pages"), what.pop("integrity", False), **what)


WAS = (b"first", ("אחד", False), ("שניים", False), [[[1], None]])
IS = (b"second", ("שלוש", True), None, [[[2], None]])


@pytest.mark.parametrize("part", ["p0001.places.json", "typed.docx", "options.json"])
def test_a_full_disk_during_a_second_import_keeps_the_first_typed_file_whole(tmp_path, monkeypatch, part):
    store = Store.create(tmp_path, "ספר")
    store.start_review(text="ממתין")
    _save(store, FIRST)
    assert _laid(store) == WAS
    replace = Store._write_bytes, Store._write

    def full(write):
        def wrapped(self, path, *args, **more):
            if path.name == part:
                raise OSError(28, "No space left on device")
            return write(self, path, *args, **more)
        return wrapped
    monkeypatch.setattr(Store, "_write_bytes", full(replace[0]))
    monkeypatch.setattr(Store, "_write", full(replace[1]))
    with pytest.raises(OSError):
        _save(store, SECOND)
    monkeypatch.undo()
    assert _laid(Store(store.folder)) == WAS
    _save(store, SECOND)
    assert _laid(Store(store.folder)) == IS
    assert store.review_file() == (None, "ממתין")  # the review the book was opened with goes on
    assert store.review()["laid"] is False
    assert not list(store.folder.glob("transcription.*"))


def test_an_app_stopped_while_the_second_takes_its_place_opens_with_the_second(tmp_path, monkeypatch):
    import heocr_proofreader.store as store_module
    store = Store.create(tmp_path, "ספר")
    _save(store, FIRST)
    replace = store_module.replace_file

    def stop(new, path):
        if path.name == "transcription":
            raise KeyboardInterrupt
        replace(new, path)
    monkeypatch.setattr(store_module, "replace_file", stop)
    with pytest.raises(KeyboardInterrupt):
        _save(store, SECOND)
    monkeypatch.undo()
    assert _laid(Store(store.folder)) == IS


def test_a_reference_text_is_replaced_whole_too(tmp_path, monkeypatch):
    store = Store.create(tmp_path, "ספר")
    store.save_reference("אחד שניים", {"p0001": "אחד", "p0002": "שניים"})
    with pytest.raises(ValueError):
        store.save_reference("שלוש", {"p0001": "שלוש", "../p0002": "ארבע"})
    assert (store.reference("p0001"), store.reference("p0002")) == ("אחד", "שניים")
    store.save_reference("שלוש", {"p0001": "שלוש"})
    assert (store.reference("p0001"), store.reference("p0002")) == ("שלוש", None)
