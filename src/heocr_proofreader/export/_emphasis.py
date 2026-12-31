"""Look for unusually heavy or sloping stems inside a single printed word."""

from statistics import median


def _measure(ink, letters):
    import numpy as np

    rows = np.flatnonzero(ink.any(axis=1))
    if not len(rows):
        return None
    ink = ink[rows[0]:rows[-1] + 1]
    h, w = ink.shape
    if not 18 <= h <= 240 or not h <= w <= 12 * h or ink.mean() > .55:
        return None

    # Follow the same stem at three levels. Its two edges should move
    # together. Curves and diagonals meeting a crossbar seldom do.
    def bars(y):
        edges = np.flatnonzero(np.diff(ink[y].astype(int), prepend=0, append=0))
        return [((a + b) / 2, b - a) for a, b in edges.reshape(-1, 2) if 1.5 <= b - a <= .36 * h]

    stems = []
    step = round(.16 * h)
    upper, middle, lower = [bars(round(.57 * h) + offset) for offset in (-step, 0, step)]
    for x, width in middle:
        near = [(a, v) for a, v in upper if abs(a - x) <= .4 * step and abs(v - width) <= .3 * width]
        if len(near) != 1:
            continue
        a = near[0][0]
        ends = [b for b, v in lower if abs(b - 2 * x + a) <= 1.25 and abs(v - width) <= .3 * width]
        if len(ends) == 1:
            stems.append(((ends[0] - a) / (2 * step), width))
    columns = np.flatnonzero(ink.any(axis=0))
    gaps = np.diff(columns) - 1
    wide = gaps[gaps > .36 * h]
    spaced = letters >= 4 and len(wide) == letters - 1 and max(wide) < 1.6 * min(wide)
    if len(wide) and not spaced:
        return None  # the box may include part of the next word
    return h, stems, spaced


def styles(scan, lines):
    """Token id to (bold, italic). Require ordinary neighbours of comparable size and several independent stems."""
    import numpy as np
    from PIL import Image

    if not scan or not scan.is_file() or not any(t.box for line in lines for t in line.tokens):
        return {}
    samples = {}
    try:
        with Image.open(scan) as image:
            gray = np.asarray(image.convert('L'))
        for line in lines:
            if line.kind not in ('text', 'verse') or '**' in line.text:
                continue
            for token in line.tokens:
                letters = sum(c.isalpha() for c in token.text)
                if not token.box or letters < 3 or token.sup or len(token.text.split()) != 1:
                    continue
                a, b, c, d = (round(x * n) for x, n in zip(token.box, gray.shape[::-1] * 2))
                if not (0 <= a < c <= gray.shape[1] and 0 <= b < d <= gray.shape[0]):
                    continue
                ink = gray[b:d, a:c] < 155
                if sample := _measure(ink, letters):
                    samples[token.id] = sample
    except (OSError, ValueError):
        return {}

    weights = [width for _, stems, _ in samples.values() for slope, width in stems if abs(slope) < .09]
    if len(samples) < 6 or len(weights) < 12:
        return {}
    normal = median(weights)
    height = median(h for h, _, _ in samples.values())
    result = {}
    for ident, (h, stems, spaced) in samples.items():
        if not .65 * height <= h <= 1.32 * height:
            continue
        bold = spaced or (len(stems) >= 2 and all(width >= 1.5 * normal for _, width in stems))
        italic = len(stems) >= 3 and any(all(.14 <= sign * slope <= .4 for slope, _ in stems) for sign in (-1, 1))
        if bold or italic:
            result[ident] = bool(bold), italic
    return result
