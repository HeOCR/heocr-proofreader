from PIL import Image

from heocr_proofreader import reading
from heocr_proofreader.model import Line, Word


def printed(text, y, left=.15, right=.87, height=.022):
    return Line([Word(word) for word in text.split()], box=(left, y, right, y + height))


def prose(top, spacing=.030):
    return [
        printed(text, top + i * spacing)
        for i, text in enumerate((
            'עכשיו נספר איך הגיעה הסירה אל הרציף',
            'לפתע הופיע ענן קטן מעל לראש התורן',
            'לפני שקיעה אספנו את כל החבלים',
        ))
    ]


def kinds(lines):
    with Image.new('L', (500, 700), 'white') as scan:
        return [line.kind for line in reading.layout(lines, scan)]


def test_prose_can_start_at_the_top_even_with_wide_line_spacing():
    first = printed('הרוח דממה.', .025, left=.65)
    assert kinds([first, *prose(.095, spacing=.070)]) == ['text'] * 4


def test_short_running_head_stands_apart_from_the_body():
    head = printed('מכתבים מהחוף', .045, left=.38, right=.62, height=.018)
    assert kinds([head, *prose(.115)]) == ['running_head', 'text', 'text', 'text']


def test_larger_centered_heading_can_start_at_the_top():
    heading = printed('מכתב ראשון', .03, left=.32, right=.68, height=.038)
    assert kinds([heading, *prose(.100)]) == ['heading', 'text', 'text', 'text']


def test_verse_can_start_at_the_top():
    lines = [
        printed(text, .035 + i * .030, left=left, right=.74)
        for i, (text, left) in enumerate((
            ('הסירה ישנה', .49), ('הרוח תועה לאטה', .45), ('ורק אור אחד', .51), ('משיב לה', .57),
        ))
    ]
    assert kinds(lines) == ['verse'] * 4


def test_repeated_margin_text_ignores_page_numbers_and_small_ocr_differences():
    reader = reading.Heocr()
    with Image.new('L', (500, 700), 'white') as scan:
        for page, head, expected in (
            ('p0001', 'מכתבים מן החוף 12', 'text'),
            ('p0001', 'מכתבים מן החוף 12', 'text'),
            ('p0002', 'מכתבים מן החופ 13', 'running_head'),
        ):
            lines = [printed(head, .050, left=.32, right=.65), *prose(.080)]
            reader._layout(page, lines, scan)
            assert lines[0].kind == expected


def test_doubtful_footnotes_and_page_numbers_stay_in_body():
    # Small print and numeric text near the edge need independent evidence.
    lines = [
        *prose(.775),
        printed('עוד משפט קטן בלי סימן', .865, height=.017),
        printed('12', .895, left=.83),
        printed('יש כאן עוד שורה', .925),
    ]
    assert kinds(lines) == ['text'] * 6
