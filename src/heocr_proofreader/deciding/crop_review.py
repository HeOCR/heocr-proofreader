"""Opt-in second evidence for marked words. Coordinates refer to the original scan."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from hashlib import sha256
from math import ceil, floor, isfinite
from typing import Literal

from heocr_proofreader.deciding import _form, _letters
from heocr_proofreader.model import PageText, Token

Pixels = tuple[int, int, int, int]
Mode = Literal['off', 'local', 'gemini']


@dataclass(frozen=True)
class Frame:
    token: str
    bounds: Pixels
    target: Pixels
    gap: bool


@dataclass(frozen=True)
class ReviewPlan:
    revision: bytes
    frames: tuple[Frame, ...]


@dataclass(frozen=True)
class Answer:
    status: Literal['word', 'blank', 'unknown']
    text: str = ''


UNKNOWN = Answer('unknown')


def _pixels(box, width, height):
    if not box or not all(isfinite(x) for x in box):
        return None
    x0, y0, x1, y1 = box
    x0, x1 = max(0, floor(x0 * width)), min(width, ceil(x1 * width))
    y0, y1 = max(0, floor(y0 * height)), min(height, ceil(y1 * height))
    if x1 > x0 and y1 > y0:
        return x0, y0, x1, y1
    return None


def _nearby(positions, index, direction):
    neighbor = index + direction
    while 0 <= neighbor < len(positions):
        if positions[neighbor]:
            return positions[neighbor]
        neighbor += direction
    return None


def _snap(box, bands):
    if box is None:
        return None
    a, b, c, d = box
    matches = [(left, right) for left, right in bands
               if min(c, right) - max(a, left) >= .55 * (max(c, right) - min(a, left))]
    if len(matches) == 1:
        left, right = matches[0]
        return left, b, right, d
    return None


def frames(draft: PageText, size: tuple[int, int], *, mode: Mode = 'off',
           ink: Callable[[Pixels], list[tuple[int, int]]] | None = None) -> list[Frame]:
    """Locate an exact word or a measured RTL gap bounded by two exact neighbors."""
    if mode == 'off':
        return []
    width, height = size
    result = []
    for line in draft.lines:
        row = _pixels(line.box, width, height)
        if not row or line.kind in ('running_head', 'page_number'):
            continue
        x0, y0, x1, y1 = row
        line_height = y1 - y0
        bands = ink(row) if ink else []
        positions = []
        for token in line.tokens:
            box = _pixels(token.box, width, height)
            positions.append(box if token.exact else _snap(box, bands))
        position_counts = Counter((box[0], box[2]) for box in positions if box)
        for index, token in enumerate(line.tokens):
            if not token.mark or token.by == 'user':
                continue
            right = _nearby(positions, index, -1)
            left = _nearby(positions, index, 1)
            gap = not token.text or token.why in ('missing', 'extra') or any(
                not c.text and c.readers for c in token.choices)
            target = positions[index]
            if target and not token.exact and position_counts[target[0], target[2]] > 1:
                target = None
            if target is None and gap and right and left:
                # A neighboring word's borrowed box must never be used as the target.
                start, end = left[2], right[0]
                crosses_ink = any(a < start < b or a < end < b for a, b in bands)
                if 3 <= end - start <= 5 * line_height and not crosses_ink:
                    target = start, y0, end, y1
            if target is None:
                continue
            a, b, c, d = target
            if not (max(y0, b) < min(y1, d) and max(x0, a) < min(x1, c)):
                continue
            margin = 2 * line_height
            bounds = (max(0, min(a, max(x0, a - margin)) - 2),
                      max(0, min(y0, b) - max(4, line_height // 7)),
                      min(width, max(c, min(x1, c + margin)) + 2),
                      min(height, max(y1, d) + max(4, line_height // 7)))
            # Frame the horizontal slice over the full row height so vowel marks
            # outside a word's tight measured ink box stay inside the frame.
            result.append(Frame(token.id, bounds, (a, min(y0, b), c, max(y1, d)), gap))
    return result


def form(text: str, pointed: bool) -> str:
    return (_form(text) if pointed else _letters(text)).strip()


def _revision(draft: PageText) -> bytes:
    return sha256(repr(draft).encode('utf-8')).digest()


def plan(draft: PageText, size: tuple[int, int], *, mode: Mode = 'off',
         ink: Callable[[Pixels], list[tuple[int, int]]] | None = None) -> ReviewPlan:
    return ReviewPlan(_revision(draft), tuple(frames(draft, size, mode=mode, ink=ink)))


def consensus(answers: list[Answer], *, pointed: bool) -> Answer:
    """Combine scales within an engine before using independent engines as votes."""
    keys = [(a.status, form(a.text, pointed)) for a in answers if a.status != 'unknown']
    votes = Counter(keys)
    if not votes:
        return UNKNOWN
    winner, count = votes.most_common(1)[0]
    if count < 2 or 2 * count <= len(answers):
        return UNKNOWN
    return next(a for a in answers if (a.status, form(a.text, pointed)) == winner)


def _resolved(token: Token, answer: Answer, pointed: bool, clear: bool) -> Token:
    if answer.status == 'unknown' or answer.status == 'word' and not answer.text.strip():
        return replace(token, mark='strong')
    key = form(answer.text, pointed) if answer.status == 'word' else ''
    shown = form(token.text, pointed)
    # Choice objects without readers are generated suggestions, not readings.
    matches = [choice for choice in token.choices if choice.readers and form(choice.text, pointed) == key]
    if key == shown and matches:
        return replace(token, mark='' if clear else 'soft')
    if len({_form(choice.text) for choice in matches}) == 1:
        winner = matches[0]
        choices = [winner, *(c for c in token.choices if c is not winner)]
        return replace(token, text=winner.text, choices=choices, mark='soft')
    return replace(token, mark='strong')


def judge(draft: PageText, answers: dict[str, Answer], *, pointed: bool,
          mode: Mode = 'off', clear_confirmed: bool = False, review_plan: ReviewPlan | None = None) -> PageText:
    """Apply independent evidence to the same draft that supplied the frames."""
    if mode == 'off' or not answers:
        return draft
    if review_plan is not None:
        if review_plan.revision != _revision(draft):
            return draft
        answers = {frame.token: answers[frame.token] for frame in review_plan.frames if frame.token in answers}
    return replace(draft, lines=[
        replace(line, tokens=[
            _resolved(token, answers[token.id], pointed, clear_confirmed)
            if token.id in answers and token.mark and token.by != 'user' else token
            for token in line.tokens
        ])
        for line in draft.lines
    ])
