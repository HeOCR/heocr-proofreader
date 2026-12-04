from dataclasses import replace

from heocr_proofreader.deciding import decide
from heocr_proofreader.deciding._verse_order import order_boxed_verse
from heocr_proofreader.model import Line, Reading, Weights, Word


def line(left, right, top, *, height=.030, kind='text'):
    return Line([Word('רוח'), Word('נעימה')], kind, (left, top, right, top + height))


def order(lines):
    indices = {id(value): i for i, value in enumerate(lines)}
    return [indices[id(value)] for value in order_boxed_verse(lines)]


def test_split_verse_uses_printed_rows_and_rejoins_split_commentary():
    title = line(.35, .63, .13, kind='heading')
    first = line(.10, .88, .20)
    second = line(.10, .86, .23)
    right = [line(.50, .88, top) for top in (.29, .32, .35, .404, .434, .485, .515)]
    left = [line(.10, .47, top + .009, height=.022) for top in (.29, .32, .35, .404, .434, .485, .515)]
    note_right = line(.49, .90, .62, height=.018, kind='footnote')
    note_left = line(.08, .49, .622, height=.017)
    note = line(.08, .90, .65, height=.019, kind='footnote')
    folio = line(.47, .54, .93, height=.015, kind='page_number')
    source = [title, first, second, *right, note_right, *left, note_left, note, folio]
    shuffled = order(source)
    assert shuffled == [0, 1, 2, 3, 11, 4, 12, 5, 13, 6, 14, 7, 15, 8, 16, 9, 17, 10, 18, 19, 20]
    assert all(order_boxed_verse(source)[i] is source[j] for i, j in enumerate(shuffled))


def test_sustained_columns_without_verse_evidence_keep_their_order():
    tops = [.20 + .035 * i for i in range(12)]
    left = [line(.08, .45, top) for top in tops]
    right = [line(.53, .90, top) for top in tops]
    source = right + left
    assert order_boxed_verse(source) == source


def test_stanza_and_short_row_gaps_can_be_equally_common():
    tops = [.28, .31, .365, .395, .45, .48, .535, .565, .62, .65]
    inside = [.452, .523, .477, .490, .54, .50, .496, .515, .554, .57]
    right = [line(start, .89, top) for start, top in zip(inside, tops)]
    left = [line(.12, .477, top+.002) for top in tops]
    opening = [line(.10, .88, top) for top in (.19, .235)]
    notes = [line(.10, .89, top, height=.018, kind='footnote') for top in (.708, .735)]
    source = opening + right + left + notes
    assert order_boxed_verse(source) == opening + [row for pair in zip(right, left) for row in pair] + notes


def test_side_note_follows_the_verse_and_commentary_finishes_the_right_column():
    first = line(.10, .86, .13)
    second = line(.10, .86, .16)
    right = [line(.50, .81, top, kind='verse') for top in (.22, .25, .31, .34)]
    left = [line(.10, .47, top, kind='verse') for top in (.22, .25, .31, .34)]
    side = line(.85, .96, .253, height=.016, kind='footnote')
    right_notes = [line(.55, .9, top, height=.018, kind='footnote') for top in (.68, .71, .74)]
    left_notes = [line(.10, .42, top, height=.018, kind='footnote') for top in (.687, .707, .741)]
    source = [first, second, *right, side, *left, *left_notes, *right_notes]
    assert order_boxed_verse(source) == [first, second, right[0], left[0], right[1], left[1], side,
                                         right[2], left[2], right[3], left[3], *right_notes, *left_notes]


def test_local_draft_reads_across_kept_boxes_with_or_without_a_peer():
    right = [line(.51, .87, top, kind='verse') for top in (.25, .29, .36)]
    left = [line(.11, .47, top + .006, kind='verse') for top in (.25, .29, .36)]
    strings = ('השחר עולה', 'כוכב נעלם', 'השמים מאירים', 'ליד הנהר', 'בין העצים', 'מעל ההר')
    lines = [replace(row, words=[Word(word) for word in text.split()])
             for row, text in zip(right + left, strings)]
    local = {'heocr-n2': Reading('heocr-n2', 'heocr', 'ok', lines=lines)}
    peer = {'heocr': Reading('heocr', 'heocr', 'ok', lines=lines)}
    printed = [0, 3, 1, 4, 2, 5]
    for readers in (local, local | peer):
        draft = decide('made-up', readers, 'pointed', Weights())
        assert [row.text for row in draft.lines] == [strings[i] for i in printed]
        assert [row.box for row in draft.lines] == [lines[i].box for i in printed]


def test_a_column_of_stanza_numbers_stays_beside_its_verse():
    tops = (.19, .37, .59, .78)
    verses = [[line(.30, .74, top+offset) for offset in (0, .04, .08)] for top in tops]
    labels = [replace(line(.81, .835, top+.003, height=.015), words=[Word(text)])
              for top, text in zip(tops, ('ל״א', 'לו', 'מא', 'מו'))]
    folio = replace(line(.92, .94, .025, kind='page_number'), words=[Word('יח')])
    source = [folio, *labels, *(row for stanza in verses for row in stanza)]
    assert order_boxed_verse(source) == [folio, *(row for label, stanza in zip(labels, verses)
                                                   for row in (label, *stanza))]


def test_short_side_text_without_a_number_run_is_left_in_reading_order():
    tops = (.19, .37, .59)
    notes = [replace(line(.81, .84, top+.004, height=.014), words=[Word(text)])
             for top, text in zip(tops, ('כו', 'לז', 'נד'))]
    source = [*notes, *(line(.30, .75, top) for top in tops)]
    assert order_boxed_verse(source) == source
