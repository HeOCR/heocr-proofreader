"""Remove a narrow strip across a continuous dark binding at a scan edge."""

from statistics import median

from PIL import Image, ImageDraw


def _seam(gray, flip):
    width, height = gray.size
    pixels = gray.load()

    def at(x, y):
        return pixels[width - 1 - x if flip else x, y]

    radius = max(3, round(.012 * width))
    candidates = range(round(.018 * width), round(.10 * width))
    step = height // 9
    rows = []
    for start in range(step // 2, height - step, step):
        band = range(start, start + step)
        medians = {x: median(at(x, y) for y in band)
                   for x in range(candidates.start - radius, candidates.stop + radius)}

        def contrast(x):
            return min(medians[x - radius], medians[x + radius]) - medians[x]

        x = max(candidates, key=contrast)
        if contrast(x) < 29:
            return None
        rows.append((x, start + step // 2))
    if len(rows) < 7 or any(abs(a[0] - b[0]) > .014 * width for a, b in zip(rows, rows[1:])):
        return None

    # A frame at the edge of a page can also run the length of the image.
    # Require ink in the narrow external strip, distinct from the seam.
    outer = range(2, round(.65 * min(x for x, _ in rows)))
    if not outer:
        return None
    paper = median(at(x, y) for x in outer for y in range(step, height - step, 3))
    outside = sum(any(at(x, y) < paper - 32 for x in outer) for y in range(step, height - step))
    if outside < .16 * (height - 2 * step):
        return None
    return [(rows[0][0], 0), *rows, (rows[-1][0], height)]


def hide_facing_leaf(image):
    """Mask only the far side of a measured spine, keeping scan coordinates."""
    if image.width >= image.height or image.width < 180:
        return
    width = min(image.width, 500)
    with image.convert('L') as light, light.resize((width, 720), Image.Resampling.BILINEAR) as gray:
        for flip in (False, True):
            seam = _seam(gray, flip)
            if not seam:
                continue
            edge = image.width if flip else 0
            scale_x, scale_y = image.width / gray.width, image.height / gray.height
            points = [(round(edge + (-1 if flip else 1) * (x + .5) * scale_x), round(y * scale_y))
                      for x, y in seam]
            sample = image.getpixel((round(.88 * image.width) if flip else round(.12 * image.width),
                                     round(.04 * image.height)))
            ImageDraw.Draw(image).polygon([(edge, 0), *points, (edge, image.height)], fill=sample)
            return
