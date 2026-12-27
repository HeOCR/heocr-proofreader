import random

import pytest
from PIL import Image, ImageDraw

from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading._apart import pictures
from heocr_proofreader.reading._sideways import credits_beside, put_beside, sideways

WIDE, HIGH = 1000, 1400


def bars(draw, rng, left, top, right, tall, gap):
    """A row of drawn letters."""
    while left < right - tall:
        draw.rectangle((left, top, left + round(.7 * tall), top + tall), fill=(20, 20, 20))
        left += round(.7 * tall) + rng.choice(gap)


def page(up=True, strip=True):
    rng = random.Random(1)
    image, lines = Image.new('RGB', (WIDE, HIGH), 'white'), []
    draw = ImageDraw.Draw(image)
    for left, right in ((560, 920), (80, 440)):
        for i in range(30):
            top = 120 + 36 * i
            bars(draw, rng, left, top, right, 16, (4, 4, 14))
            lines.append(Line([Word(word) for word in 'הסירה חזרה אל הנמל'.split()], box=(left / WIDE, top / HIGH, right / WIDE, (top + 18) / HIGH), paragraph=i // 10))
    if strip:
        with Image.new('RGB', (560, 34), 'white') as row:
            ImageDraw.Draw(row).rectangle((0, 0, 4, 4), fill=(150, 110, 20))  # the end of the row, at its left
            for at in range(8, 548, 26):
                ImageDraw.Draw(row).rectangle((at, 0, at + 19, 33), fill=(150, 110, 20))
            with row.rotate(90 if up else -90, expand=True) as turned:
                image.paste(turned, (483, 300))
        lines.insert(30, Line([Word('ב')], box=(.485, .3, .515, .32)))  # what the page reading makes of it
    return image, lines


def reader(crops):
    """Reads a crop that is upright: the small mark stands at the top left of the row."""
    out = []
    for crop in crops:
        gray = crop.convert('L')
        box = gray.point([255 if value < 128 else 0 for value in range(256)]).getbbox()
        corner = gray.crop((box[0], box[1], box[0] + 6, box[1] + 34))
        dark = sum(corner.histogram()[:128])
        out.append('הנערה ראתה את הסירה' if gray.width > gray.height and dark < 40 and corner.getpixel((2, 2)) < 128 else 'שLIEI8 tUA')
    return out


@pytest.mark.parametrize('up', [True, False])
def test_a_quotation_on_its_side_is_a_paragraph_of_its_own(up):
    image, lines = page(up)
    strips = sideways(lines, image, reader)
    (strip,), = strips
    assert strip.text == 'הנערה ראתה את הסירה' and len(lines) == 60 and all(line.text != 'ב' for line in lines)
    tops = [word.box[1] for word in strip.words]
    assert tops == sorted(tops, reverse=not up)
    put_beside(lines, strips)
    at = next(i for i, line in enumerate(lines) if line is strip)
    assert at == 20 and [line.paragraph for line in lines[18:23]] == [1, 1, 2, 3, 3]  # not after the last row, which can go on


def test_a_page_without_sideways_type_stays_as_it_is():
    image, lines = page(strip=False)
    assert sideways(lines, image, reader) == [] and len(lines) == 60
    image, lines = page()  # nothing that can be read: the lines stay too
    assert sideways(lines, image, lambda crops: ['שLIEI8 tUA'] * len(crops)) == [] and len(lines) == 61
    assert sideways(lines, image, None) == [] and len(lines) == 61


@pytest.mark.parametrize('up', [True, False])
def test_two_rows_on_their_side_are_one_paragraph(up):
    image, lines = page(up, strip=False)
    with page(up)[0] as one, one.crop((483, 300, 517, 860)) as row:
        image.paste('white', (440, 290, 560, 870))
        image.paste(row, (462, 300))
        image.paste(row, (504, 300))
    answers = {}

    def recognize(crops):
        told = reader(crops)
        for at, text in enumerate(told):  # each row says something else
            if text.startswith('הנערה'):
                answers[at] = told[at] = ('הנערה ראתה את', 'הסירה ליד הגשר')[len(answers)]
        return told

    strips = sideways(lines, image, recognize)
    (first, second), = strips
    assert (first.box[0] < second.box[0]) == up
    put_beside(lines, strips)
    at = next(i for i, line in enumerate(lines) if line is first)
    assert lines[at + 1] is second and first.paragraph == second.paragraph and len(lines) == 62
    assert {line.paragraph for line in (*lines[:at], *lines[at + 2:])}.isdisjoint({first.paragraph})


def test_it_stands_after_the_end_of_a_sentence():
    image, lines = page()
    lines[9].words[-1].text += '.'
    strips = sideways(lines, image, reader)
    put_beside(lines, strips)
    assert lines[10] is strips[0][0]


def with_a_photograph(up=True):
    """A dark picture in the left column with a caption under it, and small letters on their side along its right edge."""
    image, lines = page(strip=False)
    draw = ImageDraw.Draw(image)
    draw.rectangle((60, 110, 460, 700), fill='white')
    draw.rectangle((80, 120, 400, 520), fill=(60, 50, 40))
    lines[:] = [line for line in lines if not (line.box[0] < .3 and line.box[1] < .5)]
    with Image.new('RGB', (200, 10), 'white') as row:
        ImageDraw.Draw(row).rectangle((0, 0, 2, 2), fill=(20, 60, 90))  # the end of the row, at its left
        for at in range(5, 195, 10):
            ImageDraw.Draw(row).rectangle((at, 0, at + 6, 9), fill=(20, 60, 90))
        with row.rotate(90 if up else -90, expand=True) as turned:
            image.paste(turned, (410, 130))
    return image, lines


def credit(crops):
    """Reads a crop that is upright and large enough: the small mark stands at the top left of the row."""
    out = []
    for crop in crops:
        gray = crop.convert('L')
        box = gray.point([255 if value < 128 else 0 for value in range(256)]).getbbox()
        mark = gray.crop((box[0], box[1], box[0] + 6, box[3]))
        upright = mark.getpixel((3, 3)) < 128 and mark.getpixel((3, mark.height - 4)) > 128
        out.append('צילום: דנה הלוי' if gray.width > gray.height and box[3] - box[1] >= 24 and upright else '5 0 8 טס x 0')
    return out


@pytest.mark.parametrize('up', [True, False])
def test_the_name_of_a_photographer_is_a_caption_after_the_caption_of_the_picture(up):
    image, lines = with_a_photograph(up)
    art = pictures(image)
    strips = credits_beside(lines, image, credit, art)
    (strip,), = strips
    assert (strip.text, strip.kind) == ('צילום: דנה הלוי', 'caption') and .4 < strip.box[0] < strip.box[2] < .43
    under = Line([Word('הנמל'), Word('בערב')], box=(.1, .385, .4, .4), kind='caption', paragraph=9)
    lines.insert(12, under)  # as the layout leaves it, inside the text
    put_beside(lines, strips, art)
    assert lines[13] is strip and strip.paragraph not in (under.paragraph, lines[14].paragraph)


def test_a_picture_without_a_name_beside_it_stays_as_it_is():
    image, lines = with_a_photograph()
    before = list(lines)
    art = pictures(image)
    assert credits_beside(lines, image, lambda crops: ['5 0 8 טס x 0'] * len(crops), art) == [] and lines == before
    assert credits_beside(lines, image, None, art) == [] == credits_beside(lines, image, credit, None)
    ImageDraw.Draw(image).rectangle((405, 120, 425, 340), fill='white')
    assert credits_beside(lines, image, credit, art) == []
