"""The Ben-Yehuda Word export, on invented pages only."""

from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from heocr_proofreader.export import _benyehuda, export_docx, export_text
from heocr_proofreader.model import Page, PageText, TextLine, Token
from heocr_proofreader.store import Store

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def line(ident, text, kind='text', paragraph=1, starts=None):
    return TextLine(ident, [Token(f'{ident}-{i}', word) for i, word in enumerate(text.split())], kind=kind, paragraph=paragraph, starts=starts)


def book(tmp_path, *pages):
    store = Store.create(tmp_path, 'ספר בדיקה')
    store.change_book(pages=[f'p{i}' for i in range(1, len(pages) + 1)])
    for number, lines in enumerate(pages, 1):
        store.save_page(Page(f'p{number}', state='done'))
        store.save_text(PageText(f'p{number}', lines))
    return store


def read(target, part='word/document.xml'):
    with ZipFile(target) as archive:
        return ET.fromstring(archive.read(part))


def texts(root, tag='p'):
    return [''.join(t.text or '' for t in p.iter(W + 't')) for p in root.iter(W + tag)]


def test_tidy_rules():
    assert _benyehuda.tidy('אמר: “שלום”, ‘כן’ ...') == 'אמר: "שלום", \'כן\'...'
    assert _benyehuda.tidy('בית-ספר ועל-ידי') == 'בית־ספר ועל־ידי'
    assert _benyehuda.tidy('בשנים 1948-1967 - הן') == 'בשנים 1948–1967 – הן'
    assert _benyehuda.tidy('מה ? טוב , כן') == 'מה? טוב, כן'
    assert _benyehuda.tidy('ה״ם') == 'ה"ם'


def test_letter_spaced_emphasis_is_one_bold_word():
    # The Ben-Yehuda rule: printed letter-spacing becomes bold.
    assert _benyehuda.tidy('הוא אמר: ש ל ו ם לכולם, ו ה ו ל ך.') == 'הוא אמר: **שלום** לכולם, **והולך**.'
    assert _benyehuda.tidy('שָׁ ל וֹ ם רב') == '**שָׁלוֹם** רב'
    assert _benyehuda.tidy('**ש ל ו ם** כאן') == '**שלום** כאן'  # bold already: collapsed, not bolded twice
    assert _benyehuda.tidy('זה ה ב ית') == 'זה ה ב ית'  # three letters or fewer stay
    once = _benyehuda.tidy('ש ל ו ם')
    assert _benyehuda.tidy(once) == once == '**שלום**'


def test_letter_spaced_word_is_bold_in_the_word_file(tmp_path):
    store = book(tmp_path, [line('a', 'הוא קרא ש ל ו ם בקול .')])
    target = tmp_path / 'out.docx'
    export_docx(store, target, preset='ben-yehuda')
    document = read(target)
    assert texts(document) == ['הוא קרא שלום בקול.']
    bold = [''.join(t.text or '' for t in r.iter(W + 't')) for r in document.iter(W + 'r') if r.find(f'{W}rPr/{W}b') is not None]
    assert bold == ['שלום']


def test_paragraphs_join_over_pages_and_drop_heads_and_numbers(tmp_path):
    store = book(tmp_path, [
        line('r', 'כותרת רצה', 'running_head'),
        line('a', 'פסקה ראשונה שלמה .', paragraph=1),
        line('b', 'פסקה שנייה שלא נגמרת', paragraph=2, starts=True),
        line('n', '17', 'page_number'),
    ], [
        line('c', 'וממשיכה בעמוד הבא .', paragraph=1),
        line('d', 'פסקה שלישית', paragraph=2, starts=True),
    ])
    target = tmp_path / 'out.docx'
    assert export_docx(store, target, preset='ben-yehuda')['pages'] == 2
    out = texts(read(target))
    assert out == ['פסקה ראשונה שלמה.', 'פסקה שנייה שלא נגמרת וממשיכה בעמוד הבא.', 'פסקה שלישית']
    assert not any('כותרת' in t or '17' in t for t in out)


def test_footnotes_are_real_and_anchored(tmp_path):
    store = book(tmp_path, [
        line('a', 'המילה¹ היא כאן .'),
        line('f', '¹ זו ההערה על המילה .', 'footnote', paragraph=9),
    ])
    target = tmp_path / 'out.docx'
    export_docx(store, target, preset='ben-yehuda')
    document = read(target)
    refs = list(document.iter(W + 'footnoteReference'))
    assert len(refs) == 1
    notes = read(target, 'word/footnotes.xml')
    real = [n for n in notes.iter(W + 'footnote') if n.get(W + 'type') is None]
    assert len(real) == 1 and real[0].get(W + 'id') == refs[0].get(W + 'id')
    assert 'זו ההערה על המילה.' in ''.join(t.text or '' for t in real[0].iter(W + 't'))
    assert 'ההערה' not in ''.join(texts(document))  # the note is not left in the body


def test_poem_stanzas_numbers_and_bold(tmp_path):
    store = book(tmp_path, [
        line('v1', 'שורה ראשונה', 'verse', 1),
        line('v2', 'שורה **שנייה** באה', 'verse', 1),
        line('v3', '{5} שורה שלישית', 'verse', 2),
    ])
    target = tmp_path / 'out.docx'
    export_docx(store, target, preset='ben-yehuda')
    document = read(target)
    assert texts(document) == ['שורה ראשונה', 'שורה שנייה באה', '5שורה שלישית']
    assert len(list(document.iter(W + 'b'))) == 1
    spacing = [p.find(f'{W}pPr/{W}spacing').get(W + 'after') for p in document.iter(W + 'p')]
    assert spacing == ['0', '240', '240']


def test_latin_text_is_its_own_ltr_run_and_the_document_is_rtl(tmp_path):
    store = book(tmp_path, [line('a', 'קראתי את Python היום .')])
    target = tmp_path / 'out.docx'
    export_docx(store, target, preset='ben-yehuda')
    document = read(target)
    assert document.find(f'.//{W}sectPr/{W}bidi') is not None
    assert all(p.find(f'{W}pPr/{W}bidi') is not None for p in document.iter(W + 'p'))
    latin = [r for r in document.iter(W + 'r') if r.find(f'{W}rPr/{W}lang') is not None]
    assert [''.join(t.text for t in r.iter(W + 't')) for r in latin] == ['Python']


def test_caption_is_green_and_headings_use_the_heading_style(tmp_path):
    store = book(tmp_path, [line('h', 'כותרת', 'heading'), line('c', 'איור 1 כיתוב', 'caption', 2)])
    target = tmp_path / 'out.docx'
    export_docx(store, target, preset='ben-yehuda')
    document = read(target)
    paragraphs = list(document.iter(W + 'p'))
    assert paragraphs[0].find(f'{W}pPr/{W}pStyle').get(W + 'val') == 'Heading1'
    assert paragraphs[1].find(f'{W}pPr/{W}shd').get(W + 'fill') == 'E2F0D9'


def test_lookalike_letters_are_fixed_and_stray_foreign_letters_highlighted(tmp_path):
    assert _benyehuda.tidy('שלوם עולם') == 'שלום עולם'  # an Arabic waw inside a Hebrew word
    assert _benyehuda.tidy('hello world') == 'hello world'
    store = book(tmp_path, [line('l1', 'מילה עם ა תקועה בתוך שלושა')])
    target = tmp_path / 'out.docx'
    result = _benyehuda.export(store, target)
    assert result['odd'] > 0
    assert list(read(target).iter(W + 'highlight'))
    clean = book(tmp_path / 'c', [line('l1', 'שלום עולם')])
    assert _benyehuda.export(clean, tmp_path / 'c.docx')['odd'] == 0


def boxed(ident, text, box, kind='text', paragraph=1):
    made = line(ident, text, kind, paragraph)
    made.box = box
    return made


def test_pictures_are_cut_from_the_scan_and_placed_with_their_caption(tmp_path):
    import io
    import random

    from PIL import Image

    store = book(tmp_path, [
        boxed('a', 'פסקה לפני התמונה .', (.1, .05, .9, .09)),
        boxed('c', 'איור 1: כיתוב לתמונה', (.3, .62, .7, .66), 'caption', 2),
        boxed('b', 'פסקה אחרי התמונה .', (.1, .75, .9, .79), paragraph=3),
    ])
    random.seed(1)
    scan = Image.new('RGB', (800, 1000), 'white')
    scan.paste(Image.effect_noise((400, 300), 90).convert('RGB'), (200, 300))
    scan.save(store.scan('p1'))
    target = tmp_path / 'out.docx'
    export_docx(store, target, preset='ben-yehuda', pictures='picture')
    with ZipFile(target) as archive:
        names = archive.namelist()
        picture = Image.open(io.BytesIO(archive.read('word/media/image1.jpg')))
        rels = archive.read('word/_rels/document.xml.rels').decode()
    assert 'word/media/image1.jpg' in names and 'media/image1.jpg' in rels
    assert 380 <= picture.width <= 440 and 280 <= picture.height <= 340
    document = read(target)
    order = [('drawing' if p.find(f'.//{W}drawing') is not None else ''.join(t.text or '' for t in p.iter(W + 't'))) for p in document.iter(W + 'p')]
    assert order == ['פסקה לפני התמונה.', '', '', 'drawing', 'איור 1: כיתוב לתמונה', '', '', 'פסקה אחרי התמונה.']


def picture_page(store, page):
    import random

    from PIL import Image

    random.seed(1)
    scan = Image.new('RGB', (800, 1000), 'white')
    scan.paste(Image.effect_noise((400, 300), 90).convert('RGB'), (200, 300))
    scan.save(store.scan(page))


def with_a_picture():
    return [boxed('a', 'פסקה לפני התמונה .', (.1, .05, .9, .09)),
            boxed('c', 'איור 1: כיתוב לתמונה', (.3, .62, .7, .66), 'caption', 2),
            boxed('b', 'פסקה אחרי התמונה .', (.1, .75, .9, .79), paragraph=3)]


def test_a_red_mark_stands_at_the_place_of_a_picture_unless_something_else_is_asked_for(tmp_path):
    store = book(tmp_path, with_a_picture())
    picture_page(store, 'p1')
    target, plain = tmp_path / 'out.docx', tmp_path / 'out.txt'
    marked = ['פסקה לפני התמונה.', 'תמונה ? קובץ 1', 'איור 1: כיתוב לתמונה', 'פסקה אחרי התמונה.']
    export_docx(store, target, preset='ben-yehuda')
    with ZipFile(target) as archive:
        assert not [n for n in archive.namelist() if n.startswith('word/media')]
    assert texts(read(target)) == [marked[0], '', '', *marked[1:3], '', '', marked[3]]
    red = [''.join(t.text or '' for t in r.iter(W + 't')) for r in read(target).iter(W + 'r') if r.find(f'{W}rPr/{W}color') is not None]
    assert red == ['תמונה ? קובץ 1']
    export_text(store, plain, preset='ben-yehuda')
    assert plain.read_text('utf-8') == '\n\n\n'.join([marked[0], '\n'.join(marked[1:3]), marked[3]]) + '\n'
    # Pictures that may not be published are not marked. Their captions are text and stay.
    export_docx(store, target, preset='ben-yehuda', pictures='none')
    export_text(store, plain, preset='ben-yehuda', pictures='none')
    assert texts(read(target)) == [marked[0], *marked[2:]] and plain.read_text('utf-8') == '\n\n'.join([marked[0], *marked[2:]]) + '\n'


@pytest.mark.parametrize('numbers, state, page', [
    (['11', '12', '13'], 'ready', '12'),
    (['- 11 -', None, '13'], 'ready', '12'),  # the page with the picture has no number
    (['11', None, '12'], 'ready', '?'),  # a plate, not counted in the book
    ([None, None, '13'], 'ready', '?'),  # one number says too little
    ([None, '0', '13'], 'ready', '?'),  # no page has the number 0
    (['11', '72', '13'], 'ready', '12'),  # misread
    (['11', '72', '13'], 'done', '72'),  # the person has seen it
    (['11', '12', '31'], 'ready', '12'),
    (['10', None, '14'], 'ready', '12'),  # every second page has a number
    (['9', 'י״ב', '3'], 'ready', 'י״ב'),
])
def test_the_mark_has_the_page_of_the_book_and_the_number_of_the_scan(tmp_path, numbers, state, page):
    def numbered(number):
        return [*with_a_picture(), *([boxed('n', number, (.45, .95, .55, .97), 'page_number', 9)] if number else [])]

    store = book(tmp_path, *map(numbered, numbers))
    picture_page(store, 'p2')
    store.save_page(Page('p2', 3, state=state))
    export_docx(store, tmp_path / 'out.docx', preset='ben-yehuda')
    assert [text for text in texts(read(tmp_path / 'out.docx')) if 'קובץ' in text] == [f'תמונה {page} קובץ 4']


def test_on_an_uncut_spread_the_mark_has_the_number_on_the_side_of_the_picture(tmp_path):
    store = book(tmp_path, [*with_a_picture(), boxed('r', '12', (.9, .95, .94, .97), 'page_number', 9),
                            boxed('l', '13', (.2, .95, .24, .97), 'page_number', 9)])
    picture_page(store, 'p1')
    export_docx(store, tmp_path / 'out.docx', preset='ben-yehuda')
    assert 'תמונה 13 קובץ 1' in texts(read(tmp_path / 'out.docx'))


@pytest.mark.parametrize('lean', [0, 1])
@pytest.mark.parametrize('rows, cols, words', [(4, 3, 1), (8, 4, 2), (10, 5, 1), (12, 2, 2)])
def test_a_ruled_table_is_no_picture_and_keeps_its_words(tmp_path, rows, cols, words, lean):
    from PIL import Image, ImageDraw

    scan = Image.new('L', (1000, 1400), 248)
    draw = ImageDraw.Draw(scan)
    wide, high, lines = 760 / cols, 50, []
    for row in range(rows + 1):
        draw.line((120, 300 + row * high, 880, 300 + row * high), fill=20, width=4)
    for col in range(cols + 1):
        draw.line((120 + col * wide, 300, 120 + col * wide, 300 + rows * high), fill=20, width=4)
    for row in range(rows):
        for col in range(cols):
            x, y = 120 + (col + .2) * wide, 315 + row * high
            for at in range(int(x), int(x + .6 * wide), 12):
                draw.rectangle((at, y, at + 8, y + 18), fill=20)
            lines.append(boxed(f't{row}-{col}', ' '.join([f'תא{row}', f'טור{col}'][:words]),
                               (x / 1000, y / 1400, (x + .6 * wide) / 1000, (y + 18) / 1400), paragraph=len(lines)))
    store, target = book(tmp_path, lines), tmp_path / 'out.docx'
    scan.rotate(lean, fillcolor=248).save(store.scan('p1'))
    export_docx(store, target, preset='ben-yehuda')
    found = texts(read(target))
    assert not any('קובץ' in text for text in found)
    assert sorted(' '.join(found).split()) == sorted(' '.join(line.text for line in lines).split())
    table, = read(target).iter(W + 'tbl')
    cells = [[''.join(t.text or '' for t in cell.iter(W + 't')) for cell in row.iter(W + 'tc')] for row in table.iter(W + 'tr')]
    assert cells == [[' '.join([f'תא{row}', f'טור{col}'][:words]) for col in reversed(range(cols))] for row in range(rows)]
    assert table.find(f'{W}tblPr/{W}bidiVisual') is not None and len(table.findall(f'{W}tblGrid/{W}gridCol')) == cols
    export_text(store, tmp_path / 'out.txt', preset='ben-yehuda')
    assert (tmp_path / 'out.txt').read_text('utf-8') == '\n'.join(' | '.join(row) for row in cells) + '\n'
    # Nothing was read in it: a mark says that a table is to be typed here, also when pictures are not marked.
    store = book(tmp_path / 'unread', [boxed('a', 'פסקה לפני הטבלה .', (.1, .05, .9, .07))])
    scan.rotate(lean, fillcolor=248).save(store.scan('p1'))
    for pictures in ('mark', 'none'):
        export_docx(store, target, preset='ben-yehuda', pictures=pictures)
        assert texts(read(target)) == ['פסקה לפני הטבלה.', 'טבלה ? קובץ 1']


def test_a_page_with_only_text_has_no_pictures(tmp_path):
    from PIL import Image

    store = book(tmp_path, [boxed('a', 'רק טקסט .', (.1, .05, .9, .09))])
    Image.new('RGB', (800, 1000), 'white').save(store.scan('p1'))
    target = tmp_path / 'out.docx'
    export_docx(store, target, preset='ben-yehuda', pictures='picture')
    with ZipFile(target) as archive:
        assert not [n for n in archive.namelist() if n.startswith('word/media')]


def test_lines_of_text_the_reader_missed_are_not_taken_for_a_picture(tmp_path):
    from PIL import Image, ImageDraw

    store = book(tmp_path, [boxed('a', 'פסקה .', (.1, .05, .9, .09))])
    scan = Image.new('RGB', (800, 1000), 'white')
    draw = ImageDraw.Draw(scan)
    for row in range(10):  # ten rows of "text" with no line for them
        for x in range(120, 700, 14):
            draw.rectangle((x, 300 + row * 30, x + 9, 318 + row * 30), fill='black')
    scan.save(store.scan('p1'))
    target = tmp_path / 'out.docx'
    export_docx(store, target, preset='ben-yehuda', pictures='picture')
    with ZipFile(target) as archive:
        assert not [n for n in archive.namelist() if n.startswith('word/media')]


def test_a_real_scan_with_a_picture_and_a_caption(tmp_path):
    """Page 86 of a Hebrew popular-astronomy book of 1898 (public domain): one engraving of the moon, its caption under it."""
    import json
    import shutil
    from pathlib import Path

    folder = Path(__file__).parent / 'fixtures'
    rows = json.loads((folder / 'palmarion-1898-moon.lines.json').read_text('utf-8'))
    store = book(tmp_path, [boxed(f'l{i}', row[4], tuple(row[:4])) for i, row in enumerate(rows)])
    shutil.copy(folder / 'palmarion-1898-moon.jpg', store.scan('p1'))
    target = tmp_path / 'out.docx'
    export_docx(store, target, preset='ben-yehuda', pictures='picture')
    with ZipFile(target) as archive:
        assert [n for n in archive.namelist() if n.startswith('word/media')] == ['word/media/image1.jpg']
    document = read(target)
    paragraphs = list(document.iter(W + 'p'))
    at = next(i for i, p in enumerate(paragraphs) if p.find(f'.//{W}drawing') is not None)
    caption = paragraphs[at + 1]
    assert caption.find(f'{W}pPr/{W}shd').get(W + 'fill') == 'E2F0D9'
    assert at > 0 and len(paragraphs) > at + 2  # text before the picture and after its caption


def ruled(store, joined=(), below=()):
    from PIL import Image, ImageDraw

    scan = Image.new('L', (1000, 1400), 248)
    draw = ImageDraw.Draw(scan)
    for y in (500, 560, 620, 680):
        for col, (left, right) in enumerate(((100, 300), (300, 600), (600, 900))):
            if ((y - 500) // 60 - 1, col) not in below:
                draw.line((left, y, right, y), fill=20, width=3)
        for col, x in enumerate((100, 300, 600, 900)):
            if y < 680 and ((y - 500) // 60, col - 1) not in joined:
                draw.line((x, y, x, y + 60), fill=20, width=3)
    scan.save(store.scan('p1'))


def table_row(name, texts, y, places=((.65, .85), (.35, .55), (.12, .28)), **more):
    """A row of the table as one line, its words in their cells, from the right."""
    line = boxed(name, ' '.join(texts), (.12, y, .85, y + .015), **more)
    words = iter(line.tokens)
    for text, (left, right) in zip(texts, places):
        for _ in text.split():
            next(words).box = (left, y, right, y + .015)
    return line


def test_a_table_in_a_page_with_a_wide_cell_an_empty_one_and_a_word_the_person_added(tmp_path):
    rows = [table_row('r0', ['שם', 'מחיר והערה'], .373, ((.65, .85), (.2, .5)), paragraph=1),
            table_row('r1', ['לחם', '**12**', 'טרי'], .416, paragraph=2), table_row('r2', ['חלב', '7'], .459, paragraph=3)]
    rows[1].tokens.append(Token('new', 'מאוד', by='user'))  # typed: it has no place of its own
    store = book(tmp_path, [boxed('a', 'משפט שלא נגמר', (.1, .1, .9, .12)), *rows, boxed('b', 'אחרי הטבלה .', (.1, .6, .9, .62), paragraph=4)])
    ruled(store, joined={(0, 0)})
    export_docx(store, tmp_path / 'out.docx', preset='ben-yehuda')
    body = read(tmp_path / 'out.docx').find(W + 'body')
    kinds = [child.tag.removeprefix(W) for child in body]
    assert kinds == ['p', 'tbl', 'p', 'p', 'sectPr']  # an empty paragraph after the table
    table = body.find(W + 'tbl')
    assert [[(''.join(t.text or '' for t in cell.iter(W + 't')), (span := cell.find(f'{W}tcPr/{W}gridSpan')) is not None and span.get(W + 'val'))
             for cell in row.iter(W + 'tc')] for row in table.iter(W + 'tr')] == [
        [('שם', False), ('מחיר והערה', '2')], [('לחם', False), ('12', False), ('טרי מאוד', False)], [('חלב', False), ('7', False), ('', False)]]
    assert [''.join(t.text for t in r.iter(W + 't')) for r in table.iter(W + 'r') if r.find(f'{W}rPr/{W}b') is not None] == ['12']


def test_a_table_with_a_cell_over_three_rows(tmp_path):
    """Its words stand in the middle one of its rows, on a line of their own."""
    rows = [table_row('g', ['הנמל הצפוני'], .416, paragraph=1), table_row('r0', ['ניסן', '12'], .373, ((.35, .55), (.12, .28)), paragraph=2),
            table_row('r1', ['אייר', '18'], .416, ((.35, .55), (.12, .28)), paragraph=3),
            table_row('r2', ['סיוון', '23'], .459, ((.35, .55), (.12, .28)), paragraph=4)]
    rows[0].box = (.65, .416, .85, .431)
    store = book(tmp_path, [boxed('a', 'לפני הטבלה .', (.1, .1, .9, .12)), *rows, boxed('b', 'אחרי הטבלה .', (.1, .6, .9, .62), paragraph=5)])
    ruled(store, below={(0, 2), (1, 2)})
    export_docx(store, tmp_path / 'out.docx', preset='ben-yehuda')
    table = read(tmp_path / 'out.docx').find(W + 'body').find(W + 'tbl')
    assert [[(''.join(t.text or '' for t in cell.iter(W + 't')), (over := cell.find(f'{W}tcPr/{W}vMerge')) is not None and over.get(W + 'val'))
             for cell in row.iter(W + 'tc')] for row in table.iter(W + 'tr')] == [
        [('הנמל הצפוני', 'restart'), ('ניסן', False), ('12', False)], [('', 'continue'), ('אייר', False), ('18', False)],
        [('', 'continue'), ('סיוון', False), ('23', False)]]


def test_rows_whose_words_have_only_guessed_places_stay_text(tmp_path):
    """Drafts of earlier versions: the words are spread over the row, and run over the rules."""
    rows = [boxed(f'r{n}', 'לחםשחורוטרימאוד שנים־עשר טרי', (.12, y, .85, y + .015), paragraph=n) for n, y in enumerate((.373, .416, .459))]
    for line in rows:
        for token, (left, right) in zip(line.tokens, ((.45, .85), (.25, .44), (.12, .24))):
            token.box = left, line.box[1], right, line.box[3]
    store = book(tmp_path, rows)
    ruled(store)
    export_docx(store, tmp_path / 'out.docx', preset='ben-yehuda')
    assert not list(read(tmp_path / 'out.docx').iter(W + 'tbl'))
    assert len(texts(read(tmp_path / 'out.docx'))) == 3


def test_spaced_inside_bold_and_an_unmatched_mark_do_not_flip_following_words(tmp_path):
    store = book(tmp_path, [line('a', 'לפני **עוד ש ל ו ם כאן** אחרי'), line('b', 'סימן **פתוח נשאר', paragraph=2)])
    target = tmp_path / 'out.docx'
    export_docx(store, target, preset='ben-yehuda')
    document = read(target)
    assert texts(document) == ['לפני עוד שלום כאן אחרי', 'סימן **פתוח נשאר']
    assert [''.join(r.itertext()) for r in document.iter(W + 'r') if r.find(f'{W}rPr/{W}b') is not None] == ['עוד שלום כאן']


@pytest.mark.parametrize('preset', ['layout', 'ben-yehuda'])
def test_three_measured_stanzas_and_an_explicit_join(tmp_path, preset):
    rows = []
    for i, y in enumerate((.1, .15, .25, .3, .4, .45)):
        row = line(str(i), 'שורה של שיר', 'verse')
        row.box = (.3, y, .81, y + .03)
        rows.append(row)
    store = book(tmp_path, rows)
    for join in (False, True):
        if join:
            rows[2].starts = False
            store.save_text(PageText('p1', rows))
        target = tmp_path / f'{join}.docx'
        export_docx(store, target, preset=preset)
        doc = read(target)
        if preset == 'layout':
            assert len(texts(doc)) == 3 - join
        else:
            assert [p.find(f'{W}pPr/{W}spacing').get(W + 'after') for p in doc.iter(W + 'p')] == [
                '0', '0' if join else '240', '0', '240', '0', '240']


@pytest.mark.parametrize('preset', ['layout', 'ben-yehuda'])
def test_styles_are_local_to_the_printed_word(tmp_path, preset):
    from PIL import Image, ImageDraw

    image = Image.new('L', (1200, 200), 255)
    draw = ImageDraw.Draw(image)
    row = line('a', 'רגיל עבה רגיל נטוי רגיל little רגיל רחוק רגיל')
    for i, token in enumerate(row.tokens):
        x = 1100 - 120 * i
        token.box = (x / 1200, .25, (x + 110) / 1200, .55)
        for j in range(4):
            a = x + 14 + j * (25 if i == 7 else 15)
            width = 9 if i == 1 else 5
            shift = 10 if i == 3 else -10 if i == 5 else 0
            draw.polygon([(a, 55), (a + width - 1, 55), (a + width - 1 + shift, 104), (a + shift, 104)], fill=0)
    store = book(tmp_path, [row])
    image.save(store.scan('p1'), quality=97)
    target = tmp_path / 'out.docx'
    export_docx(store, target, preset=preset)
    document = read(target)
    for tag, expected in [('b', ['עבה', 'רחוק']), ('i', ['נטוי', 'little'])]:
        for prop in (tag, tag + 'Cs'):
            assert [''.join(r.itertext()) for r in document.iter(W + 'r')
                    if r.find(f'{W}rPr/{W}{prop}') is not None and ''.join(r.itertext()).strip('\u200f')] == expected
    assert store.text('p1').lines[0].text == row.text
