"""Where each image of the scan starts in a typed text that has no page breaks.

Most typed files are one continuous text. The words that were read from the images are found in it, and the text is cut between the
last word found of one image and the first word found of the next (``cut``). Where that leaves words nobody can place, because an
image was read only in part or not at all, the cut is a guess, and the image is named so that the proofreader looks at it.

``homes`` finds the image each typed note is printed on: at the foot of the page that refers to it, or with the endnotes, pages
later. Everything here is in ``loose`` words; nothing reads a file or changes a word.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import Callable

Aligned = Callable[[list[str], list[str]], dict[int, int]]  # which word of the second list each word of the first is

SLACK = 3  # so many words between two images say nothing: a misread word, a hyphen
TOP = 10  # with more words than this read at the top of an image and not found, its start is not known
WEAK = .15  # with less of its words found than this, an image is not where they were found
_NEAR = 40  # so many words on each side of a cut are compared letter by letter
_APART = 12  # a word found so far from the others of its image was found there by chance


@dataclass
class Cut:
    starts: list[int | None]  # for each image the word its text starts with; None for an image without typed text
    unsure: list[int] = field(default_factory=list)  # the images whose start is a guess


def _alike(a: str, b: str) -> bool:
    if a == b:
        return True
    if abs(len(a) - len(b)) > 2 or min(len(a), len(b)) < 3:
        return False
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= .6


def _reach(typed: list[str], read: list[str]) -> int:
    """How many words from the start of ``typed`` are the ``read`` ones, some of them misread."""
    typed, read = typed[:_NEAR], read[:_NEAR]
    row = [0] * (len(read) + 1)
    best, reach = 0., 0
    for n, word in enumerate(typed, 1):
        new = [0]
        for k, other in enumerate(read, 1):
            new.append(row[k - 1] + 1 if _alike(word, other) else max(row[k], new[k - 1]))
        row = new
        if row[-1] - n / 2 > best:
            best, reach = row[-1] - n / 2, n
    return reach


def _above(edge: list[str], lead: list[str]) -> list[str]:
    """What is above an image's first found word, from there upwards: its first words, then its running head."""
    return lead[::-1][:max(0, _NEAR - len(edge))] + edge[::-1]


def _together(found: list[int]) -> tuple[int, int]:
    """The first and the last of an image's found words, without one that stands far from all the others."""
    a, b = 0, len(found) - 1
    while b - a > 2 and found[b] - found[b - 1] > _APART:
        b -= 1
    while b - a > 2 and found[a + 1] - found[a] > _APART:
        a += 1
    return found[a], found[b]


def cut(typed: list[str], pages: list[list[str]], aligned: Aligned, edges: list[tuple[list[str], list[str]]] | None = None) -> Cut | None:
    """The images' starts, or None when too little of what was read is in the typed text to go by. ``edges``: the running heads and
    page numbers read above and below each image's words. Most typists leave them out; typed, they stay on their own image."""
    edges = edges or [([], [])] * len(pages)
    numbers = [sum(any(word.isdecimal() for word in edge[side]) for edge in edges) for side in (0, 1)]
    at_top = numbers[0] > numbers[1]  # where this book has its page numbers
    read = [word for page in pages for word in page]
    where = aligned(read, typed) if read and typed else {}
    if not where or len(where) < .5 * min(len(read), len(typed)):
        return None
    ends: dict[int, tuple[int, int]] = {}  # image -> its first and last found word, counted in ``read``
    edge = [0]
    for page in pages:
        edge.append(edge[-1] + len(page))
    for n, page in enumerate(pages):
        found = [i for i in range(edge[n], edge[n + 1]) if i in where]
        if found and len(found) >= WEAK * len(page):
            ends[n] = _together(found)
    if not ends:
        return None
    starts: list[int | None] = [None] * len(pages)
    unsure: set[int] = set()
    active = sorted(ends)
    usual = max(1, sorted(len(pages[n]) for n in active)[len(active) // 2])

    def give(images: list[int], a: int, b: int, last: bool = False) -> None:
        """The words from ``a`` to ``b`` go to images nobody could read, as many of them as so much text fills."""
        need = min(len(images), max(1, round((b - a) / usual)))
        takes = sorted(sorted(images, key=lambda n: (not pages[n], -n if last else n))[:need])
        for k, n in enumerate(takes):
            starts[n] = a + (b - a) * k // need
        unsure.update(images)

    first = active[0]
    head = where[ends[first][0]]
    lead = read[edge[first]:ends[first][0]]
    free = head - _reach(typed[:head][::-1], _above(edges[first][0], lead))
    starts[first] = 0
    if first and free > SLACK + len(lead):
        give(list(range(first)), 0, free, last=True)
        starts[first] = free
        unsure.add(first)
    elif free > TOP + len(lead):
        unsure.add(first)

    for before, after in zip(active, active[1:]):
        a, b = where[ends[before][1]] + 1, where[ends[after][0]]
        trail, lead = read[ends[before][1] + 1:edge[before + 1]], read[edge[after]:ends[after][0]]
        between = list(range(before + 1, after))
        here = typed[a:b]
        tail = _reach(here, trail[:max(0, _NEAR - len(edges[before][1]))] + edges[before][1])
        top = _reach(here[tail:][::-1], _above(edges[after][0], lead))
        rest = here[tail:len(here) - top]
        if rest and all(word.isdecimal() for word in rest) and len(rest) <= 2:  # page numbers that were typed and not read
            tail, top = (tail, top + len(rest)) if at_top else (tail + len(rest), top)
        low, high = a + tail, b - top
        if low > high:  # the same words fit both images
            low = high = min(low, b)
            unsure.add(after)
        free = high - low
        trail_left, lead_left = max(0, len(trail) - tail), max(0, len(lead) - top)
        if between and free > SLACK:
            give(between, low, high)
            starts[after] = high
            unsure.add(after)
        elif free <= SLACK:
            starts[after] = low + min(free, trail_left if trail_left <= SLACK else 0 if lead_left else free)
        else:  # part of one of the two images was not read: the cut that makes them about as long as each other
            begin = starts[before] if starts[before] is not None else a
            end = where[ends[after][1]] + 1
            starts[after] = min(high, max(low, (begin + end) // 2))
            unsure.add(after)
        if lead_left > TOP:
            unsure.add(after)

    final = active[-1]
    after = list(range(final + 1, len(pages)))
    a = where[ends[final][1]] + 1
    trail = read[ends[final][1] + 1:edge[final + 1]]
    a += _reach(typed[a:], trail[:max(0, _NEAR - len(edges[final][1]))] + edges[final][1])
    if after and len(typed) - a > SLACK:
        give(after, a, len(typed))

    # Starts only go forward, also where the words of two images were found in each other's place.
    last = -1
    for n, start in enumerate(starts):
        if start is None:
            continue
        if start <= last or start >= len(typed):
            starts[n] = None
            unsure.add(n)
        else:
            last = start
    return Cut(starts, sorted(unsure))


def homes(notes: list[list[str]], on: list[int], pages: list[list[str]], aligned: Aligned) -> list[list[tuple[int, int]]]:
    """For each note the images it is printed on, as [(image, the note's first word there)]. ``on``: the image that refers to it,
    where a note stays unless its words were read on a later one. ``pages``: what was read and is not in the image's own text."""
    words = [(k, n) for k, note in enumerate(notes) for n in range(len(note))]
    read = [(image, word) for image, page in enumerate(pages) for word in page]
    where = aligned([notes[k][n] for k, n in words], [word for _, word in read]) if words and read else {}
    seen: list[dict[int, list[int]]] = [{} for _ in notes]
    for i, j in sorted(where.items()):
        k, n = words[i]
        seen[k].setdefault(read[j][0], []).append(n)
    out: list[list[tuple[int, int]] | None] = []
    for k, note in enumerate(notes):
        there = {image: at for image, at in seen[k].items() if image >= on[k]}
        total = sum(map(len, there.values()))
        if total < 2 or total < .5 * len(note):
            out.append(None)
            continue
        most = max(there, key=lambda image: len(there[image]))
        kept = sorted(image for image, at in there.items() if image == most or len(at) >= SLACK)
        out.append([(image, 0 if not i else there[image][0]) for i, image in enumerate(kept)])
    # A note too short or too badly read to be found goes where the notes around it went.
    known = [k for k, home in enumerate(out) if home is not None]
    for k in range(len(notes)):
        if out[k] is not None:
            continue
        before = next((i for i in reversed(known) if i < k), None)
        after = next((i for i in known if i > k), None)
        near = [i for i in (before, after) if i is not None]
        moved = near and all(out[i][0][0] > on[i] for i in near)
        image = on[k] if not moved else out[before][-1][0] if before is not None else out[after][0][0]
        out[k] = [(max(image, on[k]), 0)]
    return out
