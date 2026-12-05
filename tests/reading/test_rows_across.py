"""Rows that stand upright across the printed lines are dropped before the page is searched for unread print."""
from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading import _without_rows_across

SIZE = 1300, 2000


def row(box, text='א'):
    return Line([Word(text)], box=box)


def test_upright_rows_across_faint_lines_are_dropped():
    across = [row((x, .27, x + .02, .69)) for x in (.75, .73, .71, .69)]
    title = row((.5, .19, .64, .22), 'שיר')
    assert _without_rows_across([*across, title], SIZE) == [title]


def test_a_few_tall_boxes_stay():
    # Two thin boxes on a decorated frame, and a short tall mark, are not a page read across its lines.
    frame = [row((.93, .34, .96, .48)), row((.08, .37, .10, .42))]
    lines = [row((.2, y, .8, y + .02), 'שורה') for y in (.2, .25, .3)]
    assert _without_rows_across([*frame, *lines], SIZE) == [*frame, *lines]
    assert _without_rows_across([row((.5, .5, .51, .52))] * 4, SIZE) == [row((.5, .5, .51, .52))] * 4
