"""Conservative recognition of ordinary text inside a single closed rule."""
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from PIL import Image, ImageDraw

from heocr_proofreader.export import _frames, export_docx
from heocr_proofreader.model import Page, PageText, TextLine, Token
from heocr_proofreader.store import Store

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def row(i, left, right):
    y = .23 + .035 * i
    return TextLine(str(i), [Token(str(i), 'מילים בשורה')], box=(left, y, right, y + .02), paragraph=1)


def scan(path, kind='closed'):
    image = Image.new('L', (800, 1000), 'white')
    draw = ImageDraw.Draw(image)
    draw.rectangle((120, 200, 680, 350), outline=0, width=3)
    if kind == 'open':
        draw.line((120, 220, 120, 325), fill=255, width=7)
    if kind == 'grid':
        draw.line((120, 280, 680, 280), fill=0, width=3)
    image.save(path)


@pytest.mark.parametrize('kind', ['open', 'grid', 'outside', 'ambiguous', 'two columns', 'heading', 'missing'])
def test_doubt_leaves_the_text_alone(tmp_path, kind):
    path = tmp_path / 'page.png'
    if kind != 'missing':
        scan(path, kind)
    lines = [row(1, .35, .65)]
    if kind == 'outside':
        lines.append(row(2, .1, .7))
    if kind == 'ambiguous':
        lines = [row(1, .2, .8)]
    if kind == 'two columns':
        lines.append(row(1, .18, .3))
    if kind == 'heading':
        lines[0].kind = 'heading'
    assert _frames.find(path, lines, [], []) == []


@pytest.mark.parametrize('alignment,edges', [
    ('center', [(.35, .65)]), ('start', [(.5, .8), (.35, .8)]), ('both', [(.2, .8), (.2, .8), (.4, .8)])])
def test_word_frame_contains_editable_text_in_its_own_paragraph(tmp_path, alignment, edges):
    store = Store.create(tmp_path, 'ספר בדיקה')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    lines = [row(i, *edge) for i, edge in enumerate(edges)]
    before, after = row(-5, .1, .9), row(6, .1, .9)
    store.save_text(PageText('p1', [before, *lines, after]))
    scan(store.scan('p1'))
    for name, options in [('on', {}), ('off', {'frame_text': False})]:
        target = tmp_path / (name + '.docx')
        export_docx(store, target, preset='ben-yehuda', **options)
        with ZipFile(target) as archive:
            doc = ET.fromstring(archive.read('word/document.xml'))
        assert ''.join(doc.itertext()).count('מילים בשורה') == len(lines) + 2
        cells = list(doc.iter(W + 'tc'))
        if name == 'on':
            assert len(cells) == 1 and ''.join(cells[0].itertext()).count('מילים בשורה') == len(lines)
            assert cells[0].find('.//' + W + 'jc').get(W + 'val') == alignment
            rules = doc.find('.//' + W + 'tblBorders')
            assert all(rules.find(W + side) is not None for side in ('top', 'bottom', 'left', 'right'))
        else:
            assert not cells


def misread(i, top, by='draft'):
    """A rule of the frame, read as letters."""
    return TextLine(str(i), [Token(str(i), 'ווהוו', by=by)], box=(.15, top - .004, .85, top + .006), paragraph=i)


@pytest.mark.parametrize('edges', [(.2,), (.35,), (.2, .35)])
def test_a_rule_read_as_letters_is_no_text(tmp_path, edges):
    store = Store.create(tmp_path, 'ספר בדיקה')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    lines = [misread(90, .2)] if .2 in edges else []
    lines += [row(1, .35, .65), row(2, .4, .6)] + ([misread(91, .35)] if .35 in edges else [])
    store.save_text(PageText('p1', [row(-5, .1, .9), *lines, row(6, .1, .9)]))
    scan(store.scan('p1'))
    export_docx(store, tmp_path / 'out.docx', preset='ben-yehuda')
    with ZipFile(tmp_path / 'out.docx') as archive:
        doc = ET.fromstring(archive.read('word/document.xml'))
    text = ''.join(doc.itertext())
    assert 'ווהוו' not in text and text.count('מילים בשורה') == 4
    cell, = doc.iter(W + 'tc')
    assert ''.join(cell.itertext()).count('מילים בשורה') == 2


@pytest.mark.parametrize('kind', ['crossing', 'touching', 'outside', 'user'])
def test_letters_at_the_edge_are_never_taken_for_the_rule(tmp_path, kind):
    path = tmp_path / 'page.png'
    scan(path)
    with Image.open(path) as image:
        image.load()
    draw, top = ImageDraw.Draw(image), {'crossing': 190, 'touching': 201, 'outside': 188}.get(kind)
    for x in range(300, 480, 20) if top else ():
        draw.line((x, top, x, top + 10), fill=60, width=3)
    image.save(path)
    line = misread(90, .2, 'user' if kind == 'user' else 'draft')
    assert _frames.find(path, [line, row(1, .35, .65)], [], []) == []


def test_a_row_of_text_close_to_the_rule_stays(tmp_path):
    path = tmp_path / 'page.png'
    scan(path)
    with Image.open(path) as image:
        image.load()
    draw = ImageDraw.Draw(image)
    for x in range(300, 500, 20):
        draw.line((x, 209, x, 225), fill=0, width=3)
    image.save(path)
    near = TextLine('near', [Token('near', 'קרוב לקו')], box=(.37, .207, .62, .227), paragraph=1)
    assert _frames.find(path, [near, row(1, .35, .65)], [], []) == [([0, 1], 'center', [])]
    assert _frames.find(path, [misread(90, .2), near, row(1, .35, .65)], [], []) == [([1, 2], 'center', [0])]


def test_full_rows_in_a_frame_are_one_paragraph(tmp_path):
    store = Store.create(tmp_path, 'ספר בדיקה')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    lines = [row(0, .2, .8), row(1, .2, .8), row(2, .4, .8)]
    for number, line in enumerate(lines):
        line.paragraph = number
    store.save_text(PageText('p1', lines))
    scan(store.scan('p1'))
    export_docx(store, tmp_path / 'out.docx', preset='ben-yehuda')
    with ZipFile(tmp_path / 'out.docx') as archive:
        cell, = ET.fromstring(archive.read('word/document.xml')).iter(W + 'tc')
    assert len(list(cell.iter(W + 'p'))) == 1 and ''.join(cell.itertext()).count('מילים בשורה') == 3


def test_picture_or_table_takes_precedence(tmp_path):
    from types import SimpleNamespace

    path = tmp_path / 'page.png'
    scan(path)
    lines = [row(1, .35, .65)]
    picture = SimpleNamespace(x=(.1, .45), y=.1, end=.3)
    grid = SimpleNamespace(box=(.1, .1, .45, .3))
    assert _frames.find(path, lines, [picture], []) == []
    assert _frames.find(path, lines, [], [grid]) == []


@pytest.mark.parametrize('kind', ['text', 'verse'])
def test_a_centred_frame_keeps_each_printed_row_even_in_one_paragraph(tmp_path, kind):
    store = Store.create(tmp_path, 'ספר בדיקה')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    lines = [row(0, .35, .65), row(1, .4, .6), row(2, .38, .62)]
    for i, line in enumerate(lines):
        line.kind = kind
        line.tokens[0].text = f'שורה {i}'
    store.save_text(PageText('p1', [row(-5, .1, .9), *lines, row(6, .1, .9)]))
    scan(store.scan('p1'))
    export_docx(store, tmp_path / 'book.docx', preset='ben-yehuda')
    with ZipFile(tmp_path / 'book.docx') as archive:
        root = ET.fromstring(archive.read('word/document.xml'))
    cell, = root.iter(W + 'tc')
    paragraphs = cell.findall(W + 'p')
    assert [''.join(p.itertext()) for p in paragraphs] == [line.text for line in lines]
    assert all(p.find('.//' + W + 'jc').get(W + 'val') == 'center' for p in paragraphs)


def test_marked_passage_is_one_editable_cell_even_without_a_measurable_rule(tmp_path, monkeypatch):
    from heocr_proofreader import editing
    from heocr_proofreader.export import _emphasis

    store = Store.create(tmp_path, 'מחברת הגן')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    lines = [TextLine(str(i), [Token(str(i), s)]) for i, s in enumerate(
        ('לפני המסגרת.', 'בגינה', 'נפתח **שער', 'חדש** מחר', 'שלכת', 'אחרי המסגרת.'))]
    text = editing.apply(PageText('p1', lines), {'do': 'frame', 'lines': ['4', '3', '1', '2'], 'align': 'start'})
    text = editing.apply(text, {'do': 'frame', 'lines': ['1'], 'align': 'center'})
    store.save_text(text)
    monkeypatch.setattr(_emphasis, 'styles', lambda scan, lines: {'4': (False, True)})
    target = tmp_path / 'marked.docx'
    export_docx(store, target, preset='ben-yehuda')
    with ZipFile(target) as archive:
        doc = ET.fromstring(archive.read('word/document.xml'))
    cell, = doc.iter(W + 'tc')
    paragraphs = cell.findall(W + 'p')
    assert [''.join(p.itertext()) for p in paragraphs] == ['בגינה', 'נפתח שער', 'חדש מחר', 'שלכת']
    assert [p.find(f'{W}pPr/{W}jc').get(W + 'val') for p in paragraphs] == ['center', 'start', 'start', 'start']
    assert all(p.find(f'{W}pPr/{W}bidi') is not None for p in paragraphs)
    assert [''.join(r.itertext()).strip() for r in cell.iter(W + 'r') if r.find(f'{W}rPr/{W}b') is not None] == ['שער', 'חדש']
    assert paragraphs[-1].find('.//' + W + 'i') is not None
    assert len(list(doc.iter(W + 'tblBorders'))) == 1 and not list(doc.iter(W + 'drawing'))
    assert ''.join(doc.itertext()).count('המסגרת') == 2


@pytest.mark.parametrize('kind', ['text', 'verse'])
def test_frame_alone_on_a_page_keeps_bold_across_centred_rows(tmp_path, kind):
    store = Store.create(tmp_path, 'כרזה')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    scan(store.scan('p1'))
    lines = [row(0, .35, .65), row(1, .4, .6), row(2, .38, .62)]
    for line, value in zip(lines, ('מחר **בחצר', 'נפתח** שער', 'כולם מוזמנים')):
        line.kind = kind
        line.tokens[0].text = value
    store.save_text(PageText('p1', lines))
    target = tmp_path / 'notice.docx'
    export_docx(store, target, preset='ben-yehuda')
    with ZipFile(target) as archive:
        cell, = ET.fromstring(archive.read('word/document.xml')).iter(W + 'tc')
    paragraphs = cell.findall(W + 'p')
    assert [''.join(p.itertext()) for p in paragraphs] == ['מחר בחצר', 'נפתח שער', 'כולם מוזמנים']
    assert all(p.find('.//' + W + 'jc').get(W + 'val') == 'center' for p in paragraphs)
    assert [''.join(r.itertext()) for r in cell.iter(W + 'r') if r.find(f'{W}rPr/{W}b') is not None] == ['בחצר', 'נפתח']


def boxed(path, *, tilt=0., thick=4, kind='telegram'):
    """A page of 1200 by 1600 with body text above and below a printed frame, and its lines. ``tilt`` in degrees."""
    import math

    image = Image.new('L', (1200, 1600), 245)
    draw = ImageDraw.Draw(image)
    lines = []

    def put(text, left, top, right, kind='text', words=False):
        tokens = []
        names = text.split()
        at = right
        for n, word in enumerate(names):  # from the right, each word a few upright strokes
            size = (right - left - 12 * (len(names) - 1)) / len(names)
            for x in range(int(at - size), int(at) - 3, 9):
                draw.line((x, top, x, top + 24), fill=40, width=3)
            tokens.append(Token(f'{len(lines)}-{n}', word, box=(at - size, top, at, top + 24), exact=words))
            at -= size + 12
        lines.append(TextLine(f'l{len(lines)}', tokens, kind=kind, box=(left, top, right, top + 24), paragraph=len(lines)))

    for n in range(4):
        put(f'שורת גוף {n}', 120, 150 + 45 * n, 1080)
    if kind == 'telegram':
        frame = 200, 400, 1000, 830
        put('דחוף מאוד', 470, 425, 730, kind='heading')
        put('מנהל הגינה', 780, 480, 970)
        put('רחוב האלה', 790, 525, 970)
        put('נא להשקות את העצים', 230, 580, 930)
        put('ואת הפרחים שליד השער', 230, 625, 970)
        put('עוד היום', 800, 670, 970)
        put('דודה רבקה', 240, 760, 420)
    else:
        frame = 200, 400, 1000, 760
        put('הודעה על הטיול', 420, 425, 780)
        put('נצא בבוקר אל הגבעה', 230, 480, 930)
        put('ונחזור לפנות ערב', 600, 525, 970)
        pairs = [('דנה מדריכה', 'אורי חובש'), ('גיל נהג', 'נעמה צלמת'), ('טל מלווה', 'רון טבח')]
        places = [(right, left, 590 + 50 * n) for n, (right, left) in enumerate(pairs)]
        if kind == 'pairs':
            for right, left, top in places:
                put(right, 740, top, 970)
                put(left, 300, top, 520)
        elif kind == 'columns':
            for right, _, top in places:
                put(right, 740, top, 970)
            for _, left, top in places:
                put(left, 300, top, 520)
        else:  # read across
            for right, left, top in places:
                put(right, 740, top, 970, words=True)
                put(left, 300, top, 520, words=True)
                second, first = lines.pop(), lines.pop()
                first.tokens += [Token(f'x{top}{n}', token.text, box=token.box, exact=True) for n, token in enumerate(second.tokens)]
                first.box = 300, top, 970, top + 24
                lines.append(first)
    inside = list(range(4, len(lines)))
    draw.rectangle(frame, outline=40, width=thick)
    for n in range(4):
        put(f'המשך הגוף {n}', 120, 900 + 45 * n, 1080)
    image.rotate(tilt, fillcolor=245, resample=Image.Resampling.BICUBIC).save(path)
    turn = math.radians(tilt)

    def placed(box):
        corners = [(x - 600, y - 800) for x in box[::2] for y in box[1::2]]
        xs = [600 + x * math.cos(turn) + y * math.sin(turn) for x, y in corners]
        ys = [800 - x * math.sin(turn) + y * math.cos(turn) for x, y in corners]
        return min(xs) / 1200, min(ys) / 1600, max(xs) / 1200, max(ys) / 1600

    for line in lines:
        line.box = placed(line.box)
        for token in line.tokens:
            token.box = placed(token.box)
    return lines, inside


def frames_in(path):
    """Of each frame of a Word file its rows, of each row its cells, of each cell its paragraphs as (side, text)."""
    with ZipFile(path) as archive:
        doc = ET.fromstring(archive.read('word/document.xml'))
    return [[[[(p.find(f'{W}pPr/{W}jc').get(W + 'val'), ''.join(t.text for t in p.iter(W + 't'))) for p in cell.findall(W + 'p') if ''.join(p.itertext())]
              for cell in row.findall(W + 'tc')] for row in table.findall(W + 'tr')] for table in doc.iter(W + 'tbl')]


def saved(tmp_path, **how):
    store = Store.create(tmp_path, 'ספר בדיקה')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    lines, inside = boxed(store.scan('p1'), **how)
    store.save_text(PageText('p1', lines))
    return store, lines, inside


TELEGRAM = [[[('center', 'דחוף מאוד'), ('start', 'מנהל הגינה'), ('start', 'רחוב האלה'),
              ('both', 'נא להשקות את העצים ואת הפרחים שליד השער עוד היום'), ('end', 'דודה רבקה')]]]
NOTICE = [[[('center', 'הודעה על הטיול'), ('both', 'נצא בבוקר אל הגבעה ונחזור לפנות ערב')]],
          [[('start', 'דנה מדריכה')], [('start', 'אורי חובש')]],
          [[('start', 'גיל נהג')], [('start', 'נעמה צלמת')]],
          [[('start', 'טל מלווה')], [('start', 'רון טבח')]]]


@pytest.mark.parametrize('how', [{}, {'tilt': .6}, {'tilt': -1.2}, {'thick': 9}])
def test_rows_on_different_sides_keep_them_in_one_frame(tmp_path, how):
    store, _, _ = saved(tmp_path, **how)
    export_docx(store, tmp_path / 'out.docx', preset='ben-yehuda')
    assert frames_in(tmp_path / 'out.docx') == [TELEGRAM]


@pytest.mark.parametrize('how', [{'kind': 'pairs'}, {'kind': 'columns'}, {'kind': 'across'}, {'kind': 'pairs', 'tilt': .6}])
def test_a_list_in_two_columns_stands_side_by_side(tmp_path, how):
    store, lines, _ = saved(tmp_path, **how)
    export_docx(store, tmp_path / 'out.docx', preset='ben-yehuda')
    assert frames_in(tmp_path / 'out.docx') == [NOTICE]
    with ZipFile(tmp_path / 'out.docx') as archive:
        doc = ET.fromstring(archive.read('word/document.xml'))
    assert sorted(' '.join(t.text for t in doc.iter(W + 't')).split()) == sorted(' '.join(line.text for line in lines).split())
    rules = doc.find('.//' + W + 'tblBorders')
    assert rules.find(W + 'insideV') is None and rules.find(W + 'insideH') is None


@pytest.mark.parametrize('kind,expected', [('telegram', TELEGRAM), ('pairs', NOTICE), ('columns', NOTICE)])
def test_a_frame_marked_as_printed_needs_no_rule_on_the_scan(tmp_path, kind, expected):
    from heocr_proofreader import editing

    store, lines, inside = saved(tmp_path, kind=kind)
    Image.new('L', (1200, 1600), 245).save(store.scan('p1'))
    text = editing.apply(store.text('p1'), {'do': 'frame', 'lines': [lines[i].id for i in inside], 'align': 'print'})
    store.save_text(text)
    export_docx(store, tmp_path / 'out.docx', preset='ben-yehuda')
    assert frames_in(tmp_path / 'out.docx') == [expected]


@pytest.mark.parametrize('mark', ['2.', '.2', '(ב)', "ב'.", '–'])
def test_the_items_of_a_list_are_not_one_paragraph(mark):
    from heocr_proofreader import framed

    def item(n, text, left):
        return TextLine(str(n), [Token(str(n), text)], box=(left, .2 + .03 * n, .8, .22 + .03 * n), paragraph=n)

    lines = [item(0, '1. להביא מים לכל הדרך', .2), item(1, f'{mark} להביא כובע', .2), item(2, 'ומשקפת', .6)]
    (cell,), = framed.layout(lines, [0, 1, 2], .18, .82)
    assert [[piece.row for piece in part.pieces] for part in cell] == [[0], [1, 2]]


def test_a_long_row_of_uneven_text_is_not_centred_by_chance():
    from heocr_proofreader import framed

    places = [(.4, .6), (.24, .77), (.26, .8), (.2, .8), (.3, .8), (.21, .4)]  # a heading, four rows of text, a signature
    lines = [TextLine(str(n), [Token(str(n), 'מילים')], box=(left, .1 + .03 * n, right, .12 + .03 * n), paragraph=n)
             for n, (left, right) in enumerate(places)]
    (cell,), = framed.layout(lines, list(range(6)), .17, .83)
    assert [part.align for part in cell for _ in part.pieces] == ['center', 'start', 'start', 'both', 'both', 'end']
    for n, (left, right) in enumerate([(.3, .7), (.2, .8), (.32, .68)]):  # all about one middle: it is centred
        lines[n].box = (left, .1 + .03 * n, right, .12 + .03 * n)
    (cell,), = framed.layout(lines[:3], [0, 1, 2], .1, .9)
    assert [part.align for part in cell] == ['center'] * 3


@pytest.mark.parametrize('tilt', [0, .6])
def test_a_frame_whose_own_rule_was_read_as_a_row_up_to_its_corners(tmp_path, tilt):
    store, lines, _ = saved(tmp_path, tilt=tilt)
    slope = .0065 if tilt else 0
    for n, (at, y) in enumerate(((4, 400), (12, 830))):
        lines.insert(at, TextLine(f'rule{n}', [Token(f'rule{n}', '__')], paragraph=50 + n,
                                  box=(.16, y / 1600 - .004 - slope / 2, .84, y / 1600 + .004 + slope / 2)))
    store.save_text(PageText('p1', lines, revision=store.text('p1').revision))
    export_docx(store, tmp_path / 'out.docx', preset='ben-yehuda')
    assert frames_in(tmp_path / 'out.docx') == [TELEGRAM]


@pytest.mark.parametrize('tilt', [0, .6])
@pytest.mark.parametrize('at', [-8, -3, 1, 4])
def test_one_small_word_on_the_rule_is_kept(tmp_path, tilt, at):
    """The page is as it was read, and a word that touches the rule is ink of its own: no frame, and every word stays."""
    store, lines, _ = saved(tmp_path, tilt=tilt)
    with Image.open(store.scan('p1')) as image:
        image.load()
    draw = ImageDraw.Draw(image)
    for x in (560, 569, 578):  # in the middle, where a tilted rule is at its height
        draw.line((x, 400 + at, x, 411 + at), fill=40, width=3)
    image.save(store.scan('p1'))
    lines.insert(4, TextLine('word', [Token('word', 'תות')], box=(.16, .244, .84, .258), paragraph=50))
    store.save_text(PageText('p1', lines, revision=store.text('p1').revision))
    export_docx(store, tmp_path / 'out.docx', preset='ben-yehuda')
    with ZipFile(tmp_path / 'out.docx') as archive:
        assert 'תות' in archive.read('word/document.xml').decode('utf-8')


def test_the_side_a_person_chose_goes_before_the_print(tmp_path):
    from heocr_proofreader import editing

    store, lines, inside = saved(tmp_path)
    ids = [lines[i].id for i in inside]
    text = editing.apply(store.text('p1'), {'do': 'frame', 'lines': ids, 'align': 'print'})
    store.save_text(editing.apply(text, {'do': 'frame', 'lines': ids[-1:], 'align': 'center'}))
    export_docx(store, tmp_path / 'out.docx', preset='ben-yehuda')
    (((*_, last),),), = frames_in(tmp_path / 'out.docx')
    assert last == ('center', 'דודה רבקה')


@pytest.mark.parametrize('kind', ['drawing', 'unread row', 'line through the side', 'rule inside', 'open side', 'page border', 'heading alone'])
def test_doubt_makes_no_frame_of_rows_on_different_sides(tmp_path, kind):
    path = tmp_path / 'page.png'
    lines, inside = boxed(path)
    with Image.open(path) as image:
        image.load()
    draw = ImageDraw.Draw(image)
    if kind == 'drawing':
        draw.ellipse((450, 700, 650, 810), outline=40, width=4)
    if kind == 'unread row':
        for x in range(500, 900, 9):
            draw.line((x, 720, x, 744), fill=40, width=3)
    if kind == 'line through the side':
        line = lines[inside[2]]
        line.box = (line.box[0], line.box[1], .95, line.box[3])
    if kind == 'rule inside':
        draw.line((200, 710, 1000, 710), fill=40, width=4)
    if kind == 'open side':
        draw.rectangle((190, 480, 210, 700), fill=245)
    if kind == 'page border':
        draw.rectangle((190, 390, 1010, 840), outline=245, width=14)
        draw.rectangle((60, 100, 1140, 1100), outline=40, width=4)
    if kind == 'heading alone':
        for i in inside:
            lines[i].kind = 'heading'
    image.save(path)
    assert _frames.find(path, lines, [], []) == []


@pytest.mark.parametrize('layout', ['center', 'mixed'])
def test_printed_frame_keeps_settled_letters_and_styles_on_their_words(tmp_path, monkeypatch, layout):
    from heocr_proofreader.export import _emphasis

    if layout == 'mixed':
        store, lines, inside = saved(tmp_path)
        first, second = lines[5:7]
    else:
        store = Store.create(tmp_path, 'ספר העננים')
        store.change_book(pages=['p1'])
        store.save_page(Page('p1', state='done'))
        first, second = row(1, .35, .65), row(2, .38, .62)
        lines, inside = [row(-5, .1, .9), first, second, row(6, .1, .9)], [1, 2]
        scan(store.scan('p1'))
    first.tokens = [Token('a', 'ויטמיןB', by='user'), Token('b', 'שמש')]
    second.tokens = [Token('d', 'ענןא', by='user', sup=[[3, 4]]), Token('e', 'אפור')]
    store.save_text(PageText('p1', lines))
    # Supply the measured bold word. The exporter still detects the frame and matches styles to words.
    monkeypatch.setattr(_emphasis, 'styles', lambda scan, lines: {'b': (True, False)})
    target = tmp_path / 'framed.docx'
    export_docx(store, target, preset='ben-yehuda')
    with ZipFile(target) as archive:
        doc = ET.fromstring(archive.read('word/document.xml'))
    cell, = doc.iter(W + 'tc')
    paragraphs = cell.findall(W + 'p')
    assert ' '.join(''.join(p.itertext()) for p in paragraphs).replace('\u200f', '') == ' '.join(lines[i].text for i in inside)
    runs = [r for p in paragraphs if 'שמש' in ''.join(p.itertext()) or 'ענןא' in ''.join(p.itertext()) for r in p.iter(W + 'r')]
    assert ''.join(r.findtext(W + 't') or '' for r in runs if r.find(f'{W}rPr/{W}b') is not None) == 'שמש'
    raised = f"{W}rPr/{W}vertAlign[@{W}val='superscript']"
    assert ''.join(r.findtext(W + 't') or '' for r in runs if r.find(raised) is not None) == 'א'
