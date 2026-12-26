"""Pictures that the proofreader marked on the scan. They go before those that the export finds (``export/_figures.py``)."""
from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import replace

from heocr_proofreader.model import Box, PageText, Picture, TextLine

SMALLEST = .01  # of the page's width or height


def size(box: Box) -> float:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def shared(a: Box, b: Box) -> float:
    return size((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def inside(line: TextLine, text: PageText) -> bool:
    """Whether the middle of the line is in a picture marked by hand."""
    if not line.box:
        return False
    x, y = (line.box[0] + line.box[2]) / 2, (line.box[1] + line.box[3]) / 2
    return any(picture.kind == "picture" and picture.box[0] <= x <= picture.box[2] and picture.box[1] <= y <= picture.box[3]
               for picture in text.pictures)


def shown(text: PageText) -> PageText:
    """The page without the rows inside its hand-made pictures: they are kept, but not exported, donated or asked about."""
    if not any(picture.kind == "picture" for picture in text.pictures):
        return text
    return replace(text, lines=[line for line in text.lines if not inside(line, text)])


def found_apart(found: Iterable[Box], text: PageText) -> list[Box]:
    """The boxes that the export found, without those at a place the proofreader spoke about."""
    def settled(box: Box) -> bool:
        return any(shared(box, own.box) > .5 * (min(size(box), size(own.box)) if own.kind == "picture" else size(box))
                   for own in text.pictures)

    return [box for box in found if not settled(box)]


def marked(text: PageText) -> list[Box]:
    return [picture.box for picture in text.pictures if picture.kind == "picture"]


def proper(value: object) -> Box:
    """A box that came from the window. ValueError when it is none."""
    if not isinstance(value, (list, tuple)) or len(value) != 4 or not all(type(v) in (int, float) and math.isfinite(v) for v in value):
        raise ValueError("no box")
    x0, y0, x1, y1 = (min(1.0, max(0.0, float(v))) for v in value)
    if x1 - x0 < SMALLEST or y1 - y0 < SMALLEST:
        raise ValueError("box too small")
    return x0, y0, x1, y1


def mark(text: PageText, ident: str, box: Box, instead: Box | None = None) -> None:
    """A picture is at ``box``: a new one, or the one named ``ident`` moved there. ``instead`` is the place of a picture that the
    export found and the proofreader moved: none is left there."""
    text.pictures = [own for own in text.pictures if own.id != ident and not (own.kind == "none" and shared(own.box, box) > .5 * size(own.box))]
    if instead is not None and shared(instead, box) <= .5 * min(size(instead), size(box)):
        text.pictures.append(Picture(ident + "-was", instead, "none"))
    text.pictures.append(Picture(ident, box))


def unmark(text: PageText, ident: str, box: Box) -> None:
    """No picture is at ``box``; the one named ``ident`` goes."""
    text.pictures = [own for own in text.pictures if own.id != ident] + [Picture(ident, box, "none")]
