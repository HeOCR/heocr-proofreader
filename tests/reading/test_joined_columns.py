"""A row read straight across two columns must not break their order. The text is invented."""
from PIL import Image, ImageDraw

from heocr_proofreader import reading
from heocr_proofreader.model import Line, Word

W, H = 1000, 1500
RIGHT, LEFT = (.515, .92), (.08, .495)


def row(text, box):
    return Line([Word(word) for word in text.split()], box=box)


def scan_and_rows(joined, bridge=False):
    scan = Image.new('L', (W, H), 236)
    draw = ImageDraw.Draw(scan)
    lines = []
    for side, (x0, x1) in (('ימין', RIGHT), ('שמאל', LEFT)):
        for i in range(18):
            y = .15 + i * .03
            for x in range(round(x0 * W), round(x1 * W) - 14, 22):
                draw.rectangle((x, y * H + 5, x + 13, y * H + 25), outline=25, width=4)
            lines.append(row(f'בצד {side} נכתבה השורה {i}', (x0, y, x1, y + .022)))
    if bridge:
        draw.rectangle((490, (.15 + joined * .03) * H + 10, 520, (.15 + joined * .03) * H + 16), fill=25)
    halves = lines[joined].text, lines[joined + 18].text
    lines[joined:joined+1] = [row(' '.join(halves), (LEFT[0], lines[joined].box[1], RIGHT[1], lines[joined].box[3]))]
    del lines[joined + 18]
    return scan, lines, halves


def test_the_row_is_parted_and_the_right_column_comes_first():
    scan, lines, halves = scan_and_rows(8)
    out = reading.layout(lines, scan, recognize=lambda crops: list(halves)[:len(crops)] if len(crops) == 2 else [])
    assert [line.text for line in out] == [f'בצד {side} נכתבה השורה {i}' for side in ('ימין', 'שמאל') for i in range(18)]


def test_a_row_that_really_crosses_the_page_stays_whole():
    for scan, lines, answers in ((*scan_and_rows(8, bridge=True)[:2], ('א', 'ב')), (*scan_and_rows(8)[:2], ('', ''))):
        whole = lines[8]
        out = reading.layout(lines, scan, recognize=lambda crops: list(answers)[:len(crops)])
        assert any(line is whole for line in out) and len(out) == 35
