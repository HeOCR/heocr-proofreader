"""Identify short, evenly spaced metre marks above a printed verse row."""

from statistics import median


def _centre(box, axis):
    return (box[axis] + box[axis+2]) / 2


def metre_strips(components, typical):
    strokes = [box for box, _ in components
               if 2 <= box[3]-box[1] <= .28 * typical
               and .16 * typical <= box[2]-box[0] <= 1.2 * typical
               and box[2]-box[0] >= 1.4 * (box[3]-box[1])]
    letters = [box for box, _ in components if .34 * typical <= box[3]-box[1] <= 1.7 * typical]
    rows = []
    for stroke in sorted(strokes, key=lambda box: _centre(box, 1)):
        if not rows or _centre(stroke, 1) - _centre(rows[-1][0], 1) > .17 * typical:
            rows.append([])
        rows[-1].append(stroke)
    strips = []
    for row in reversed(rows):
        run = []
        for stroke in [*sorted(row), None]:
            if run and (stroke is None or _centre(stroke, 0) - _centre(run[-1], 0) > typical):
                if len(run) >= 5:
                    gaps = [_centre(b, 0) - _centre(a, 0) for a, b in zip(run, run[1:])]
                    pitch = median(gaps)
                    # A wider space separates groups of metrical feet.
                    regular = sum(abs(gap - pitch) <= .18 * pitch for gap in gaps)
                    spaced = sum(abs(gap - 1.5 * pitch) <= .18 * pitch for gap in gaps)
                    left, right = run[0][0], max(box[2] for box in run)
                    top, bottom = min(box[1] for box in run), max(box[3] for box in run)
                    # The immediately following ink should be taller letter shapes.
                    below = sum(bottom + 1 <= b[1] <= bottom + .75 * typical
                                and left <= _centre(b, 0) <= right for b in letters)
                    next_strip = any(0 < b - bottom <= .75 * typical
                                     and min(right, c) - max(left, a) >= .6 * min(right-left, c-a)
                                     for a, b, c, _ in strips)
                    if (.32 * typical <= pitch and regular >= .6 * len(gaps)
                            and regular + spaced >= len(gaps) - 1 and (below >= 3 or next_strip)):
                        strips.append((left, top, right, bottom))
                run = []
            if stroke is not None:
                run.append(stroke)
    return strips


def trim_ocr_strips(lines, strips):
    for line in lines[:]:
        if not line.box:
            continue
        left, top, right, bottom = line.box
        for a, b, c, d in strips:
            if min(right, c) - max(left, a) < .45 * min(c-a, right-left):
                continue
            if top > d or bottom < b:
                continue
            if top >= b - 1.5 * (d-b) and bottom <= d + 1.5 * (d-b):
                lines.remove(line)
                break
            if d - top <= .35 * (bottom - top):
                # Retain the lower part of a box that also covers the verse.
                if min(right, c) - max(left, a) >= .45 * (right-left):
                    line.box = left, d, right, bottom
                while line.words and set(line.words[0].text) <= set('-–—˘') and (
                        '˘' in line.words[0].text or len(line.words[0].text) >= 2):
                    line.words = line.words[1:]
                break
