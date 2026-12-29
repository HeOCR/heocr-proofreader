"""Notes over two pages, notes of several paragraphs, lists and chapter summaries in the three Word files. Invented text only."""

from dataclasses import replace
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from heocr_proofreader.export import export_docx, export_text
from heocr_proofreader.export._structure import structured
from heocr_proofreader.export._verse import printed_rows
from heocr_proofreader.model import Page, PageText, TextLine, Token
from heocr_proofreader.store import Store

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
PRESETS = ('ben-yehuda', 'layout', 'proofreading-ready')


def line(ident, text, kind='text', paragraph=1, starts=None, box=None, sup=None):
    tokens = [Token(f'{ident}-{i}', word) for i, word in enumerate(text.split())]
    if sup:
        tokens[sup[0]].sup = [list(sup[1:])]
    return TextLine(ident, tokens, kind=kind, paragraph=paragraph, starts=starts, box=box)


def foot(ident, text, paragraph=9, **more):
    return line(ident, text, 'footnote', paragraph, **more)


def written(tmp_path, preset, *pages):
    """The paragraphs of the text with [n] at each note's place, and the paragraphs of every note."""
    store = Store.create(tmp_path / preset, 'ספר בדיקה')
    store.change_book(pages=[f'p{i}' for i in range(1, len(pages) + 1)])
    for number, lines in enumerate(pages, 1):
        store.save_page(Page(f'p{number}', state='done'))
        store.save_text(PageText(f'p{number}', lines))
    target = tmp_path / f'{preset}.docx'
    export_docx(store, target, preset=preset)
    with ZipFile(target) as archive:
        body, notes = (ET.fromstring(archive.read(f'word/{part}.xml')) for part in ('document', 'footnotes'))

    def words(paragraph):
        out = ''
        for node in paragraph.iter():
            if node.tag == W + 't':
                out += node.text or ''
            elif node.tag == W + 'footnoteReference':
                out += f'[{node.get(W + "id")}]'
            elif node.tag in (W + 'br', W + 'tab') and W + 'pos' not in node.attrib:
                out += ' '
        return ' '.join(out.replace('\u200b', '').split())

    return ([words(p) for p in body.iter(W + 'p')],
            {note.get(W + 'id'): [words(p) for p in note.iter(W + 'p')] for note in notes.iter(W + 'footnote') if note.get(W + 'type') is None})


def ending(notes, number='1'):
    return ' '.join(notes[number]).lstrip('¹²³⁴()[]^:0123456789 ')


@pytest.mark.parametrize('preset', PRESETS)
def test_a_note_that_goes_on_overleaf_is_one_note_and_the_sentence_over_it_stays_whole(tmp_path, preset):
    body, notes = written(tmp_path, preset, [
        line('a', 'הסירה¹ יצאה אל לב הים ולא'), foot('n1', '¹ ראו במפה הישנה של'),
    ], [
        line('b', 'חזרה² עוד .', starts=False), foot('n2', 'הנמל הצפוני .', 8), foot('n3', '² שם .', 9),
    ])
    assert len(notes) == 2 and len(notes['1']) == 1
    assert ending(notes).replace(' .', '.') == 'ראו במפה הישנה של הנמל הצפוני.'
    assert not any('הנמל הצפוני' in paragraph for paragraph in body)
    if preset != 'proofreading-ready':  # that one does not join paragraphs over a page
        assert sum('לב הים ולא חזרה' in paragraph for paragraph in body) == 1


@pytest.mark.parametrize(('first', 'second', 'joined'), [
    ('¹ ראו במפה הישנה .', '² שם .', False),  # the note has ended
    ('¹ ראו במפה הישנה', '³ שם .', False),  # note 2 is missing: the rows may be its
    ('¹ ראו במפה הישנה', '¹ שם .', True),  # every page counts from 1
])
def test_rows_without_a_mark_are_the_note_before_only_when_nothing_else_fits(tmp_path, first, second, joined):
    mark = second[0]
    body, notes = written(tmp_path, 'ben-yehuda', [line('a', 'הסירה¹ יצאה .'), foot('n1', first)],
                          [line('b', f'חזרה{mark} עוד .'), foot('n2', 'של הנמל .', 8), foot('n3', second, 9)])
    assert ('הנמל' in ' '.join(notes['1'])) == joined
    assert any('של הנמל' in paragraph for paragraph in body) != joined


@pytest.mark.parametrize('preset', PRESETS)
def test_a_note_of_several_paragraphs_keeps_them(tmp_path, preset):
    body, notes = written(tmp_path, preset, [
        line('a', 'הסירה¹ יצאה² .'), foot('n1', '¹ מכתב הקברניט .', 7), foot('q', 'שאלה: מתי ?', 8), foot('r', 'תשובה: מחר .', 9), foot('n2', '² שם .', 10),
    ])
    assert [len(notes[key]) for key in '12'] == [3, 1]
    assert notes['1'][1].startswith('שאלה') and notes['1'][2].startswith('תשובה')
    assert len(body) == 1


def test_a_paragraph_is_not_given_to_a_note_while_a_mark_in_the_text_has_none(tmp_path):
    body, notes = written(tmp_path, 'ben-yehuda', [
        line('a', 'הסירה¹ יצאה² .'), foot('n1', '¹ מכתב .', 7), foot('q', 'שם בעמוד הבא .', 8),
    ])
    assert notes['1'] == ['מכתב.'] and body[-1] == 'שם בעמוד הבא.'


def test_a_mark_that_was_not_read_is_known_from_its_neighbours(tmp_path):
    _, notes = written(tmp_path, 'ben-yehuda', [
        line('a', 'הסירה⁴ יצאה⁵ וחזרה⁶ .'), foot('n4', '⁴ ארבע .', 7), foot('n5', 'חמש .', 8), foot('n6', '⁶ שש .', 9),
    ])
    assert notes == {'1': ['ארבע.'], '2': ['חמש.'], '3': ['שש.']}


@pytest.mark.parametrize('preset', PRESETS)
@pytest.mark.parametrize(('word', 'sup', 'note', 'note_sup'), [
    ('הסירה4', (0, 5, 6), '4 ראו שם .', None),
    ('הסירה(4)', (0, 6, 7), '(4) ראו שם .', None),
    ('הסירה4', (0, 5, 6), '4ראו שם .', (0, 0, 1)),
    ('הסירה[^4]', None, '4) ראו שם .', None),  # the person typed the mark that was not read
    ('הסירה⁴', None, '[^4]: ראו שם .', None),
])
def test_a_raised_digit_or_a_typed_mark_leads_to_the_note(tmp_path, preset, word, sup, note, note_sup):
    body, notes = written(tmp_path, preset, [line('a', f'{word} יצאה .', sup=sup), foot('n', note, sup=note_sup)])
    assert ending(notes).replace(' .', '.') == 'ראו שם.' and '[1]' in body[0] and len(body) == 1
    if preset == 'ben-yehuda':
        assert body == ['הסירה[1] יצאה.'] and notes['1'] == ['ראו שם.']


@pytest.mark.parametrize('preset', PRESETS)
def test_a_typed_note_keeps_all_its_rows(tmp_path, preset):
    body, notes = written(tmp_path, preset, [
        line('a', 'הסירה[^1] יצאה[^2] .'), foot('n1', '[^1]: ראו במפה', 7), foot('m', 'הישנה .', 7), foot('n2', '[^2]: שם .', 7),
    ])
    assert ending(notes).replace(' .', '.') == 'ראו במפה הישנה.' and ending(notes, '2').replace(' .', '.') == 'שם.'
    assert len(body) == 1 and '^' not in ''.join(body)


def test_two_notes_with_one_number_are_not_linked_by_guess(tmp_path):
    body, notes = written(tmp_path, 'ben-yehuda', [
        line('a', 'הסירה[^1] יצאה .'), foot('n1', '[^1]: אחת .', 7), foot('n2', '[^1]: שתיים .', 8),
    ])
    assert not notes and any('אחת' in paragraph for paragraph in body) and any('שתיים' in paragraph for paragraph in body)


@pytest.mark.parametrize(('text', 'out'), [
    ('הסירה¹) יצאה .', 'הסירה[1] יצאה.'),
    ('הסירה (¹) יצאה .', 'הסירה [1] יצאה.'),
    ('יצאה (ראו שם¹) וחזרה .', 'יצאה (ראו שם[1]) וחזרה.'),
])
def test_the_bracket_of_a_mark_goes_with_it_and_one_of_the_text_stays(tmp_path, text, out):
    assert written(tmp_path, 'ben-yehuda', [line('a', text), foot('n', '¹) שם .')])[0] == [out]


@pytest.mark.parametrize('end', ['', '.', ',', ':', ';'])
@pytest.mark.parametrize(('mark', 'note'), [('א)', 'א)'), ('(א)', 'א)'), ('1)', '1)'), ('*', '*')])
def test_a_mark_that_stands_before_the_end_of_the_sentence_leads_to_its_note(tmp_path, mark, note, end):
    body, notes = written(tmp_path, 'ben-yehuda', [
        line('a', f'הסירה עגנה שם עשרה ימים {mark}{end} אחר כך חזרה'), foot('n', f'{note} לפי יומן המסע'),
    ])
    assert body == [f'הסירה עגנה שם עשרה ימים [1]{end} אחר כך חזרה']
    assert ending(notes).endswith('לפי יומן המסע')


def test_a_letter_before_a_full_stop_without_a_note_stays_in_the_text(tmp_path):
    body, notes = written(tmp_path, 'ben-yehuda', [
        line('a', 'ראו בסעיף קטן (ב). אחר כך חזרה'), foot('n', 'א) לפי יומן המסע'),
    ])
    assert 'ראו בסעיף קטן (ב). אחר כך חזרה' in body and not notes


def test_letters_that_the_person_raised_are_raised_in_every_word_file(tmp_path):
    for preset in PRESETS:
        written(tmp_path, preset, [line('a', 'מטר2 רבוע', sup=(0, 3, 4))])
        with ZipFile(tmp_path / f'{preset}.docx') as archive:
            runs = ET.fromstring(archive.read('word/document.xml')).iter(W + 'r')
        assert [run.findtext(W + 't') for run in runs if run.find(f'{W}rPr/{W}vertAlign') is not None] == ['2']


def test_a_note_without_a_place_does_not_enter_the_sentence_that_goes_on_overleaf(tmp_path):
    body, _ = written(tmp_path, 'ben-yehuda', [line('a', 'הסירה יצאה אל'), foot('n', '⁵ ראו שם .')], [line('b', 'לב הים .')])
    assert body == ['הסירה יצאה אל לב הים.', '⁵ ראו שם.']


def test_the_text_file_has_the_paragraphs_of_a_note(tmp_path):
    written(tmp_path, 'ben-yehuda', [line('a', 'הסירה¹ יצאה .'), foot('n1', '¹ מכתב .', 7), foot('q', 'שאלה .', 8)])
    export_text(Store(tmp_path / 'ben-yehuda' / next(p.name for p in (tmp_path / 'ben-yehuda').iterdir())), tmp_path / 'b.txt', preset='ben-yehuda')
    assert (tmp_path / 'b.txt').read_text(encoding='utf-8') == 'הסירה[1] יצאה.\n\n[1] מכתב.\nשאלה.\n'


# -- lists and summaries -----------------------------------------------------------------------------------------------------

LONG = 'הסירה יצאה מן הנמל בבוקר והרוח נשבה בין המפרשים'


def rows(*texts, top=.1, paragraph=1, kind='text', left=.1, right=.9):
    return [line(f'{kind}{paragraph}-{top}-{i}', text, kind, paragraph, box=(left, top + .03 * i, right, top + .03 * i + .02))
            for i, text in enumerate(texts)]


def opens(lines):
    return [bool(line.starts) for line in lines]


def test_items_that_follow_one_another_are_paragraphs():
    page = rows(LONG, f'א. {LONG}', LONG, f'ב. {LONG}', f'ג. {LONG}')
    assert opens(structured([page])[0]) == [False, True, False, True, True]
    assert opens(structured([rows(LONG, f'א. {LONG}', LONG, LONG)])[0]) == [False] * 4  # one letter is no list
    assert opens(structured([rows(LONG, f'ב. {LONG}', LONG, f'א. {LONG}')])[0]) == [False] * 4
    said = [replace(row, starts=False) if i == 3 else row for i, row in enumerate(page)]
    assert opens(structured([said])[0]) == [False, True, False, False, True]  # what the person said stays


def test_a_list_goes_on_over_the_page():
    first, second = structured([rows(LONG, LONG, LONG, f'(1) {LONG}'), rows(LONG, f'(2) {LONG}', LONG)])
    assert opens(first) == [False, False, False, True] and opens(second) == [False, True, False]


@pytest.mark.parametrize('preset', PRESETS)
def test_the_items_of_a_list_are_apart_in_the_word_file(tmp_path, preset):
    body, _ = written(tmp_path, preset, rows(f'ג) {LONG}', f'ד) {LONG}', LONG))
    assert [paragraph[:2] for paragraph in body] == ['ג)', 'ד)']


def summary(*edges, gap=.05):
    title = rows('פרק ראשון', top=.1, kind='heading', left=.4, right=.6)
    middle = [line(f's{i}', LONG, paragraph=i + 2, box=(left, .15 + .03 * i, right, .17 + .03 * i)) for i, (left, right) in enumerate(edges)]
    return [*title, *middle, *rows(LONG, LONG, LONG, LONG, top=.15 + .03 * len(edges) - .01 + gap, paragraph=9)]


@pytest.mark.parametrize(('page', 'whole'), [
    (summary((.2, .8), (.2, .8), (.4, .6)), True),
    (summary((.2, .8), (.2, .8), (.4, .6), gap=.012), False),  # no white under it
    (summary((.2, .8), (.3, .7), (.2, .8)), False),  # rows of a title page
    (summary((.2, .8)), False),
])
def test_the_summary_of_a_chapter_is_one_paragraph(page, whole):
    own = {line.paragraph for line in structured([page])[0] if line.id.startswith('s')}
    assert (len(own) == 1) == (whole or sum(line.id.startswith('s') for line in page) == 1)


# -- the halves of a poem ----------------------------------------------------------------------------------------------------

def poem(count, wide, exact=True):
    """Rows of six words whose boxes touch; the two words at the middle share ``wide`` more white."""
    out = []
    for i in range(count):
        tokens, x = [], .85
        for j, word in enumerate(('הנמל', 'סירה', 'גלים', 'ערבה', 'מפרש', 'כוכב')):
            width = .09 + (wide / 2 if j in (2, 3) else 0)
            tokens.append(Token(f'{i}-{j}', word, box=(x - width, .1 + .03 * i, x, .12 + .03 * i), exact=exact))
            x -= width
        out.append(TextLine(f'v{i}', tokens, kind='verse', box=(x, .1 + .03 * i, .85, .12 + .03 * i)))
    return out


def test_the_rows_of_a_poem_tell_together_where_its_halves_part():
    assert printed_rows(poem(4, .08))[1] == {f'v{i}': 3 for i in range(4)}
    assert not printed_rows(poem(4, 0))[1]
    assert not printed_rows(poem(2, .08))[1]  # two rows can be chance
    assert not printed_rows(poem(4, .08, exact=False))[1]  # places that nobody measured


def test_a_narrow_white_that_is_as_wide_in_every_row_parts_the_halves():
    """The left half begins where the right one ends, so the white stands elsewhere in every row."""
    def rows(whites, counts=(2, 4, 3, 2, 4)):
        out = []
        for i, (white, count) in enumerate(zip(whites, counts)):
            tokens, x = [], .85
            for j in range(6):
                x -= white if j == count else .008
                tokens.append(Token(f'{i}-{j}', 'הנמל', box=(x - .07, .1 + .03 * i, x, .12 + .03 * i), exact=True))
                x -= .07
            out.append(TextLine(f'v{i}', tokens, kind='verse', box=(x, .1 + .03 * i, .85, .12 + .03 * i)))
        return out

    assert printed_rows(rows([.04] * 5))[1] == {'v0': 2, 'v1': 4, 'v2': 3, 'v3': 2, 'v4': 4}
    assert not printed_rows(rows([.014, .04, .014, .03, .02]))[1]  # not as wide in each
    assert not printed_rows(rows([.04] * 3))[1]
