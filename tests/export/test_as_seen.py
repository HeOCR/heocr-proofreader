"""What the page shows is what the files say: bold, raised letters, stars, stanzas and captions. Invented text only."""

from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from heocr_proofreader.export import export_docx, export_text
from heocr_proofreader.model import Page, PageText, TextLine, Token
from heocr_proofreader.store import Store

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
READY, LAYOUT, BEN_YEHUDA = PRESETS = ('proofreading-ready', 'layout', 'ben-yehuda')


def line(ident, text, kind='text', paragraph=1, sup=None):
    """``sup``: (the word's number, from, to), letters that the proofreader raised."""
    tokens = [Token(f'{ident}-{i}', word) for i, word in enumerate(text.split())]
    if sup:
        tokens[sup[0]].sup = [list(sup[1:])]
    return TextLine(ident, tokens, kind=kind, paragraph=paragraph)


def book(tmp_path, *lines):
    store = Store.create(tmp_path, 'ספר בדיקה')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    store.save_text(PageText('p1', list(lines)))
    return store


def word(tmp_path, preset, *lines):
    """The Word file's paragraphs (text, bold letters, raised letters; no spaces in the last two), and the paragraphs themselves."""
    target = tmp_path / 'out.docx'
    export_docx(book(tmp_path / 'book', *lines), target, preset=preset)
    with ZipFile(target) as archive:
        body = ET.fromstring(archive.read('word/document.xml'))
    out, nodes = [], []
    for p in body.iter(W + 'p'):
        whole = bold = high = ''
        for r in p.iter(W + 'r'):
            text = ''.join(t.text or '' for t in r.iter(W + 't')).replace('\u200b', '')
            whole += text
            bold += text.replace(' ', '') if r.find(f'{W}rPr/{W}b') is not None else ''
            align = r.find(f'{W}rPr/{W}vertAlign')
            high += text if align is not None and align.get(W + 'val') == 'superscript' else ''
        if whole.strip():
            out.append((' '.join(whole.split()), bold, high))
            nodes.append(p)
    return out, nodes


def text(tmp_path, preset, *lines, **more):
    target = tmp_path / 'out.txt'
    export_text(book(tmp_path / 'book', *lines), target, preset=preset, **more)
    return target.read_text(encoding='utf-8')


@pytest.mark.parametrize('typed, whole, bold', [
    ('לפני **מ ו ד ג ש** אחרי', 'לפני מודגש אחרי', 'מודגש'),
    ('לפני **שלום מ ו ד ג ש כאן** אחרי', 'לפני שלום מודגש כאן אחרי', 'שלוםמודגשכאן')])
def test_a_letter_spaced_word_inside_typed_bold_is_bold_without_stars(tmp_path, typed, whole, bold):
    assert word(tmp_path / 'w', READY, line('a', typed))[0] == [(whole, bold, '')]
    assert text(tmp_path / 't', READY, line('a', typed)).count('**') == 2


def test_a_star_of_the_page_brings_no_stars_to_a_letter_spaced_word(tmp_path):
    found = word(tmp_path, READY, line('a', 'הערה ** כאן'), line('b', 'לפני מ ו ד ג ש אחרי', paragraph=2))[0]
    assert ' '.join(whole for whole, _, _ in found).count('**') == 1


@pytest.mark.parametrize('preset', PRESETS)
def test_the_stars_of_printed_notes_are_not_bold(tmp_path, preset):
    found = word(tmp_path / 'w', preset, line('a', 'הסירה** יצאה** לדרך'))[0]
    assert found == [('הסירה** יצאה** לדרך', '', '')]
    assert text(tmp_path / 't', preset, line('a', 'הסירה** יצאה** לדרך'), keep_marks=False) == 'הסירה** יצאה** לדרך\n'


@pytest.mark.parametrize('preset', PRESETS)
def test_a_raised_letter_is_raised_in_the_text_file_too(tmp_path, preset):
    row = line('a', 'שטח של מטר2 רבוע', sup=(2, 3, 4))
    assert text(tmp_path / 'kept', preset, row) == 'שטח של מטר^{2} רבוע\n'
    assert text(tmp_path / 'plain', preset, row, keep_marks=False) == 'שטח של מטר2 רבוע\n'


@pytest.mark.parametrize('preset', PRESETS)
@pytest.mark.parametrize('typed, sup, whole, bold, high', [
    ('דוד: שטח מטר2 גדול', (2, 3, 4), 'דוד: שטח מטר2 גדול', '', '2'),
    ('שטח **מטר2** גדול', (1, 5, 6), 'שטח מטר2 גדול', 'מטר2', '2'),
    ('**שטח מטר2 גדול** כאן', (1, 3, 4), 'שטח מטר2 גדול כאן', 'שטחמטר2גדול', '2'),
    ('מילה בְּרֵאשִׁיתָהּ כאן', (1, 0, 14), 'מילה בְּרֵאשִׁיתָהּ כאן', '', 'בְּרֵאשִׁיתָהּ')],
    ids=['speaker', 'bold word', 'in bold words', 'long'])
def test_raised_letters_stay_raised_in_word(tmp_path, preset, typed, sup, whole, bold, high):
    assert word(tmp_path, preset, line('a', typed, sup=sup))[0] == [(whole, bold, high)]


@pytest.mark.parametrize('preset', PRESETS)
def test_a_text_without_marks_keeps_what_was_never_a_mark(tmp_path, preset):
    assert text(tmp_path, preset, line('a', 'הערה ** כאן ועוד [^9] סימן'), keep_marks=False) == 'הערה ** כאן ועוד [^9] סימן\n'


@pytest.mark.parametrize('preset', PRESETS)
def test_bold_goes_on_in_the_next_paragraph(tmp_path, preset):
    found = word(tmp_path, preset, line('a', 'לפני **שורה ראשונה'), line('b', 'שורה שנייה** כאן', paragraph=2))[0]
    assert found == [('לפני שורה ראשונה', 'שורהראשונה', ''), ('שורה שנייה כאן', 'שורהשנייה', '')]


def test_bold_goes_on_in_a_numbered_line_of_verse(tmp_path):
    found = word(tmp_path, BEN_YEHUDA, line('a', '**שורה ראשונה', 'verse'), line('b', '{5} שורה שנייה** כאן', 'verse'))[0]
    assert '**' not in ''.join(whole for whole, _, _ in found)
    assert ''.join(bold for _, bold, _ in found) == 'שורהראשונהשורהשנייה'


def test_stanzas_are_set_apart_in_the_ready_files(tmp_path):
    rows = [line('a', 'שורה ראשונה', 'verse'), line('b', 'שורה שנייה', 'verse'),
            line('c', 'שורה שלישית', 'verse', 2), line('d', 'שורה רביעית', 'verse', 2)]
    nodes = word(tmp_path / 'w', READY, *rows)[1]
    assert [p.find(f'{W}pPr/{W}spacing') is not None for p in nodes] == [False, True, False, False]
    assert text(tmp_path / 't', READY, *rows) == 'שורה ראשונה\n\nשורה שנייה\n\n\nשורה שלישית\n\nשורה רביעית\n'


def test_a_caption_of_two_rows_is_one_paragraph_in_the_ready_files(tmp_path):
    rows = [line('a', 'איור של סירה', 'caption'), line('b', 'בים הגדול', 'caption')]
    assert text(tmp_path, READY, *rows) == 'איור של סירה בים הגדול\n'


@pytest.mark.parametrize('preset', PRESETS)
def test_the_stars_of_notes_leave_the_bold_of_the_page_bold(tmp_path, preset):
    rows = [line('a', 'הסירה** יצאה מן **הנמל הגדול** לדרך'), line('b', 'היא **שבה** בערב', paragraph=2), line('c', '** ראו שם.', paragraph=3)]
    found = word(tmp_path / 'w', preset, *rows)[0]
    assert found == [('הסירה** יצאה מן הנמל הגדול לדרך', 'הנמלהגדול', ''), ('היא שבה בערב', 'שבה', ''), ('** ראו שם.', '', '')]
    assert ' '.join(text(tmp_path / 't', preset, *rows, keep_marks=False).split()) == (
        'הסירה** יצאה מן הנמל הגדול לדרך היא שבה בערב ** ראו שם.')
