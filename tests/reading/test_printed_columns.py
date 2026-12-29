"""Printed columns on invented pages: the order they are read in, and the paragraphs of each column."""
import time

import pytest
from PIL import Image

from heocr_proofreader import reading
from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading._flow import join_pieces, order_columns, ragged_prose, wide_prose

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


def round_a_picture(indents=()):
    """Two columns, narrower beside the picture that stands between them, and the caption and a box of text under the picture."""
    def rows(name, left, right, inner_left, inner_right):
        full, narrow = column(name, left, right, rows=40), column(name, inner_left, inner_right, rows=40, indents=indents)
        return [narrow[i] if 8 <= i < 28 else full[i] for i in range(40)]

    right, left = rows('א', .52, .95, .74, .95), rows('ב', .05, .48, .05, .26)
    caption = [printed(f'ג{i} {TEXT}', .435 + .016 * i, .30, .70, .011) for i in range(3)]
    box = [printed(f'ד{i} {TEXT}', .51 + .018 * i, .30, .70, .013) for i in range(6)]
    return right, left, caption, box


def test_columns_round_a_picture_are_read_to_their_end():
    """The narrow rows beside the picture were read as a column of their own, before the rows above them. The text goes on from the
    right column to the left one, so the box of text between them comes after both."""
    right, left, caption, box = round_a_picture()
    page = sorted([*right, *left, *caption, *box], key=lambda line: (line.box[1], -line.box[2]))
    page = laid_out(page)
    assert order(page) == order([*right, *left, *caption, *box])
    opened = [line.text.split()[0] for before, line in zip([None, *page], page) if before is None or before.paragraph != line.paragraph]
    assert opened == ['א0', 'ג0', 'ד0']


def test_an_indent_beside_a_picture_opens_a_paragraph():
    right, left, caption, box = round_a_picture(indents=(14, 21))
    page = laid_out([*right, *left, *caption, *box])
    opened = {line.text.split()[0] for before, line in zip(page, page[1:]) if before.paragraph != line.paragraph}
    assert {'א14', 'א21', 'ב14', 'ב21'} <= opened and len(opened) == 6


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


def wide(lefts, ends=(), gaps=(), centred=False):
    """Rows of verse as wide as a page: their left ends, the rows that end a sentence, and the rows with white over them."""
    y, rows = .1, []
    for i, left in enumerate(lefts):
        y += .032 if i in gaps else .02
        rows.append(printed('אבגד הוזח טיכל מנסע פצקר' + '.' * (i in ends), y, left, 1 - left if centred else .82))
        rows[-1].kind = 'verse'
    return rows


def test_the_short_end_of_a_paragraph_stays_in_its_column_on_a_tilted_page():
    """The columns lean to the left on their way down. The short row reached over the cut, had no side, and came before its column."""
    def leaning(name, left, right):
        return [printed(f'{name}{i} {TEXT}', .10 + i * .02, left - .001 * i, right - .001 * i) for i in range(32)]
    right, left = leaning('א', .62, .97), leaning('ב', .22, .578)
    left[12] = printed('סוף.', .34, .53, .566)
    left[24] = printed('הערב.', .58, .50, .554)
    out = [*right, *left]
    order_columns(out)
    assert order(out) == order([*right, *left])


def test_a_report_with_uneven_left_ends_is_no_verse():
    """Titles, full rows and the short ends of paragraphs. The rows of an office page came out as a poem."""
    rows = wide([.6, .2, .23, .5, .65, .21, .2, .24, .4, .2, .22, .6], ends=(3, 8, 11), gaps=(4, 9))
    wide_prose(rows)
    assert {line.kind for line in rows} == {'text'}


def test_a_few_rows_of_prose_under_a_title_are_no_verse():
    """Too few for the rule above: a title, three rows that end at the margin, and a last short one."""
    rows = wide([.57, .13, .132, .134, .45], ends=(0, 4))
    wide_prose(rows)
    assert {line.kind for line in rows} == {'text'}


@pytest.mark.parametrize('rows', [
    wide([.2, .4, .22, .38, .25, .41, .21, .37], ends=(3, 7), gaps=(4,)),  # rows that end where the poet ended them
    wide([.4, .42, .41, .43, .4, .42, .41, .43], ends=(3, 7), gaps=(4,)),  # narrow, and of one length
    wide([.2, .23, .21, .26, .2, .24, .19, .25], centred=True),
    wide([.13, .30, .131, .27, .22, .35]),  # two rows can end together by chance
    wide([.45, .451, .452, .5, .47]),  # three that end together in a narrow poem
])
def test_wide_or_even_verse_stays_verse(rows):
    wide_prose(rows)
    assert {line.kind for line in rows} == {'verse'}


def test_verse_in_two_short_halves_is_read_row_by_row():
    """Three or four words in each half, with uneven ends. The reader often calls such rows text."""
    rows = []
    for i in range(24):
        for side, right in (('א', .82), ('ב', .47)):
            words = 3 + (i * 7 + (side == 'ב')) % 3 % 2
            rows.append(printed(' '.join([f'{side}{i}', *TEXT.split()[:words - 1]]), .1 + .026 * i, right - .055 * words - .01 * (i % 5), right, .014))
    assert order(laid_out(rows)) == order(rows)


def test_verse_in_two_wide_halves_that_the_reader_read_row_by_row_stays_so():
    rows = []
    for i in range(24):
        for side, right in (('א', .90), ('ב', .47)):
            rows.append(printed(f'{side}{i} {TEXT}', .1 + .026 * i, right - .3 - .012 * (i * 5 % 7), right, .014))
    assert order(laid_out(rows)) == order(rows)


def test_a_list_of_terms_is_read_row_by_row():
    rows = []
    for i in range(24):
        rows.append(printed(f'מונח{i} של הים', .08 + i * .03, .77, .90))
        rows.append(printed(f'פירוש{i} {TEXT}', .08 + i * .03, .12 + .017 * (i * 7 % 11), .70))
    assert order(laid_out(rows)) == order(rows)


def test_a_poem_beside_a_column_of_prose_is_read_by_itself():
    poem = [printed(f'ש{i} {TEXT}', .1 + .02 * i + .008 * (i // 4), .62 + .02 * (i * 5 % 7), .92) for i in range(24)]
    prose = column('פ', .08, .48, rows=26)
    assert order(laid_out(mixed(poem, prose))) == order([*poem, *prose])


@pytest.mark.parametrize('edges', [[(.52, .95), (.05, .48)], [(.68, .95), (.365, .635), (.05, .32)]])
def test_columns_of_short_rows_are_put_in_order(edges):
    """Dialogue: half the rows end early."""
    columns = [column(name, *edge, rows=30) for name, edge in zip('אבג', edges)]
    for shift, rows in enumerate(columns):
        for i, line in enumerate(rows):
            if (i * 7 + shift) % 4 < 2:
                left, top, right, bottom = line.box
                line.box = (left + (right - left) * (.2 + .06 * (i % 6)), top, right, bottom)
    assert order(laid_out(mixed(*columns))) == order([line for rows in columns for line in rows])


def interview(end='.'):
    """Two columns of questions and answers of one to three rows, read straight across."""
    columns = [column(name, *edge, rows=30) for name, edge in zip('אב', [(.52, .95), (.05, .48)])]
    for shift, rows in enumerate(columns):
        for i, line in enumerate(rows):
            if (i + shift) % 5 in (1, 3):  # the last row of a paragraph
                left, top, right, bottom = line.box
                line.box = (left + (right - left) * (.3 + .08 * (i % 5)), top, right, bottom)
                line.words[-1].text += end
    return columns


def test_an_interview_read_across_its_columns_is_put_in_order():
    columns = interview()
    page = [line for pair in zip(*columns) for line in pair]
    assert order(laid_out(page)) == order([*columns[0], *columns[1]])


def test_short_rows_that_end_no_sentence_stay_as_they_were_read():
    page = [line for pair in zip(*interview(end='')) for line in pair]
    assert order(laid_out(page)) == order(page)


def test_rows_set_far_apart_are_one_paragraph():
    """Each full row of a magazine set with much white between its rows became a paragraph of its own."""
    rows = column('א', .1, .9, rows=20, step=.023)
    rows[9].box = (.6, *rows[9].box[1:])
    for line in rows[10:]:
        line.box = (line.box[0], line.box[1] + .012, line.box[2], line.box[3] + .012)  # white between two paragraphs
    laid_out(rows)
    assert [line.paragraph for line in rows] == [0] * 10 + [1] * 10


def test_a_newspaper_page_is_put_in_order_at_once():
    """Every place for a cut was tried on every pair of rows: 25 seconds for a page of six columns."""
    page = mixed(*[column(f'ט{n}ו', .06 + .146 * n, .19 + .146 * n, top=.05, rows=120, step=.0075) for n in reversed(range(6))])
    start = time.process_time()
    order_columns(page)
    assert time.process_time() - start < 2


def test_a_row_read_in_two_pieces_and_one_out_of_its_place_go_back_into_their_column():
    right, left = column('ימין', .52, .95), column('שמאל', .05, .48)
    ends = printed('קצה השורה', .10 + 7 * .02, .05, .20)
    left[7].box = (.23, *left[7].box[1:])
    lines = [*right, left[-1], *left[:-1], ends]
    lines = laid_out(lines)
    assert [line.text for line in lines] == [line.text for line in [*right, *left[:7]]] + [f'{left[7].text} {ends.text}'] + [line.text for line in left[8:]]
    assert len({line.paragraph for line in lines}) == 1


def in_pieces(line, *cuts):
    """The row as two or more, with wide white between them: ``cuts`` are the places where a piece ends, from the right."""
    left, top, right, bottom = line.box
    edges = [right, *cuts, left]
    return [printed(f'{line.text} {i}', top, b + (.01 if b != left else 0), a - (.01 if i else 0), bottom - top)
            for i, (a, b) in enumerate(zip(edges, edges[1:]))]


def test_rows_with_wide_spaces_that_were_read_in_pieces_are_whole_again():
    right, left = column('ימין', .52, .95, rows=24), column('שמאל', .05, .48, rows=24)
    parted = {5: (.80,), 9: (.85, .70), 12: (.88, .80, .70, .60)}
    pieces = [piece for i, cuts in parted.items() for piece in in_pieces(right[i], *cuts)]
    expected = [' '.join(f'{line.text} {n}' for n in range(len(parted[i]) + 1)) if i in parted else line.text for i, line in enumerate(right)]
    lines = laid_out([*(line for i, line in enumerate(right) if i not in parted), *left, *pieces])
    assert [line.text for line in lines] == expected + [line.text for line in left]
    assert len({line.paragraph for line in lines}) == 1


@pytest.mark.parametrize('high', (2, 3))
def test_a_large_first_letter_and_rows_in_pieces_in_one_column(high):
    """The letter's middle can stand at a row beside it, but it is no piece of that row."""
    right, left = column('ימין', .52, .95, rows=24), column('שמאל', .05, .48, rows=24)
    for line in right[:high]:
        line.box = (.52, line.box[1], .865, line.box[3])
    letter = printed('ב', .10, .87, .95, (high - 1) * .02 + .012)
    pieces = in_pieces(right[8], .85, .70)
    texts = [line.text for line in right]
    texts[0], texts[8] = 'ב' + texts[0], ' '.join(piece.text for piece in pieces)
    lines = laid_out([letter, *right[:8], *pieces, *right[9:], *left])
    assert [line.text for line in lines] == texts + [line.text for line in left]
    assert len({line.paragraph for line in lines[:24]}) == 1


def test_pieces_that_do_not_fill_the_column_stay_apart():
    right, left = column('ימין', .52, .95, rows=24), column('שמאל', .05, .48, rows=24)
    far = [printed('ראשון', .10 + 24 * .02, .88, .95), printed('אחרון', .10 + 24 * .02, .52, .60)]  # as in a list: far from each other
    short = [printed('ראשון', .10 + 25 * .02, .88, .95), printed('שני', .10 + 25 * .02, .80, .86)]  # and a row that ends early
    lines = [*right, *far, *short, *left]
    join_pieces(lines)
    assert len(lines) == 52


def test_a_list_in_two_columns_under_prose_stays_a_list():
    right, left = column('ימין', .52, .95, rows=12), column('שמאל', .05, .48, rows=40)
    items = [printed(text, .40 + .02 * i, *at) for i in range(20) for text, at in (('סירה', (.75, .95)), ('מפרש', (.52, .72)))]
    lines = [*right, *items, *left]
    join_pieces(lines)
    assert len(lines) == 92


def test_a_large_quotation_that_stands_out_of_its_column_does_not_move_the_margin():
    right, left = column('ימין', .52, .92, rows=24), column('שמאל', .05, .48, rows=24)
    for i, line in enumerate(right[4:14]):  # beside a round picture
        line.box = (.52 + .02 * min(i, 9 - i) + .1, *line.box[1:])
    quotation = [printed('הגשם ירד על הבתים', .10 + i * .02, .60, .95, .024) for i in (20, 22)]
    lines = laid_out([*right[:20], *quotation, *left])
    assert len({line.paragraph for line in right[:20]}) == 1


def test_a_large_quotation_with_rows_of_the_column_beside_it_stands_after_the_column():
    right, left = column('ימין', .52, .95), column('שמאל', .05, .48)
    for line in right[8:12]:
        line.box = (.52, line.box[1], .66, line.box[3])
    quotation = printed('הגשם ירד על הבתים', .10 + 9 * .02, .70, .97, .024)
    lines = laid_out([*right[:9], quotation, *right[9:], *left])
    assert lines == [*right, quotation, *left]


def test_a_caption_across_the_strip_with_rows_beside_it_does_not_part_the_page():
    right, left = column('ימין', .52, .95), column('שמאל', .05, .48)
    for rows, edges in ((right, (.80, .95)), (left, (.05, .20))):
        for line in rows[6:14]:
            line.box = (edges[0], line.box[1], edges[1], line.box[3])
    caption = printed('נמל קטן בקצה המפרץ', .10 + 13 * .02, .30, .78)
    caption.kind = 'caption'
    lines = [*right[:14], *left[:14], caption, *right[14:], *left[14:]]
    order_columns(lines)
    assert lines == [*right, *left, caption]


def test_a_large_quotation_is_one_paragraph_apart_from_the_text_before_and_after_it():
    right, left = column('ימין', .52, .95, rows=20), column('שמאל', .05, .48)
    quotation = [printed('הגשם ירד על כל', y, .54, .95, .024) for y in (.51, .54)]
    lines = laid_out([*right, *quotation, *left])
    assert lines == [*right, *quotation, *left]
    assert quotation[0].paragraph == quotation[1].paragraph
    assert right[-1].paragraph < quotation[0].paragraph < left[0].paragraph


def test_a_row_with_a_tall_first_letter_does_not_leave_its_paragraph():
    right, left = column('ימין', .52, .95), column('שמאל', .05, .48)
    right[0].box = (*right[0].box[:3], right[0].box[1] + .026)
    laid_out([*right, *left])
    assert len({line.paragraph for line in right}) == 1
