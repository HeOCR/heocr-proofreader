"""How the print of a row looks: how thick its strokes are, its colour, and a black square in front of it."""
from __future__ import annotations

from heocr_proofreader.reading._coverage import _components

SQUARE = '■'


def hue(pixels):
    """How far the ink is from grey: red against green, and green against blue. The darkest pixels are the ink."""
    import numpy as np

    light = pixels.sum(axis=1)
    red, green, blue = pixels[light <= np.percentile(light, 12)].mean(axis=0)
    return red - green, green - blue


def other_colour(a, b) -> bool:
    return max(abs(x - y) for x, y in zip(a, b)) > 22


class Print:
    """The print of one page. ``size`` is the height of a row, as a part of the page."""

    def __init__(self, image, size: float) -> None:
        import numpy as np

        self.size = size
        self.page = np.asarray(image.convert('RGB'), dtype=np.float32)
        self.gray = self.page.mean(axis=2)
        self._weights: dict[tuple, float] = {}

    def _part(self, page, box):
        height, width = self.gray.shape
        return page[max(0, int(box[1] * height)):int(box[3] * height) + 1, max(0, int(box[0] * width)):int(box[2] * width) + 1]

    def weight(self, line) -> float:
        """The thickness of the strokes, in pixels. Bold print has about half as much again as the print around it, on a small and
        blurred scan too, because grey counts for the part of the pixel that is ink."""
        import numpy as np

        if line.box not in self._weights:
            part = self._part(self.gray, line.box)
            paper = np.percentile(part, 85)
            ink = np.clip((paper - part) / max(40, paper), 0, 1)
            inside = ink > .3
            strokes = (np.diff(inside.astype(np.int8), axis=1, prepend=0) == 1).sum()
            self._weights[line.box] = float(ink[inside].sum() / strokes) if strokes else 0
        return self._weights[line.box]

    def colour(self, line):
        return hue(self._part(self.page, line.box).reshape(-1, 3))

    def square(self, line, gray):
        """The box of a black square right in front of the row, or at its beginning; else None."""
        width, height = gray.size
        size, right = self.size * height, line.box[2] * width
        left, top = max(0, round(right - 1.5 * size)), max(0, round(line.box[1] * height - .3 * size))
        with gray.crop((left, top, min(width, round(right + 2 * size)), min(height, round(line.box[3] * height + .3 * size)))) as crop:
            if min(crop.size) < 6:
                return None
            marks = [((a + left, b + top, c + left, d + top), ink) for (a, b, c, d), ink in _components(crop)]
        for (a, b, c, d), ink in marks:
            w, h = c - a, d - b
            if (.35 * size <= min(w, h) and max(w, h) <= size and max(w, h) <= 1.35 * min(w, h) and ink >= .85 * w * h
                    and not any(other[0] >= c and other[3] - other[1] > .3 * size for other, _ in marks)):
                return a / width, b / height, c / width, d / height
        return None


def differ(a: float, b: float) -> bool:
    """One of the two rows is bold and the other is not."""
    return max(a, b) > 1.25 * min(a, b)


def coloured(lines, look) -> set[int]:
    """The ids of the rows in another colour than the text of the page, in type that is no heavier than it: so no headings."""
    from statistics import median

    rows = [line for line in lines if line.kind in ('text', 'footnote', 'verse') and line.box and line.words]
    if len(rows) < 12:
        return set()
    colours = {id(line): look.colour(line) for line in rows}
    usual = [median(colour[i] for colour in colours.values()) for i in (0, 1)]
    weight = median(look.weight(line) for line in rows)
    found = {id(line) for line in rows if other_colour(colours[id(line)], usual) and look.weight(line) < 1.05 * weight}
    return found if len(found) < .3 * len(rows) else set()
