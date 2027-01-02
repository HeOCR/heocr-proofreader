"""An existing transcription (typed by volunteers) laid over the OCR draft of each page.

The transcription is the default: every word shows the transcription's version. Only where the transcription and the OCR
disagree in letters is the place marked "strong", with the transcription's word first and the OCR's word second, so the
proofreader steps through the suspects only; full or defective spelling (ו, י) is a difference in letters too. A difference only
in punctuation or niqqud is a small one (why "transcription_small"): by the person's setting it is marked softly, to look at
after the others ("after"), strongly ("show"), or not at all ("hide"). Niqqud has a setting of its own (``AUTO``). A word the
proofreader already settled is never touched.

Nothing here reads a file: ``clean`` works on text, ``apply`` on a page's draft.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from itertools import pairwise
from typing import Callable, Container, Iterable

from heocr_proofreader import typed_words
from heocr_proofreader.layout_columns import crosses_columns, in_file_order, latin_rows
from heocr_proofreader.model import Choice, PageText, Reading, TextLine, Token, renumber, worked_on

SKIP_KINDS = ("running_head", "page_number")
READER = "transcript"
SETTLED = "settled"  # "reads" the word a person settled here, beside another one that a newer typed file has
CHANGED = "transcription_changed"
_ADDED = re.compile(r"t[0-9a-f]{8}")  # the id of a word that the proofreader added (``editing.new_id``)
WHY = ("transcription", "transcription_missing", "transcription_extra", "transcription_small", "transcription_moved", "transcription_unread",
       CHANGED, "unclosed")
SMALL = {"after": "soft", "show": "strong", "hide": ""}  # the mark of a small difference, by the setting
AUTO = "auto"  # niqqud alone is marked softly on a pointed page, and not on one with little or none
POINTED = .8  # of a page's words have niqqud: a pointed page

_WORK_MARK = re.compile(r"&{3}[^\S\f]*")  # a form feed is a page break, and stays
_QUOTE_MARK = re.compile(r"(?<![\w\u0590-\u05ff])(?:התחלהה|סוףף)(?![\w\u0590-\u05ff])[^\S\f]*")
# A title that the typist added has a line to itself, or stands before "/". Other brackets, "[...]" above all, are in the print.
_TITLE = re.compile(r"^[^\S\n\f]*\[(?=[^\]\n\f]*[^\W\d_])[^\]\n\f]*\][^\S\n\f]*(?:/[^\S\n\f]*|(?:\n|(?=\f)|\Z))", re.M)
_HEADING = re.compile(r"^[^\S\f]*#{1,6}[^\S\f]*", re.M)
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


def loose(word: str) -> str:
    key = _key(word)
    return key.replace("ו", "").replace("י", "") or key


_DASHES = dict.fromkeys(map(ord, "־‐‑‒–—―−"), "-")
_CONVENTION = {**_DASHES, **dict.fromkeys(map(ord, "״“”„‟″"), '"'), **dict.fromkeys(map(ord, "׳’‘‚‛′"), "'"), ord("…"): "...",
               **dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2060\u2066\u2067\u2068\u2069\ufeff"))}
_TOGETHER = 4  # so many words at most are one word, or a few others, in the other text


def _house(words: str) -> str:
    """The words as any publisher would set them: which maqaf, dash, quotation mark or dots were chosen, and whether there are
    spaces around a dash, is a convention of the typist or the printer and no mistake. The points of one letter may be stored
    in any order."""
    words = unicodedata.normalize("NFD", words).translate(_CONVENTION)
    return re.sub(r"\s*-\s*", "-", re.sub("-+", "-", words).replace("\'\'", '"')).strip()


_SLASH = re.compile(r"(\s*)(/(?:\s*/)*)(\s*)")  # one, or the two between stanzas


def _alike(typed: str, read: str) -> bool:
    """The typed words say what was read, but for a convention or a sign that the readers often get wrong: a run of dots counts as three,
    a slash is read as an upright line or not at all. The spaces around a slash are judged in ``_slashes``."""
    if typed == read:
        return True
    typed, read = (_SLASH.sub(lambda m: "/" * m[2].count("/"), words)
                   for words in (_house(typed), re.sub(r"\.{2,}", "...", _house(read)).replace("|", "/")))
    return typed == read or "/" in typed and "/" not in read and " ".join(typed.replace("/", " ").split()) == " ".join(read.split())


def _are_words(text: str) -> bool:
    from heocr_proofreader.deciding._doubt import _known, unpointed

    words = [re.sub(r"[\W_]", "", unpointed(word)) for word in re.split(r"[\s-]+", text.translate(_CONVENTION)) if _key(word)]
    return bool(words) and all(len(word) > 1 and _known(word) for word in words)


def _only_spaces(typed: str, read: str) -> bool:
    """The reader joined words, or broke one: the letters are the same, and only as typed are they words."""
    if "/" in typed and _alike(typed, read):
        return True
    one, other = ("".join(_house(_bare(words)).split()) for words in (typed, read))
    if one != other or re.search(r"[^\W\u05d0-\u05ea]", one):  # only Hebrew: a word in another language is in no list here
        return False
    return _house(_bare(typed)) == _house(_bare(read)) or _are_words(typed) and not _are_words(read)


def _bare(words: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", words) if not unicodedata.combining(c))


def pointed(text: PageText) -> bool:
    """Most of the words read from the page have niqqud. On a page with a few pointed words the readers often miss a single
    point, or fill in the usual ones, so there a difference in niqqud says little."""
    read = [_read_there(token) if _is_laid(token) else token.text
            for line in text.lines if line.kind not in SKIP_KINDS for token in line.tokens]
    read = [word for word in read if len(_key(word)) > 1]
    return bool(read) and sum(_bare(word) != unicodedata.normalize("NFD", word) for word in read) >= POINTED * len(read)


def small_kind(typed: str, read: str) -> str:
    """How two words that say the same differ: "niqqud" (only in it), "punctuation" (with niqqud or without), or "" for not at all."""
    if _alike(typed, read):
        return ""
    return "niqqud" if _alike(_bare(typed), _bare(read)) else "punctuation"


def difference(token: Token) -> str:
    """The kind of a small difference that the transcription has here, also where it is not marked; "" for any other place."""
    if not _is_laid(token) or len(token.choices) < 2:
        return ""
    typed, read = token.choices[0].text, token.choices[1].text
    if token.why != "transcription_small" and (loose(typed) != loose(read) or _key(typed) != _key(read)):
        return ""
    return small_kind(typed, read) or ("punctuation" if token.why == "transcription_small" else "")  # the spaces around a slash


def _divided(mine: list[str], theirs: list[str], ends: list[bool]) -> list[tuple[int, int, int, int, bool]]:
    """Where the same letters are divided into words in another way around a hyphen or a dash, or because the reader lost a space or put one
    in: (from, to in ``mine``, from, to in ``theirs``, whether that is only a convention). ``ends``: the words of ``mine`` that end a
    printed line."""
    found = []
    keys, other = [loose(w) for w in mine], [loose(w) for w in theirs]
    ways = sorted(((a, b) for a in range(1, _TOGETHER + 1) for b in range(1, _TOGETHER + 1) if a != b), key=sum)
    i = j = 0
    while i < len(mine):
        hit = next(((n, a, b) for n in range(j, len(theirs)) for a, b in ways
                    if i + a <= len(mine) and n + b <= len(theirs)
                    and keys[i] and other[n] and keys[i + a - 1] and other[n + b - 1]
                    and "".join(keys[i:i + a]) == "".join(other[n:n + b])), None)
        if hit:
            n, a, b = hit
            print_, typed = " ".join(mine[i:i + a]), " ".join(theirs[n:n + b])
            # a word that the printed line broke, typed whole
            whole = "".join(re.sub("-$", "", w.translate(_CONVENTION)) if ends[i + k] and k < a - 1 else w + " "
                            for k, w in enumerate(mine[i:i + a]))
            spaces = _only_spaces(typed, print_)
            if spaces or "-" in (print_ + typed).translate(_CONVENTION):
                found.append((i, i + a, n, n + b, spaces or _house(typed) in (_house(print_), _house(whole))))
                i, j = i + a, n + b
                continue
        i += 1
    return found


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


def cut_by_words(text: str, pages: list[list[str]],
                 edges: list[tuple[list[str], list[str]]] | None = None) -> tuple[list[int | None], list[int]] | None:
    """Where each image's text starts in the typed text, by one alignment of the whole book's OCR words (``pages``: each page's words
    in order, running heads left out; ``edges``: these, above and below each page) against it: ([its first letter, or None], [the images whose start is a guess]). None when too
    little of the OCR matches (the caller then matches page by page)."""
    words = list(re.finditer(r"\S+", text))
    found = typed_words.cut([loose(m.group()) for m in words], [[loose(word) for word in page] for page in pages], _aligned,
                            [tuple([loose(word) for word in side] for side in edge) for edge in edges] if edges else None)
    if found is None:
        return None
    return [None if at is None else words[at].start() for at in found.starts], found.unsure


def same_starts(old: str, new: str, starts: list[int | None]) -> list[int | None] | None:
    """Where the images start in a newer copy of the same typed text: each at the word it started with, or at the first one after it
    that is still there. None when too little of the old text is in it: that is another text."""
    mine, theirs = list(re.finditer(r"\S+", old)), list(re.finditer(r"\S+", new))
    where = _aligned([m.group() for m in mine], [m.group() for m in theirs])
    if not where or len(where) < .5 * max(len(mine), len(theirs)):
        return None
    kept = sorted(where)
    found: list[int | None] = []
    for start in starts:
        if start is None:
            found.append(None)
            continue
        word = bisect_left([m.start() for m in mine], start) if start else 0
        at = bisect_left(kept, word)
        found.append(0 if not word else theirs[where[kept[at]]].start() if at < len(kept) else len(new))
    return found


def parts_from(text: str, starts: list[int | None]) -> dict[int, str]:
    """Each image's part of the text, from its start to the next one's."""
    at = [(n, start) for n, start in enumerate(starts) if start is not None]
    ends = [start for _, start in at[1:]] + [len(text)]
    return {n: part for (n, start), end in zip(at, ends) if (part := text[start:end].rstrip())}


def note_homes(notes: list[str], on: list[int], parts: list[str], pages: list[list[str]]) -> list[list[tuple[int, int]]]:
    """The images each typed note is printed on (``typed_words.homes``). ``parts``: the body text on each image, ``pages``: the
    words read from it."""
    rest = []
    for part, page in zip(parts, pages):
        read = [loose(word) for word in page]
        body = _aligned(read, [loose(word) for word in part.split()])
        rest.append([word for i, word in enumerate(read) if i not in body])
    return typed_words.homes([[loose(word) for word in note.split()] for note in notes], on, rest, _aligned)


def _is_laid(token: Token) -> bool:
    """The transcription was laid over this place before: its first choice is the transcription's word."""
    return bool(token.choices) and token.choices[0].readers == [READER]


def typed_word(token: Token) -> str | None:
    """The typed file's word at this place ("" where it has none); None where the file was not laid."""
    return token.choices[0].text if _is_laid(token) else None


def compared(text: PageText) -> bool:
    """The transcription lies over the page, beside what was read from its image."""
    return bool(text.readings) and any(_is_laid(token) for token in text.tokens())


ONE_SIDED = ("transcription_missing", "transcription_extra")


def _answer(token: Token) -> str:
    """Where a one-sided place stands: "open", the side a person took ("typed" or "read"), or "" for anything else they did."""
    if token.by != "user":
        return "" if token.review_source else "open"
    if token.settled_by != "word":
        return token.settled_by if token.settled_by == "page" else ""
    return {token.choices[1].text: "read", token.choices[0].text: "typed"}.get(token.text, "")


def runs(text: PageText) -> list[list[str]]:
    """Words in a row that only the file has, or only the scan, and that stand alike: all open, or all answered the same way. Each run
    is one difference. It may go on over the end of a line. A dash or dots between two of its words belong to it. Worked out from the
    places themselves, so it also holds for older books and after a page is read again."""
    found: list[list[str]] = []
    run: list[str] = []
    between: list[str] = []
    now = None
    size = 0

    def close() -> None:
        if size > 1:
            found.append(run)

    for line in text.lines:
        if line.kind in SKIP_KINDS:
            continue
        for token in line.tokens:
            if not token.text and not any(choice.text for choice in token.choices) and not token.mark:
                continue  # nothing is here, in the file or on the scan
            lone = token.why != CHANGED and _is_laid(token) and len(token.choices) == 2 and bool(token.choices[0].text) != bool(token.choices[1].text)
            side = (bool(token.choices[0].text), _answer(token)) if lone else None
            if lone and token.why in ONE_SIDED and side[1]:
                if side == now:
                    run += [*between, token.id]
                    size += 1
                else:
                    close()
                    run, now, size = [token.id], side, 1
                between = []
            elif lone and now and side == now and not _key(token.choices[0].text or token.choices[1].text):
                between.append(token.id)
            else:
                close()
                run, between, now, size = [], [], None, 0
    close()
    return found


def strong_places(text: PageText, why: str = "") -> int:
    """The places that ask for a decision (``why``: of these kinds only). A run asks for one."""
    strong = {token.id for token in text.tokens() if token.mark == "strong" and token.why.startswith(why)}
    return len(strong) - sum(max(0, len(strong.intersection(run)) - 1) for run in runs(text))


def lost_place(text: PageText) -> bool:
    """Fewer than half the typed words match here. Count the original comparison, even after a decision."""
    words = found = 0
    for token in text.tokens():
        if not _is_laid(token):
            continue
        if token.why == "transcription_unread":
            return True
        key = _key(token.choices[0].text)
        if key:
            words += 1
            if len(token.choices) == 1 or key == _key(token.choices[1].text):
                found += 1
    return 2 * found < words


_NIQQUD = re.compile(r"[\u05b0-\u05bd\u05bf\u05c1\u05c2\u05c7]")


def points_only(token: Token, *, final_sign: bool = False) -> bool:
    """Only the points differ. Check words ending in a sign separately against both local readings."""
    if (token.mark != "soft" or token.why != "transcription_small" or token.by == "user"
            or not _is_laid(token) or len(token.choices) < 2 or not token.text or token.text != token.choices[0].text):
        return False
    read = unicodedata.normalize("NFD", _read_there(token))
    pattern = "[א-ת]+[.,!?:;]" if final_sign else "[א-ת]+"
    return (bool(re.fullmatch(pattern, token.text) and _NIQQUD.search(read))
            and _NIQQUD.sub("", read) == unicodedata.normalize("NFD", token.text))


def unpointed_page(text: PageText, typed: str) -> bool:
    """One point anywhere in the original page, even outside the aligned words, rules out the shortcut."""
    return (bool(typed.strip()) and not _NIQQUD.search(unicodedata.normalize("NFD", typed))
            and compared(text) and not lost_place(text))


def skippable_points(text: PageText, *, final_sign: bool = False) -> set[str]:
    """Keep both sides of a doubled word and words beside a detached sign or gap."""
    words = list(text.tokens())
    skip = set()
    for i, token in enumerate(words):
        if not points_only(token, final_sign=final_sign):
            continue
        neighbours = words[max(i - 1, 0):i] + words[i + 1:i + 2]
        if all(_key(t.text) and _key(t.text) != _key(token.text) for t in neighbours):
            skip.add(token.id)
    return skip


def confirmed_endings(text: PageText, readings: dict[str, Reading]) -> set[str]:
    """Both local readers must put the same letters and the very same sign in this word's box."""
    candidates = skippable_points(text, final_sign=True)
    for name in ("heocr", "heocr-n2"):
        reading = readings.get(name)
        if (not candidates or name not in text.readings or not reading or reading.status != "ok"
                or reading.reason or reading.family != "heocr" or reading.reader != name
                or reading.page and reading.page != text.page):
            return set()
        seen = set()
        for line in reading.lines:
            for word in line.words:
                if word.box:
                    left, top, right, bottom = word.box
                    # A detached sign can inherit a whole word. Reject narrow, sign-sized boxes.
                    if right - left >= bottom - top > 0:
                        seen.add((word.box, _NIQQUD.sub("", unicodedata.normalize("NFD", word.text))))
        candidates = {t.id for t in text.tokens() if t.id in candidates and len(t.choices) == 2 and (t.box, t.text) in seen}
    return candidates


def _file_was_right(token: Token) -> bool:
    """The proofreader looked at a difference here and left the transcription's word."""
    return (token.by == "user" and token.settled_by == "word" and _is_laid(token) and len(token.choices) > 1
            and token.text == token.choices[0].text)


def _stands_for(token: Token) -> str:
    """The word by which a place is matched to the transcription, "" for a place that has no part in it. A place the
    proofreader settled stands for the word that was there, also when they removed it: else the transcription's word would
    find no place and be put in again."""
    first = token.choices[0].text if token.choices else ""
    if (typed := _typed_before(token)) is not None:  # the word of the file, and for one that it did not have, the word of the scan
        return typed or token.text or _read_there(token)
    if token.by != "user":
        return token.text or (first if _is_laid(token) else "")
    return token.text or first


def _typed_before(token: Token) -> str | None:
    """The word that the typed file had at a place a person settled; None when it was not laid over the place."""
    return token.choices[0].text if token.by == "user" and _is_laid(token) else None


def pending_answers(text: PageText) -> PageText:
    """Keep an unresolved app answer through the draft made for another Word revision."""
    if not any(t.why == CHANGED and t.by != "user" for t in text.tokens()):
        return text
    held = deepcopy(text)
    for token in held.tokens():
        if token.why == CHANGED and token.by != "user" and any(SETTLED in c.readers for c in token.choices):
            token.by = "user"  # temporary, until _typed_again compares the new file
    return held


def _typed_again(token: Token, typed: str) -> None:
    """A typed file is laid over a place that a person settled while the file had another word there. Their word is never changed by
    the program, and a word corrected in the file is never dropped: the place is open again with both, and until someone
    chooses, the page says what the file says."""
    if token.why == CHANGED and token.mark and not token.settled_by:
        token.text = next(c.text for c in token.choices if SETTLED in c.readers)
        token.mark, token.settled_by = "", "word"
    elif typed == token.choices[0].text:
        return
    if typed == token.text:  # corrected in the file as it was settled here
        token.choices[0].text = typed
        return
    read = [choice.text for choice in token.choices[1:] if choice.readers != [SETTLED]][:1]
    token.choices = [Choice(typed, [READER]), Choice(token.text, [SETTLED])]
    for word in read:
        if word == token.choices[1].text:
            token.choices[1].readers.append("heocr")
        elif word != typed:
            token.choices.append(Choice(word, ["heocr"]))
    token.text, token.by, token.settled_by, token.looked = typed, "draft", "", False
    token.mark, token.why, token.review_cause = "strong", CHANGED, ""


def _slots(text: PageText) -> list[tuple[int, int, str]]:
    """The places the transcription's words may take: (line, place in it, the word it stands for). Running heads and page
    numbers are not typed."""
    return [(li, ti, word) for li, line in enumerate(text.lines) for ti, token in enumerate(line.tokens)
            if line.kind not in SKIP_KINDS and (word := _stands_for(token))]


def _put(token: Token, text: str, ocr: str, why: str) -> None:
    """The transcription's word is shown; ``ocr`` is the other choice. ``why`` "" is no suspect."""
    other = [Choice(ocr, ["heocr"])] if ocr != text else []
    token.text = text
    token.choices = [Choice(text, [READER])] + other
    token.mark, token.why = ("strong", why) if why else ("", "")
    token.review_cause = ""


def _same_convention(text: PageText) -> None:
    """Take the small marks off neighbouring words that are the same but for a convention: a dash that stands alone in the print
    and is typed at the end of the word before it."""
    row = [t for line in text.lines if line.kind not in SKIP_KINDS for t in line.tokens]
    for at, token in enumerate(row):
        if token.why != "transcription_small":
            continue
        if not token.text and not _read_there(token).strip("/|") and (
                at and "/" in row[at - 1].text or at + 1 < len(row) and row[at + 1].text.startswith("/")):
            token.mark = token.why = ""  # typed, but joined to the word beside it
            continue
        for size in range(2, _TOGETHER + 2):
            for start in range(max(0, at - size + 1), at + 1):
                near = row[start:start + size]
                if (all(t.by != "user" and _is_laid(t) and t.why in ("", "transcription_small") for t in near)
                        and _alike(" ".join(t.text for t in near if t.text), " ".join(w for t in near if (w := _read_there(t))))):
                    for t in near:
                        t.mark = t.why = ""


def _printed_slashes(readings: Iterable[Reading]) -> dict[tuple[str, str], tuple[bool | None, bool | None]]:
    """Whether the print has a space before and after each slash, by the words around it. None: the readers do not agree, only one saw
    the slash, or the printed line ends there."""
    seen: dict[tuple[str, str], dict[str, set]] = {}
    for reading in readings:
        rows = [_house(line.text).replace("|", "/") for line in reading.lines if line.kind not in SKIP_KINDS and line.text.strip()]
        for n, row in enumerate(rows):
            for m in _SLASH.finditer(row):
                left, right = row[:m.start()], row[m.end():]
                sides = bool(m[1]) if left else None, bool(m[3]) if right else None
                beside = _beside(left or (rows[n - 1] if n else ""), right or (rows[n + 1] if n + 1 < len(rows) else ""))
                if all(beside):
                    seen.setdefault(beside, {}).setdefault(reading.reader, set()).add(sides)
    found = {}
    for beside, by in seen.items():
        shapes = set().union(*by.values())
        found[beside] = tuple(next(iter(side)) if len(by) > 1 and len(side) == 1 else None for side in map(set, zip(*shapes)))
    return found


def _beside(left: str, right: str) -> tuple[str, str]:
    """The last word before a slash and the first one after it."""
    before, after = left.replace("/", " ").split(), right.replace("/", " ").split()
    return loose(before[-1]) if before else "", loose(after[0]) if after else ""


def _slashes(text: PageText, readings: Iterable[Reading], marks: dict[str, str]) -> None:
    """Mark a slash that was not typed with the printed spaces. A printed space that was not typed is a mistake. A space that is only typed
    is one where the print has none on either side ("this/that"); after a single one it balances the slash between two verses."""
    row = [(t, line) for line in text.lines if line.kind not in SKIP_KINDS for t in line.tokens if t.text]
    if not any("/" in t.text for t, _ in row) or not (printed := _printed_slashes(readings)):
        return
    typed, starts = "", []
    for token, _ in row:
        starts.append(len(typed))
        typed += token.text + " "
    typed = typed[:-1]
    at = lambda place: bisect_right(starts, place) - 1
    spans: list[list] = []  # [first word, last word, the changes in them]
    for m in _SLASH.finditer(typed):
        before, after = printed.get(_beside(typed[:m.start()], typed[m.end():]), (None, None))
        never = before is False and after is False
        left = "" if never else " " if before else m[1]
        right = "" if never else " " if after else m[3]
        if (left, right) == (m[1], m[3]):
            continue
        first = at(m.start() - 1 if len(left) < len(m[1]) else m.start(2))
        last = at(m.end() if len(right) < len(m[3]) else m.end(2) - 1)
        change = (m.start(), m.end(), left + m[2] + right)
        if spans and first <= spans[-1][1]:
            spans[-1][1] = last
            spans[-1][2].append(change)
        else:
            spans.append([first, last, [change]])
    for first, last, changes in spans:
        place, line = row[first]
        words = [t for t, _ in row[first:last + 1]]
        if (any(home is not line for _, home in row[first:last + 1])
                or any(t.by == "user" or not _is_laid(t) or t.why for t in words)):
            continue
        start, end = starts[first], starts[last] + len(row[last][0].text)
        should = typed[start:end]
        for a, b, new in reversed(changes):
            new = new.lstrip() if a < start else new
            should = should[:max(a - start, 0)] + (new.rstrip() if b > end else new) + should[b - start:]
        whole = typed[start:end]
        for other in words[1:]:  # one place for them all, so that one answer puts all of them right
            _put(other, "", _read_there(other), "")
        _put(place, whole, should, "transcription_small")
        place.mark = marks["punctuation"]


def _put_in(token: Token) -> bool:
    """A typed word that was put between the places that were read."""
    return token.id.startswith("tx-") and len(token.choices) > 1


def _between_lines(text: PageText, source: list[Token], before: Token, after: Token, edges: set[int]) -> bool:
    """A whole short line read near the head or foot, but printed between two matched body lines."""
    rows = {t.id: i for i, line in enumerate(text.lines) for t in line.tokens}
    here = {rows[t.id] for t in source}
    a, b = rows[before.id], rows[after.id]
    if not here & edges or a >= b or max(here | {a, b}) - min(here | {a, b}) > 4:
        return False
    if any(text.lines[i].by == "user" or text.lines[i].kind not in ("text", "verse") for i in here | {a, b}):
        return False
    if {t.id for i in here for t in text.lines[i].tokens} != {t.id for t in source}:
        return False
    if not all(t.by == "draft" and not t.why and _key(t.text) and _key(t.text) == _key(_read_there(t))
               for t in (before, after)):
        return False
    right, left = source
    if not all(t.exact and t.box for t in (before, right, left, after)):
        return False
    x, y = right.box, left.box
    overlap = min(x[3], y[3]) - max(x[1], y[1])
    if not (y[0] < y[2] <= x[0] < x[2] and overlap >= .5 * min(x[3] - x[1], y[3] - y[1]) > 0
            and before.box[3] <= min(x[1], y[1]) < max(x[3], y[3]) <= after.box[1]):
        return False
    # A line at the same height in a neighbouring column is not enough.
    for i in (a, b):
        boxes = [t.box for t in text.lines[i].tokens if t.exact and t.box and t.text and _read_there(t)]
        if not boxes or max(box[2] for box in boxes) <= y[0] or min(box[0] for box in boxes) >= x[2]:
            return False
    return True


def move_places(text: PageText) -> dict[str, dict[str, list[str]]]:
    """Recover both places from the saved choices. Only the window needs this, including for older books."""
    if not any(t.why == "transcription_moved" for t in text.tokens()):
        return {}
    # A later heading classification can change a line's kind after the move.
    # Its saved comparison slots still identify the original position.
    row = [t for t in text.tokens() if _is_laid(t)]
    # _show_move leaves the printed words in empty slots and copies their boxes to the inserted words.
    typed = [t for t in row if _put_in(t) and not _read_there(t)]
    read = [t for t in row if not t.choices[0].text and _read_there(t) and not t.why]
    seen = [(w.box, loose(_read_there(w))) for w in read]
    places = {}
    for start, token in enumerate(typed):
        if token.why != "transcription_moved":
            continue
        group = [token]
        for word in typed[start + 1:]:
            if word.why:
                break
            group.append(word)
        keys = [(w.box, loose(w.choices[0].text)) for w in group]
        # A misread word may separate two parts of one move. The endpoints still
        # identify both places. Unboxed copies need a unique full sequence.
        matches = [i for i in range(len(read) - len(group) + 1)
                   if seen[i:i + len(group)] == keys or len(group) == 2 and seen[i:i + 2] == keys[::-1]]
        if len(matches) == 1:
            start_at = matches[0]
            source = read[start_at:start_at + len(group)]
        elif all(key[0] and seen.count(key) == 1 for key in keys):
            positions = [seen.index(key) for key in keys]
            if positions != sorted(positions):
                continue
            source = [read[i] for i in positions]
        else:
            continue
        places[token.id] = {"typed": [w.id for w in group], "read": [w.id for w in source]}
    return places


def _moved(text: PageText) -> None:
    """A passage that was read in one place and typed in another is not missing. Mostly the page was read across two columns; the
    typist may also have put a paragraph in the wrong place, so its first word has a soft mark."""
    row = [t for line in text.lines if line.kind not in SKIP_KINDS for t in line.tokens if t.by != "user"]
    lost = [t for t in row if t.why == "transcription_missing"]
    extra = [t for t in row if t.why == "transcription_extra"]
    blocks = difflib.SequenceMatcher(None, [loose(_read_there(t)) for t in lost], [loose(t.text) for t in extra],
                                     autojunk=False).get_matching_blocks()
    a = b = 0  # after the passage found before this one
    for i, j, size in blocks:
        if size < RUN:
            continue
        near = 0 < a and i - a <= RUN and j - b <= RUN  # a word or two between them were misread, or typed wrong
        if near and i - a == j - b:
            for there, typed in zip(lost[a:i], extra[b:j]):
                typed.choices[1:], typed.box, typed.exact = [Choice(_read_there(there), ["heocr"])], there.box, there.exact
                typed.why = "transcription"
                _put(there, "", _read_there(there), "")
        _show_move(lost[i:i + size], extra[j:j + size], near)
        a, b = i + size, j + size


def _show_move(lost: list[Token], extra: list[Token], near: bool = False) -> None:
    for there, typed in zip(lost, extra):
        typed.box, typed.exact = there.box, there.exact
        typed.mark = typed.why = ""
        _put(there, "", _read_there(there), "")
    if not near:
        extra[0].mark, extra[0].why = "soft", "transcription_moved"


def _short_moves(text: PageText, accept: Callable[[list[Token], Token, Token], bool] | None = None) -> None:
    """Two words are too few for the loose comparison. Require real neighbours, unique on both sides,
    with all their letters and signs. Even a single typed vowel makes the points count too."""
    row = list(text.tokens())
    if sum(t.why == "transcription_extra" for t in row) < 2 or sum(t.why == "transcription_missing" for t in row) < 2:
        return
    plain = all(_bare(t.text) == unicodedata.normalize("NFD", t.text) for t in row if _is_laid(t))

    def key(word: str) -> str:
        word = unicodedata.normalize("NFD", word)
        return re.sub(r"[\u05b0-\u05bd\u05bf\u05c1\u05c2\u05c7]", "", word) if plain else word

    def counts(words: Iterable[str]) -> Counter[tuple[str, str]]:
        # A refrain already accounted for elsewhere is not evidence of a move.
        return Counter(pairwise(key(w) for w in words if w))

    printed = counts(_read_there(t) for t in row)
    # At a page break a two-word fragment may belong to the adjoining page.
    # Require typed context on both sides of the proposed move.
    typed = [t for t in row if _is_laid(t) and t.text]
    if len(typed) < 4:
        return
    written = counts(t.text for t in row)
    pairs = [(a, b) for a, b in pairwise(row)
             if a.why == b.why and a.by == b.by == "draft" and _is_laid(a) and _is_laid(b)]
    sources = {}
    for a, b in pairs:
        if a.why != "transcription_missing":
            continue
        left, right = a.box, b.box
        # Two pieces of a Hebrew line may have been read from the left. Only measured, separated
        # words on the same baseline establish the opposite order.
        if (a.exact and b.exact and left and right and left[2] <= right[0]
                and min(left[3], right[3]) - max(left[1], right[1]) >= .5 * min(left[3] - left[1], right[3] - right[1]) > 0):
            a, b = b, a
        x, y = key(_read_there(a)), key(_read_there(b))
        if (all(re.fullmatch(r"[א-ת]{2,}[.,;:!?]?", _bare(w)) for w in (x, y))
                and printed[x, y] + printed[y, x] == 1 and written[x, y] == 1):
            sources[x, y] = [a, b]
    for a, b in pairs:
        if a.why == b.why == "transcription_extra" and a is not typed[0] and b is not typed[-1]:
            source = sources.get((key(a.text), key(b.text)))
            if source and all(t.why == "transcription_missing" for t in source):
                if accept is not None:
                    at = typed.index(a)
                    if not accept(source, typed[at - 1], typed[at + 2]):
                        continue
                _show_move(source, [a, b])


def _read_there(token: Token) -> str:
    """What was read at a place that the transcription lies over."""
    return next((choice.text for choice in token.choices[1:] if choice.readers != [SETTLED]), token.text)


def _by_kind(text: PageText, small: str, niqqud: str) -> dict[str, str]:
    """The mark of each kind of small difference on this page. ``niqqud`` "" goes as ``small`` does."""
    if niqqud == AUTO:
        niqqud = "after" if pointed(text) else "hide"
    return {"punctuation": SMALL.get(small, ""), "niqqud": SMALL.get(niqqud or small, "")}


def _small(token: Token, marks: dict[str, str]) -> None:
    """Mark the transcription's word by how it differs from the OCR's in letters that ``loose`` leaves out, punctuation or niqqud."""
    if token.why not in ("", "transcription_small"):
        return  # a mark of another kind (an unclosed bracket) stays
    ocr = _read_there(token)
    if loose(ocr) == loose(token.text):  # else the same letters, divided into words in another way: judged when they were laid
        if _key(ocr) != _key(token.text):  # ו or י
            token.mark, token.why = "strong", "transcription"
            return
        token.why = "transcription_small" if small_kind(token.text, ocr) else ""
    token.mark = marks[small_kind(token.text, ocr) or "punctuation"] if token.why else ""


def remark(text: PageText, small: str, *, niqqud: str = "", integrity: bool = False, readings: Iterable[Reading] = ()) -> PageText:
    """The page with its small differences marked in another way (``small`` and ``niqqud``, as in ``apply``). Only marks change: no word, line
    or choice does. A new page is returned."""
    text = deepcopy(text)
    marks = _by_kind(text, small, niqqud)
    was = {token.id: (token.mark, token.why) for token in text.tokens()}
    for token in text.tokens():
        if token.by == "user" or not _is_laid(token) or token.why not in ("", "transcription_small", "unclosed"):
            continue
        token.mark = ""
        token.why = "" if token.why == "unclosed" else token.why
        _small(token, marks)
    _same_convention(text)
    _slashes(text, readings, marks)
    if integrity:
        _unclosed(text)
    for token in text.tokens():
        token.looked = token.looked and was[token.id][1] == token.why
    return text


def column_readings(readings: dict[str, Reading], transcription: str) -> dict[str, Reading]:
    """Only use word order as evidence when it agrees with measured columns."""
    words = None

    def file_words():
        nonlocal words
        if words is None:
            words = " " + " ".join(filter(None, map(_key, transcription.split()))) + " "
        return words

    def matches(row):
        words = file_words()
        phrase = " " + " ".join(_key(w.text) for line in row for w in line.words) + " "
        at = words.find(phrase)
        return at >= 0 and words.find(phrase, at + 1) < 0

    def follows(a, b, *, unique=True):
        left = [key for w in a.words if (key := _key(w.text))][-4:]
        right = [key for w in b.words if (key := _key(w.text))][:3]
        if min(len(left), len(right)) < 2:
            return False
        phrase = " " + " ".join(left + right) + " "
        return file_words().count(phrase) == 1 if unique else phrase in file_words()

    return {name: latin_rows(in_file_order(r, follows), follows, matches) if r.family == "heocr" else r
            for name, r in readings.items()}


def separated_readings(before: PageText, readings: dict[str, Reading]) -> dict[str, Reading]:
    """New local readings that resolve a run of full-width rows with a stranded typed passage."""
    if (before.shaped or any(line.by == "user" or line.starts is not None or line.frame for line in before.lines)
            or not any(sum(_put_in(t) for t in line.tokens) >= 3 for line in before.lines)
            or any(r.family != "heocr" for r in readings.values())):
        return {}
    bands = [line.box for line in before.lines if line.box]
    return {name: r for name, r in readings.items()
            if crosses_columns([line.box for line in r.lines if line.box and line.words], bands)}


def restore_answers(before: PageText, fresh: PageText) -> PageText | None:
    """Transfer by position in the original file, even for repeated, replaced or deleted words.

    The old OCR order is unreliable here. If the file places themselves changed,
    keep the usual redraw and its old lines instead of guessing at a match.
    """
    def typed(token):
        return token.choices[0].text if _is_laid(token) else ""

    old = [t for t in before.tokens() if typed(t)]
    new = [t for t in fresh.tokens() if typed(t)]
    if not old or [typed(t) for t in old] != [typed(t) for t in new]:
        return None
    if sum(_put_in(t) for t in new) >= sum(_put_in(t) for t in old):
        return None
    noted = {note.token for note in before.notes}
    extras = {}
    at = 0
    for token in before.tokens():
        if typed(token):
            at += 1
        elif token.by == "user" or token.id in noted or token.sup or token.review_source:
            # A hand insertion or an answered empty place has no file word.
            # Keep it beside the same file word. A changed header is ambiguous.
            if token.choices and not _is_laid(token):
                return None
            extras.setdefault(at, []).append(deepcopy(token))

    used = {t.id for t in before.tokens()}
    # An answered OCR-only place may occur again at the same file boundary.
    # Consume it once, or its old question would appear beside the answer.
    answered = {t.id for group in extras.values() for t in group if _is_laid(t)}
    at = 0
    for line in fresh.lines:
        tokens = []
        for token in line.tokens:
            if not typed(token):
                if _is_laid(token):
                    same = next((t for t in extras.get(at, ()) if t.id in answered
                                 and _read_there(t) == _read_there(token)), None)
                    if same:
                        answered.remove(same.id)
                        same.box, same.exact = token.box, token.exact
                        continue
                while token.id in used:
                    token.id = "r-" + token.id
                used.add(token.id)
                tokens.append(token)
                continue
            if at == 0:
                tokens.extend(extras.get(0, ()))
            prior = old[at]
            if prior.by == "user" or prior.review_source:
                # A confirmed file word may now have a matching printed place.
                # Keeping its old blank alternative would strand it again on the next vote.
                answer = replace(deepcopy(prior), box=token.box, exact=token.exact)
                if _file_was_right(prior) and len(token.choices) == 1:
                    answer.choices = token.choices
                token = answer
            else:
                token.id = prior.id
                token.sup = deepcopy(prior.sup)
                token.looked = prior.looked and (prior.text, prior.why) == (token.text, token.why)
            tokens.append(token)
            at += 1
            tokens.extend(extras.get(at, ()))
        line.tokens = tokens
    return replace(fresh, notes=deepcopy(before.notes), pictures=deepcopy(before.pictures),
                   repeat_answers=before.repeat_answers.copy())


def untouched(text: PageText) -> bool:
    """The transcription lies over the page, and nobody changed anything there since. When one more reader has read the page, the typed
    text can then be laid anew. (Laid over what the first reader saw, pieces of a word that the next one reads whole would stay.)"""
    return any(_is_laid(token) for token in text.tokens()) and not worked_on(text)


def seen_before(text: PageText, before: PageText) -> PageText:
    """The places that the proofreader has seen already, and that are marked as they were."""
    looked = {(token.id, token.text, token.why) for token in before.tokens() if token.looked}
    for token in text.tokens():
        token.looked = token.looked or (token.id, token.text, token.why) in looked
    return text


def held(current: PageText) -> PageText:
    """The page as a new draft should be matched to it: each place by the word that was read there, and the words that only the
    typist has as words of a person, which stay where they are."""
    text = deepcopy(current)
    for token in text.tokens():
        if not _is_laid(token):
            continue
        right = _file_was_right(token)
        if (token.by != "user" or right) and token.text and (not _read_there(token) or _put_in(token)):
            token.by, token.choices = "user", []
        else:
            if right:  # the new draft says what is read here now
                token.by, token.settled_by = "draft", ""
            token.choices = token.choices[1:] or token.choices
    return text


def _lay_word(token: Token, typed: str, ocr: str, marks: dict[str, str]) -> None:
    """The typed word at the place where ``ocr`` is read now. "" is a word that the typist does not have, or none reads."""
    if not loose(typed or ocr):  # a dash or dots that only one of the two has
        _put(token, typed, ocr, "")
        _small(token, marks)
    elif not typed:
        _put(token, "", ocr, "transcription_missing")
    elif not ocr:
        _put(token, typed, "", "transcription_extra")
    elif loose(typed) == loose(ocr):
        _put(token, typed, ocr, "")
        _small(token, marks)
    else:
        _put(token, typed, ocr, "transcription")


def _over_again(draft: PageText, before: PageText, marks: dict[str, str]) -> PageText:
    """A new draft of a page that the transcription lies over already. The page stays as it was: its words, their order and its
    lines, all of them typed or the proofreader's. From the draft come the other choice and the marks of each place, and
    the words that nobody had read before: they are suspects, as words that the typist does not have. (Matching the whole
    transcription again would undo what the proofreader changed since.) A line of the page's head or foot, which the
    transcription does not have, is as in every draft."""
    fresh = {token.id: token for token in draft.tokens()}
    fresh_lines = {line.id: line for line in draft.lines}
    was = {token.id for token in before.tokens()}
    noted = {note.token for note in before.notes}
    new = [token for line in draft.lines if line.kind not in SKIP_KINDS for token in line.tokens
           if token.id not in was and token.text]
    read = _read_at_last(before, fresh, new, draft)
    taken = {token.id for token in read.values()}
    counted = all(line.id in fresh_lines for line in before.lines)  # else the draft's paragraph numbers do not fit all lines
    lines: list[TextLine] = []
    for prior_line in before.lines:
        now = fresh_lines.get(prior_line.id)
        if (now is not None and prior_line.kind in SKIP_KINDS and prior_line.by != "user"
                and not any(t.by == "user" or _is_laid(t) or t.id in noted for t in prior_line.tokens)):
            # A typed word that nobody read (``held``) may have been drafted into this line. Its own place is in the text.
            tokens = [deepcopy(token) if now.kind in SKIP_KINDS else _as_read(token) for token in now.tokens if token.by != "user"]
            lines.append(replace(deepcopy(now), kind=prior_line.kind, tokens=tokens))
            continue
        line = replace(deepcopy(prior_line), tokens=[])
        if now is not None:
            line.box, line.paragraph = now.box, now.paragraph if counted else prior_line.paragraph
            if line.by != "user" and now.kind not in SKIP_KINDS and line.kind not in SKIP_KINDS:
                line.kind = now.kind
        for prior in prior_line.tokens:
            token, found = deepcopy(prior), read.get(prior.id) or fresh.get(prior.id)
            if found is not None and found.box:
                token.box, token.exact = found.box, found.exact
            if prior.by == "user":
                token.choices = token.choices or (deepcopy(found.choices) if found is not None else [])
                now_read = found.text if found is not None and found.by != "user" else ""
                if (now_read and _file_was_right(prior)
                        and loose(now_read) not in map(loose, (prior.text, *(choice.text for choice in prior.choices)))):
                    # "The file is right" was said of another reading: the word stays, and the place is open again.
                    token.by, token.settled_by, token.looked = "draft", "", False
                    _lay_word(token, prior.text, now_read, marks)
            elif prior.why == CHANGED:
                pass  # asked about the file and the person's word, whatever is read here
            elif _is_laid(prior):
                typed = prior.choices[0].text
                ocr = "" if found is None else found.text if found.by != "user" else found.choices[0].text if found.choices else ""
                if not typed and not ocr and prior.id not in noted:
                    continue  # nobody has a word here any more
                if _put_in(prior) and prior.id not in read:
                    pass  # it has no place of its own in the draft
                elif prior.why in ("", "transcription_small", "transcription_moved") and (
                        ocr == _read_there(prior) or "/" in typed and loose(ocr) in loose(typed) == loose(_read_there(prior))):
                    _small(token, marks)  # nothing new was read: also words divided in another way stay as they were judged
                else:
                    _lay_word(token, typed, ocr, marks)
                token.looked = prior.looked and (prior.text, prior.why) == (token.text, token.why)
            elif found is not None:
                token = replace(deepcopy(found), text=found.text or prior.text)
                if token.text and not prior.text:  # the readers were not sure that there is a word here; now they are
                    _put(token, "", token.text, "transcription_missing")
            elif not prior.text and prior.id not in noted:
                continue
            line.tokens.append(token)
        lines.append(line)
    text = replace(draft, lines=lines)
    _add_new(text, draft, {token.id for token in new} - taken, was, counted, marks)
    text.lines = [line for line in text.lines if line.tokens]
    renumber(text.lines)
    _heads(text, [li for li, line in enumerate(text.lines) if line.kind not in SKIP_KINDS], {line.id for line in before.lines})
    return text


def _as_read(token: Token) -> Token:
    """A word of the page's head or foot: no suspect."""
    token = deepcopy(token)
    if token.text:
        token.choices, token.mark, token.why, token.review_cause = [Choice(token.text, ["heocr"])], "", "", ""
    return token


def _read_at_last(before: PageText, fresh: dict[str, Token], new: list[Token], draft: PageText) -> dict[str, Token]:
    """Typed words that no reader had, or whose place the new draft does not have, by id, with the new word that reads each."""
    lone = [t for t in before.tokens() if (t.by != "user" or _file_was_right(t)) and t.text and _is_laid(t)
            and (t.id not in fresh or t.why == "transcription_extra" and not fresh[t.id].choices)]
    found: dict[str, Token] = {}
    for a, b, size in difflib.SequenceMatcher(None, [loose(t.text) for t in lone], [loose(t.text) for t in new],
                                              autojunk=False).get_matching_blocks():
        found.update((lone[a + k].id, new[b + k]) for k in range(size))
    order = {token.id: n for n, token in enumerate(draft.tokens())}
    # A word that stands in both, but far from its place, is another word.
    return {ident: token for ident, token in found.items() if ident not in order or abs(order[ident] - order[token.id]) <= 2}


def _add_new(text: PageText, draft: PageText, new: set[str], was: set[str], counted: bool,
             marks: dict[str, str]) -> None:
    """Put the words read for the first time (``new``) where the draft has them, after the word before them."""
    home = {token.id: line for line in text.lines for token in line.tokens}
    known = {line.id: line for line in text.lines}
    last: Token | None = None
    for source in draft.lines:
        head = source.kind in SKIP_KINDS
        if head and source.id in known:
            continue
        place = next((home[t.id] for t in source.tokens if t.id in home), None) or known.get(source.id)
        for token in source.tokens:
            if token.id in home:
                last = next(t for t in home[token.id].tokens if t.id == token.id)
                continue
            if token.id in was or not head and token.id not in new and token.text:
                continue
            token = deepcopy(token)
            if head:
                token = _as_read(token)
            elif token.text:
                _lay_word(token, "", token.text, marks)
            if place is None:  # a line that nobody had read
                place = replace(deepcopy(source), tokens=[])
                at = next((n for n, line in enumerate(text.lines) if last is not None and line is home[last.id]), -1)
                beside = text.lines[max(at, 0)] if text.lines else None
                if not counted:
                    place.paragraph = beside.paragraph if beside is not None and beside.kind == place.kind else -1 - len(known)
                text.lines.insert(at + 1, place)
                known[place.id] = place
            if last is not None and home[last.id] is place:
                place.tokens.insert(next(n for n, t in enumerate(place.tokens) if t is last) + 1, token)
            else:
                place.tokens.insert(0, token)
            home[token.id] = place
            last = token


def _whole_lines(steps: list[tuple[str, int, int, int, int]], mine: list[str], ends: list[bool],
                 outer: list[bool]) -> list[tuple[str, int, int, int, int]]:
    """The steps of a comparison, with a gap in the typed text moved to where whole printed lines are missing. Of "take it, / leave
    it" and a typed "take it", the second line is missing, not "it, / leave". ``outer``: the words in lines that would be taken for the
    page's head or foot if none of them were typed (``_heads``); no gap is moved there, where nobody would see it."""
    steps = [list(step) for step in steps]
    for before, gap, after in zip(steps, steps[1:], steps[2:]):
        if (before[0], gap[0], after[0]) != ("equal", "delete", "equal"):
            continue
        start, end = gap[1:3]
        up = down = 0
        while up < start - before[1] - 1 and mine[start - up - 1] == mine[end - up - 1]:
            up += 1
        while down < after[2] - end - 1 and mine[start + down] == mine[end + down]:
            down += 1
        by = next((n for n in sorted(range(-up, down + 1), key=abs)
                   if ends[start + n - 1] and ends[end + n - 1] and not any(outer[start + n:end + n])), 0)
        for step, places in ((before, (2, 4)), (gap, (1, 2, 3, 4)), (after, (1, 3))):
            for place in places:
                step[place] += by
    return [tuple(step) for step in steps]


def apply(draft: PageText, transcription: str, *, integrity: bool = False, small: str = "hide", niqqud: str = "",
          before: PageText | None = None, readings: Iterable[Reading] = ()) -> PageText:
    """The page's draft with the transcription over it. A new draft is returned; the argument is not changed. ``small`` is
    how a difference only in punctuation is marked: "after" (softly), "show" (strongly) or "hide"; ``niqqud`` the same for one
    only in niqqud, or ``AUTO``: by how much of the page is pointed. ``before`` is
    the page until now when this same transcription may lie over it already (the draft is then made from ``held(before)``). ``readings``
    show the spaces that are printed around a slash."""
    text, marks = deepcopy(draft), _by_kind(draft, small, niqqud)
    if before is not None and text.lines and any(_is_laid(token) for token in before.tokens()):
        text = _over_again(text, before, marks)
        _same_convention(text)
        _slashes(text, readings, marks)
        if integrity:
            _unclosed(text)
        return text
    slots = _slots(text)
    theirs = re.findall(r"\S+", clean(transcription))
    if not slots and theirs:
        if before is not None and any(_is_laid(token) for token in before.tokens()):
            text.lines = deepcopy(before.lines)  # laid already, and the proofreader may have changed it since
        else:
            text.lines += _unread(clean(transcription), text)
    if not slots or not theirs:
        return text
    mine = [text.lines[li].tokens[ti] for li, ti, _ in slots]
    matcher = difflib.SequenceMatcher(None, [loose(word) for _, _, word in slots], [loose(w) for w in theirs], autojunk=False)
    inserts: dict[int, list[tuple[str, str]]] = {}  # after which place, the typed words and why they are marked
    ends = [ti == len(text.lines[li].tokens) - 1 for li, ti, _ in slots]
    rows = sorted({li for li, _, _ in slots})
    outer = [li in rows[:2] + rows[-2:] for li, _, _ in slots]
    existing = {t.id for t in text.tokens()}
    newer = any(_is_laid(t) for t in text.tokens())  # a word that the proofreader added then never takes one of the file's

    def differ(i1: int, i2: int, j1: int, j2: int) -> None:
        """The places and the typed words between two that agree."""
        places = list(range(i1, i2))
        if j2 > j1:  # with places to spare, a word that only the proofreader wrote takes no typed word from a read one
            spare = len(places) - (j2 - j1)
            written = [i for i in places if mine[i].by == "user" and not (mine[i].choices and mine[i].choices[0].text)]
            alone = [i for i in written if newer and not mine[i].choices and _ADDED.fullmatch(mine[i].id)]
            written = alone + [i for i in written if i not in alone][:max(0, spare - len(alone))]
            places = [i for i in places if i not in written]
        paired = min(len(places), j2 - j1)
        for k in range(paired):
            if mine[places[k]].by != "user":
                _put(mine[places[k]], theirs[j1 + k], mine[places[k]].text, "transcription")
            elif _is_laid(mine[places[k]]):
                _typed_again(mine[places[k]], theirs[j1 + k])
        for i in places[paired:]:  # OCR words the transcription does not have
            if mine[i].by != "user":
                _lay_word(mine[i], "", mine[i].text, marks)
            elif _is_laid(mine[i]):
                _typed_again(mine[i], "")
        if j1 + paired < j2:  # transcription words the OCR does not have: after the OCR word before them
            inserts.setdefault(i2 - 1, []).extend((word, "transcription_extra") for word in theirs[j1 + paired:j2])

    for tag, i1, i2, j1, j2 in _whole_lines(matcher.get_opcodes(), [loose(word) for _, _, word in slots], ends, outer):
        if tag == "equal":
            for i, j in zip(range(i1, i2), range(j1, j2)):
                if mine[i].by == "user":
                    if _is_laid(mine[i]):
                        _typed_again(mine[i], theirs[j])
                    continue
                if not mine[i].text:  # an extra word kept only as the place of the proofreader's note: it shows again
                    _put(mine[i], theirs[j], "", "transcription_extra")
                    continue
                if not _is_laid(mine[i]):
                    _put(mine[i], theirs[j], mine[i].text, "")
                _small(mine[i], marks)
            continue
        if tag == "replace":
            first, second = i1, j1
            for a1, a2, b1, b2, convention in _divided([word for _, _, word in slots[i1:i2]], theirs[j1:j2], ends[i1:i2]):
                a1, a2, b1, b2 = first + a1, first + a2, second + b1, second + b2
                if any(mine[i].by == "user" or not mine[i].text for i in range(a1, a2)):
                    continue
                differ(i1, a1, j1, b1)
                for k in range(max(a2 - a1, b2 - b1)):
                    typed = theirs[b1 + k] if b1 + k < b2 else ""
                    if a1 + k < a2:
                        _put(mine[a1 + k], typed, mine[a1 + k].text, "")
                    else:
                        inserts.setdefault(a2 - 1, []).append((typed, ""))
                if not convention:
                    mine[a1].mark, mine[a1].why = marks["punctuation"], "transcription_small"
                i1, j1 = a2, b2
        differ(i1, i2, j1, j2)
    for at in sorted(inserts, reverse=True):
        li, ti = slots[at][:2] if at >= 0 else (slots[0][0], -1)
        line = text.lines[li]
        beside = line.tokens[ti] if ti >= 0 else None
        box = beside.box if beside else None
        n = 0
        for word, why in inserts[at]:
            while (ident := f"tx-{beside.id if beside else 'start'}-{n}") in existing:
                n += 1  # settled by the proofreader before: another word
            existing.add(ident)
            token = Token(id=ident, text=word, box=box)
            _put(token, word, "", why if loose(word) else "")
            if why and not loose(word):
                _small(token, marks)
            ti += 1
            line.tokens.insert(ti, token)
    _moved(text)
    # Once an unmatched margin line becomes a running head its words no longer
    # participate in the comparison. Check its position against the typed neighbours first.
    edges = set(rows[:2] + rows[-2:])
    if any(t.why == "transcription_missing" for i in edges for t in text.lines[i].tokens):
        _short_moves(text, lambda source, before, after: _between_lines(text, source, before, after, edges))
    _heads(text, [li for li, _, _ in slots])
    _short_moves(text)
    _same_convention(text)
    _slashes(text, readings, marks)
    if integrity:
        _unclosed(text)
    return text


def _unread(transcription: str, text: PageText) -> list[TextLine]:
    """The typed text by itself, a line for each of its paragraphs, for an image on which nothing could be read. Nothing was
    compared, so its first word asks the proofreader to look at the whole page."""
    lines: list[TextLine] = []
    number, after = 0, max((line.paragraph for line in text.lines), default=-1) + 1
    for paragraph in re.split(r"[\n\f]+", transcription):
        tokens = []
        for word in paragraph.split():
            token = Token(id=f"tx-start-{number}", text=word)
            _put(token, word, word, "transcription_unread" if not number else "")
            tokens.append(token)
            number += 1
        if tokens:
            lines.append(TextLine(id=f"tx-line-{len(lines)}", tokens=tokens, paragraph=after + len(lines)))
    return lines


def unread_again(before: PageText, transcription: str) -> PageText:
    """A newer typed file on an image that nobody could read, where a person corrected the text: their words stay, and a word that was
    changed both here and in the file is open again."""
    text = apply(before, transcription)
    was = {token.id: token for token in before.tokens()}
    for line in text.lines:
        for token in line.tokens:
            if token.by != "user" and token.why != CHANGED and _is_laid(token):  # nothing was read here to differ from
                prior = was.get(token.id)
                _put(token, token.text, token.text, "")
                if prior is not None and prior.why == "transcription_unread" and token.text:
                    token.mark, token.why, token.looked = prior.mark, prior.why, prior.looked
        line.tokens = [token for token in line.tokens if token.text or token.by == "user" or token.why == CHANGED]
    text.lines = [line for line in text.lines if line.tokens]
    renumber(text.lines)
    return text


def _matched(line: TextLine) -> bool:
    return any(_is_laid(t) and (word := _key(t.text)) and word == _key(_read_there(t)) for t in line.tokens)


def _heads(text: PageText, lines: list[int], old: Container[str] = ()) -> None:
    """The first or last two lines of the page that none of the transcription's words matches is the page's head or foot (the issue,
    the date, the page number), not a missing text: it is kept as the OCR read it, as a running head, with no suspect. The lines in ``old`` were judged before."""
    distinct = sorted(set(lines))
    for li in distinct[:2] + distinct[-2:]:
        line = text.lines[li]
        # An already recognised folio, then matched body text, then a gap: this is the
        # third printed line, even though the folio had no slot in the transcription.
        if ((li == 2 and text.lines[0].kind == "page_number" and _matched(text.lines[1]))
                or (li == len(text.lines) - 3 and text.lines[-1].kind == "page_number" and _matched(text.lines[-2]))):
            continue
        if line.id in old:
            continue
        words = [t for t in line.tokens if t.text or t.why in ("transcription_missing", "transcription_small")]
        if not any(t.why == "transcription_missing" for t in words) or any(t.text or t.by == "user" for t in words):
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
