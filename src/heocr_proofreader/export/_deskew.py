"""Straighten a rectangular illustration only when its four outer edges agree."""
from __future__ import annotations

import math


def _edge(ink, far):
    """Fit the first ink from one side. Ignore the corners, where the neighbouring side can be the first ink."""
    import numpy as np

    height, width = ink.shape
    x = np.arange(width // 6, width - width // 6)
    band = (ink[::-1] if far else ink)[:height // 5, x]
    y = band.argmax(axis=0)
    valid = band.any(axis=0) & (y > 1)
    if valid.mean() < .76:
        return None
    if far:
        y = height - 1 - y
    # Estimate the line from distant groups of actual ink. A gap can be
    # blank or expose a stroke deeper inside the picture.
    n = len(x) // 4
    ends = []
    for section in (slice(None, n), slice(-n, None)):
        use = valid[section]
        if use.mean() < .55:
            return None
        ends.append((np.median(x[section][use]), np.median(y[section][use])))
    (x0, y0), (x1, y1) = ends
    slope = (y1 - y0) / (x1 - x0)
    intercept = np.median((y - slope * x)[valid])
    good = valid & (abs(y - slope * x - intercept) <= 1.5)
    if good.mean() < .76 or min(good[:n].mean(), good[-n:].mean()) < .55:
        return None
    x, y = x[good] + .5, y[good] + .5
    dx = x - x.mean()
    slope = (dx * (y - y.mean())).sum() / (dx * dx).sum()
    if (abs(y - y.mean() - slope * dx) <= 1).mean() < .97:
        return None
    return math.atan(slope), x.mean(), y.mean()


def straighten(piece):
    """Return a single bicubic sampling of the original, or None to use the ordinary crop unchanged."""
    import numpy as np
    from PIL import Image

    w, h = piece.size
    if min(w, h) < 140 or max(w, h) < 320:
        return None
    ink = np.asarray(piece.convert('L')) < 175
    sides = [_edge(view, far) for view in (ink, ink.T) for far in (False, True)]
    if not all(sides):
        return None
    top, bottom, left, right = sides
    angles = [top[0], bottom[0], -left[0], -right[0]]
    # The same one-pixel uncertainty affects a short edge more.
    angle = ((angles[0] + angles[1]) * w ** 2 + (angles[2] + angles[3]) * h ** 2) / (2 * (w ** 2 + h ** 2))
    if not .3 <= abs(math.degrees(angle)) <= 5 or math.degrees(max(angles) - min(angles)) > .25:
        return None
    c, s = math.cos(angle), math.sin(angle)
    # In level coordinates keep a thin strip of real paper on all four sides of the picture.
    x0, x1 = (c * x + s * y for _, y, x in (left, right))
    y0, y1 = (c * y - s * x for _, x, y in (top, bottom))
    x0, y0, x1, y1 = math.floor(x0 - 2), math.floor(y0 - 2), math.ceil(x1 + 2), math.ceil(y1 + 2)
    # Every output corner, including the interpolation neighbourhood, must come from the scan.
    for x in (x0, x1):
        for y in (y0, y1):
            if not (1 <= c * x - s * y <= w - 1 and 1 <= s * x + c * y <= h - 1):
                return None
    # Do not trim a label or drawing outside an inner rectangle.
    for y in range(0, h, 64):
        rows, cols = np.nonzero(ink[y:y + 64])
        rows += y
        u, v = c * cols + s * rows, c * rows - s * cols
        if ((u < x0) | (u > x1) | (v < y0) | (v > y1)).sum() > 4:
            return None
    matrix = c, -s, c * x0 - s * y0, s, c, s * x0 + c * y0
    return piece.transform((x1 - x0, y1 - y0), Image.Transform.AFFINE, matrix, Image.Resampling.BICUBIC)
