"""Light words printed on a dark box, as a magazine opens a column or names a section.

The readers take dark letters on light paper, so the reading gets a copy of the scan in which such a box is turned round. The
Ben-Yehuda export gives the words in it as bold. Nothing here changes the scan itself.
"""
from __future__ import annotations

import tempfile
from contextlib import contextmanager
from pathlib import Path

_WIDTH = 1200  # the page is looked at at this width


def _longest(marks) -> tuple[int, int]:
    """The longest unbroken run of true values: its start and its end."""
    best, start = (0, 0), None
    for at, mark in enumerate([*marks, False]):
        if mark and start is None:
            start = at
        elif not mark and start is not None:
            best, start = max(best, (start, at), key=lambda run: run[1] - run[0]), None
    return best


def find(image) -> list[tuple[float, float, float, float]]:
    """The dark boxes with light words in them, from 0 to 1 of the page, from the top down."""
    import numpy as np
    from PIL import Image

    from heocr_proofreader.export._figures import _areas

    with image.convert('L') as gray:
        if gray.width > _WIDTH:
            gray = gray.resize((_WIDTH, max(1, round(gray.height * _WIDTH / gray.width))), Image.BILINEAR)
        pixels = np.asarray(gray, dtype=np.int16)
    height, width = pixels.shape
    paper = np.percentile(pixels, 85)
    if paper < 150:
        return []
    dark = pixels < .62 * paper
    boxes = []
    for left, top, right, bottom in _areas(dark):
        if right - left < .03 * width or not .008 * height <= bottom - top <= .08 * height:
            continue
        # Letters beside the box can touch it, so it is taken from where its own upper and lower edges run.
        area = dark[top:bottom + 1, left:right + 1]
        first, last = _longest(area.mean(axis=1) >= .4)
        if last - first < 10:
            continue
        rim = max(2, (last - first) // 12)
        start, end = _longest((area[first:first + rim].mean(axis=0) >= .5) & (area[last - rim:last].mean(axis=0) >= .5))
        box = left + start, top + first, left + end, top + last
        w, h = end - start, last - first
        if w < 1.2 * h or w < .03 * width:
            continue
        inside, solid = pixels[box[1]:box[3], box[0]:box[2]], dark[box[1]:box[3], box[0]:box[2]]
        if not .45 <= solid.mean() <= .93 or inside[solid].std() > 26:
            continue  # a rule or a bar without words, or a part of a photograph
        light = inside > (np.median(inside[solid]) + paper) / 2
        # Letters: several light shapes, nearly all of one height, standing clear of the rim.
        shapes = [(c - a + 1, d - b + 1) for a, b, c, d in _areas(light) if b > 0 and d < h - 1]
        tall = max((tall for _, tall in shapes), default=0)
        letters = [shape for shape in shapes if shape[1] >= .55 * tall and shape[0] <= 2.5 * tall]
        if tall < 6 or len(letters) < 3 or sum(a * b for a, b in letters) < .08 * w * h:
            continue
        boxes.append((box[0] / width, box[1] / height, box[2] / width, box[3] / height))
    return sorted(boxes, key=lambda box: box[1])


def turned(image, boxes):
    """A copy of the page with dark letters on light paper in these boxes too."""
    from PIL import ImageOps

    page = image.convert('RGB')
    paper = []
    for channel in page.split():
        seen = 0
        for value, count in enumerate(channel.histogram()):
            seen += count
            if seen >= .85 * page.width * page.height:
                break
        paper.append(value)
    rim = max(1, round(page.width / 800))
    for x0, y0, x1, y1 in boxes:
        box = round(x0 * page.width), round(y0 * page.height), round(x1 * page.width), round(y1 * page.height)
        inner = box[0] + rim, box[1] + rim, box[2] - rim, box[3] - rim
        with page.crop(inner) as piece, piece.convert('L') as gray:
            words = ImageOps.autocontrast(ImageOps.invert(gray), cutoff=(1, 40))
        page.paste(tuple(paper), (box[0] - 2 * rim, box[1] - 2 * rim, box[2] + 2 * rim, box[3] + 2 * rim))  # with the soft edge round it
        page.paste(ImageOps.colorize(words, 'black', tuple(paper)), inner[:2])
    return page


@contextmanager
def readable(scan: Path):
    """The scan to read: the page's own, or for a page with such boxes a copy that is gone afterwards."""
    from PIL import Image

    try:
        with Image.open(scan) as image:
            boxes = find(image)
            page = turned(image, boxes) if boxes else None
            dpi = image.info.get('dpi')
    except OSError:  # the reading itself says what is wrong with it
        page = None
    if page is None:
        yield scan
        return
    with tempfile.TemporaryDirectory(prefix='heocr-page-', ignore_cleanup_errors=True) as folder, page:
        copy = Path(folder) / 'scan.png'
        page.save(copy, **({'dpi': dpi} if dpi else {}))
        yield copy
