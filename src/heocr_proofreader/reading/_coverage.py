"""Recover printed rows that page OCR left uncovered."""

from contextlib import ExitStack
from math import ceil, floor
from statistics import median
from unicodedata import normalize

from PIL import ImageFilter, ImageOps

from heocr_proofreader.layout_columns import crosses_columns
from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading._bands import column_bands, scan_bands
from heocr_proofreader.reading._metre import metre_strips, trim_ocr_strips


def _components(image):
    """Bounds of connected ink, using horizontal runs rather than individual pixels."""
    import numpy as np

    gray = np.asarray(image, dtype=np.int16)
    with image.filter(ImageFilter.BoxBlur(12)) as background:
        paper = np.asarray(background, dtype=np.int16)
    return components((gray < 210) & (paper - gray > 30))


def components(mask):
    """Boxes and pixel counts for eight-connected runs of ink."""
    import numpy as np

    edges = np.diff(mask, axis=1, prepend=False, append=False)
    rows, columns = np.nonzero(edges)
    parents, bounds = [], []

    def root(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    previous, current = [], []
    row, start = -2, 0
    for y, left, right in zip(rows[::2].tolist(), columns[::2].tolist(), columns[1::2].tolist()):
        if y != row:
            previous, current = (current if y == row + 1 else []), []
            row, start = y, 0
        index = len(parents)
        parents.append(index)
        bounds.append((left, y, right, y + 1))
        current.append((left, right, index))
        while start < len(previous) and previous[start][1] < left:
            start += 1
        for at in range(start, len(previous)):
            a, _, other = previous[at]
            if a > right:
                break
            parents[root(other)] = index
    boxes = {}
    for index, box in enumerate(bounds):
        key = root(index)
        prior, pixels = boxes.get(key, (box, 0))
        boxes[key] = _union(prior, box), pixels + box[2] - box[0]
    return list(boxes.values())


def ink_boxes(gray):
    """The bounds of the ink on a page. It takes a while, so the picture keeps them for whoever asks next."""
    if not hasattr(gray, 'ink_boxes'):
        gray.ink_boxes = [box for box, _ in _components(gray)]
    return gray.ink_boxes


def _union(a, b):
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def _centre(box):
    return (box[1] + box[3]) / 2


def _scaled(box, width, height):
    return box[0] * width, box[1] * height, box[2] * width, box[3] * height


def _nontext(components, width, height, typical):
    """Bound large connected drawings and dark strips at the scan edges."""
    zones = []
    for box, pixels in components:
        left, top, right, bottom = box
        w, h = right - left, bottom - top
        if h >= .22 * height and h >= 3 * w:
            if left <= .035 * width and right <= .14 * width:
                zones.append((0, top, max(right + typical, .07 * width), bottom))
                continue
            if right >= .965 * width and left >= .86 * width:
                zones.append((min(left - typical, .93 * width), top, width, bottom))
                continue
        if (min(w, h) >= 4 * typical and pixels >= max(.013 * w * h, 6 * typical ** 2)
                and (w < .88 * width or h < .88 * height)):
            zones.append(box)
    return zones


def _line_height(lines, page_height):
    heights = [(line.box[3] - line.box[1]) * page_height for line in lines if line.box and line.words]
    return max(6, min(median(heights) if heights else .019 * page_height, .045 * page_height))


def _regions(image, lines, components, strips):
    width, height = image.size
    known = [(line, _scaled(line.box, width, height)) for line in lines if line.box and line.words]
    typical = _line_height(lines, height)
    zones = _nontext(components, width, height, typical) + strips
    parts = []
    for b, _ in components:
        w, h = b[2] - b[0], b[3] - b[1]
        if not (max(2, .21 * typical) <= h <= 1.7 * typical and 1 <= w <= 2.6 * typical and w <= 4 * h):
            continue
        # Ink that is physically cut off by the raster cannot establish a row.
        if b[0] <= 1 or b[1] <= 1 or b[2] >= width - 1 or b[3] >= height - 1:
            continue
        x, y = (b[0] + b[2]) / 2, _centre(b)
        if any(a <= x <= c and d <= y <= e for a, d, c, e in zones):
            continue
        if not any(a - 1 <= x <= c + 1 and d - 1 <= y <= e + 1 for _, (a, d, c, e) in known):
            parts.append(b)
    parts.sort(key=_centre)
    rows = []
    for part in parts:
        if not rows or _centre(part) - _centre(rows[-1][0]) > .58 * typical:
            rows.append([])
        rows[-1].append(part)

    def groups(row):
        row = sorted(row)
        group = [row[0]]
        for part in row[1:]:
            if part[0] - max(b[2] for b in group) > 2.6 * typical:
                yield group
                group = []
            group.append(part)
        yield group

    for row in rows:
        for group in groups(row):
            box = group[0]
            for part in group[1:]:
                box = _union(box, part)
            a, b, c, d = box
            if c - a < .42 * typical or d - b > 1.85 * typical:
                continue
            neighbour = next((line for line, (x0, y0, x1, y1) in known
                              if min(y1, d) - max(y0, b) >= .4 * min(y1-y0, d-b)
                              and ((0 <= x0 - c < 0.72 * typical) or (0 <= a - x1 < 0.72 * typical))), None)
            letters = sum(part[3] - part[1] >= .34 * typical for part in group)
            if len(group) >= (2 if neighbour else 3) and (neighbour or letters >= 3):
                yield neighbour, (a / width, b / height, c / width, d / height)


def _extend(line, words, gaps):
    """Keep the first reading verbatim and attach only newly read text."""
    def letters(text):
        return ''.join(char for char in normalize('NFD', text) if char.isalpha() or char.isdigit())

    old = [letters(word.text) for word in line.words]
    new = [letters(word) for word in words]
    position = next((i for i in range(len(new) - len(old) + 1) if new[i:i+len(old)] == old), None)
    if position is None:
        return gaps
    before = words[:position]
    after = words[position+len(old):]
    right = [b for b in gaps if b[0] >= line.box[2]]
    left = [b for b in gaps if b[2] <= line.box[0]]
    accounted = (right if before else []) + (left if after else [])
    line.words = ([Word(w) for w in before] if right else []) + line.words + ([Word(w) for w in after] if left else [])
    for box in accounted:
        line.box = _union(line.box, box)
    return [box for box in gaps if box not in accounted]


def _merge_unread(additions, lines, x_scale, y_scale, gutters=()):
    """Combine nearby unread ink while keeping intervening text separate."""
    marks = [line.box for line in additions if not line.words]
    if gutters:
        split = []
        for x0, y0, x1, y1 in marks:
            edges = (x0, *(cut for cut in gutters if x0 < cut < x1), x1)
            split.extend((a, y0, b, y1) for a, b in zip(edges, edges[1:]))
        marks = split
    text = [line for line in [*lines, *additions] if line.words and line.box]

    def close(a, b):
        if any(a[0] >= cut >= b[2] or b[0] >= cut >= a[2] for cut in gutters):
            return False
        x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
        if y1-y0 >= .5 * min(a[3]-a[1], b[3]-b[1]) and x0-x1 <= x_scale:
            between = x1, y0, x0, y1
        elif x1-x0 >= .35 * min(a[2]-a[0], b[2]-b[0]) and y0-y1 <= y_scale:
            between = x0, y1, x1, y0
        else:
            return False
        x0, y0, x1, y1 = between
        if x1 <= x0 or y1 <= y0:
            return True
        return not any(max(x0, l.box[0]) < min(x1, l.box[2])
                       and max(y0, l.box[1]) < min(y1, l.box[3]) for l in text)

    groups = []
    for box in marks:
        touching = [group for group in groups if any(close(box, part) for part in group)]
        merged = [box]
        for group in touching:
            merged.extend(group)
            groups.remove(group)
        groups.append(merged)
    result = [line for line in additions if line.words]
    for group in groups:
        box = group[0]
        for part in group[1:]:
            box = _union(box, part)
        result.append(Line(box=box))
    return result


def _read_crops(image, boxes, recognize, bounds, *, narrow=False, extended=False):
    width, height = image.size
    with ExitStack() as stack:
        crops = []
        for box in boxes:
            x0, y0, x1, y1 = _scaled(box, width, height)
            line_height = y1 - y0
            px = max(3, line_height * (.045 if narrow else .26))
            py = max(2, line_height * (.36 if extended else .20))
            top, bottom = y0 - py, y1 + py
            if extended:
                # Leave room for vowel points without pulling in adjacent rows.
                for left, before, right, after in bounds:
                    if min(right, x1) <= max(left, x0):
                        continue
                    if after <= y0:
                        top = max(top, (after + y0) / 2)
                    elif before >= y1:
                        bottom = min(bottom, (before + y1) / 2)
            crop = stack.enter_context(image.crop((max(0, floor(x0-px)), max(0, floor(top)),
                                                   min(width, ceil(x1+px)), min(height, ceil(bottom)))))
            if crop.height < 44:
                crop = stack.enter_context(crop.resize((round(crop.width * 44 / crop.height), 44)))
            crops.append(stack.enter_context(ImageOps.expand(crop, border=8, fill='white')))
        try:
            answers = list(recognize(crops))
        except Exception:
            answers = []
        return [(answers[i] or '').split() if i < len(answers) else [] for i in range(len(boxes))]


def _rebuild_bands(image, lines, bands, recognize, cancel):
    """When OCR repeatedly fragments one column, retry each physical row once."""
    if len(bands) < 10 or cancel.is_set():
        return []
    height = median(box[3] - box[1] for box in bands)
    groups = [[] for _ in bands]
    for line in lines:
        if not line.box:
            continue
        at = min(range(len(bands)), key=lambda i: abs(_centre(bands[i]) - _centre(line.box)))
        a, b, c, d = bands[at]
        if (b - .15 * height <= _centre(line.box) <= d + .15 * height
                and line.box[3] - line.box[1] <= 1.8 * height
                and min(c, line.box[2]) > max(a, line.box[0])):
            groups[at].append(line)
    if sum(len(group) > 1 for group in groups) < 4:
        return []

    # A gutter can end halfway down the page. Retrying across it loses the
    # lines in the second column, even if the crop recovers every word.
    if crosses_columns([line.box for line in lines if line.box and line.words], bands):
        return []

    scaled = [_scaled(box, *image.size) for box in bands]
    jobs = []
    kept = []
    for box, group in zip(bands, groups):
        if len(group) == 1 and group[0].words and group[0].box[0] <= box[0] + .025 and group[0].box[2] >= box[2] - .025:
            kept.append(group[0])
        else:
            jobs.append((box, group))

    for offset in range(0, len(jobs), 16):
        if cancel.is_set():
            return []
        chunk = jobs[offset:offset+16]
        answers = _read_crops(image, [box for box, _ in chunk], recognize, scaled, narrow=True, extended=True)
        for (box, group), words in zip(chunk, answers):
            if any('א' <= char <= 'ת' for word in words for char in word):
                kept.append(Line([Word(word) for word in words], box=box))
            else:
                # An unsuccessful retry cannot replace the only readable parts.
                # Overlapping snippets are rival readings of the same ink.
                visible = []
                for line in sorted((line for line in group if line.words),
                                   key=lambda line: line.box[0] - line.box[2]):
                    if all(min(prior.box[2], line.box[2]) <= max(prior.box[0], line.box[0]) for prior in visible):
                        visible.append(line)
                words = [word for line in sorted(visible, key=lambda line: -line.box[2]) for word in line.words]
                kept.append(Line(words, box=box))
    replaced = {id(line) for group in groups for line in group}
    rebuilt = sorted([line for line in lines if id(line) not in replaced] + kept,
                     key=lambda line: (_centre(line.box), -line.box[2]) if line.box else (0, 0))
    # Rows of a tilted or tight page can run into one band, and a crop of two lines reads only part of them: a rebuild
    # that loses words keeps what OCR had.
    if sum(len(line.words) for line in rebuilt) < .9 * sum(len(line.words) for line in lines):
        return []
    lines[:] = rebuilt
    return bands


def _complete_rows(bands, lines, regions):
    def beside(a, b):
        y = min(a[3], b[3]) - max(a[1], b[1])
        x = min(a[2], b[2]) - max(a[0], b[0])
        height = min(a[3]-a[1], b[3]-b[1])
        return (y >= .42 * height and abs(_centre(a)-_centre(b)) <= .63 * height
                and x >= .55 * min(a[2]-a[0], b[2]-b[0]))

    read = [line.box for line in lines if line.box and line.words]
    for box in bands:
        if any(beside(box, known) for known in read):
            continue
        if any(beside(box, other) and other[0] <= box[0] + .025 and other[2] >= box[2] - .025
               for _, other in regions):
            continue
        regions = [(owner, other) for owner, other in regions
                   if owner is not None or not beside(box, other)
                   or other[0] < box[0] - .025 or other[2] > box[2] + .025]
        regions.append((None, box))
    return regions


def _printed_run(bands):
    if not bands:
        return []
    pitch = median(b-a for a, b in zip(map(_centre, bands), map(_centre, bands[1:])) if a < b)

    def neighbour(a, b):
        width = min(a[2]-a[0], b[2]-b[0])
        return (abs(_centre(a)-_centre(b)) <= 1.65 * pitch
                and min(a[2], b[2]) - max(a[0], b[0]) >= .65 * width)

    return [box for i, box in enumerate(bands) if box[2]-box[0] >= .11 and (
            i > 0 and neighbour(box, bands[i-1]) or i+1 < len(bands) and neighbour(box, bands[i+1]))]


def recover(image, lines, recognize, cancel, *, pointed=False):
    """Retry uncovered print with line OCR; leave a boxed empty line on failure."""
    with image.convert('L') as preview:
        preview.thumbnail((1500, 1500))
        w, h = preview.size
        components = _components(preview)
        strips = metre_strips(components, max(.019 * h, _line_height(lines, h)))
        measured = [(a/w, b/h, c/w, d/h) for a, b, c, d in strips]
        trim_ocr_strips(lines, measured)
        bands = scan_bands(preview) if len(lines) >= 3 and not strips else []
        repaired = _rebuild_bands(image, lines, bands, recognize, cancel)
        # All ink in a rebuilt row was already sent to the line reader together.
        regions = list(_regions(preview, lines, components, strips + [_scaled(box, w, h) for box in repaired]))
        gutters = ()
        if bands and not repaired:
            regions = _complete_rows(_printed_run(bands), lines, regions)
        elif len(lines) >= 16 and not strips and not bands:
            gutters, columns = column_bands(preview)
            regions = _complete_rows(columns, lines, regions)
    if measured and regions and not cancel.is_set():
        # Clear strip pixels from every retry, including padded crops below them.
        with image.copy() as cleaned:
            for strip in measured:
                box = tuple(round(value * size) for value, size in zip(strip, image.size * 2))
                cleaned.paste('white', box)
            _recover_regions(cleaned, lines, regions, recognize, cancel, pointed)
    else:
        _recover_regions(image, lines, regions, recognize, cancel, pointed, gutters)
        # A page can gain its fragments during the component-based retry.
        if not strips and not repaired and len(lines) >= 14 and not cancel.is_set():
            if not bands:
                with image.convert('L') as preview:
                    preview.thumbnail((1500, 1500))
                    bands = scan_bands(preview)
            _rebuild_bands(image, lines, bands, recognize, cancel)


def _recover_regions(image, lines, regions, recognize, cancel, pointed, gutters=()):
    if not regions or cancel.is_set():
        return
    jobs, extensions = [], {}
    for neighbour, box in regions:
        if neighbour is None:
            jobs.append((None, box, [box]))
        else:
            key = id(neighbour)
            if key not in extensions:
                extensions[key] = (neighbour, neighbour.box, [])
            line, full, gaps = extensions[key]
            gaps.append(box)
            extensions[key] = (line, _union(full, box), gaps)
    jobs.extend(extensions.values())

    width, height = image.size
    bounds = [_scaled(line.box, width, height) for line in lines if line.box and line.words]
    additions = []
    for offset in range(0, len(jobs), 16):
        if cancel.is_set():
            return
        chunk = jobs[offset:offset+16]
        boxes = [box for _, box, _ in chunk]
        answers = _read_crops(image, boxes, recognize, bounds)
        if pointed:
            for extended in (False, True):
                empty = [i for i, words in enumerate(answers) if not words]
                if not empty or cancel.is_set():
                    break
                retry = _read_crops(image, [boxes[i] for i in empty], recognize, bounds,
                                    narrow=True, extended=extended)
                for i, words in zip(empty, retry):
                    if any('א' <= char <= 'ת' for word in words for char in word):
                        answers[i] = words
        for (line, box, gaps), words in zip(chunk, answers):
            if line is None and words:
                additions.append(Line([Word(word) for word in words], box=box))
            elif line is not None and words:
                additions.extend(Line(box=gap) for gap in _extend(line, words, gaps))
            else:
                additions.extend(Line(box=gap) for gap in gaps)

    typical = _line_height(lines, height)
    additions = _merge_unread(additions, lines, 1.25 * typical / width, .85 * typical / height, gutters)
    # Keep the original reading order. On a shared row the right half comes first.
    for line in sorted(additions, key=lambda l: (_centre(l.box), -l.box[2])):
        box = line.box
        row = [(i, old.box) for i, old in enumerate(lines) if old.box
               and min(old.box[3], box[3]) - max(old.box[1], box[1]) > .5 * (box[3] - box[1])]
        if row:
            left = next((i for i, old in row if old[2] < box[2]), None)
            index = left if left is not None else row[-1][0] + 1
        else:
            index = next((i for i, old in enumerate(lines) if old.box and _centre(old.box) > _centre(box)), len(lines))
        lines.insert(index, line)
