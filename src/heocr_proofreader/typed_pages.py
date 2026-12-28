"""Which part of a typed file belongs to which image of the scan.

A typist who starts a page in Word where the print does has said where the pages are, so the file is cut there (``cut``) and
part N goes on image N, also when that image can't be read. When there are more or fewer parts than images (a cover, a blank or
a missing image) ``best`` proposes a match by the words, and the proofreader is asked to look at it: ``shift`` moves the text by
one image from any image on. Nothing here reads a file or changes a word.

A match is a list with one place for each image: the number of its part, or None. The numbers only grow.
"""

from __future__ import annotations

from collections import Counter

Part = tuple[int, int]  # from letter, to letter of the typed text, without the white space at its edges
Match = list[int | None]

FEW = .5  # with fewer parts than this for each image, the breaks are of chapters, not of pages
CLEARLY = .5  # so much better must another way of cutting fit, to be taken: one image out of place is about .7
_CHANCE = .3  # two pages of one book have this much in common by chance
_PLACE = .02  # what a part on an image is worth when the words say nothing (an image that can't be read)


def _part(text: str, a: int, b: int) -> Part:
    inside = text[a:b]
    return a + len(inside) - len(inside.lstrip()), max(a + len(inside.rstrip()), a + len(inside) - len(inside.lstrip()))


def cut(text: str, starts: list[int] | None = None, pages: int = 0) -> list[Part]:
    """The text cut at its form feeds, or where each page ``starts``. A break at the very end starts no page. A page left empty is
    kept only when that makes the number of ``pages``: it may stand for a blank image, or be a break typed twice."""
    if starts is None:
        edges = [0]
        for at, letter in enumerate(text):
            if letter == "\f":
                edges.append(at + 1)
    else:
        edges = sorted(set(starts))
        if not edges:
            edges = [0]
        elif len(text[:edges[0]].split()) > 3:  # the first page has no mark
            edges.insert(0, 0)
        else:
            edges[0] = 0
    parts = [_part(text, a, b) for a, b in zip(edges, [*edges[1:], len(text)])]
    while parts and parts[-1][0] == parts[-1][1]:
        parts.pop()
    full = [part for part in parts if part[1] > part[0]]
    return parts if len(parts) == pages else full


def _likeness(parts: list[list[str]], images: list[list[str]]):
    ours, theirs = [Counter(w for w in p if w) for p in parts], [Counter(w for w in p if w) for p in images]

    def like(image: int, part: int) -> float:
        a, b = theirs[image], ours[part]
        whole = a.total() + b.total()
        return max(0., 2 * (a & b).total() / whole - _CHANCE) + _PLACE if whole else _PLACE

    return like


def best(parts: list[list[str]], images: list[list[str]]) -> Match:
    """The match, in order, with the most words in common; of two as good, the one that starts at the first image."""
    like = _likeness(parts, images)
    n, m = len(images), len(parts)
    slack = abs(n - m) + 3
    worst = float("-inf")
    # total[i][j]: the best for the images from i on and the parts from j on
    total = [[0.] * (m + 1) for _ in range(n + 1)]
    step = [[""] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            pair = total[i + 1][j + 1] + like(i, j) if abs(i - j) <= slack else worst
            total[i][j], step[i][j] = max((pair, "pair"), (total[i + 1][j], "image"), (total[i][j + 1], "part"),
                                          key=lambda way: way[0])
    match: Match = [None] * n
    i = j = 0
    while i < n and j < m:
        if step[i][j] == "pair":
            match[i] = j
            i, j = i + 1, j + 1
        elif step[i][j] == "image":
            i += 1
        else:
            j += 1
    return match


def doubtful(match: Match, parts: list[list[str]], images: list[list[str]]) -> bool:
    """Whether the words say that another match is right on more than one image: then the proofreader is asked, although there are
    as many parts as images (a cover in the scan, and a page break too many in the file)."""
    return fits(parts, images, best(parts, images)) - fits(parts, images, match) > 1


def fits(parts: list[list[str]], images: list[list[str]], match: Match) -> float:
    """How well the parts fit their images: up to about .7 for each."""
    like = _likeness(parts, images)
    return sum(like(image, part) for image, part in enumerate(match) if part is not None)


def left(match: Match, parts: int) -> list[int]:
    """The parts that are on no image."""
    used = set(match)
    return [part for part in range(parts) if part not in used]


def shift(match: Match, image: int, by: int, parts: int) -> Match:
    """The text from ``image`` on, one image later (``by`` 1) or earlier (-1). Later: the image takes the part that was left out just
    before, if there is one, else it has none. Earlier: its own part is left out, and it takes the next one."""
    head, tail = match[:image], match[image:]
    before = max((part for part in head if part is not None), default=-1)
    if by > 0:
        after = next((part for part in tail if part is not None), parts)
        new = [after - 1 if after - 1 > before else None, *tail[:-1]]
    else:
        last = max((part for part in match if part is not None), default=-1)
        new = [*tail[1:], last + 1 if last + 1 < parts else None]
    return head + new
