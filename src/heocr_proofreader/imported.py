"""An existing transcription (typed by volunteers) laid over the OCR draft of each page.

The transcription is the default: every word shows the transcription's version. Only where the transcription and the OCR
disagree in letters is the place marked "strong", with the transcription's word first and the OCR's word second, so the
proofreader steps through the suspects only. Differences in niqqud, punctuation and full or defective spelling (ו, י) are
not suspects. A word the proofreader already settled is never touched.

Nothing here reads a file: ``clean`` and ``anchors_in`` work on text, ``apply`` on a page's draft.
"""

from __future__ import annotations

import difflib
import re
from copy import deepcopy
from dataclasses import replace
from typing import Callable

from heocr_proofreader.model import Choice, PageText, TextLine, Token

SKIP_KINDS = ("running_head", "page_number")
READER = "transcript"
WHY = ("transcription", "transcription_missing", "transcription_extra", "unclosed")

_WORK_MARK = re.compile(r"&{3}\s*")
_QUOTE_MARK = re.compile(r"(?<![\w\u0590-\u05ff])(?:התחלהה|סוףף)(?![\w\u0590-\u05ff])\s*")
_TITLE = re.compile(r"\[[^\]\n]*\]\s*(?:/\s*)?")
_HEADING = re.compile(r"^\s*#{1,6}\s*", re.M)
OPENERS = {"(": ")", "[": "]", "{": "}", "«": "»", "“": "”", "‘": "’"}
CLOSERS = {v: k for k, v in OPENERS.items()}
STRAIGHT = ('"', "״", "'")


def clean(text: str) -> str:
    """Editing marks that are not in the print: ``&&&`` (start of a work), ``[a title added by the typist]``, the marks around an indented quote (התחלהה, סוףף), a Markdown heading mark."""
    text = _HEADING.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = _WORK_MARK.sub("", text)
    text = _QUOTE_MARK.sub("", text)
    return _TITLE.sub("", text)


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


def _slots(text: PageText) -> list[tuple[int, int]]:
    return [(li, ti) for li, line in enumerate(text.lines) if line.kind not in SKIP_KINDS
            for ti, token in enumerate(line.tokens) if token.text]


def _put(token: Token, text: str, ocr: str, why: str) -> None:
    """The transcription's word is shown; ``ocr`` is the other choice. ``why`` "" is no suspect."""
    other = [Choice(ocr, ["heocr"])] if ocr != text else []
    token.text = text
    token.choices = [Choice(text, [READER])] + other
    token.mark, token.why = ("strong", why) if why else ("", "")
    token.review_cause = ""


def apply(draft: PageText, transcription: str, *, integrity: bool = False) -> PageText:
    """The page's draft with the transcription over it. A new draft is returned; the argument is not changed."""
    text = deepcopy(draft)
    slots = _slots(text)
    theirs = re.findall(r"\S+", clean(transcription))
    if not slots or not theirs:
        return text
    mine = [text.lines[li].tokens[ti] for li, ti in slots]
    matcher = difflib.SequenceMatcher(None, [_loose(t.text) for t in mine], [_loose(w) for w in theirs], autojunk=False)
    inserts: dict[int, list[str]] = {}
    existing = {t.id for t in text.tokens()}
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for i, j in zip(range(i1, i2), range(j1, j2)):
                if mine[i].by != "user" and not (mine[i].choices and mine[i].choices[0].readers == [READER]):
                    _put(mine[i], theirs[j], mine[i].text, "")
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
    for at in sorted(inserts, reverse=True):
        li, ti = slots[at] if at >= 0 else (slots[0][0], -1)
        line = text.lines[li]
        before = line.tokens[ti] if ti >= 0 else None
        box = before.box if before else None
        new = []
        for n, word in enumerate(inserts[at]):
            ident = f"tx-{before.id if before else 'start'}-{n}"
            if ident in existing:
                continue
            token = Token(id=ident, text=word, box=box)
            _put(token, word, "", "transcription_extra")
            new.append(token)
        line.tokens[ti + 1:ti + 1] = new
    if integrity:
        _unclosed(text)
    return text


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
