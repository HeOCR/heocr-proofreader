"""The print right under a picture, where a part of it was not read.

A caption is small, often slanted or coloured, and stands close under a photograph. heocr can then lose its rows and give scraps of
them. The rows are found here by their ink, and each is read whole.
"""
from __future__ import annotations

from statistics import median

from heocr_proofreader.deciding._doubt import word_evidence
from heocr_proofreader.export._figures import _areas
from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading._coverage import _components


def _rows(gray, art, area, normal):
    """The rows of print that begin right under a picture and follow each other closely: boxes in parts of the page."""
    import numpy as np

    width, height = gray.size
    size = normal * height
    left, _, right, bottom = area
    left, right = max(0, left / art.shape[1] * width - size), min(width, (right + 1) / art.shape[1] * width + size)
    top = (bottom + 1) / art.shape[0] * height
    end = min(height, top + 14 * size)
    if end - top < size:
        return []
    with gray.crop((round(left), round(top), round(right), round(end))) as crop:
        marks = [(a + round(left), b + round(top), c + round(left), d + round(top)) for (a, b, c, d), ink in _components(crop)
                 if ink >= 3 and .25 * size < d - b < 1.6 * size and c - a < 4 * size]
    if not marks:
        return []
    ink = np.zeros(height + 1, int)
    for _, b, _, d in marks:
        ink[b:d] += 1
    edges = np.flatnonzero(np.diff(ink >= max(3, .12 * ink.max()), prepend=False, append=False))
    rows, last = [], top
    for a, b in zip(edges[::2], edges[1::2]):
        if a - last > 1.3 * size:
            break
        last = b
        own = [mark for mark in marks if a <= (mark[1] + mark[3]) / 2 <= b]
        if not .3 * size < b - a < 1.7 * size:
            return []  # rows that run into each other, or two columns that do not stand level
        rows.append((min(m[0] for m in own) / width, min(m[1] for m in own) / height,
                     max(m[2] for m in own) / width, max(m[3] for m in own) / height))
    return rows


def _known(text):
    """How many letters of a text stand in words that are known."""
    return sum(sum(map(str.isalpha, word)) for word in text.split() if sum(map(str.isalpha, word)) > 1 and not word_evidence(word))


def under_pictures(lines, image, art, read):
    """The lines, with the rows under a picture read once more when a piece of them has no words. They stay as they were unless more
    known words are found. ``read`` reads crops of the page."""
    placed = [line for line in lines if line.box and line.words]
    if not art.any() or len(placed) < 3 or all(line.words for line in lines if line.box):
        return lines
    normal = median(line.box[3] - line.box[1] for line in placed)
    with image.convert('L') as gray:
        for area in _areas(art):
            rows = _rows(gray, art, area, normal)
            if not rows:
                continue
            band = min(r[0] for r in rows), rows[0][1], max(r[2] for r in rows), rows[-1][3]
            inside = [line for line in lines if line.box and band[1] - .5 * normal < (line.box[1] + line.box[3]) / 2 < band[3] + .5 * normal
                      and min(line.box[2], band[2]) - max(line.box[0], band[0]) > .5 * (line.box[2] - line.box[0])]
            if not inside or all(line.words for line in inside):
                continue
            answers = read(gray, rows)
            if len(answers) != len(rows) or not all(any(map(str.isalpha, text)) for text in answers):
                continue
            if sum(map(_known, answers)) <= sum(_known(line.text) for line in inside):
                continue
            at = next(i for i, line in enumerate(lines) if any(line is other for other in inside))
            after = [line for line in lines[at:] if not any(line is other for other in inside)]
            lines = [*lines[:at], *(Line([Word(word) for word in text.split()], box=box) for text, box in zip(answers, rows)), *after]
    return lines
