"""A band rebuild that would lose words keeps what OCR read (a tilted page whose rows run into one band)."""

import threading

from PIL import Image

from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading._coverage import _rebuild_bands


def _bands(n):
    return [(0.1, 0.04 + 0.075 * i, 0.9, 0.04 + 0.075 * i + 0.07) for i in range(n)]


def _line(i, part):
    top = 0.04 + 0.075 * i
    box = (0.1, top, 0.5, top + 0.05) if part == 0 else (0.5, top, 0.9, top + 0.05)
    return Line([Word(f"w{i}{part}{k}", box) for k in range(5)], box=box)


def test_a_rebuild_that_loses_words_keeps_the_ocr_lines():
    image = Image.new("L", (1000, 1000), 255)
    bands = _bands(12)
    lines = [_line(i, p) for i in range(12) for p in (0, 1)]
    before = [line.words for line in lines]
    answers = lambda crops: ["אבג"] * len(crops)  # one short word where each band has ten
    assert _rebuild_bands(image, lines, bands, answers, threading.Event()) == []
    assert [line.words for line in lines] == before


def test_a_rebuild_that_keeps_words_replaces_the_fragments():
    image = Image.new("L", (1000, 1000), 255)
    bands = _bands(12)
    lines = [_line(i, p) for i in range(12) for p in (0, 1)]
    answers = lambda crops: ["אבג דהו זחט יכל מנס עפצ קרש תאב גדה וזח"] * len(crops)
    assert _rebuild_bands(image, lines, bands, answers, threading.Event()) == bands
    assert len(lines) == 12
