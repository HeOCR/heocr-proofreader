"""Prose set to both margins whose paragraphs begin at the margin: only the short last row tells where one ends."""
import pytest
from PIL import Image

from heocr_proofreader import reading
from heocr_proofreader.model import Line, Word

LEFT, RIGHT, PITCH = .12, .88, .026
FULL = 'הסירה הקטנה עגנה ליד המזח הישן והדייגים ירדו ממנה אל החוף'


def rows(*parts):
    """(text, left edge, inset at the right) from the top down."""
    return [Line([Word(word) for word in text.split()], box=(left, .10 + i * PITCH, RIGHT - inset, .12 + i * PITCH))
            for i, (text, left, inset) in enumerate(parts)]


def full(inset=0.):
    return FULL, LEFT, inset


def starts(lines):
    out = reading.layout(lines, Image.new('L', (1000, 1400), 246))
    return [i for i in range(1, len(out)) if out[i].paragraph != out[i - 1].paragraph]


def test_a_short_row_ends_its_paragraph():
    page = rows(full(), full(), ('איש לא דיבר עד הערב.', .60, 0), full(), full(), ('לאן אתה הולך?', .70, 0), ('הביתה.', .81, 0),
                full(), full(), full(), ('אז כבה הפנס.', .72, 0), full(), full())
    assert starts(page) == [3, 6, 7, 11]


def test_a_short_row_without_the_end_of_a_sentence_goes_on():
    page = rows(full(), full(), full(), ('והנער חיכה ליד', .66, 0), full(), full(), full(), full())
    assert starts(page) == []


def test_a_row_with_no_room_for_the_next_word_goes_on():
    page = rows(full(), full(), full(), ('איש לא דיבר עד הערב וגם אחר כך שתקו כולם.', .165, 0), full(), full(), full(), full())
    assert starts(page) == []


def test_a_number_alone_in_its_row_stands_apart_from_the_text_under_it():
    page = rows(full(), full(), ('איש לא דיבר עד הערב.', .60, 0), ('5', .86, 0), *[full()] * 7)
    assert starts(page) == [3, 4]


def test_a_page_with_indents_keeps_to_them():
    """There a short row in the middle of a paragraph, before a quotation or a formula, starts nothing."""
    page = rows(full(.04), full(), ('וזה מה שאמר לנו.', .66, 0), full(), full(), full(.04), full(), full(), full(.04), full())
    assert starts(page) == [5, 8]


@pytest.mark.parametrize('quoted', [3, 5])
def test_the_rows_of_a_quotation_are_no_indents(quoted):
    page = rows(full(), full(), ('איש לא דיבר עד הערב.', .60, 0), full(), full(), *[full(.07)] * quoted, full(), full(),
                ('אז כבה הפנס.', .72, 0), *[full()] * 8)
    assert {3, 8 + quoted} <= set(starts(page))


TALK = [('איש לא דיבר עד הערב.', .60, 0), ('לאן אתה הולך?', .70, 0), ('הביתה, אמר הנער.', .66, 0), full(), ('אז כבה הפנס.', .72, 0),
        ('למה?', .82, 0), full(), full(), ('הרוח עברה בסמטה.', .64, 0), ('ומה אמר הדייג?', .69, 0), full(), ('הוא שתק.', .77, 0),
        ('גם אתה?', .78, 0), ('כן, גם אני.', .73, 0), full(), ('כך היה.', .79, 0), ('והסירה?', .80, 0), ('עגנה ליד המזח.', .67, 0)]


def test_a_page_of_dialogue_is_prose_with_a_paragraph_for_each_speaker():
    out = reading.layout(rows(*TALK), Image.new('L', (1000, 1400), 246))
    assert {row.kind for row in out} == {'text'}
    assert starts(rows(*TALK)) == [1, 2, 3, 5, 6, 9, 10, 12, 13, 14, 16, 17]


def test_a_poem_whose_rows_end_without_a_full_stop_is_verse():
    poem = [(text.rstrip('.?'), left, inset) for text, left, inset in TALK]
    assert 'verse' in {row.kind for row in reading.layout(rows(*poem), Image.new('L', (1000, 1400), 246))}
