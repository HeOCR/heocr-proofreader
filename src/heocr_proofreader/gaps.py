"""Extra space between two lines in the print (between stanzas above all) that the typed Word file doesn't have.

Typists miss it easily, and nothing in the words tells. The space is measured on the lines as they were read, against the page's usual
distance between lines. Where it is clearly larger and the typed file goes on with no empty line, the first word after it gets a soft
mark (why "gap"): a place to look at. Nothing is ever changed for it, neither the text nor the file.

It is silent where it can't be sure: on a page with lines side by side, beside a heading, a caption or an ornament, at a footnote, under the page's first line, and
where the words before and after the space are not neighbours in the typed file.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from itertools import pairwise
from statistics import median

from heocr_proofreader import imported
from heocr_proofreader.model import PageText, TextLine, Token

WHY = "gap"
BODY = ("text", "verse")
PROSE, VERSE = 1.45, 1.28  # so many times the usual distance is an extra space
MOST = 4.0  # more than that is a picture, a new page's top, or lines that nobody read
_NOTE = re.compile(r"\W*(?:\d{1,3}\W*\)|\*+\W*\))")  # a line that begins as a footnote does, whatever it was read as
FEWEST = 6  # with fewer distances on the page, nothing says what is usual


def _distance(above: TextLine, below: TextLine) -> float:
    """From line to line by their tops and by their feet, the smaller: a tall letter or niqqud moves only one of them."""
    return min(below.box[1] - above.box[1], below.box[3] - above.box[3])


def _beside(lines: list[TextLine]) -> bool:
    """Some lines stand side by side: columns, a table, notes in the margin."""
    rows = sorted((line.box for line in lines), key=lambda box: box[1])
    for k, one in enumerate(rows):
        for other in rows[k + 1:]:
            shared = min(one[3], other[3]) - max(one[1], other[1])
            if shared <= 0 and other[1] > one[3]:
                break
            if shared > .5 * min(one[3] - one[1], other[3] - other[1]) and (one[2] <= other[0] + .01 or other[2] <= one[0] + .01):
                return True
    return False


def wide(lines: list[TextLine]) -> list[tuple[TextLine, TextLine]]:
    """The neighbouring lines of the page with an extra space between them, in reading order."""
    placed = [line for line in lines if line.box]
    if _beside([line for line in placed if line.kind in BODY]):
        return []
    pairs = [(a, b) for a, b in pairwise(placed) if a.kind in BODY and b.kind in BODY
             and b.box[1] > a.box[1] and min(a.box[2], b.box[2]) > max(a.box[0], b.box[0])]
    if len(pairs) < FEWEST:
        return []
    far = {id(b): _distance(a, b) for a, b in pairs}
    usual = median(far.values())
    if usual <= 0:
        return []
    top = min(placed, key=lambda line: line.box[1])  # it may be the running head, read as text
    return [(a, b) for a, b in pairs if a is not top and not _NOTE.match(b.text)
            and (VERSE if a.kind == b.kind == "verse" else PROSE) * usual <= far[id(b)] < MOST * usual
            and _letters(a) and _letters(b)]


def _letters(line: TextLine) -> bool:
    """A line of words: not a star, a rule or a number between two parts."""
    return len(re.findall(r"[^\W\d_]", line.text)) > 3


def _shown(between: str) -> bool:
    """The typed Word file has an empty line here, other space that it was given, or a new page: ``typed_word`` gives each of these
    more than the two line ends between any two paragraphs."""
    return "\f" in between or between.count("\n") > 2


def mark(text: PageText, transcription: str) -> None:
    """Mark the first word after each extra space that the typed Word file doesn't have. ``transcription`` is the file's text for this page,
    laid over ``text`` already."""
    for token in text.tokens():
        if token.why == WHY and token.by != "user":
            token.mark = token.why = ""  # judged again below
    found = wide(text.lines)
    if not found:
        return
    clean = imported.clean(transcription)
    words = list(re.finditer(r"\S+", clean))
    laid = [(line.id, token) for line in text.lines for token in line.tokens if (typed := imported.typed_word(token)) is not None and typed]
    at: dict[int, int] = {}
    for mine, theirs, size in SequenceMatcher(None, [imported.typed_word(t) for _, t in laid], [w.group() for w in words],
                                              autojunk=False).get_matching_blocks():
        at |= {id(laid[mine + k][1]): theirs + k for k in range(size)}
    for above, below in found:
        if any(token.why == WHY and token.by == "user" for token in below.tokens):
            continue  # answered
        last = next((t for t in reversed(above.tokens) if imported.typed_word(t)), None)
        first = next((t for t in below.tokens if imported.typed_word(t)), None)
        if last is None or first is None or at.get(id(last), -2) + 1 != at.get(id(first), -1):
            continue  # the lines are typed elsewhere
        if any(len(token.choices) > 1 and not token.choices[1].text for token in (last, first)):
            continue  # words of the file that were not read: a whole line of them may stand in that space
        before, after = words[at[id(last)]], words[at[id(first)]]
        if _shown(clean[before.end():after.start()]) or _stanza(clean, before.start(), before.end(), after.start()):
            continue
        place = next((t for t in below.tokens if t.by != "user" and not t.mark and t.text), None)
        if place is not None:
            place.mark, place.why = "soft", WHY


def _stanza(clean: str, start: int, end: int, after: int) -> bool:
    """The file has its verses in one paragraph, each on a line of its own: there, a new paragraph is a new stanza."""
    if clean.count("\n", end, after) < 2:
        return False
    paragraph = clean[clean.rfind("\n\n", 0, start) + 1:end]
    return "\n" in paragraph.strip()
