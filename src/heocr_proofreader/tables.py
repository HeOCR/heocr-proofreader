"""Ruled tables on a page's scan: where their rules run, so that words can be put into cells.

Only tables ruled in both directions are known. heocr reads what stands in the cells; the places come from here, and nothing about
a table is saved with the page: the rules are found again on the scan whenever they are needed.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property

_WIDTH = 1200  # the page is looked at at this width: rules are thin
_MIN_RULES = 3


Rule = tuple[float, float]
"""A straight line, on the page (0 to 1): from side to side, its height at the left and at the right edge of the page; from top to
bottom, how far right it is at the top and at the foot. The rules of a page photographed at an angle are not parallel."""


def _at(rule: Rule, along: float) -> float:
    return rule[0] + (rule[1] - rule[0]) * along


@dataclass
class Table:
    across: list[Rule]  # from the top
    down: list[Rule]  # from the left
    joined: frozenset = frozenset()  # (row, column) with no rule to the next column on the right: a cell over more than one column
    below: frozenset = frozenset()  # (row, column) with no rule to the next row: a cell over more than one row

    @property
    def rows(self) -> int:
        return len(self.across) - 1

    @property
    def cols(self) -> int:
        return len(self.down) - 1

    @cached_property
    def box(self) -> tuple[float, float, float, float]:
        first, last = self.cell_box(0, 0), self.cell_box(self.rows - 1, self.cols - 1)
        other, more = self.cell_box(self.rows - 1, 0), self.cell_box(0, self.cols - 1)
        return min(first[0], other[0]), min(first[1], more[1]), max(last[2], more[2]), max(last[3], other[3])

    def cell(self, x: float, y: float) -> tuple[int, int] | None:
        """The row and the column of a place on the page, counted from the top and from the left; None beside the table."""
        row, col = sum(_at(rule, x) < y for rule in self.across) - 1, sum(_at(rule, y) < x for rule in self.down) - 1
        return (row, col) if 0 <= row < self.rows and 0 <= col < self.cols else None

    def pieces(self, row: int) -> list[tuple[int, int]]:
        """The cells of a row from the left: the first and the last column of each."""
        out: list[tuple[int, int]] = []
        for col in range(self.cols):
            if col and (row, col - 1) in self.joined:
                out[-1] = out[-1][0], col
            else:
                out.append((col, col))
        return out

    @cached_property
    def spans(self) -> dict[tuple[int, int], tuple[int, int]]:
        """For each cell, by its row and its first column from the left, the first and the last row that it stands in. In all of
        these rows it has the same columns."""
        out: dict[tuple[int, int], tuple[int, int]] = {}
        for row in range(self.rows):
            before = self.pieces(row - 1) if row else []
            for first, last in self.pieces(row):
                on = (first, last) in before and all((row - 1, col) in self.below for col in range(first, last + 1))
                top = out[row - 1, first][0] if on else row
                for own in range(top, row + 1):
                    out[own, first] = top, row
        return out

    def is_read(self, lines) -> bool:
        """There is text in most of the cells: those that a word stands in, or a whole line goes through."""
        filled = set()
        for line in lines:
            if line.box and line.text.strip():
                left, top, right, bottom = line.box
                for row in {self.cell(x, (top + bottom) / 2) for x in (left, (left + right) / 2, right)} - {None}:
                    for col in range(self.cols):
                        x0, _, x1, _ = self.cell_box(row[0], col)
                        if left < (x0 + x1) / 2 < right or x0 < (left + right) / 2 < x1:
                            filled.add((row[0], col))
        for row in range(self.rows):  # the words of a cell over several rows stand in one of them
            for first, last in self.pieces(row):
                top, foot = self.spans[row, first]
                if foot > top and any((own, col) in filled for own in range(top, foot + 1) for col in range(first, last + 1)):
                    filled.update((row, col) for col in range(first, last + 1))
        return len(filled) >= .5 * self.rows * self.cols

    def cell_box(self, row: int, col: int) -> tuple[float, float, float, float]:
        y = (_at(self.across[row], .5) + _at(self.across[row + 1], .5)) / 2
        left, right = _at(self.down[col], y), _at(self.down[col + 1], y)
        return left, _at(self.across[row], (left + right) / 2), right, _at(self.across[row + 1], (left + right) / 2)


def find(image) -> list[Table]:
    """The tables of a page, from the top down."""
    import numpy as np
    from PIL import Image, ImageFilter

    from .export._figures import _areas, _grown

    gray = image.convert('L')
    if gray.width > _WIDTH:
        gray = gray.resize((_WIDTH, max(1, round(gray.height * _WIDTH / gray.width))), Image.BILINEAR)
    width, height = gray.size
    with gray.filter(ImageFilter.BoxBlur(16)) as background:
        ink = np.asarray(background, dtype=np.int16) - np.asarray(gray, dtype=np.int16) > 25
    long = max(20, round(.035 * width))
    level, upright = _long_runs(ink, long), _long_runs(ink.T, long).T
    found = []
    for left, top, right, bottom in _areas(_grown(level | upright)):
        if right - left < .12 * width or bottom - top < .02 * height:
            continue
        part = slice(top, bottom + 1), slice(left, right + 1)
        across, ends, short_across = _rules(level[part], left, top, width, height)
        down, _, short_down = _rules(upright[part].T, top, left, height, width)
        if len(across) < _MIN_RULES or not down:
            continue
        # A table can be open at its sides: the rows go on past the last rule, and there is another column.
        middle = (top + bottom) / 2 / height
        for edge, last in ((ends[0], down[0]), (ends[1], down[-1])):
            if abs(edge - _at(last, middle)) > .035 and (edge < _at(last, middle)) == (last is down[0]):
                down = sorted([*down, (edge, edge)], key=lambda rule: _at(rule, middle))
        if len(down) >= _MIN_RULES:
            across = _with_short(across, short_across, down)
            down = _with_short(down, short_down, across)
            table = Table(across, down)
            found.append(Table(across, down, _joined(table, upright), _below(table, level)))
    return sorted(found, key=lambda table: table.box[1])


def _long_runs(ink, long: int):
    """Only the ink that goes on to the side for ``long`` pixels, a hair up or down allowed."""
    import numpy as np

    thick = ink.copy()
    thick[1:] |= ink[:-1]
    thick[:-1] |= ink[1:]
    edges = np.diff(thick.astype(np.int8), axis=1, prepend=0, append=0)
    rows, starts = np.nonzero(edges == 1)
    ends = np.nonzero(edges == -1)[1]
    kept = ends - starts >= long
    marks = np.zeros((ink.shape[0], ink.shape[1] + 1), dtype=np.int32)
    np.add.at(marks, (rows[kept], starts[kept]), 1)
    np.add.at(marks, (rows[kept], ends[kept]), -1)
    return np.cumsum(marks, axis=1)[:, :-1] > 0


def _with_short(rules: list[Rule], short: list[tuple[Rule, float, float]], others: list[Rule]) -> list[Rule]:
    """The rules, and with them the short ones that go from one of the ``others`` to another: beside them stands a cell over several
    rows or columns. A line under a word, or a box in a cell, does not reach the rules at both sides."""
    out = list(rules)
    for rule, start, end in short:
        reached = [min(range(len(others)), key=lambda n: abs(_at(others[n], _at(rule, at)) - at)) for at in (start, end)]
        if reached[0] != reached[1] and all(abs(_at(others[n], _at(rule, at)) - at) < .02 for n, at in zip(reached, (start, end))):
            out.append(rule)
    return sorted(out, key=lambda rule: _at(rule, .5))


def _rules(ink, left: int, top: int, width: int, height: int):
    """The lines from side to side in a part of the page, from the top, where most of them begin and end, and the short lines, each
    with its two ends. ``ink`` has only long runs. Each line is followed by itself, strip by strip."""
    import numpy as np

    size = max(8, ink.shape[1] // 24)
    starts = range(0, ink.shape[1] - size + 1, size)
    tracks: list[list[tuple[float, float]]] = []
    for start in starts:
        edges = np.diff((ink[:, start:start + size].sum(axis=1) >= .5 * size).astype(int), prepend=0, append=0)
        x, rows = start + size / 2, list(zip(np.nonzero(edges == 1)[0].tolist(), np.nonzero(edges == -1)[0].tolist()))
        taken = set()
        for y in ((a + b - 1) / 2 for a, b in rows if b - a <= 14):
            near = [(abs(track[-1][1] - y), n) for n, track in enumerate(tracks) if n not in taken and x - track[-1][0] <= 6 * size
                    and abs(track[-1][1] - y) <= 2.5 + .06 * (x - track[-1][0])]
            if near:
                taken.add(n := min(near)[1])
                tracks[n].append((x, y))
            else:
                taken.add(len(tracks))
                tracks.append([(x, y)])
    lines, short = [], []
    for track in tracks:
        if 3 <= len(track) < .45 * len(starts):
            short.append(track)
        elif len(track) >= max(3, .45 * len(starts)):
            slope, base = np.polyfit([x for x, _ in track], [y for _, y in track], 1).tolist()
            lines.append((base + slope * ink.shape[1] / 2, slope, base, track[0][0] - size / 2, track[-1][0] + size / 2))
    lines.sort()
    lines = [line for n, line in enumerate(lines) if not n or line[0] - lines[n - 1][0] >= 8]  # one of a double rule

    def rule(slope, base):
        return (top + base - slope * left) / height, (top + base + slope * (width - left)) / height

    rules = [rule(slope, base) for _, slope, base, _, _ in lines]
    ends = tuple((left + float(np.median([line[at] for line in lines]))) / width for at in (3, 4)) if lines else (0., 1.)
    parts, taken = [], []
    for track in short if lines else ():  # too short to tell how it leans: as the long ones do
        slope = float(np.median([line[1] for line in lines]))
        base = float(np.mean([y - slope * x for x, y in track]))
        x = (track[0][0] + track[-1][0]) / 2
        if all(abs(base + slope * x - other) >= 8 for other in [line[2] + line[1] * x for line in lines] + [b + a * x for a, b in taken]):
            taken.append((slope, base))
            parts.append((rule(slope, base), (left + track[0][0] - size / 2) / width, (left + track[-1][0] + size / 2) / width))
    return rules, ends, parts


def _joined(table: Table, upright) -> frozenset:
    """The cells that no rule parts from the next one."""
    height, width = upright.shape
    joined = set()
    for row in range(table.rows):
        for col in range(table.cols - 1):
            _, top, x, bottom = table.cell_box(row, col)
            inset = .25 * (bottom - top)
            part = upright[int((top + inset) * height):max(int((top + inset) * height) + 1, int((bottom - inset) * height)),
                           max(0, round(x * width) - 6):round(x * width) + 7]
            if part.size and part.any(axis=1).mean() < .3:
                joined.add((row, col))
    return frozenset(joined)


def _below(table: Table, level) -> frozenset:
    """The cells that no rule parts from the one under them."""
    height, width = level.shape
    open_ = set()
    for row in range(table.rows - 1):
        for col in range(table.cols):
            left, top, right, y = table.cell_box(row, col)
            inset, near = .15 * (right - left), min(12, .3 * (y - top) * height)
            part = level[max(0, round(y * height - near)):round(y * height + near) + 1,
                         int((left + inset) * width):max(int((left + inset) * width) + 1, int((right - inset) * width))]
            if part.size and part.any(axis=0).mean() < .15:
                open_.add((row, col))
    return frozenset(open_)
