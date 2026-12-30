"""A page whose draft is made again, or whose marks change, shows the words it showed: what the proofreader did stays done."""

import random
from copy import deepcopy
from dataclasses import replace

import pytest

from heocr_proofreader import typed_word
from heocr_proofreader.parts import PartError
from support import all_read, open_madeup, wait_for
from typed_fixture import typed_file


def words(session, page):
    return [token.text for token in session.store.text(page).tokens() if token.text]


def rows(session, page):
    """The lines as the proofreader sees them, without the head and foot, which are as each draft reads them."""
    return [[token.text for token in line.tokens if token.text] for line in session.store.text(page).lines
            if line.kind not in ("running_head", "page_number") and line.text]


def lay(session):
    data = typed_file()
    typed = typed_word.read(data)
    session.import_transcription(typed.text, typed=typed, typed_file=data)


@pytest.fixture
def session(tmp_path):
    session = open_madeup(tmp_path, services=False)
    session.read_all()
    wait_for(lambda: all_read(session, 2) and not session._busy)
    yield session
    session.close()


def test_a_page_number_joined_to_the_last_line_stays(session):
    lay(session)
    page = session.store.book().pages[0]
    number = next(line for line in session.store.text(page).lines if line.kind == "page_number")
    before = words(session, page)
    lines = session.store.text(page).lines
    session.edit(page, {"do": "join_line", "line": lines[lines.index(number) - 1].id})
    assert words(session, page) == before
    session._draft(page)
    assert words(session, page) == before


def test_a_word_moved_into_the_running_head_is_not_put_in_again(session):
    page = session.store.book().pages[1]
    lines = session.store.text(page).lines
    first = next(line for line in lines if line.kind == "text")
    session.edit(page, {"do": "line", "line": first.id, "text": first.text + " חדש"})
    lay(session)
    session.edit(page, {"do": "split_line", "line": first.id, "after": first.tokens[0].id})
    session.edit(page, {"do": "join_line", "line": lines[lines.index(first) - 1].id})
    before = words(session, page)
    session._draft(page)
    assert words(session, page) == before


def test_a_typed_word_is_not_lost_beside_words_written_before_the_file_came(session):
    page = session.store.book().pages[0]
    line = next(line for line in session.store.text(page).lines if line.text.endswith("אל"))
    session.edit(page, {"do": "insert_line", "line": line.id, "where": "below", "text": "שורה נוספת כאן"})
    lay(session)
    assert "הסלעים." in words(session, page)  # read as another word, and typed right


def random_change(session, page, rng):
    text = session.store.text(page)
    tokens = [token for token in text.tokens() if token.text]
    lines = [line for line in text.lines if line.text]
    token, line = rng.choice(tokens), rng.choice(lines)
    change = rng.choice([
        {"do": "type", "token": token.id, "text": rng.choice(["אבגד", "שתי מילים", token.text + "ם"])},
        {"do": "delete", "token": token.id}, {"do": "confirm", "token": token.id},
        {"do": "insert", "after": token.id, "text": token.text}, {"do": "delete_line", "line": line.id},
        {"do": "line", "line": line.id, "text": "חדש " + " ".join(reversed(line.text.split()))},
        {"do": "split_line", "line": line.id, "after": line.tokens[0].id}, {"do": "join_line", "line": line.id},
        {"do": "insert_line", "line": line.id, "where": "below", "text": "שורה נוספת כאן"},
        {"do": "kind", "line": line.id, "kind": rng.choice(["running_head", "heading"])}])
    try:
        session.edit(page, change)
    except PartError:
        pass  # not every change fits every place


def other_readings(readings, rng):
    """The same page as other readers might read it: words more, less, and other ones."""
    readings = deepcopy(readings)
    for reading in readings.values():
        for line in reading.lines:
            at = rng.randrange(len(line.words))
            change = rng.choice(["", "drop", "other", "swap"])
            if change == "drop" and len(line.words) > 1:
                del line.words[at]
            elif change == "other":
                line.words[at].text = rng.choice(["שונה", line.words[at].text + "ה"])
            elif change == "swap" and at:
                line.words[at - 1], line.words[at] = line.words[at], line.words[at - 1]
    return readings


@pytest.mark.parametrize("seed", [0, 2, 7])
def test_whatever_was_changed_a_new_draft_shows_the_same_words_and_lines(session, seed, monkeypatch):
    rng = random.Random(seed)
    pages, read = session.store.book().pages, session._good
    for page in pages:
        random_change(session, page, rng)
        random_change(session, page, rng)
    lay(session)
    for page in pages:
        for turn in range(8):
            random_change(session, page, rng)
            before = rows(session, page)
            late = other_readings(read(page), rng) if turn % 2 else read(page)
            monkeypatch.setattr(session, "_good", lambda other: late if other == page else read(other))
            session._draft(page)
            assert rows(session, page) == before


def test_a_draft_with_nothing_new_changes_nothing_and_a_new_word_is_a_suspect(session, monkeypatch):
    lay(session)
    page = session.store.book().pages[0]
    assert not any(session._draft(page) for page in session.store.book().pages)
    readings, shown = session._good(page), words(session, page)
    for reading in readings.values():
        line = next(line for line in reading.lines if len(line.words) > 5)
        line.words.insert(3, deepcopy(line.words[2]))
        line.words[3].text = "ולבסוף"
    monkeypatch.setattr(session, "_good", lambda other: readings)
    session._draft(page)
    assert words(session, page) == shown
    assert [(t.text, t.mark, t.why) for t in session.store.text(page).tokens() if any(c.text == "ולבסוף" for c in t.choices)] == [
        ("", "strong", "transcription_missing")]


def test_marking_small_differences_in_another_way_changes_only_marks_and_keeps_undo(session, monkeypatch):
    lay(session)
    page = session.store.book().pages[-1]  # with niqqud, so with small differences
    word = next(token for token in session.store.text(page).tokens() if token.text and not token.why)
    session.edit(page, {"do": "type", "token": word.id, "text": "אדום"})
    monkeypatch.setattr(session.parts.deciding, "decide", None)  # no new draft is made
    plain = lambda: [(line.id, line.kind, [(t.id, t.text, t.choices, t.by) for t in line.tokens]) for line in session.store.text(page).lines]
    marks = lambda: {t.mark for t in session.store.text(page).tokens() if t.why == "transcription_small"}
    before, seen = plain(), {}
    for setting in ("show", "hide"):
        session.settings.review_niqqud = setting
        session.remark_transcription()
        assert plain() == before
        seen[setting] = marks()
    assert seen == {"show": {"soft"}, "hide": {""}}
    session.settings.review_niqqud = "show"
    session.remark_transcription()
    session.edit(page, {"do": "undo"})
    assert word.text in words(session, page) and "אדום" not in words(session, page) and marks() == {"soft"}
    session.edit(page, {"do": "redo"})
    assert "אדום" in words(session, page) and marks() == {"soft"}


def test_half_a_word_that_only_the_second_reader_sees_is_not_a_missing_word(session):
    """The print breaks a word at the end of a line, and the first reader sees only its second half."""
    page = session.store.book().pages[0]
    lay(session)
    marked = [(token.text, token.why) for token in session.store.text(page).tokens() if token.why]
    whole, half = [], []
    for reading in session.store.readings(page).values():
        text = [line for line in reading.lines if line.kind == "text"]
        at = next(n for n, line in enumerate(text[:-1]) if len(line.words) > 3 and len(line.words[-1].text) > 4)
        word = text[at].words[-1]
        text[at].words[-1] = replace(word, text=word.text[:2] + "-")
        text[at + 1].words.insert(0, replace(text[at + 1].words[0], text=word.text[2:]))
        whole.append(reading)
        half.append(deepcopy(reading))
        [line for line in half[-1].lines if line.kind == "text"][at].words.pop()
    for reading in half:
        session.store.save_reading(page, reading)
    session._draft(page, imported_now=True)
    for reading in whole:
        session.store.save_reading(page, reading)
    session._draft(page)
    assert [(token.text, token.why) for token in session.store.text(page).tokens() if token.why] == marked
