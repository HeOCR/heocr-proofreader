"""Pictures of a page for the Ben-Yehuda export: where they are on the scan, and the pictures cut out of it.

The reader gives lines of text only, so a picture is found as what is left on the page once the text lines are taken away:
a large, connected area of ink (a photograph, a drawing, a map). A caption (a line of kind ``caption``) next to it goes
with it. Nothing here reads the picture; it is only cut out and placed.
"""
from __future__ import annotations

import io
from collections import deque
from pathlib import Path

MAX_SIDE = 1600  # the longest side of a picture in the file, in pixels
_WIDTH = 400  # the page is looked at at this width


def find(scan: Path, lines) -> list[tuple[float, float, float, float]]:
    """The boxes (0 to 1 of the page) of the pictures on the scan, top to bottom."""
    import numpy as np
    from PIL import Image, ImageFilter

    with Image.open(scan) as opened:
        gray = opened.convert('L')
    scale = min(1.0, _WIDTH / gray.width)
    if scale < 1:
        gray = gray.resize((_WIDTH, max(1, round(gray.height * scale))), Image.BILINEAR)
    width, height = gray.size
    with gray.filter(ImageFilter.BoxBlur(8)) as background:
        paper = np.asarray(background, dtype=np.int16)
    pixels = np.asarray(gray, dtype=np.int16)
    ink = (pixels < 215) & (paper - pixels > 25)
    for line in lines:
        if line.box:
            x0, y0, x1, y1 = line.box
            ink[max(0, int(y0 * height) - 2):int(y1 * height) + 3, max(0, int(x0 * width) - 2):int(x1 * width) + 3] = False
    with Image.fromarray((ink * 255).astype('uint8')).filter(ImageFilter.MaxFilter(9)) as grown:
        joined = np.asarray(grown) > 0
    seen = np.zeros_like(joined)
    boxes = []
    for y, x in zip(*np.nonzero(joined)):
        if seen[y, x]:
            continue
        seen[y, x] = True
        queue, left, top, right, bottom = deque([(y, x)]), x, y, x, y
        while queue:
            cy, cx = queue.popleft()
            left, right, top, bottom = min(left, cx), max(right, cx), min(top, cy), max(bottom, cy)
            for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                if 0 <= ny < height and 0 <= nx < width and joined[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    queue.append((ny, nx))
        w, h = right - left + 1 - 8, bottom - top + 1 - 8  # the growing gave 4 pixels on each side
        if w < .15 * width or h < .08 * height or (w > .95 * width and h > .95 * height):
            continue
        area = ink[top + 4:bottom - 3, left + 4:right - 3] if w > 0 and h > 0 else ink[:0, :0]
        if not area.size:
            continue
        # text the reader missed has rows of ink with white between them; a picture is ink nearly throughout
        gaps = (area.mean(axis=1) < .02).mean()
        if area.mean() >= .15 and gaps <= .15:
            boxes.append(((left + 4) / width, (top + 4) / height, (right - 3) / width, (bottom - 3) / height))
    return sorted(boxes, key=lambda box: box[1])


def crop(scan: Path, box) -> tuple[bytes, tuple[int, int]]:
    """The picture as JPEG bytes and its size in pixels."""
    from PIL import Image

    with Image.open(scan) as opened:
        w, h = opened.size
        margin = .005
        x0, y0, x1, y1 = box
        piece = opened.convert('RGB').crop((max(0, round((x0 - margin) * w)), max(0, round((y0 - margin) * h)),
                                            min(w, round((x1 + margin) * w)), min(h, round((y1 + margin) * h))))
    if max(piece.size) > MAX_SIDE:
        piece.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    piece.save(out, format='JPEG', quality=85)
    return out.getvalue(), piece.size
