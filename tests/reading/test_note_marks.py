"""Raised note numbers, "⁷)", found on the scan. The pages and texts are invented, and the line model is a stand-in."""
from PIL import Image, ImageDraw, ImageFont
import pytest

from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading import _note_marks as marks

W, H = 1000, 1400


def mark(*read, first=False):
    return marks.Mark(0, (0, 0, 5, 9), (0, 0, 4, 20), 18, first, set(read))


def numbers(body, notes):
    return [number for _, _, number in marks.pair_marks(body, notes)]


def test_the_same_number_in_the_text_and_at_a_note():
    assert numbers([mark(5), mark(6)], [mark(5, first=True), mark(6, first=True)]) == [5, 6]
    assert numbers([mark(1)], [mark(first=True)]) == [1]  # The only mark on both sides. At the note it was illegible.
    assert numbers([mark(7)], [mark(2, first=True)]) == []
    assert numbers([mark(14)], [mark(1, first=True)]) == []
    assert numbers([], [mark(1, first=True)]) == numbers([mark(1)], []) == []


def test_an_illegible_place_in_the_text_is_no_mark():
    assert numbers([mark()], [mark(1, first=True)]) == []


def test_the_order_corrects_digits_that_look_alike():
    # 3, 5 and 6 in small print are often read as 8.
    body = [mark(1), mark(2), mark(8), mark(4), mark(8), mark(8), mark(7)]
    notes = [mark(n, first=n == 1) for n in (1, 2, 3, 4, 5, 8, 7)]
    assert numbers(body, notes) == [1, 2, 3, 4, 5, 6, 7]
    # Without neighbours on both sides nothing holds such a number.
    assert numbers([mark(1), mark(8)], [mark(1, first=True), mark(8, first=True), mark(9, first=True)]) == [1]


def test_a_mark_that_was_missed_on_one_side_leaves_its_neighbours_in_place():
    body = [mark(1), mark(2), mark(4), mark(7)]
    found = marks.pair_marks(body, [mark(n, first=True) for n in (1, 2, 3, 4, 7)])
    assert found == [(0, 0, 1), (1, 1, 2), (2, 3, 4), (3, 4, 7)]


@pytest.mark.parametrize('text, parts, number, want', [
    ('הסירה עגנה ). ומשם', ('הסירה עגנה', '). ומשם'), 7, 'הסירה עגנה ⁷). ומשם'),
    ("הסירה עגנה. ומשם", ('הסירה עגנה', 'ומשם'), 7, 'הסירה עגנה ⁷). ומשם'),
    ("הסירה עגנהי. ומשם", ('הסירה עגנה', '. ומשם'), 7, 'הסירה עגנה ⁷). ומשם'),
    ('אל החוף (ליד הגשר) ומשם', ('אל החוף (ליד הגשר)', 'ומשם'), 12, 'אל החוף (ליד הגשר) ¹²) ומשם'),
    ("הסירה עגנה') ומשם", ('הסירה עגנה', 'ומשם'), 3, 'הסירה עגנה ³) ומשם'),
    ('האם עגנה!" ומשם', ('האם עגנה', '!" ומשם'), 1, 'האם עגנה ¹)!" ומשם'),
    ('הסירה עגנה – ומשם', ('הסירה עגנה', '– ומשם'), 2, 'הסירה עגנה ²) – ומשם'),
    ('הסירה עגנה 2 ומשם', ('הסירה עגנה', 'ומשם'), 2, 'הסירה עגנה ²) ומשם'),
])
def test_the_mark_takes_the_place_of_what_was_read_there(text, parts, number, want, monkeypatch):
    body, note = put(monkeypatch, text, 'שם האי', [((500, 480), number)], parts, number)
    assert body.text == want and note.text == f'{str(number).translate(marks.RAISED)}) שם האי'


def put(monkeypatch, text, note, places, parts, number):
    """Run the placing with marks at given places: one in the text, one before the note."""
    body = Line([Word(word) for word in text.split()], 'text', (.1, .2, .9, .225))
    foot = Line([Word(word) for word in note.split()], 'footnote', (.5, .8, .9, .82))
    found = [marks.Mark(0, (places[0][0][0], 282, places[0][0][0] + 12, 296), (places[0][0][1], 282, places[0][0][1] + 10, 312), 20, False),
             marks.Mark(1, (905, 1122, 915, 1134), (890, 1122, 898, 1146), 18, True)]
    monkeypatch.setattr(marks, 'find_marks', lambda gray, boxes: found)
    asked = []

    def read(crops):
        asked.append(len(crops))
        return [str(number)] * 2 if len(asked) == 1 else [*parts, note][:len(crops)]
    with Image.new('L', (W, H), 236) as gray:
        marks.add_note_marks(gray, [body, foot], read)
    return body, foot


def test_the_end_of_a_note_stays_before_the_next_number(monkeypatch):
    foot = Line([Word(word) for word in 'שם. –) כתב יד'.split()], 'footnote', (.5, .8, .9, .82))
    body = Line([Word(word) for word in 'חוף וגשר'.split()], 'text', (.1, .2, .9, .225))
    found = [marks.Mark(0, (700, 282, 712, 296), (680, 282, 690, 312), 20, False), marks.Mark(0, (400, 282, 412, 296), (380, 282, 390, 312), 20, False),
             marks.Mark(1, (905, 1122, 915, 1134), (890, 1122, 898, 1146), 18, True), marks.Mark(1, (705, 1122, 715, 1134), (690, 1122, 698, 1146), 18, False)]
    monkeypatch.setattr(marks, 'find_marks', lambda gray, boxes: found)
    answers = iter((['1', '2', '1', '2'], ['חוף', 'וגשר', '', 'שם. –', 'כתב יד']))
    with Image.new('L', (W, H), 236) as gray:
        marks.add_note_marks(gray, [body, foot], lambda crops: next(answers))
    assert body.text == 'חוף ¹) וגשר ²)' and foot.text == '¹) שם. – ²) כתב יד'


def printed(draw, x, y, letter, number=None, bracket=True, raised=True, opening=False):
    """Letter-like forms with a gap for a mark at x: returns nothing, draws a row."""
    for left in range(120, 880, 26):
        if not x - 62 < left < x + 30:
            draw.rectangle((left, y, left + 17, y + letter), outline=25, width=4)
    if bracket:
        draw.arc((x - 34, y - 4, x - 14, y + letter + 7), 90, 270, fill=20, width=3)
    if opening:
        draw.arc((x - 18, y - 4, x + 2, y + letter + 7), 270, 90, fill=20, width=3)
    if number:
        font = ImageFont.load_default(17 if raised else 30)
        draw.text((x - 21, y - 3 if raised else y - 5), number, font=font, fill=20, stroke_width=1)


@pytest.mark.parametrize('row, parts, want', [
    # Read otherwise the second time, or without its space: the chapter and verse stay, on their side of the mark.
    ("דברים ל\"א ו'. כן כתוב בספר", ["דברים ל\"א ז'. –", 'כן כתוב בספר'], ["דברים ל\"א ו'.", 'כן כתוב בספר']),
    ("וי יי. יואל די ני.", ["ז'י'", "יואל ד' ג'."], ['וי יי.', 'יואל די ני.']),
    # Nothing is printed there but the number.
    ('ו נדפם גם בספר', ['', 'נדפס גם בס פר'], ['', 'נדפם גם בספר']),
])
def test_a_short_word_beside_a_mark_is_kept(row, parts, want):
    words = [Word(text) for text in row.split()]
    cut, = marks._cuts(words, parts)
    sides = [marks._without_remains(words[:cut], parts[0], 0, 9, False, True)[0],
             marks._without_remains(words[cut:], parts[1], 9, 0, False, True)[0]]
    assert [' '.join(word.text for word in side) for side in sides] == want


def test_a_small_number_beside_its_bracket_is_found_and_other_things_are_not():
    with Image.new('L', (W, H), 236) as gray:
        draw = ImageDraw.Draw(gray)
        rows = [(200, dict(number='4')), (260, dict(number='12')), (320, dict(bracket=False, number='4')),
                (380, dict(number=None)), (440, dict(number='2', opening=True))]
        for y, what in rows:
            printed(draw, 500, y, 24, **what)
        boxes = [(.11, (y - 6) / H, .89, (y + 34) / H) for y, _ in rows]
        found = marks.find_marks(gray, boxes)
        assert [mark.row for mark in found] == [0, 1]
        assert not any(mark.first for mark in found)
        assert all(470 < mark.digits[0] < mark.digits[2] < 520 for mark in found)


def test_a_one_has_a_foot():
    with Image.new('L', (120, 60), 236) as gray:
        draw = ImageDraw.Draw(gray)
        draw.rectangle((14, 10, 18, 40), fill=20)  # 1
        draw.rectangle((11, 37, 21, 40), fill=20)
        draw.rectangle((54, 10, 58, 40), fill=20)  # vav
        draw.rectangle((49, 10, 58, 13), fill=20)
        assert marks._is_one(gray, (11, 10, 22, 41)) and not marks._is_one(gray, (49, 10, 59, 41))


def test_pages_without_notes_are_not_searched(monkeypatch):
    monkeypatch.setattr(marks, 'find_marks', lambda *args: pytest.fail('searched'))
    with Image.new('L', (W, H), 236) as gray:
        marks.add_note_marks(gray, [Line([Word('חוף')], 'text', (.1, .2, .9, .225))], None)
