"""Ink that should and should not ask the proofreader for attention."""

import random
from threading import Event

from PIL import Image, ImageDraw

from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading._coverage import recover


def engraving(draw, left, top, width, height):
    right, bottom = left + width, top + height
    draw.ellipse((left, top, right, bottom), outline=35, width=3)
    # A connected silhouette and detached engraving strokes on both sides.
    mid_x, mid_y = (left + right)//2, (top + bottom)//2
    draw.line((left, mid_y, right, mid_y), fill=30, width=3)
    draw.ellipse((mid_x-44, top+55, mid_x+44, bottom-55), fill=80)
    for y in range(top + height//3, bottom - height//3, 14):
        for x in (*range(left+34, mid_x-54, 9), *range(mid_x+54, right-34, 9)):
            draw.line((x, y + (x % 3), x + 3, y + 7 + (x % 3)), fill=20, width=2)


def letters(draw, x, y):
    for offset in (0, 10, 20, 32, 42, 55, 67, 78, 93, 105, 117):
        left = x + offset
        draw.line((left, y, left, y + 10, left+5, y+10), fill=25, width=2)


def test_engraving_does_not_make_review_marks():
    with Image.new('L', (640, 880), 244) as scan:
        engraving(ImageDraw.Draw(scan), 96, 120, 448, 585)
        lines = []
        crops = []
        recover(scan, lines, lambda batch: crops.extend(batch) or [], Event())
    assert not crops and not lines


def test_dark_facing_edge_and_clipped_fragments_do_not_make_review_marks():
    with Image.new('L', (640, 880), 244) as scan:
        draw = ImageDraw.Draw(scan)
        draw.rectangle((0, 25, 9, 845), fill=32)
        for y in range(50, 840, 22):
            for x in (15, 24, 32, 40):
                draw.line((x, y, x, y+9), fill=40, width=2)
            draw.line((0, y+4, 16, y+4), fill=40, width=2)
        lines = []
        crops = []
        recover(scan, lines, lambda batch: crops.extend(batch) or [], Event())
    assert not crops and not lines


def test_dirt_is_not_a_row_of_letters():
    rng = random.Random(780)
    with Image.new('L', (640, 880), 241) as scan:
        draw = ImageDraw.Draw(scan)
        for y in range(90, 780, 26):
            x = rng.randrange(55, 470)
            for i in range(5):
                px = x + i * rng.randrange(6, 11)
                py = y + rng.randrange(-3, 4)
                draw.ellipse((px, py, px+rng.randrange(1, 4), py+rng.randrange(2, 5)), fill=65)
        lines = []
        crops = []
        recover(scan, lines, lambda batch: crops.extend(batch) or [], Event())
    assert not crops and not lines


def test_lost_paragraph_next_to_picture_is_retried_and_becomes_one_review_mark():
    with Image.new('L', (700, 880), 244) as scan:
        draw = ImageDraw.Draw(scan)
        engraving(draw, 66, 165, 323, 535)
        for y in (310, 331, 352, 373):
            letters(draw, 450, y)
            letters(draw, 575, y)
        calls = []
        lines = [Line([Word('פתיחה')], box=(.64, .20, .96, .217))]

        def unread(crops):
            calls.extend(crop.size for crop in crops)
            return [''] * len(crops)

        recover(scan, lines, unread, Event())
    assert len(calls) == 4
    unread_lines = [line for line in lines if not line.words]
    assert len(unread_lines) == 1
    x0, y0, x1, y1 = unread_lines[0].box
    assert .63 < x0 < .65 and x1 > .98
    assert .35 < y0 < .36 and y1 > .43


def test_intact_letters_of_a_row_touching_edge_are_still_retried():
    with Image.new('L', (500, 640), 244) as scan:
        draw = ImageDraw.Draw(scan)
        letters(draw, -3, 212)
        letters(draw, 122, 212)
        lines = []
        recover(scan, lines, lambda batch: ['סירה קטנה'] * len(batch), Event())
    assert len(lines) == 1 and lines[0].text == 'סירה קטנה'
    assert lines[0].box[0] > 0


def test_close_rows_are_not_coalesced_through_readable_text():
    with Image.new('L', (500, 640), 244) as scan:
        draw = ImageDraw.Draw(scan)
        letters(draw, 180, 202)
        letters(draw, 180, 217)
        letters(draw, 180, 232)
        lines = [Line([Word('טקסט')], box=(.35, .337, .65, .358))]
        recover(scan, lines, lambda batch: [''] * len(batch), Event())
    assert [line.text for line in lines] == ['', 'טקסט', '']
