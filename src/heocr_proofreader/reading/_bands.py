"""Find separately printed baselines on a blurred, single-column scan."""

from statistics import median

from PIL import ImageFilter


def scan_bands(gray):
    import numpy as np

    width, height = gray.size
    left, right = round(.07 * width), round(.96 * width)
    if right - left < 24 or height < 48:
        return []
    with gray.filter(ImageFilter.BoxBlur(12)) as background:
        ink = (np.asarray(gray) < 210) & (np.asarray(background, dtype=np.int16) - np.asarray(gray) > 20)
    ink = ink[:, left:right]
    y = ink.sum(axis=1)
    smooth = np.convolve(y, (.12, .24, .28, .24, .12), mode='same')
    limits = np.flatnonzero(np.diff(smooth >= max(4, .018 * (right - left)), prepend=False, append=False))
    runs = [(int(a), int(b)) for a, b in zip(limits[::2], limits[1::2]) if b - a >= .003 * height]
    if not runs:
        return []
    # A little space inside one line can separate the vowel points from the
    # letters. Use the main print to tell that space from a line break.
    broad = [b-a for a, b in runs if max(smooth[a:b]) >= .13 * (right-left)]
    if len(broad) < 8:
        return []
    typical = median(broad)
    bands = [runs[0]]
    for a, b in runs[1:]:
        start, end = bands[-1]
        if a - end <= .24 * typical and b - start <= 1.5 * typical:
            bands[-1] = start, b
        else:
            bands.append((a, b))

    packed = []
    for top, bottom in bands:
        if (not .25 * typical <= bottom-top <= 1.65 * typical
                or max(y[top:bottom]) >= .7 * width):  # a printed rule
            continue
        columns = ink[top:bottom].sum(axis=0)
        xs = np.flatnonzero(columns >= max(2, .08 * (bottom-top)))
        if len(xs):
            packed.append(((int(xs[0])+left, top, int(xs[-1])+left+1, bottom), columns))
    wide = [cols for box, cols in packed if box[2]-box[0] >= .55 * width]
    if len(wide) < 8:
        return []
    inner = np.asarray(wide)[:, round(.32 * width)-left:round(.68 * width)-left]
    at_gutter = (inner <= 1).mean(axis=0) >= .85
    gaps = np.flatnonzero(np.diff(at_gutter, prepend=False, append=False))
    if any(b-a >= max(2, .004*width) for a, b in zip(gaps[::2], gaps[1::2])):
        return []
    return [(a/width, b/height, c/width, d/height) for (a, b, c, d), _ in packed]
