"""Remove a narrow strip across a continuous dark binding at a scan edge."""

from statistics import median

from PIL import Image, ImageDraw


def _rows_with_ink(at, columns, rows):
    sample = rows[::3]
    paper = 3 * len(sample) // 4
    cutoffs = {x: sorted(at(x, y) for y in sample)[paper] - 30 for x in columns}
    minimum = max(2, .09 * len(columns))
    return [sum(at(x, y) < cutoffs[x] for x in columns) >= minimum for y in rows]


def _seam(gray, flip):
    width, height = gray.size
    pixels = gray.load()

    def at(x, y):
        return pixels[width - 1 - x if flip else x, y]

    radius = max(3, round(.012 * width))
    candidates = range(round(.018 * width), round(.10 * width))
    step = height // 9
    rows = []
    shaded = 0
    for start in range(step // 2, height - step, step):
        band = range(start, start + step)
        medians = {x: median(at(x, y) for y in band)
                   for x in range(max(0, candidates.start - 3 * radius), candidates.stop + radius)}

        def contrast(x):
            return min(medians[x - radius], medians[x + radius]) - medians[x]

        x = max(candidates, key=contrast)
        if contrast(x) < 29:
            return None
        rows.append((x, start + step // 2))
        # A binding falls into shadow before its darkest seam. A printed
        # rule can have the same dark centre and light paper on both sides.
        if x >= 3 * radius:
            far = median(medians[i] for i in range(x - 3 * radius, x - 2 * radius + 1))
            near = median(medians[i] for i in range(x - radius - 1, x - radius + 2))
            shaded += far - near >= 8
    if (len(rows) < 7 or shaded < .75 * len(rows)
            or any(abs(a[0] - b[0]) > .014 * width for a, b in zip(rows, rows[1:]))):
        return None

    # The far side must contain print at different heights. A narrow
    # numbered column aligned with table or ledger rows belongs to this page.
    outer = range(2, round(.65 * min(x for x, _ in rows)))
    inner_start = max(round(.085 * width), max(x for x, _ in rows) + 2 * radius)
    scan_rows = range(step, height - step)
    outside = _rows_with_ink(at, outer, scan_rows)
    if sum(outside) < .16 * len(scan_rows):
        return None
    inside = _rows_with_ink(at, range(inner_start, inner_start + round(.12 * width)), scan_rows)
    aligned = sum(on and any(inside[max(0, i - 3):i + 4]) for i, on in enumerate(outside))
    if sum(inside) < .16 * len(scan_rows) or aligned >= .92 * sum(outside):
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
