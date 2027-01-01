"""The scan and the typed file both give the order of a split Latin line."""

from dataclasses import replace

import pytest

from heocr_proofreader import deciding, imported
from heocr_proofreader.model import Line, Reading, Weights, Word


def piece(text, left, right, top=.4):
    return Line([Word(w) for w in text.split()], box=(left, top, right, top + .024))


def pieces():
    return [piece("after dark.", .70, .91),
            piece("shone beside the winding path", .29, .68),
            piece("Small lanterns", .08, .27)]


FILE = "Small lanterns shone beside the winding path after dark."


def place(readings, text):
    ordered = imported.column_readings(readings, text)
    draft = deciding.decide("page", ordered, "old", Weights())
    return imported.apply(draft, text, small="after", readings=ordered.values())


def test_latin_pieces_return_to_their_own_places_between_hebrew_lines():
    rows = [piece("לפני הערב", .1, .9, .3), *pieces(), piece("בסוף הדרך", .1, .9, .5)]
    readings = {name: Reading(name, "heocr", lines=rows) for name in ("heocr", "heocr-n2")}
    text = f"לפני הערב {FILE} בסוף הדרך"
    out = place(readings, text)
    assert [line.box for line in out.lines] == [rows[i].box for i in (0, 3, 2, 1, 4)]
    assert [w.text for w in out.tokens()] == text.split()
    assert not any(w.mark for w in out.tokens())
    assert rows[1:4] == pieces()  # neither saved reading was edited


def test_the_order_does_not_settle_a_difference_in_punctuation():
    read = Reading("heocr", "heocr", lines=pieces())
    out = place({"heocr": read}, FILE.replace("path", "path,"))
    assert [(t.text, t.mark) for t in out.tokens() if t.mark] == [("path,", "soft")]


@pytest.mark.parametrize("text", [
    FILE.replace("winding", "windingg"), FILE + " " + FILE,
    FILE + " after dark. shone beside the",  # the old join also occurs
    FILE.replace("path", "path extra") + " shone beside the winding path after dark.",
])
def test_the_whole_line_and_both_joins_must_be_clear(text):
    read = Reading("heocr", "heocr", lines=pieces())
    assert imported.column_readings({"heocr": read}, text)["heocr"] is read


def test_leave_other_layouts_and_readers_alone():
    right, middle, left = pieces()
    for lines in (
        [right, left], [left, middle, right],
        [right, replace(middle, box=None), left],
        [right, replace(middle, kind="heading"), left],
        [right, replace(middle, box=(.29, .43, .68, .46)), left],
        [right, replace(middle, box=(.32, .4, .61, .424)), left],
        [right, replace(middle, box=(.29, .4, .72, .424)), left],
        [piece("עוד שורה", .92, .99), right, middle, left],
        [piece("after היום", .70, .91), middle, left],
        [piece("after 12", .70, .91), middle, left],
    ):
        read = Reading("heocr", "heocr", lines=lines)
        text = " ".join(line.text for line in reversed(lines))
        assert imported.column_readings({"heocr": read}, text)["heocr"] is read
    remote = Reading("gemini", "gemini", lines=pieces())
    assert imported.column_readings({"gemini": remote}, FILE)["gemini"] is remote


def test_even_a_repeated_old_join_or_a_nonadjacent_column_blocks_the_move():
    read = Reading("heocr", "heocr", lines=pieces())
    ambiguous = FILE + " after dark. shone beside the" * 2
    assert imported.column_readings({"heocr": read}, ambiguous)["heocr"] is read
    more = [piece("continued below", .1, .7, .5), piece("עוד טור", .92, .99)]
    other_column = replace(read, lines=pieces() + more)
    assert imported.column_readings({"heocr": other_column}, FILE)["heocr"] is other_column


def test_a_typing_error_is_still_marked():
    reading = Reading("heocr", "heocr", lines=pieces())
    out = place({"heocr": reading}, FILE.replace("lanterns", "lantrens"))
    assert any(t.text == "lantrens" and t.mark == "strong" for t in out.tokens())


def test_a_later_vote_preserves_a_correction_from_the_previous_order():
    readings = {"heocr": Reading("heocr", "heocr", lines=pieces())}
    old = imported.apply(deciding.decide("page", readings, "old", Weights()), FILE)
    word = next(t for t in old.tokens() if t.text == "lanterns")
    word.text, word.by, word.settled_by, word.mark = "lamps", "user", "word", ""
    ordered = imported.column_readings(readings, FILE)
    draft = deciding.decide("page", ordered, "old", Weights(), imported.held(old))
    out = imported.apply(draft, FILE, before=old, readings=ordered.values())
    assert [(t.id, t.text) for t in out.tokens() if t.by == "user"] == [(word.id, "lamps")]
    assert [t.text for t in out.tokens() if t.text] == FILE.replace("lanterns", "lamps").split()


def test_moving_the_pieces_keeps_paragraph_breaks_at_both_ends():
    lines = [piece("ערב אחד", .1, .9, .3), *pieces(), piece("לאורך השביל", .1, .9, .5)]
    paragraphs = [2, 2, 3, 4, 4]
    original = [replace(line, paragraph=n) for line, n in zip(lines, paragraphs)]
    read = Reading("heocr", "heocr", lines=original)
    ordered = imported.column_readings({"heocr": read}, FILE)["heocr"]
    assert [line.text for line in ordered.lines] == [lines[i].text for i in (0, 3, 2, 1, 4)]
    assert [line.paragraph for line in ordered.lines] == paragraphs
    assert [line.paragraph for line in read.lines] == paragraphs
