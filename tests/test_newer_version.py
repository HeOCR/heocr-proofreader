"""A page that a newer version saved, opened and saved by this one: nothing that this version doesn't know is lost. Invented text."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

import heocr_proofreader
from heocr_proofreader.model import Choice, PageText, TextLine, Token, dump, keep_newer, load
from heocr_proofreader.parts import PartError
from heocr_proofreader.store import NewerText
from support import PAGES, canned, open_madeup

PAGE = PAGES[2]
NEW = {"mood": "שמח", "weight": 0.123456789, "more": {"deep": [1, None, {"a": 1e-9}]}, "newer": True}


@pytest.fixture
def session(tmp_path):
    found = open_madeup(tmp_path, services=False, local=False)
    found.store.save_reading(PAGE, canned("heocr", PAGE))
    found._draft(PAGE)
    found.edit(PAGE, {"do": "note", "text": "לבדוק"})
    found.edit(PAGE, {"do": "picture", "box": [.1, .8, .3, .9]})
    found._clear_undo(PAGE)
    yield found
    found.close()


def path(session):
    return session.store.page_folder(PAGE) / "text.json"


def read(session):
    return json.loads(path(session).read_text("utf-8"))


def newer(session, **page):
    """A newer version saves the page, with names of its own at every level."""
    data = read(session)
    line = data["lines"][2]
    for part in (data, line, line["tokens"][1], line["tokens"][1]["choices"][0], data["notes"][0], data["pictures"][0]):
        part.update(deepcopy(NEW))
    data.update(page)
    path(session).write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    return line["id"], line["tokens"][1]["id"]


def kept(data, line, token):
    def has(part):
        return {name: part.get(name) for name in NEW} == NEW
    row = next(one for one in data["lines"] if one["id"] == line)
    word = next(one for other in data["lines"] for one in other["tokens"] if one["id"] == token)
    return [has(part) for part in (data, row, word, word["choices"][0], data["notes"][0], data["pictures"][0])]


def another(session, line):
    return next(t.id for one in session.store.text(PAGE).lines if one.id != line for t in one.tokens if t.text)


def test_a_file_is_written_back_as_it_was(session):
    newer(session)
    data = read(session)
    assert dump(load(PageText, data)) == data
    assert dump(load(PageText, {"page": "p"})) == dump(PageText("p"))


CHANGES = {
    "another word": lambda s, line, token: {"do": "type", "token": another(s, line), "text": "ענן"},
    "the word itself": lambda s, line, token: {"do": "type", "token": token, "text": "ענן"},
    "the word deleted": lambda s, line, token: {"do": "delete", "token": token},
    "the line": lambda s, line, token: {"do": "line", "line": line, "text": "ענן גשר חלון"},
    "the line's kind": lambda s, line, token: {"do": "kind", "line": line, "kind": "text"},
    "the line split": lambda s, line, token: {"do": "split_line", "line": line, "after": token},
    "the note": lambda s, line, token: {"do": "edit_note", "note": s.store.text(PAGE).notes[0].id, "text": "נבדק"},
    "the picture": lambda s, line, token: {"do": "picture", "picture": s.store.text(PAGE).pictures[0].id, "box": [.4, .8, .6, .9]},
}


@pytest.mark.parametrize("name", CHANGES)
def test_an_edit_undo_and_redo_keep_it_at_every_level(session, name):
    line, token = newer(session)
    session.edit(PAGE, CHANGES[name](session, line, token))
    assert all(kept(read(session), line, token))
    session.edit(PAGE, {"do": "undo"})
    assert all(kept(read(session), line, token))
    session.edit(PAGE, {"do": "redo"})
    assert all(kept(read(session), line, token))


def test_a_line_joined_to_the_one_above_brings_it_along(session):
    line, token = newer(session)
    lines = session.store.text(PAGE).lines
    above = lines[[one.id for one in lines].index(line) - 1].id
    session.edit(PAGE, {"do": "join_line", "line": above})
    assert all(kept(read(session), above, token))


@pytest.mark.parametrize("typed", [False, True])
def test_another_reading_keeps_it(session, typed):
    if typed:
        words = " ".join(word.text for one in canned("heocr", PAGE).lines for word in one.words)
        session.store.save_transcription(words, {PAGE: words})
        session._draft(PAGE, imported_now=True)
    line, token = newer(session)
    session._save(PAGE, canned("heocr-n2", PAGE))
    assert read(session)["readings"] == ["heocr", "heocr-n2"]
    assert all(kept(read(session), line, token))


def test_a_typed_text_brought_in_keeps_it(session):
    line, token = newer(session)
    words = " ".join(word.text for one in canned("heocr", PAGE).lines for word in one.words)
    session.store.save_transcription(words, {PAGE: words})
    assert session._draft(PAGE, imported_now=True)
    found = kept(read(session), line, token)
    assert all(found) or session.store._other_texts(PAGE)


def _without_its_line(session, line):
    """The same reader, and now it misses the whole line."""
    reading = canned("heocr", PAGE)
    del reading.lines[[one.id for one in session.store.text(PAGE).lines].index(line)]
    return reading


def test_a_reading_that_has_no_place_for_it_leaves_the_page_as_it_is(session):
    line, token = newer(session)
    before = read(session)
    assert not session.page_view(PAGE)["reading_left_out"]
    session._save(PAGE, _without_its_line(session, line))
    assert read(session) == before
    assert session.page_view(PAGE)["reading_left_out"]
    session._save(PAGE, canned("heocr", PAGE))  # this one has a place for everything
    assert not session.page_view(PAGE)["reading_left_out"]


def test_a_page_still_says_so_when_the_book_is_opened_again(session):
    line, _ = newer(session)
    missing = _without_its_line(session, line)
    session._save(PAGE, missing)
    missing.reader = "heocr-n2"
    session.store.save_reading(PAGE, missing)
    session._left_out.clear()  # as in a new session: only the files tell
    assert session.page_view(PAGE)["reading_left_out"]
    session.store.change_page(PAGE, state="done")
    assert not session.page_view(PAGE)["reading_left_out"]


def test_another_page_says_nothing(session):
    session._save(PAGE, canned("heocr-n2", PAGE))
    assert not session.page_view(PAGE)["reading_left_out"]


def test_a_typed_text_that_has_no_place_for_it_leaves_the_page_beside_it(session):
    line, token = newer(session)
    before = read(session)
    session.store.save_reading(PAGE, _without_its_line(session, line))
    words = " ".join(word.text for one in _without_its_line(session, line).lines for word in one.words)
    session.store.save_transcription(words, {PAGE: words})
    assert session._draft(PAGE, imported_now=True)
    beside, = session.store._other_texts(PAGE)
    assert json.loads(beside.read_text("utf-8")) == before


def test_finishing_the_page_and_going_back_to_it_keep_it(session):
    line, token = newer(session)
    session.edit(PAGE, {"do": "read_page"})
    assert all(kept(read(session), line, token))
    done = json.loads((session.store.page_folder(PAGE) / "text.done.json").read_text("utf-8"))
    assert all(kept(done, line, token))


def test_what_is_not_kept_is_said():
    was = PageText("p", [TextLine("l", [Token("t", "מים", [Choice("מים", ["heocr"])], newer={"a": 1})], newer={"b": 2})])
    now = PageText("p", [TextLine("k", [Token("t", "מים", [Choice("מים", ["heocr"])])])])
    assert keep_newer(now, was)
    assert (now.lines[0].newer, now.lines[0].tokens[0].newer) == ({"b": 2}, {"a": 1})
    assert not keep_newer(PageText("p", [TextLine("k", [Token("u", "יין")])]), was)


def test_a_page_of_a_form_this_version_would_break_is_shown_and_never_saved(session):
    line, _ = newer(session, schema=2)
    before = path(session).read_bytes()
    assert session.page_view(PAGE)["text"]["lines"]
    with pytest.raises(PartError) as error:
        session.edit(PAGE, {"do": "type", "token": another(session, line), "text": "ענן"})
    assert error.value.code == "newer_page"
    with pytest.raises(PartError):
        session.edit(PAGE, {"do": "read_page"})
    with pytest.raises(NewerText):
        session.store.save_text(session.store.text(PAGE))
    session.looked(PAGE, [another(session, line)])
    session._save(PAGE, canned("heocr-n2", PAGE))
    assert path(session).read_bytes() == before
    assert session.page_view(PAGE)["reading_left_out"]
    assert session.store.page(PAGE).state == "open"


@pytest.mark.parametrize("language", ["he", "en"])
def test_the_window_says_so_in_both_languages(language):
    strings = json.loads((Path(heocr_proofreader.__file__).parent / "window/ui/strings.json").read_text("utf-8"))
    assert strings[language]["newer_page"] and strings[language]["readingLeftOut"]
