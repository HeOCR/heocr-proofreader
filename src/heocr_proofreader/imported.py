"""An existing transcription (typed by volunteers) laid over the OCR draft of each page.

The transcription is the default: every word shows the transcription's version. Only where the transcription and the OCR
disagree in letters is the place marked "strong", with the transcription's word first and the OCR's word second, so the
proofreader steps through the suspects only. A difference only in niqqud, punctuation or full or defective spelling (ו, י) is
a small one (why "transcription_small"): by the person's setting it is marked softly, to look at after the others ("after"),
strongly ("show"), or not at all ("hide"). A word the proofreader already settled is never touched.

Nothing here reads a file: ``clean`` and ``anchors_in`` work on text, ``apply`` on a page's draft.
"""

from __future__ import annotations

import difflib
import re
from bisect import bisect_left
from copy import deepcopy
from dataclasses import replace
from typing import Callable

from heocr_proofreader.model import Choice, PageText, TextLine, Token

SKIP_KINDS = ("running_head", "page_number")
READER = "transcript"
WHY = ("transcription", "transcription_missing", "transcription_extra", "transcription_small", "unclosed")
SMALL = {"after": "soft", "show": "strong", "hide": ""}  # the mark of a small difference, by the setting

_WORK_MARK = re.compile(r"&{3}\s*")
_QUOTE_MARK = re.compile(r"(?<![\w\u0590-\u05ff])(?:התחלהה|סוףף)(?![\w\u0590-\u05ff])\s*")
_TITLE = re.compile(r"\[[^\]\n]*\]\s*(?:/\s*)?")
_HEADING = re.compile(r"^\s*#{1,6}\s*", re.M)
OPENERS = {"(": ")", "[": "]", "{": "}", "«": "»", "“": "”", "‘": "’"}
CLOSERS = {v: k for k, v in OPENERS.items()}
STRAIGHT = ('"', "״", "'")


def clean(text: str) -> str:
    """Editing marks that are not in the print: ``&&&`` (start of a work), ``[a title added by the typist]``, the marks around an indented quote (התחלהה, סוףף), a Markdown heading mark."""
    return clean_kept(text)[0]


_CR = re.compile(r"\r(?=\n)")


def _drop(pattern: re.Pattern, text: str, kept: list[int]) -> tuple[str, list[int]]:
    out: list[str] = []
    still: list[int] = []
    at = 0
    for m in pattern.finditer(text):
        out.append(text[at:m.start()])
        still += kept[at:m.start()]
        at = m.end()
    out.append(text[at:])
    still += kept[at:]
    return "".join(out), still


def clean_kept(text: str) -> tuple[str, list[int]]:
    """``clean(text)``, and for each of its letters where it was in ``text``: so a typed Word file's words keep their places."""
    kept = list(range(len(text)))
    text, kept = _drop(_CR, text, kept)
    text = text.replace("\r", "\n")
    for pattern in (_HEADING, _WORK_MARK, _QUOTE_MARK, _TITLE):
        text, kept = _drop(pattern, text, kept)
    return text, kept


def _key(word: str) -> str:
    from heocr_proofreader.deciding import _letters

    return "".join(c for c in _letters(word) if c.isalnum())


def _loose(word: str) -> str:
    key = _key(word)
    return key.replace("ו", "").replace("י", "") or key


def anchors_in(runs: list[tuple[str, bool]]) -> list[str]:
    """The first words of each page, from a Word file's runs ``(text, highlighted)``: consecutive highlighted runs are one anchor."""
    found, current = [], []
    for text, marked in runs:
        if marked:
            current.append(text)
        elif current and text.strip():
            found.append("".join(current).strip())
            current = []
    if current:
        found.append("".join(current).strip())
    return [a for a in found if a]


def split(text: str, anchors: list[str], pages: int) -> dict[int, str] | None:
    """The transcription cut into ``pages`` parts, by page-start anchors; None when the anchors do not fit the pages
    (the caller then matches the words to the OCR instead)."""
    words = list(re.finditer(r"\S+", text))
    keys = [_loose(m.group()) for m in words]
    cursor, starts = 0, []
    for anchor in anchors:
        want = [_loose(w) for w in anchor.split()][:3]
        if not want or not all(want):
            return None
        for i in range(cursor, len(keys) - len(want) + 1):
            if keys[i:i + len(want)] == want:
                starts.append(i)
                cursor = i + 1
                break
        else:
            return None
    if not starts:
        return None
    if starts[0] > 3:  # the first page has no anchor: it starts with the text
        starts.insert(0, 0)
    if len(starts) != pages:
        return None
    ends = starts[1:] + [len(words)]
    return {k: text[words[a].start():words[b - 1].end()] for k, (a, b) in enumerate(zip(starts, ends)) if b > a}


RUN = 3  # words in a row that, found once in each text, tie the two together


def _aligned(mine: list[str], theirs: list[str]) -> dict[int, int]:
    """Which word of ``theirs`` each word of ``mine`` is. Comparing two whole books word by word takes minutes, so they are first
    tied where the same run of words occurs once in each, and only what lies between two ties is compared."""
    def once(words: list[str]) -> dict[tuple, int]:
        seen: dict[tuple, int] = {}
        for i in range(len(words) - RUN + 1):
            run = tuple(words[i:i + RUN])
            seen[run] = -1 if run in seen else i
        return {run: i for run, i in seen.items() if i >= 0}

    other = once(theirs)
    ties = [(i, other[run]) for run, i in once(mine).items() if run in other]  # in the order of ``mine``
    # The longest chain of ties that goes forward in both texts: a run that came to stand elsewhere is no tie.
    tails: list[int] = []
    ends: list[int] = []
    back = [-1] * len(ties)
    for n, (_, j) in enumerate(ties):
        at = bisect_left(tails, j)
        back[n] = ends[at - 1] if at else -1
        tails[at:at + 1], ends[at:at + 1] = [j], [n]
    chain = []
    n = ends[-1] if ends else -1
    while n >= 0:
        chain.append(ties[n])
        n = back[n]
    where: dict[int, int] = {}
    a = b = 0
    for i, j in [*reversed(chain), (len(mine), len(theirs))]:
        if i > a and j > b:
            for x, y, size in difflib.SequenceMatcher(None, mine[a:i], theirs[b:j], autojunk=False).get_matching_blocks():
                where.update((a + x + k, b + y + k) for k in range(size))
        if i < len(mine) and i >= a and j >= b:
            where.update((i + k, j + k) for k in range(RUN))
            a, b = i + RUN, j + RUN
        elif i < len(mine) and i + RUN > a and i - a == j - b:  # ties that overlap go on together
            where.update((i + k, j + k) for k in range(RUN))
            a, b = i + RUN, j + RUN
    return where


def split_global(text: str, pages: list[list[str]]) -> dict[int, str] | None:
    """The transcription cut at the page boundaries of one alignment of the whole book's OCR words (``pages``: each page's words in
    order, running heads left out) against the whole text. Where the page-by-page word matching drifts, this keeps the boundaries
    in step. None when too little of the OCR matches (the caller then matches page by page)."""
    words = list(re.finditer(r"\S+", text))
    theirs = [_loose(m.group()) for m in words]
    mine, owner = [], []
    for index, page in enumerate(pages):
        for word in page:
            mine.append(_loose(word))
            owner.append(index)
    if not mine or not theirs:
        return None
    where = _aligned(mine, theirs)  # OCR word -> transcription word
    if len(where) < 0.5 * min(len(mine), len(theirs)):
        return None
    first: dict[int, int] = {}
    last: dict[int, int] = {}
    for i in sorted(where):
        first.setdefault(owner[i], i)
        last[owner[i]] = i
    counts = [len(page) for page in pages]
    active = sorted(first)
    cuts = [0]
    for before, after in zip(active, active[1:]):
        end_before = where[last[before]] + 1
        start_after = where[first[after]]
        gap = start_after - end_before
        trail = sum(counts[:before + 1]) - 1 - last[before]  # unmatched OCR words after the last match of ``before``
        cuts.append(end_before + max(0, min(trail, gap)) if gap > 0 else end_before)
    cuts.append(len(words))
    out = {}
    for n, page in enumerate(active):
        a, b = cuts[n], cuts[n + 1]
        if b > a:
            out[page] = text[words[a].start():words[b - 1].end()]
    return out or None


def _is_laid(token: Token) -> bool:
    """The transcription was laid over this place before: its first choice is the transcription's word."""
    return bool(token.choices) and token.choices[0].readers == [READER]


def _stands_for(token: Token, again: bool) -> str:
    """The word by which a place is matched to the transcription, "" for a place that has no part in it. A place the
    proofreader settled stands for the word that was there, also when they removed or replaced it: else the
    transcription's word would find no place and be put in again. ``again``: this transcription was laid here before, so a
    word the proofreader wrote where nothing was typed has no counterpart in it."""
    first = token.choices[0].text if token.choices else ""
    if token.by != "user":
        return token.text or (first if _is_laid(token) else "")
    if again and (_is_laid(token) or not token.choices):
        return first
    return token.text or first


def _slots(text: PageText, before: PageText | None = None) -> list[tuple[int, int, str]]:
    """The places the transcription's words may take: (line, place in it, the word it stands for). Running heads and page
    numbers are not typed, except where the proofreader made one of a line that was (``before``: the page until now)."""
    again = before is not None and any(_is_laid(token) for token in before.tokens())
    typed = {token.id for line in before.lines if line.kind in SKIP_KINDS for token in line.tokens
             if _is_laid(token)} if again else set()
    return [(li, ti, word) for li, line in enumerate(text.lines) for ti, token in enumerate(line.tokens)
            if (line.kind not in SKIP_KINDS or token.id in typed) and (word := _stands_for(token, again))]


def _put(token: Token, text: str, ocr: str, why: str) -> None:
    """The transcription's word is shown; ``ocr`` is the other choice. ``why`` "" is no suspect."""
    other = [Choice(ocr, ["heocr"])] if ocr != text else []
    token.text = text
    token.choices = [Choice(text, [READER])] + other
    token.mark, token.why = ("strong", why) if why else ("", "")
    token.review_cause = ""


def _small(token: Token, small: str) -> None:
    """Mark the transcription's word by how it differs from the OCR's in niqqud, punctuation or ו/י only."""
    if token.why not in ("", "transcription_small"):
        return  # a mark of another kind (an unclosed bracket) stays
    ocr = token.choices[1].text if len(token.choices) > 1 else token.text
    token.why = "transcription_small" if ocr != token.text else ""
    token.mark = SMALL.get(small, "") if token.why else ""


def apply(draft: PageText, transcription: str, *, integrity: bool = False, small: str = "hide",
          before: PageText | None = None) -> PageText:
    """The page's draft with the transcription over it. A new draft is returned; the argument is not changed. ``small`` is
    how a difference only in niqqud, punctuation or ו/י is marked: "after" (softly), "show" (strongly) or "hide". ``before`` is the page until now
    when this same transcription may lie over it already: what the proofreader took out of it since then stays out."""
    text = deepcopy(draft)
    slots = _slots(text, before)
    theirs = re.findall(r"\S+", clean(transcription))
    if not slots or not theirs:
        return text
    mine = [text.lines[li].tokens[ti] for li, ti, _ in slots]
    matcher = difflib.SequenceMatcher(None, [_loose(word) for _, _, word in slots], [_loose(w) for w in theirs], autojunk=False)
    inserts: dict[int, list[str]] = {}
    existing = {t.id for t in text.tokens()}
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for i, j in zip(range(i1, i2), range(j1, j2)):
                if mine[i].by == "user":
                    continue
                if not mine[i].text:  # an extra word kept only as the place of the proofreader's note: it shows again
                    _put(mine[i], theirs[j], "", "transcription_extra")
                    continue
                if not _is_laid(mine[i]):
                    _put(mine[i], theirs[j], mine[i].text, "")
                _small(mine[i], small)
            continue
        paired = min(i2 - i1, j2 - j1) if tag == "replace" else 0
        for k in range(paired):
            if mine[i1 + k].by != "user":
                _put(mine[i1 + k], theirs[j1 + k], mine[i1 + k].text, "transcription")
        for i in range(i1 + paired, i2):  # OCR words the transcription does not have
            if mine[i].by != "user":
                _put(mine[i], "", mine[i].text, "transcription_missing")
        if j1 + paired < j2:  # transcription words the OCR does not have: after the OCR word before them
            inserts.setdefault(i2 - 1, []).extend(theirs[j1 + paired:j2])
    order = {token.id: n for n, token in enumerate(before.tokens())} if before is not None else {}
    for at in sorted(inserts, reverse=True):
        li, ti = slots[at][:2] if at >= 0 else (slots[0][0], -1)
        line = text.lines[li]
        beside = line.tokens[ti] if ti >= 0 else None
        box = beside.box if beside else None
        n = 0
        for word in inserts[at]:
            while (ident := f"tx-{beside.id if beside else 'start'}-{n}") in existing:
                n += 1  # settled by the proofreader before: another word
            existing.add(ident)
            token = Token(id=ident, text=word, box=box)
            _put(token, word, "", "transcription_extra")
            ti += 1
            while ti < len(line.tokens) and order.get(line.tokens[ti].id, len(order)) < order.get(ident, 0):
                ti += 1  # a word the proofreader wrote before this one stays before it
            line.tokens.insert(ti, token)
    _heads(text, [li for li, _, _ in slots])
    if integrity:
        _unclosed(text)
    return text


def _heads(text: PageText, lines: list[int]) -> None:
    """The first or last two lines of the page that none of the transcription's words matches is the page's head or foot (the issue,
    the date, the page number), not a missing text: it is kept as the OCR read it, as a running head, with no suspect."""
    distinct = sorted(set(lines))
    for li in distinct[:2] + distinct[-2:]:
        line = text.lines[li]
        words = [t for t in line.tokens if t.text or t.why == "transcription_missing"]
        if not words or any(t.why != "transcription_missing" or t.by == "user" for t in words):
            continue
        for token in words:
            token.text = token.choices[1].text
            token.choices, token.mark, token.why = [Choice(token.text, ["heocr"])], "", ""
        if line.by != "user":  # what the proofreader called this line stays
            line.kind = "running_head"


def _unclosed(text: PageText) -> None:
    """Soft marks on a bracket or quotation mark that is opened and not closed (or the other way round)."""
    stack: list[tuple[str, Token]] = []

    def flag(token: Token) -> None:
        if token.by != "user" and not token.mark:
            token.mark, token.why = "soft", "unclosed"

    for line in text.lines:
        if line.kind in SKIP_KINDS:
            continue
        for token in line.tokens:
            for char in token.text:
                if char in OPENERS:
                    stack.append((char, token))
                elif char in CLOSERS:
                    if stack and stack[-1][0] == CLOSERS[char]:
                        stack.pop()
                    else:
                        flag(token)
    for _, token in stack:
        flag(token)
    paragraphs: dict[int, list[Token]] = {}
    for line in text.lines:
        if line.kind not in SKIP_KINDS:
            for token in line.tokens:
                if any(c in token.text for c in STRAIGHT):
                    paragraphs.setdefault(line.paragraph, []).append(token)
    for tokens in paragraphs.values():
        if sum(c in STRAIGHT for t in tokens for c in t.text) % 2:
            flag(tokens[-1])
