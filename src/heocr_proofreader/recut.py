"""Cutting a page that somebody already worked on, and joining its halves again: every word, note, picture and frame goes to the
half where it is on the scan. Nothing is read again and nothing is thrown away. What can't be placed for certain is marked."""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from difflib import SequenceMatcher
from typing import Any

from heocr_proofreader.editing import new_id
from heocr_proofreader.model import Box, Line, Page, PageText, Picture, Reading, TextLine, renumber
from heocr_proofreader.pictures import SMALLEST
from heocr_proofreader.store import Sheet

WHY = "page_cut"  # the code of a place marked here
WHOLE = (0.0, 0.0, 1.0, 1.0)
_OVER = .01  # of the scan's width: a row that goes this far over the cut is looked at
_REST = "cut"  # the left part of a divided row has the row's id with this at its end, so that joining makes one row of them
_IDS = ("token", "tokens", "line", "lines", "after", "anchor")  # where a row of the log names a place


# -- places ------------------------------------------------------------------------------------


def _to_scan(box: Box | None, crop: Box) -> Box | None:
    if box is None:
        return None
    width, height = crop[2] - crop[0], crop[3] - crop[1]
    return crop[0] + box[0] * width, crop[1] + box[1] * height, crop[0] + box[2] * width, crop[1] + box[3] * height


def _to_page(box: Box | None, crop: Box) -> Box | None:
    if box is None:
        return None
    width, height = crop[2] - crop[0], crop[3] - crop[1]
    return tuple(min(1.0, max(0.0, v)) for v in ((box[0] - crop[0]) / width, (box[1] - crop[1]) / height,
                                                 (box[2] - crop[0]) / width, (box[3] - crop[1]) / height))


def _move(rows: list, crop: Box, how: Callable[[Box | None, Box], Box | None]) -> None:
    for row in rows:
        row.box = how(row.box, crop)
        for word in _words(row):
            word.box = how(word.box, crop)


def _words(row: TextLine | Line) -> list:
    return row.tokens if isinstance(row, TextLine) else row.words


def _with(row: TextLine | Line, words: list, **more: Any) -> TextLine | Line:
    return replace(row, **{"tokens" if isinstance(row, TextLine) else "words": words}, **more)


def _around(words: list, row: Box | None) -> Box | None:
    boxes = [word.box for word in words if word.box]
    if not boxes:
        return None
    top, bottom = (row[1], row[3]) if row else (min(b[1] for b in boxes), max(b[3] for b in boxes))
    return min(b[0] for b in boxes), top, max(b[2] for b in boxes), bottom


# -- cutting -----------------------------------------------------------------------------------


def _share(rows: list, at: float, guess: Callable[[Any], int | None] = lambda row: None) -> list[tuple[Any, int, bool]]:
    """Each row with its half (0 the right one, 1 the left one) and whether to look at it. A row read across both pages is
    divided between its words. One without a place goes where the row before it went."""
    def side(box: Box) -> int:
        return int((box[0] + box[2]) / 2 < at)

    found: list[tuple[Any, int | None, bool]] = []
    for row in rows:
        words = _words(row)
        sides = [side(word.box) if word.box else None for word in words]
        known = {s for s in sides if s is not None}
        over = row.box is not None and row.box[0] < at - _OVER and row.box[2] > at + _OVER
        if len(known) == 2:
            last = next(s for s in sides if s is not None)
            halves: tuple[list, list] = ([], [])
            for word, s in zip(words, sides, strict=True):
                last = last if s is None else s
                halves[last].append(word)
            found.append((_with(row, halves[0], box=_around(halves[0], row.box)), 0, True))
            more: dict[str, Any] = {"note": None}
            if isinstance(row, TextLine):
                more["id"] = row.id + _REST
            found.append((_with(row, halves[1], box=_around(halves[1], row.box), **more), 1, True))
        elif known:
            found.append((row, known.pop(), over))
        elif row.box and not over:
            found.append((row, side(row.box), False))
        else:
            found.append((row, guess(row), True))
    settled = []
    for i, (row, half, look) in enumerate(found):
        if half is None:
            half = settled[-1][1] if settled else next((h for _, h, _ in found[i:] if h is not None), 0)
        settled.append((row, half, look))
    return settled


def _mark(row: TextLine) -> None:
    """One place in the row asks for a look. A place that is marked already does."""
    words = [token for token in row.tokens if token.text]
    if words and not any(token.mark == "strong" for token in words):
        first = next((token for token in words if not token.mark), words[0])
        first.mark, first.why, first.review_cause, first.looked = "strong", WHY, "", False


def _whole_frames(rows: list[TextLine]) -> None:
    """A frame is a run of rows. Rows of one frame that are apart now are two frames."""
    seen, before, name = set(), "", ""
    for row in rows:
        if row.frame != before:
            before = row.frame
            name = new_id("f") if row.frame in seen else row.frame
            seen.add(row.frame)
        if row.frame:
            row.frame = name


def _cut_pictures(pictures: list[Picture], at: float) -> tuple[list[Picture], list[Picture]]:
    halves: tuple[list[Picture], list[Picture]] = ([], [])
    for picture in pictures:
        x0, y0, x1, y1 = picture.box
        least = max(SMALLEST, .05 * (x1 - x0))  # less than this beyond the cut is the margin of the mark
        if x1 - at < least or at - x0 < least:
            halves[int((x0 + x1) / 2 < at)].append(picture)
        else:
            halves[0].append(replace(picture, box=(at, y0, x1, y1)))
            halves[1].append(replace(picture, id=new_id("p"), box=(x0, y0, at, y1)))
    return halves


def _cut_text(text: PageText, at: float, pages: tuple[Page, Page], came: dict[str, int], mark: bool) -> tuple[PageText, PageText]:
    """``came``: the half that each row was in until now, when the page was already cut."""
    rows: tuple[list[TextLine], list[TextLine]] = ([], [])
    late = []
    shares = _share(text.lines, at)
    for row, half, look in shares:
        if came.get(row.id.removesuffix(_REST), half) != half:
            late.append((row, half))
            continue
        if look and mark:
            _mark(row)
        rows[half].append(row)
    for row, half in late:  # from the other page: to its height on this one
        height = (row.box[1] + row.box[3]) / 2 if row.box else 1
        where = next((i for i, r in enumerate(rows[half]) if r.box and (r.box[1] + r.box[3]) / 2 > height), len(rows[half]))
        if mark:
            _mark(row)
        rows[half].insert(where, row)
    pictures = _cut_pictures(text.pictures, at)
    left = {token.id for row in rows[1] for token in row.tokens}
    made = []
    for half, page in enumerate(pages):
        _whole_frames(rows[half])
        _move(rows[half], page.crop, _to_page)
        made.append(replace(
            text, page=page.id, lines=rows[half], repeat_answers=dict(text.repeat_answers),
            notes=[note for note in text.notes if (note.token in left) == bool(half)],  # one about the whole page: to the first half
            pictures=[replace(p, box=_to_page(p.box, page.crop)) for p in pictures[half]],
            shaped=text.shaped or len(shares) > len(text.lines)))
    return made[0], made[1]


def _cut_reading(reading: Reading, at: float, pages: tuple[Page, Page], texts: tuple[PageText, PageText] | None) -> list[Reading]:
    counts = [Counter(t.text for t in text.tokens()) for text in texts] if texts else [Counter(), Counter()]

    def guess(row: Line) -> int | None:  # a service gives no places: the half that has these words
        right, left = (sum(word.text in count for word in row.words) for count in counts)
        return None if right == left else int(left > right)

    rows: tuple[list[Line], list[Line]] = ([], [])
    for row, half, _ in _share(reading.lines, at, guess):
        rows[half].append(row)
    made = []
    for half, page in enumerate(pages):
        _move(rows[half], page.crop, _to_page)
        made.append(replace(reading, page=page.id, lines=rows[half], cost_usd=0.0 if half else reading.cost_usd,  # paid once
                            status="empty" if reading.status == "ok" and not rows[half] else reading.status))
    return made


def _names(row: dict) -> set[str]:
    values = (row.get(key) for key in _IDS)
    return {name for value in values for name in (value if isinstance(value, list) else [value]) if isinstance(name, str)}


def _cut_reference(reference: str, texts: tuple[PageText, PageText]) -> tuple[str, str]:
    """The other edition's text, divided where the left page's words begin in it."""
    words = list(re.finditer(r"\S+", reference))
    right, left = (text.text.split() for text in texts)
    blocks = SequenceMatcher(None, right + left, [word.group() for word in words], autojunk=False).get_matching_blocks()
    start = next((b + max(0, len(right) - a) for a, b, size in blocks if size and a + size > len(right)), len(words))
    at = words[start].start() if start < len(words) else len(reference)
    return reference[:at], reference[at:]


def cut(whole: Sheet, at: float, came: dict[str, int] | None = None) -> list[Sheet]:
    """The right page and the left one. ``whole`` is not used any more afterwards."""
    page = whole.page
    pages = (replace(page, id=page.id + "r", side="right", crop=(at, 0.0, 1.0, 1.0), width=0, height=0),
             replace(page, id=page.id + "l", side="left", crop=(0.0, 0.0, at, 1.0), width=0, height=0))
    halves = [Sheet(p) for p in pages]
    if whole.text is not None:
        for half, text in zip(halves, _cut_text(whole.text, at, pages, came or {}, True), strict=True):
            half.text = text
    if whole.done is not None:
        for half, text in zip(halves, _cut_text(whole.done, at, pages, came or {}, False), strict=True):
            half.done = text
    texts = (halves[0].text, halves[1].text) if whole.text is not None else None
    for name, reading in whole.readings.items():
        for half, part in zip(halves, _cut_reading(reading, at, pages, texts), strict=True):
            half.readings[name] = part
    ids = [{line.id for line in text.lines} | {token.id for token in text.tokens()} for text in texts] if texts else [set(), set()]
    for row in whole.log:
        names = _names(row)
        for mine, half in enumerate(halves):
            if names & ids[mine] or not names & ids[1 - mine]:
                half.log.append(row)
    if whole.reference is not None:
        parts = _cut_reference(whole.reference, texts) if texts else (whole.reference, "")
        for half, part in zip(halves, parts, strict=True):
            half.reference = part
    for half in halves:
        if half.page.state == "done" and half.text and any(token.why == WHY and token.mark for token in half.text.tokens()):
            half.page.state = "open"
    return halves


# -- joining -----------------------------------------------------------------------------------


def _join_pictures(right: list[Picture], left: list[Picture]) -> list[Picture]:
    rest = list(left)
    found = []
    for a in right:
        other = next((b for b in rest if a.kind == b.kind and abs(a.box[0] - b.box[2]) < .001
                      and abs(a.box[1] - b.box[1]) < .001 and abs(a.box[3] - b.box[3]) < .001), None)
        if other:  # one picture that was cut in two
            rest.remove(other)
            a = replace(a, box=(other.box[0], *a.box[1:]), newer={**other.newer, **a.newer})
        found.append(a)
    return found + rest


def _join_texts(page: str, texts: list[PageText], crops: list[Box], names: dict[str, str]) -> PageText:
    """``names``: new ids for those of the left page that the right page has too. Filled here the first time."""
    right, left = texts
    for text, crop in zip(texts, crops, strict=True):
        _move(text.lines, crop, _to_scan)
        for picture in text.pictures:
            picture.box = _to_scan(picture.box, crop)
    by_id = {line.id: line for line in right.lines}
    taken = set(by_id) | {t.id for t in right.tokens()} | {n.id for n in right.notes} | {p.id for p in right.pictures}
    taken |= {line.frame for line in right.lines if line.frame}

    def name(ident: str, letter: str) -> str:
        if ident in taken and ident not in names:
            names[ident] = new_id(letter)
        return names.get(ident, ident)

    last = max((line.paragraph for line in right.lines), default=-1) + 1
    rows = []
    for line in left.lines:
        for token in line.tokens:
            token.id = name(token.id, "t")
        whole = by_id.get(line.id.removesuffix(_REST)) if line.id.endswith(_REST) else None
        if whole:  # the two parts of a row that the cut divided
            whole.tokens += line.tokens
            whole.newer = {**line.newer, **whole.newer}
            whole.box = _around(whole.tokens, whole.box) or whole.box or line.box
            for token in whole.tokens:
                if token.why == WHY:
                    token.mark = token.why = ""
            continue
        line.id, line.paragraph = name(line.id, "l"), line.paragraph + last
        line.frame = name(line.frame, "f") if line.frame else ""
        rows.append(line)
    for note in left.notes:
        note.id, note.token = name(note.id, "n"), names.get(note.token, note.token) if note.token else None
    for picture in left.pictures:
        picture.id = name(picture.id, "p")
    rows = right.lines + rows
    renumber(rows)
    families = None if None in (right.reader_families, left.reader_families) else [*dict.fromkeys(right.reader_families + left.reader_families)]
    return replace(right, page=page, lines=rows, notes=right.notes + left.notes, readings=[*dict.fromkeys(right.readings + left.readings)],
                   shaped=right.shaped or left.shaped, reader_families=families, repeat_answers=left.repeat_answers | right.repeat_answers,
                   pictures=_join_pictures(right.pictures, left.pictures), newer={**left.newer, **right.newer})


def join(right: Sheet, left: Sheet) -> Sheet:
    """One page of two halves, the right one's rows first. They are not used any more afterwards."""
    ident = right.page.id.removesuffix("r")
    states = {right.page.state, left.page.state}
    whole = Sheet(replace(right.page, id=ident, side="whole", crop=WHOLE, width=0, height=0, state="done" if states == {"done"} else "open"))
    crops, names = [right.page.crop, left.page.crop], {}
    if right.text is not None or left.text is not None:
        texts = [half.text or PageText(half.page.id, reader_families=[]) for half in (right, left)]
        whole.text = _join_texts(ident, texts, crops, names)
    if right.done is not None and left.done is not None:
        whole.done = _join_texts(ident, [right.done, left.done], crops, names)
    for reader in right.readings.keys() & left.readings.keys():  # one that read only one of them reads the page again
        halves = [right.readings[reader], left.readings[reader]]
        for reading, crop in zip(halves, crops, strict=True):
            _move(reading.lines, crop, _to_scan)
        last = max((line.paragraph for line in halves[0].lines), default=-1) + 1
        for line in halves[1].lines:
            line.paragraph += last
        lines = halves[0].lines + halves[1].lines
        status = "ok" if lines else next((r.status for r in halves if r.status != "empty"), "empty")
        raw = halves[0].raw if halves[0].raw == halves[1].raw else "\n".join(r.raw for r in halves if r.raw)
        whole.readings[reader] = replace(halves[0], page=ident, status=status, lines=lines, raw=raw,
                                         cost_usd=sum(r.cost_usd for r in halves), seconds=sum(r.seconds for r in halves))

    def named(value: Any) -> Any:
        return [named(v) for v in value] if isinstance(value, list) else names.get(value, value) if isinstance(value, str) else value

    theirs = [{key: named(value) if key in _IDS else value for key, value in row.items()} for row in left.log if row not in right.log]
    whole.log = sorted(right.log + theirs, key=lambda row: str(row.get("at", "")))
    parts = [half.reference for half in (right, left) if half.reference]
    whole.reference = "\n".join(part.strip("\n") for part in parts) if parts else None
    return whole


def again(sheets: list[Sheet], at: float | None) -> list[Sheet]:
    """The pages of one scan, cut at ``at`` instead, or one page (None). ``sheets`` stay as they are."""
    sheets = deepcopy(sheets)
    came: dict[str, int] = {}
    if len(sheets) == 2:
        right, left = sheets if sheets[0].page.side == "right" else sheets[::-1]
        ids = [[line.id for line in half.text.lines] if half.text else [] for half in (right, left)]
        before = {id(line): half for half, sheet in enumerate((right, left)) if sheet.text for line in sheet.text.lines}
        whole = join(right, left)
        if whole.text:
            divided = {name.removesuffix(_REST) for name in ids[1] if name.endswith(_REST)}
            came = {line.id: before[id(line)] for line in whole.text.lines if id(line) in before and line.id not in divided}
    else:
        whole, = sheets
    return [whole] if at is None else cut(whole, at, came)


def words(sheets: list[Sheet]) -> Counter:
    """What may not change when a page is cut or joined."""
    texts = [sheet.text for sheet in sheets if sheet.text]
    return Counter((token.text, token.by, tuple(map(tuple, token.sup))) for text in texts for token in text.tokens()) + Counter(
        ("note", note.text) for text in texts for note in text.notes)


__all__ = ["WHY", "Sheet", "again", "cut", "join", "words"]
