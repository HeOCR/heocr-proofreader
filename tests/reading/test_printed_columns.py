"""Printed columns on invented pages: the order they are read in, and the paragraphs of each column."""
import pytest
from PIL import Image

from heocr_proofreader import reading
from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading._flow import ragged_prose

TEXT = 'הגשם ירד על הבתים בכפר הקטן'


def printed(text, y, left, right, height=.012):
    return Line([Word(word) for word in text.split()], box=(left, y, right, y + height))


def column(name, left, right, top=.10, rows=20, step=.02, indents=()):
    return [printed(f'{name}{i} {TEXT}', top + i * step, left, right - (.02 if i in indents else 0)) for i in range(rows)]


def laid_out(lines):
    with Image.new('L', (900, 1200), 'white') as scan:
        return reading.layout(lines, scan)


def mixed(*columns):
    """The reader's jumps: three rows of one column, then three of the next."""
    out, longest = [], max(map(len, columns))
    for start in range(0, longest, 3):
        for rows in columns:
            out += rows[start:start + 3]
    return out


def order(lines):
    return [line.text.split()[0] for line in lines]


@pytest.mark.parametrize('edges', [
    [(.52, .95), (.05, .48)],
    [(.68, .95), (.365, .635), (.05, .32)],
    [(.74, .95), (.51, .72), (.28, .49), (.05, .26)],
    [(.40, .95), (.05, .36)],  # columns of two widths
])
def test_each_column_is_read_to_its_end(edges):
    columns = [column(name, *edge) for name, edge in zip('אבגד', edges)]
    page = mixed(*columns)
    assert order(laid_out(page)) == order([line for rows in columns for line in rows])


def test_a_title_over_both_columns_parts_the_page():
    top = [column(name, *edge, rows=12) for name, edge in (('א', (.52, .95)), ('ב', (.05, .48)))]
    title = printed('הנמל הישן נפתח שוב לסירות הדיג', .37, .2, .8, height=.024)
    under = [column(name, *edge, top=.42, rows=12) for name, edge in (('ג', (.52, .95)), ('ד', (.05, .48)))]
    page = [*mixed(*top), title, *mixed(*under)]
    assert order(laid_out(page)) == order([*top[0], *top[1], title, *under[0], *under[1]])


def test_paragraphs_are_told_apart_in_every_column():
    """The margins of the whole page hid the indents of the left column, and its first row always opened a paragraph."""
    columns = [column('א', .52, .95, indents=(0, 8)), column('ב', .05, .48, indents=(5, 14))]
    page = laid_out(mixed(*columns))
    opened = [line.text.split()[0] for before, line in zip([None, *page], page) if before is None or before.paragraph != line.paragraph]
    assert opened == ['א0', 'א8', 'ב5', 'ב14']


def test_prose_with_an_uneven_left_edge_is_no_verse():
    right = column('א', .52, .95, rows=24)
    left = column('ב', .05, .48, rows=24)
    for i, short in zip(range(10, 16), (.03, .045, .02, .05, .035, .025)):
        left[i].box = (.05 + short, *left[i].box[1:])
        left[i].kind = 'verse'
    ragged_prose([*right, *left], {id(line): (side,) for side, rows in ((1, right), (-1, left)) for line in rows})
    assert {line.kind for line in left} == {'text'}


def test_verse_in_a_column_stays_verse():
    right = column('א', .52, .95, rows=24)
    left = column('ב', .05, .48, rows=24)
    for i, short in zip(range(10, 16), (.18, .15, .2, .16, .19, .17)):
        left[i].box = (.05 + short, *left[i].box[1:])
        left[i].kind = 'verse'
    ragged_prose([*right, *left], {id(line): (side,) for side, rows in ((1, right), (-1, left)) for line in rows})
    assert [line.kind for line in left[10:16]] == ['verse'] * 6
