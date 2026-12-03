"""Measure verse classification on invented scans with known text and line boxes."""

from collections import Counter
from random import Random

import pytest
from PIL import Image, ImageDraw, ImageFont

from heocr_proofreader import reading
from heocr_proofreader.model import Line, Word


LAYOUTS = ('two columns', 'three columns', 'around a picture', 'newspaper',
           'single verse', 'verse in halves', 'play', 'list')
WORDS = ('חלון', 'קטן', 'רוח', 'סירות', 'מכתב', 'בוקר', 'מקום', 'מים',
         'אור', 'צל', 'גבעה', 'פרח', 'דרך', 'יער', 'גשר', 'קול')


def invented_page(style, variant, scan):
    rng = Random(variant)
    step = .027 + .002 * variant
    top = .16 + .010 * variant
    lines, expected = [], []
    font = ImageFont.load_default(size=18)

    def put(left, right, row, kind='text', prefix='', shift=0):
        y = top + step * row + shift
        words = rng.choices(WORDS, k=max(2, round((right - left) * 31)))
        text = ' '.join([prefix, *words]).lstrip()
        box = (left, y, right, y + .68 * step)
        lines.append(Line([Word(word) for word in text.split()], box=box))
        expected.append(kind)
        x0, y0, x1, y1 = (round(value * size) for value, size in zip(box, scan.size * 2))
        # Paint glyphs into the truth box so the normal layout pass sees ink.
        left, top_ink, right, bottom = font.getbbox(text)
        with Image.new('L', (right - left, bottom - top_ink), 255) as ink:
            ImageDraw.Draw(ink).text((-left, -top_ink), text, fill=15, font=font)
            with ink.resize((x1 - x0, y1 - y0)) as fitted:
                scan.paste(fitted, (x0, y0))

    def prose(left, right, rows, *, offset=0, ragged=False):
        width = right - left
        for row in rows:
            indent = .06 * width if row % 6 == 0 else 0
            if row % 6 == 5:
                end = rng.uniform(.25, .56) * width
            elif ragged:
                end = rng.uniform(0, .24) * width
            else:
                end = rng.uniform(0, .025) * width
            put(left + end, right - indent - rng.uniform(0, .004), row, shift=offset)

    if style == 'two columns':
        prose(.53, .93, range(16), offset=.002 * variant)
        prose(.08, .46, range(17))
    elif style == 'three columns':
        for x in (.67, .36, .05):
            prose(x, x + .24, range(16), offset=rng.uniform(0, .016))
    elif style == 'around a picture':
        prose(.08, .90, range(3))
        x0, x1 = .30 + .025 * variant, .72 - .013 * variant
        draw = ImageDraw.Draw(scan)
        box = (round(x0 * scan.width), round((top + 3 * step) * scan.height),
               round(x1 * scan.width), round((top + 12 * step) * scan.height))
        draw.rectangle(box, fill=180, outline=75, width=2)
        draw.ellipse(box, outline=100, width=5)
        prose(x1 + .035, .91, range(3, 12), ragged=True)
        prose(.06, x0 - .035, range(3, 12), offset=.014, ragged=True)
        prose(.08, .90, range(12, 17))
    elif style == 'newspaper':
        columns = ((.73, .95), (.47, .69), (.25, .43), (.05, .21))
        for i, (left, right) in enumerate(columns[:2 + variant % 3]):
            prose(left, right, range(i % 2, 18 - i % 3),
                  offset=.004 * i + .002 * variant, ragged=(i + variant) % 2 == 0)
    elif style == 'single verse':
        widths = [.23, .40, .31, .45, .27, .37, .26, .42, .33, .25]
        rng.shuffle(widths)
        for row, width in enumerate(widths):
            width *= 1 + .11 * variant
            right = .70 + .04 * variant if variant % 2 == 0 else .50 + width / 2
            put(right - width, right, row + row // 5, 'verse')
    elif style == 'verse in halves':
        left_end, right_start = .41 + .031 * variant, .51 + .031 * variant
        for row in range(12):
            left_width = (.17, .29, .23, .32, .18, .26)[(row + variant) % 6]
            right_width = (.32, .24, .29, .16, .25, .20)[(row + 2 * variant) % 6]
            nudge = rng.uniform(-.006, .006)
            put(right_start + nudge, right_start + nudge + right_width, row, 'verse',
                shift=rng.uniform(-.004, .004))
            put(left_end + nudge - left_width, left_end + nudge, row, 'verse')
    elif style == 'play':
        for row in range(14):
            speaker = ('טל:', 'גפן:', 'ניצן:')[row % 3]
            put(.74, .91, row, prefix=speaker)
            put(.17 + rng.uniform(0, .20), .63, row)
    else:
        for row in range(14):
            marker = f'{row + 1}.' if variant % 2 == 0 else '•'
            put(.79 - rng.uniform(.17, .40), .79, row, prefix=marker)
    return lines, expected


def classify_page(style, variant, classify=reading.layout):
    with Image.new('L', (650, 900), 248) as scan:
        lines, expected = invented_page(style, variant, scan)
        # Alternate between column-by-column and geometric OCR ordering.
        order = range(len(lines))
        if variant % 2:
            order = sorted(order, key=lambda i: (lines[i].box[1], -lines[i].box[2]))
        ordered = [lines[i] for i in order]
        classify(ordered, scan)
    return Counter((expected[i], lines[i].kind) for i in order)


@pytest.mark.parametrize('style', LAYOUTS)
@pytest.mark.parametrize('variant', range(5))
def test_verse_classification(style, variant):
    counts = classify_page(style, variant)
    assert counts['text', 'verse'] == 0
    expected_verse = sum(n for (expected, _), n in counts.items() if expected == 'verse')
    assert counts['verse', 'verse'] >= .95 * expected_verse


if __name__ == '__main__':
    for style in LAYOUTS:
        counts = sum((classify_page(style, variant) for variant in range(5)), Counter())
        print(style, dict(counts))
