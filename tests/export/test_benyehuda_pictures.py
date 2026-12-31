"""Pictures and captions in the Ben-Yehuda export, on invented magazine pages: each picture stands in one printed column."""
import pytest
from PIL import Image, ImageDraw

from heocr_proofreader.export import _benyehuda
from heocr_proofreader.model import PageText, TextLine, Token

RIGHT, LEFT = (.52, .95), (.05, .48)
WORDS = 'הרוח נשבה מן הים אל תוך הרחובות הצרים'
TAIL = 'ולא שבה עוד .'


def row(ident, text, y, column, *, paragraph=1, kind='text', tall=.014, x=None, by='draft', starts=None):
    left, right = x or column
    return TextLine(ident, [Token(f'{ident}-{i}', word) for i, word in enumerate(text.split())], kind=kind,
                    box=(left, y, right, y + tall), paragraph=paragraph, by=by, starts=starts)


def picture(top, bottom, column):
    return _benyehuda.Blk('figure', '', y=top, end=bottom, x=column)


def shape(blocks):
    return [(block.kind, block.text) for block in blocks]


def column(name, x, ys, paragraph, last=TAIL):
    """Rows of one paragraph down a column; the last one is short and ends the sentence."""
    lines = [row(f'{name}{i}', f'{name}{i} {WORDS}', y, x, paragraph=paragraph) for i, y in enumerate(ys)]
    lines.append(row(f'{name}z', last, ys[-1] + .02, x, paragraph=paragraph, x=(x[1] - .2, x[1])))
    return lines


def steps(start, count):
    return [round(start + .02 * i, 3) for i in range(count)]


def test_a_picture_does_not_break_the_other_column():
    right = column('ימין', RIGHT, steps(.1, 12), 1)
    left = [*column('שמאל', LEFT, steps(.1, 4), 2), *column('המשך', LEFT, steps(.6, 4), 3)]
    blocks = _benyehuda._page([*right, *left], [], [picture(.22, .55, LEFT)])
    assert [block.kind for block in blocks] == ['text', 'text', 'figure', 'text']
    assert blocks[0].rows == 13 and blocks[1].rows == 5 and blocks[3].rows == 5


def test_narrow_rows_under_a_picture_are_one_paragraph():
    """Ragged rows of a narrow column were each a paragraph of its own."""
    narrow = [row(f'n{i}', f'שורה{i} קצרה מאוד כאן', .5 + .02 * i, RIGHT, x=(.95 - width, .95), paragraph=2)
              for i, width in enumerate((.27, .24, .29, .22, .28, .25))]
    blocks = _benyehuda._page([*column('א', RIGHT, steps(.1, 4), 1), *narrow], [], [picture(.22, .48, RIGHT)])
    assert [(block.kind, block.rows) for block in blocks] == [('text', 5), ('figure', 1), ('text', 6)]


@pytest.mark.parametrize('sign', ['white', 'small', 'narrow letters', 'middle', 'marked'])
def test_a_caption_is_taken_out_and_the_sentence_goes_on(sign):
    above = [row(f'a{i}', f'א{i} {WORDS}', y, RIGHT) for i, y in enumerate(steps(.1, 6))]
    box = {'white': RIGHT, 'small': RIGHT, 'narrow letters': (.70, .95), 'middle': (.65, .82), 'marked': RIGHT}[sign]
    text = 'מפת העיר' if sign == 'middle' else 'מפת העיר כפי שנראתה מן הגבעה הגבוהה'
    caption = row('c', text, .5, RIGHT, x=box, tall=.009 if sign == 'small' else .014, paragraph=2,
                  kind='caption' if sign == 'marked' else 'text')
    first = .56 if sign == 'white' else .52
    below = column('ב', RIGHT, steps(first, 5), 3 if sign == 'white' else 2)
    blocks = _benyehuda._page([*above, caption, *below], [], [picture(.23, .49, RIGHT)])
    assert [block.kind for block in blocks] == ['text', 'figure', 'caption']
    assert blocks[0].rows == 12 and blocks[2].text == text
    assert f'{WORDS} ב0' in blocks[0].text


def test_a_caption_on_two_rows_is_one_caption():
    above = column('א', RIGHT, steps(.1, 4), 1)
    caption = [row(f'c{i}', text, .5 + .012 * i, RIGHT, tall=.009, paragraph=2)
               for i, text in enumerate(('השוק הישן ביום חמישי', 'לפני רדת הגשם'))]
    blocks = _benyehuda._page([*above, *caption, *column('ב', RIGHT, steps(.54, 4), 2)], [], [picture(.23, .49, RIGHT)])
    assert [block.kind for block in blocks] == ['text', 'figure', 'caption', 'text']
    assert blocks[2].text == 'השוק הישן ביום חמישי לפני רדת הגשם'


@pytest.mark.parametrize('stamp', [False, True])
def test_two_short_rows_under_a_drawing_on_its_own_page_are_its_caption(stamp):
    """Nothing but a drawing on the page: the rows under it are in the text's own type. A stamp in the corner was read as a letter."""
    page = [row('s', 'ב', .01, (.03, .15), tall=.07)] if stamp else []
    page += [row('c', 'הבית הקטן של האופה.', .75, None, x=(.27, .68), tall=.03, paragraph=1),
             row('d', '"כיכר הלחם"', .78, None, x=(.38, .56), tall=.023, paragraph=2)]
    blocks = _benyehuda._page(page, [], [picture(.1, .73, (.08, .92))])
    assert shape(blocks)[-2:] == [('figure', ''), ('caption', 'הבית הקטן של האופה. "כיכר הלחם"')]
    assert len(blocks) == (3 if stamp else 2)


def test_a_caption_row_that_was_read_in_pieces_is_one_row():
    """The reader gave the second row first and the first row in three pieces."""
    page = [row('d', '"כיכר הלחם"', .774, None, x=(.39, .565), tall=.023),
            row('a', 'הבית הקטן של', .754, None, x=(.42, .684), tall=.022, paragraph=2),
            row('b', 'האופה', .752, None, x=(.37, .418), tall=.015, paragraph=3),
            row('c', 'הזקן.', .752, None, x=(.275, .345), tall=.014, paragraph=4)]
    blocks = _benyehuda._page(page, [], [picture(.12, .734, (.087, .93))])
    assert shape(blocks) == [('figure', ''), ('caption', 'הבית הקטן של האופה הזקן. "כיכר הלחם"')]


def test_the_rows_of_two_columns_under_a_picture_are_not_one_row():
    page = [*column('א', (.52, .95), steps(.5, 4), 1), *column('ב', (.05, .485), steps(.5, 4), 2)]
    blocks = _benyehuda._page(page, [], [picture(.1, .49, (.05, .95))])
    assert not any('א0' in block.text and 'ב0' in block.text for block in blocks)


def test_a_centred_row_under_a_picture_does_not_take_the_text_below_it():
    caption = row('c', 'הבית הקטן', .5, None, x=(.65, .82), paragraph=1)
    said = [row('d', 'מי שם ?', .52, None, x=(.66, .81), paragraph=2), *column('ב', RIGHT, steps(.54, 4), 3)]
    blocks = _benyehuda._page([caption, *said], [], [picture(.1, .49, RIGHT)])
    assert [block.text for block in blocks if block.kind == 'caption'] == ['הבית הקטן']


def test_the_paragraph_after_a_picture_stays_one_of_its_own():
    """The sentence above it has ended, or the row under it is indented."""
    ended = _benyehuda._page([*column('א', RIGHT, steps(.1, 4), 1), *column('ב', RIGHT, steps(.5, 5), 2)], [], [picture(.23, .48, RIGHT)])
    assert [block.kind for block in ended] == ['text', 'figure', 'text']
    above = [row(f'a{i}', f'א{i} {WORDS}', y, RIGHT) for i, y in enumerate(steps(.1, 5))]
    below = column('ב', RIGHT, steps(.5, 5), 2)
    below[0].box = (RIGHT[0], .5, RIGHT[1] - .03, .514)
    indented = _benyehuda._page([*above, *below], [], [picture(.23, .48, RIGHT)])
    assert [block.kind for block in indented] == ['text', 'figure', 'text']


def test_the_end_of_a_paragraph_under_a_picture_is_no_caption():
    above = [row(f'a{i}', f'א{i} {WORDS}', y, RIGHT) for i, y in enumerate(steps(.1, 5))]
    tail = row('t', 'ונשארה שם עד הבוקר .', .5, RIGHT, x=(.75, .95), paragraph=2)
    after = column('ב', RIGHT, steps(.52, 4), 3)
    after[0].box = (RIGHT[0], .52, RIGHT[1] - .03, .534)
    blocks = _benyehuda._page([*above, tail, *after], [], [picture(.23, .49, RIGHT)])
    assert [block.kind for block in blocks] == ['text', 'figure', 'text']
    assert blocks[0].text.endswith('ונשארה שם עד הבוקר .')


def test_what_the_proofreader_calls_text_is_no_caption():
    line = row('c', 'מפת העיר', .5, RIGHT, x=(.65, .82), paragraph=2, by='user')
    blocks = _benyehuda._page([*column('א', RIGHT, steps(.1, 4), 1), line, *column('ב', RIGHT, steps(.56, 4), 3)], [],
                              [picture(.23, .49, RIGHT)])
    assert 'caption' not in [block.kind for block in blocks]


def test_text_beside_a_picture_stays_whole():
    """Rows go over the page, beside the picture and over the page again."""
    page, beside = (.05, .95), (.5, .95)
    lines = [row(f'r{i}', f'ש{i} {WORDS}', y, beside if .2 <= y < .4 else page) for i, y in enumerate(steps(.1, 20))]
    lines[-1].tokens[-1].text += '.'
    blocks = _benyehuda._page(lines, [], [picture(.2, .39, (.05, .46))])
    assert [(block.kind, block.rows) for block in blocks] == [('text', 20), ('figure', 1)]


def test_a_picture_does_not_part_a_stanza_and_a_page_of_pictures_does_not_part_a_sentence():
    verse = [row(f'v{i}', f'שיר{i} קטן', y, RIGHT, kind='verse') for i, y in enumerate((.1, .12, .4, .42))]
    assert [block.kind for block in _benyehuda._page(verse, [], [picture(.15, .38, RIGHT)])] == ['verse'] * 4 + ['figure']
    pages = [_benyehuda._page([row('a', f'{WORDS} עד', .1, RIGHT)], [], [picture(.3, .6, RIGHT)]), [picture(.1, .9, RIGHT)],
             _benyehuda._page([row('b', 'סוף הדרך .', .5, RIGHT)], [], [picture(.1, .4, RIGHT)])]
    assert shape(_benyehuda.paragraphs(pages)) == [('text', f'{WORDS} עד סוף הדרך.'), ('figure', ''), ('figure', ''), ('figure', '')]


@pytest.mark.parametrize('after', ['a new part', 'a heading', 'text'])
def test_the_end_of_a_sentence_between_a_picture_and_white_is_no_caption(after):
    """The picture is as wide as its column, and stands in the middle of the sentence."""
    above = [row(f'a{i}', f'א{i} {WORDS}', y, RIGHT) for i, y in enumerate(steps(.1, 6))]
    end = [row('b0', f'ב0 {WORDS}', .5, RIGHT), row('b1', 'ונשארה שם עד הבוקר.', .52, RIGHT, x=(.72, .95))]
    if after == 'text':
        end = end[1:]
    heading = [row('h', 'פרק שני', .57, RIGHT, x=(.7, .78), kind='heading', paragraph=2)] if after == 'a heading' else []
    blocks = _benyehuda._page([*above, *end, *heading, *column('ג', RIGHT, steps(.6, 3), 3)], [], [picture(.23, .49, RIGHT)])
    assert [block.kind for block in blocks] == ['text', 'figure', *['heading'] * len(heading), 'text']
    assert blocks[0].text.endswith('עד הבוקר.') and blocks[-1].text.startswith('ג0')


@pytest.mark.parametrize('said', [['לא אמר לה דבר.'], ['לא אמר לה דבר.', 'היא הלכה הביתה.']])
def test_short_talk_under_a_picture_is_no_caption(said):
    talk = [row(f't{i}', text, .5 + .02 * i, RIGHT, x=(.7, .94), paragraph=2 + i) for i, text in enumerate(said)]
    blocks = _benyehuda._page([*column('א', RIGHT, steps(.1, 4), 1), *talk, *column('ב', RIGHT, steps(.6, 4), 5)], [],
                              [picture(.22, .49, RIGHT)])
    assert [block.text for block in blocks if block.kind == 'text'][1:-1] == said
    assert not [block for block in blocks if block.kind == 'caption']


def test_the_last_words_before_a_picture_are_no_caption():
    above = [row(f'a{i}', f'א{i} {WORDS}', y, RIGHT) for i, y in enumerate(steps(.1, 4))]
    end = row('t', 'ולא שבה עוד.', .18, RIGHT, x=(.66, .81))
    blocks = _benyehuda._page([*above, end, *column('ב', RIGHT, steps(.5, 3), 2)], [], [picture(.21, .48, RIGHT)])
    assert [block.kind for block in blocks] == ['text', 'figure', 'text'] and blocks[0].text.endswith(end.text)


@pytest.mark.parametrize('by', ['draft', 'user'])
def test_a_short_last_row_beside_a_picture_stays_and_a_label_in_it_does_not(by):
    """Text runs round a picture. The box of the picture holds the last row too."""
    wide, half = (.1, .9), (.5, .9)
    rows = [*[row(f'a{i}', f'א{i} {WORDS}', y, wide) for i, y in enumerate(steps(.1, 4))],
            *[row(f'w{i}', f'ו{i} {WORDS}', y, half) for i, y in enumerate(steps(.2, 6))],
            row('end', 'עד הבוקר.', .32, half, x=(.76, .9), by=by), row('label', 'נהר', .39, wide, x=(.3, .36))]
    blocks = _benyehuda._page([*rows, *column('ת', wide, steps(.5, 3), 2)], [], [picture(.2, .45, (.1, .92))])
    text = ' '.join(block.text for block in blocks)
    assert 'עד הבוקר.' in text and 'נהר' not in text
    typed = row('typed', 'נהר', .39, wide, x=(.3, .36), by='user')
    assert 'נהר' in ' '.join(b.text for b in _benyehuda._page([*rows[:-1], typed], [], [picture(.2, .45, (.1, .92))]))


def test_rows_of_an_open_sentence_between_two_pictures_are_text():
    above = [row(f'a{i}', f'א{i} {WORDS}', y, RIGHT) for i, y in enumerate(steps(.1, 6))]
    between = [row(f'b{i}', f'ב{i} {WORDS}', y, RIGHT, paragraph=2) for i, y in enumerate(steps(.47, 2))]
    blocks = _benyehuda._page([*above, *between, *column('ג', RIGHT, steps(.78, 2), 3)], [],
                              [picture(.23, .45, RIGHT), picture(.55, .75, RIGHT)])
    assert [block.kind for block in blocks].count('caption') == 0
    text = ' '.join(block.text for block in blocks if block.kind == 'text')
    assert f'א5 {WORDS} ב0 {WORDS} ב1 {WORDS} ג0' in text


def test_a_box_of_text_between_the_columns_is_no_part_of_the_sentence():
    """The sentence at the foot of the right column goes on at the top of the left one, not in the box under the picture."""
    right = [row(f'r{i}', f'א{i} {WORDS}', y, RIGHT) for i, y in enumerate(steps(.1, 20))]
    box = [row(f'm{i}', f'ב{i} {WORDS}', y, (.3, .7), paragraph=2) for i, y in enumerate(steps(.36, 4))]
    left = [row(f'l{i}', f'ג{i} {WORDS}', y, LEFT, paragraph=3) for i, y in enumerate(steps(.1, 20))]
    blocks = _benyehuda._page([*right, *box, *left], [], [picture(.2, .34, (.3, .7))])
    assert [(block.kind, block.rows) for block in blocks if block.kind == 'text'] == [('text', 20), ('text', 4), ('text', 20)]


def test_a_sentence_goes_on_in_the_next_column_after_a_caption():
    right = [*column('א', RIGHT, steps(.1, 9), 1), *(row(f'r{i}', f'ב{i} {WORDS}', y, RIGHT, paragraph=2) for i, y in enumerate(steps(.32, 9)))]
    caption = row('c', 'מפת העיר כפי שנראתה מן הגבעה הגבוהה', .3, (.35, .65), tall=.009, paragraph=3)
    left = [row(f'l{i}', f'ג{i} {WORDS}', y, LEFT, paragraph=4) for i, y in enumerate(steps(.1, 9))]
    blocks = _benyehuda._page([*right, caption, *left], [], [picture(.12, .29, (.35, .65))])
    assert [block.rows for block in blocks if block.kind == 'text'] == [10, 18]


def diagram(folder):
    """A thick ring with four labels on it and one beside it, between two columns: the scan and the rows that were read."""
    scan = Image.new('RGB', (1000, 1400), 'white')
    draw = ImageDraw.Draw(scan)
    draw.arc((330, 420, 660, 750), 0, 360, fill=(20, 120, 90), width=26)
    lines = []

    def write(ident, text, left, top, right, paragraph=1):
        for x in range(left, right - 6, 12):  # letters
            draw.rectangle((x, top, x + 6, top + 13), outline='black', width=2)
        lines.append(row(ident, text, top / 1400, (left / 1000, right / 1000), paragraph=paragraph, tall=14 / 1400))

    for i in range(20):
        write(f'r{i}', f'א{i} {WORDS}', 730, 400 + 20 * i, 950)
    for i in range(20):
        write(f'l{i}', f'ב{i} {WORDS}', 50, 400 + 20 * i, 270, 2)
    for i, (x, y) in enumerate([(455, 415), (620, 570), (455, 735), (300, 570)]):
        draw.rectangle((x - 5, y - 8, x + 85, y + 24), fill=(240, 200, 110))
        write(f'd{i}', 'שם קצר', x, y, x + 80, 3 + i)
    write('d4', 'נכשלים', 655, 690, 700, 8)
    path = folder / 'scan.png'
    scan.save(path)
    return path, lines


def test_a_diagram_is_a_picture_and_its_labels_are_no_text(tmp_path):
    """The words of an open drawing ran into the text, and the drawing was missing."""
    scan, lines = diagram(tmp_path)
    text = [line for line in lines if not line.id.startswith('d')]
    mixed = [*lines[:6], *lines[40:], *lines[6:40]]  # the labels were read in the middle of the right column
    figures = _benyehuda._page_figures(scan, PageText('p1', mixed))
    assert len(figures) == 1 and figures[0].x[0] < .31 and figures[0].x[1] > .69
    blocks = _benyehuda._page(mixed, [], figures)
    assert sum(block.rows for block in blocks if block.kind == 'text') == len(text)
    assert not any('שם' in block.text or 'נכשלים' in block.text for block in blocks)


def test_rows_that_were_not_read_are_no_diagram(tmp_path):
    scan, lines = diagram(tmp_path)
    figures = _benyehuda._page_figures(scan, PageText('p1', [line for line in lines if not line.id.startswith('l')]))
    assert len(figures) == 1 and figures[0].x[0] > .28


def test_two_photographs_with_a_caption_between_them_stay_two(tmp_path):
    scan = Image.effect_noise((1000, 1400), 90)
    page = Image.new('L', (1000, 1400), 'white')
    for top in (200, 520):
        page.paste(scan.crop((0, 0, 400, 280)), (300, top))
    page.save(tmp_path / 'scan.png')
    lines = [row('c', 'מפת העיר', 494 / 1400, (.45, .55), tall=12 / 1400)]
    assert len(_benyehuda._page_figures(tmp_path / 'scan.png', PageText('p1', lines))) == 2


def page_of(folder, paint, size=(1000, 1400), ground='white'):
    scan = folder / 'page.png'
    with Image.new('RGB', size, ground) as image:
        paint(ImageDraw.Draw(image))
        image.save(scan)
    return scan


def test_an_open_drawing_in_thin_lines_is_a_picture_and_a_frame_is_none(tmp_path):
    from heocr_proofreader.export import _figures

    def wheel(draw):
        draw.ellipse((300, 400, 700, 800), outline='black', width=5)
        for x, y in ((300, 600), (360, 460), (500, 400), (640, 460), (700, 600), (640, 740), (500, 800), (360, 740)):
            draw.line((500, 600, x, y), fill='black', width=4)

    found = _figures.find(page_of(tmp_path, wheel), [])
    assert [tuple(round(value, 1) for value in box) for box in found] == [(.3, .3, .7, .6)]
    frame = page_of(tmp_path, lambda draw: draw.rectangle((300, 400, 700, 800), outline='black', width=4))
    assert _figures.find(frame, []) == []


def test_an_even_photograph_is_a_picture_but_no_shaded_text_and_no_dark_edge():
    from heocr_proofreader.export import _figures

    def dark(box, lines=()):
        with Image.new('L', (400, 560), 'white') as page:
            ImageDraw.Draw(page).rectangle(box, fill=120)
            return [tuple(round(value, 1) for value in found) for found in _figures._dark(page, lines)]

    assert dark((120, 168, 320, 336)) == [(.3, .3, .8, .6)]
    assert dark((120, 168, 320, 336), [row(f'r{i}', WORDS, .31 + .025 * i, RIGHT, x=(.32, .78)) for i in range(11)]) == []
    assert dark((0, 360, 400, 560)) == []


def test_short_rows_of_a_paragraph_and_a_large_title_beside_a_drawing_are_not_lost():
    beside = [row(f'n{i}', text, .30 + .02 * i, LEFT, x=(.48 - .04 * len(text.split()), .48), paragraph=2)
              for i, text in enumerate(('הרוח נשבה מן הים', 'אל תוך', 'הרחובות הצרים', 'ולא שבה', 'אל הים עוד לעולם.'))]
    title = row('t', 'סוף הקיץ', .26, LEFT, x=(.30, .48), tall=.024, paragraph=1)
    label = row('l', 'גלגל', .50, LEFT, x=(.30, .36), paragraph=3)
    blocks = _benyehuda._page([title, *beside, label], [], [picture(.25, .55, (.05, .60))])
    text = ' '.join(block.text for block in blocks)
    assert 'סוף הקיץ' in text and 'הים אל תוך הרחובות הצרים ולא שבה אל הים' in text
    assert 'גלגל' not in text


def marked_caption():
    return [row(f'c{i}', text, .57 + .015 * i, LEFT, x=(.20, .48), paragraph=5, kind='caption')
            for i, text in enumerate(('השוק הישן ביום חמישי', 'לפני רדת הגשם', 'ואחריו'))]


def test_a_marked_caption_goes_with_its_picture_when_the_other_columns_text_is_nearer():
    right = column('א', RIGHT, steps(.10, 26), 1)
    blocks = _benyehuda._page([*right, *column('ב', LEFT, steps(.10, 6), 2), *marked_caption()], [], [picture(.30, .54, (.15, .80))])
    at = [block.kind for block in blocks].index('figure')
    assert (blocks[at + 1].kind, blocks[at + 1].text) == ('caption', 'השוק הישן ביום חמישי לפני רדת הגשם ואחריו')
    assert sum(block.rows for block in blocks if block.kind == 'text') == 34


def test_the_rows_of_a_caption_whose_picture_was_not_found_are_one_paragraph():
    blocks = _benyehuda._page([*column('א', RIGHT, steps(.1, 4), 1), *marked_caption()], [])
    assert [(block.kind, block.rows) for block in blocks] == [('text', 5), ('caption', 3)]


def test_a_large_quotation_does_not_run_into_the_text_when_a_picture_stands_there():
    above = [row(f'a{i}', f'א{i} {WORDS}', y, RIGHT) for i, y in enumerate(steps(.1, 5))]
    quotation = [row(f'q{i}', 'הגשם ירד על כל הבתים', .21 + .03 * i, RIGHT, tall=.024, paragraph=2) for i in range(2)]
    below = column('ב', RIGHT, steps(.28, 5), 3)
    blocks = _benyehuda._page([*above, *quotation, *below], [], [picture(.20, .27, (.30, .95))])
    assert [block.rows for block in blocks if block.kind == 'text'] == [5, 2, 6]


def unit(picture_first=True, text='תמונה 1 קובץ 1', caption='השוק הישן'):
    pair = [_benyehuda.Blk('figure', text), _benyehuda.Blk('caption', caption)]
    pair = pair if picture_first else pair[::-1]
    pair[1].beside = True
    return pair


def say(*texts):
    return [_benyehuda.Blk('text', text) for text in texts]


@pytest.mark.parametrize('picture_first', (True, False))
@pytest.mark.parametrize('image', (b'', b'jpeg'))
def test_a_picture_and_its_caption_have_two_empty_lines_on_each_side(picture_first, image):
    import re

    blocks = [*say('לפני כן ירד גשם.'), *unit(picture_first), *say('אחר כך יצאה השמש.', 'ושוב ירד גשם.')]
    next(block for block in blocks if block.kind == 'figure').image, size = image, (30, 20)
    next(block for block in blocks if block.kind == 'figure').size = size
    first, second = ('תמונה 1 קובץ 1', 'השוק הישן') if picture_first else ('השוק הישן', 'תמונה 1 קובץ 1')
    assert _benyehuda.text_of(blocks, []) == (f'לפני כן ירד גשם.\n\n\n{first}\n{second}\n\n\nאחר כך יצאה השמש.\n\nושוב ירד גשם.\n')
    body, _ = _benyehuda.document_parts(blocks, [], [])
    paras = re.findall(r'<w:p>.*?</w:p>', body)
    empty = [not re.search(r'<w:t[^>]*>[^<]|<w:drawing', para) for para in paras]
    assert empty == [False, True, True, False, False, True, True, False, False]
    assert 'w:spacing w:after="0"' in paras[3]  # nothing between the picture and its caption


def test_two_pictures_in_a_row_a_page_that_opens_with_one_and_a_caption_without_its_picture():
    assert _benyehuda.text_of([*unit(), *unit(text='תמונה 2 קובץ 1', caption='הנמל'), *say('סוף.')], []) == (
        'תמונה 1 קובץ 1\nהשוק הישן\n\n\nתמונה 2 קובץ 1\nהנמל\n\n\nסוף.\n')
    assert _benyehuda.text_of([*say('ראש.'), _benyehuda.Blk('caption', 'השוק הישן'), *say('סוף.')], []) == 'ראש.\n\nהשוק הישן\n\nסוף.\n'


def test_the_page_says_which_caption_belongs_to_which_picture():
    blocks = _benyehuda._page([*column('א', RIGHT, steps(.10, 26), 1), *column('ב', LEFT, steps(.10, 6), 2), *marked_caption()], [],
                              [picture(.30, .54, (.15, .80))])
    at = [block.kind for block in blocks].index('figure')
    assert [block.beside for block in blocks[at:at + 3]] == [False, True, False]


@pytest.mark.parametrize('image', [b'', b'picture'])
@pytest.mark.parametrize('by,kind', [('draft', 'caption'), ('user', 'text')])
def test_short_line_below_a_picture_stays_with_it_in_word(image, by, kind):
    above = row('a', WORDS, .1, RIGHT)
    under = row('c', 'מבט אל העיר.', .5, RIGHT, x=(.63, .84), paragraph=2, by=by)
    below = row('b', WORDS, .56, RIGHT, paragraph=3, starts=True)
    figure = picture(.2, .49, RIGHT)
    figure.image, figure.size = image, (200, 100)
    blocks = _benyehuda.paragraphs([_benyehuda._page([above, under, below], [], [figure])])
    assert [b.kind for b in blocks] == ['text', 'figure', kind, 'text']
    assert blocks[2].text == under.text
    xml, _ = _benyehuda.document_parts(blocks, [])
    before, blank, blank2, drawing, caption, blank3, blank4, after = xml.split('</w:p>')[:-1]
    assert blank == blank2 == blank3 == blank4 and '<w:r>' not in blank
    assert '<w:keepNext/>' in drawing and '<w:spacing w:after="0"/>' in drawing
    assert '<w:jc w:val="center"/>' in drawing
    assert ('<w:jc w:val="center"/>' in caption) == (kind == 'caption')
    assert ('<w:shd ' in caption) == (kind == 'caption')


def test_uncertain_short_line_keeps_its_place_at_page_breaks():
    line = row('c', 'מעבר להרים', .5, RIGHT, x=(.65, .82), by='user')
    page = _benyehuda._page([line], [], [picture(.2, .49, RIGHT)])
    blocks = _benyehuda.paragraphs([[_benyehuda.Blk('text', WORDS)], page, [_benyehuda.Blk('text', WORDS)]])
    assert [b.text for b in blocks] == [WORDS, '', line.text, WORDS]
    assert _benyehuda._set_apart(blocks) == {1, 3}


def test_explicit_continuation_under_a_picture_stays_in_the_sentence():
    above = row('a', WORDS, .1, RIGHT)
    under = row('c', 'עד הבוקר.', .5, RIGHT, x=(.63, .84), starts=False)
    blocks = _benyehuda._page([above, under], [], [picture(.2, .49, RIGHT)])
    assert shape(blocks) == [('text', WORDS + ' ' + under.text), ('figure', '')]


@pytest.mark.parametrize('size', [(1600, 800), (160, 80)])
def test_picture_width_is_a_share_of_its_own_column_independent_of_resolution(size):
    right = column('א', (.55, .95), steps(.1, 3), 1)
    left = column('ב', LEFT, steps(.1, 5), 2)
    figure = picture(.25, .45, (.65, .85))
    figure.image, figure.size = b'picture', size
    blocks = _benyehuda._page([*right, *left], [], [figure])
    xml, _ = _benyehuda.document_parts(blocks, [])
    width = _benyehuda.MAX_WIDTH // 2
    for name in ('wp:extent', 'a:ext'):
        assert f'<{name} cx="{width}" cy="{width // 2}"' in xml


def test_picture_without_column_evidence_keeps_pixel_size_and_tall_picture_fits():
    assert 'cx="952500" cy="952500"' in _benyehuda._drawing(1, (100, 100))
    assert 'cx="700000" cy="7000000"' in _benyehuda._drawing(1, (200, 2000), .5)


@pytest.mark.parametrize('kind', ['mast', 'touching', 'mosaic', 'shaded', 'grid'])
def test_framed_art_is_distinct_from_an_unread_grid(tmp_path, kind):
    from heocr_proofreader import tables

    frame = Image.new('L', (700, 560), 255)
    pen = ImageDraw.Draw(frame)
    pen.rectangle((0, 0, 699, 559), outline=0, width=6)
    if kind in ('mast', 'touching'):
        pen.polygon([(83, 391), (622, 391), (553, 475), (139, 475)], outline=0, width=8)
        pen.line((340, 17 if kind == 'mast' else 6, 340, 390), fill=0, width=8)
        pen.polygon([(357, 78), (357, 356), (595, 356)], outline=0, width=8)
        pen.polygon([(319, 125), (319, 354), (116, 354)], outline=0, width=8)
    else:
        for y in range(55, 505, 50):
            for x in range(50, 650, 50):
                tone = 105 if kind == 'shaded' else 35 + (17 * (x - 50) + 13 * (y - 55)) % 152
                pen.rectangle((x, y, x + 47, y + 47), fill=tone)
        if kind == 'grid':
            for x in range(50, 651, 50):
                pen.line((x, 55, x, 505), fill=0, width=4)
            for y in range(55, 506, 50):
                pen.line((50, y, 650, y), fill=0, width=4)
    tilted = frame.rotate(2, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=255)
    page = Image.new('L', (1120, 1480), 255)
    page.paste(tilted, ((page.width - tilted.width) // 2, 329))
    scan = tmp_path / 'page.jpg'
    page.save(scan, quality=95)
    with Image.open(scan) as image:
        ruled = tables.find(image)
    assert ruled
    for cut in (False, True):
        figure, = _benyehuda._page_figures(scan, PageText('p'), ruled, cut=cut, straighten=True)
        assert figure.table == (kind not in ('mast', 'mosaic'))
        if cut and not figure.table:
            assert 702 <= figure.size[0] <= 706 and 562 <= figure.size[1] <= 566
    if kind == 'mosaic':
        # A word in a cell is stronger evidence than the tones.
        text = PageText('p', [row('place', 'סכום', .4, (.4, .55))])
        labelled = _benyehuda._page_figures(scan, text, ruled)
        assert labelled and all(f.table for f in labelled)

    if kind in ('mast', 'touching', 'grid'):
        from heocr_proofreader.export import _figures

        labels = [row('a', 'רפרף', .32, (.36, .44)), row('b', 'גלגל', .48, (.58, .66))]
        caption = row('c', 'סירה בנהר', .646, (.41, .59), kind='caption', paragraph=2)
        assert not _figures._framed_drawings(scan, labels, ruled)
        assert not _figures._framed_drawings(scan, [*labels, row('far', 'סירה', .84, (.4, .6), kind='caption')], ruled)
        text = PageText('p', [*labels, caption])
        figures = _benyehuda._page_figures(scan, text, ruled, cut=False)
        if kind == 'mast':
            assert len(figures) == 1 and not figures[0].table
            assert shape(_benyehuda._page(text.lines, [], figures, tables=ruled)) == [('figure', ''), ('caption', 'סירה בנהר')]
            labels[0].tokens[0].by = 'user'
            labels[0].tokens[0].settled_by = 'word'
            figures = _benyehuda._page_figures(scan, text, ruled, cut=False)
        assert figures and all(f.table for f in figures)
