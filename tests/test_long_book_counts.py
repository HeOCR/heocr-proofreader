"""A book's pages are read once to count their places, not each time the window asks for the book."""

from heocr_proofreader import editing
from support import PAGES, all_read, open_madeup, wait_for


def read_book(tmp_path):
    session = open_madeup(tmp_path, services=False)
    session.read_all()
    wait_for(lambda: all_read(session, 2))
    wait_for(lambda: not session._busy)
    session.book_view()
    return session


def reads(monkeypatch, session):
    """The pages whose text the store reads from now on."""
    asked, whole = [], session.store.text
    monkeypatch.setattr(session.store, "text", lambda page: asked.append(page) or whole(page))
    return asked


def counted(session, page):
    row = next(row for row in session.book_view()["pages"] if row["id"] == page)
    return {name: row[name] for name in ("strong", "soft", "reader_family_count")}


def fresh(session, page):
    text = session._reviewed(page)
    return {**editing.review_counts(text), "reader_family_count": text.reader_family_count}


def test_the_book_is_not_read_again_for_each_look_at_it(tmp_path, monkeypatch):
    session = read_book(tmp_path)
    try:
        asked = reads(monkeypatch, session)
        for _ in range(3):
            session.book_view()
        assert asked == []
    finally:
        session.close()


def test_a_changed_page_is_counted_again_and_the_others_are_not(tmp_path, monkeypatch):
    session = read_book(tmp_path)
    try:
        page = next(p for p in PAGES if counted(session, p)["strong"] + counted(session, p)["soft"])
        before = counted(session, page)
        token = next(t for t in session._reviewed(page).tokens() if t.mark)
        session.edit(page, {"do": "type", "token": token.id, "text": "מילה"})
        asked = reads(monkeypatch, session)
        after = counted(session, page)
        assert set(asked) == {page}
        assert after != before and after == fresh(session, page)
        session.edit(page, {"do": "undo"})
        assert counted(session, page) == before
        session.done(page)
        assert counted(session, page) == fresh(session, page)
    finally:
        session.close()


def test_a_book_opens_without_reading_its_pages_and_they_are_counted_after(tmp_path):
    session = read_book(tmp_path)
    try:
        whole = {p: counted(session, p) for p in PAGES}
        session._counts.clear()
        rows = session.book_view(count=False)["pages"]
        assert [row["id"] for row in rows] == list(PAGES) and all(row["counted"] is False for row in rows)
        session._count_pages()
        rows = session.book_view(count=False)["pages"]
        assert {row["id"]: {name: row[name] for name in whole[row["id"]]} for row in rows} == whole
        assert not any("counted" in row for row in rows)
    finally:
        session.close()
