"""The data model: what a book is on disk and what the parts pass to each other. docs/ARCHITECTURE.md explains it.

Plain dataclasses, saved as JSON. Everything that may be missing in an older or newer file has a default, and ``load`` ignores
names it does not know, so a book opens in both versions. In a page's text it keeps them in ``newer``, and ``dump`` writes them
back: a page that an older version saves loses nothing that a newer one put there. Nothing here imports anything outside the standard library.
"""

from __future__ import annotations

import dataclasses
import types
import typing
from dataclasses import dataclass, field
from functools import cache
from typing import Any, Literal

SCHEMA = 1
Box = tuple[float, float, float, float]
"""x0, y0, x1, y1 as fractions (0 to 1) of the page's own scan, origin at the top left. Never pixels: the scan is shown in many sizes."""

Family = Literal["heocr", "gemini", "claude"]
FAMILIES: tuple[str, ...] = ("heocr", "gemini", "claude")
Print = Literal["unknown", "modern", "old", "pointed"]
"""The kind of print, for the readers' weights: unpointed modern print, old print (about before 1948), pointed (with niqqud)."""
LineKind = Literal["text", "heading", "verse", "footnote", "running_head", "page_number", "caption"]


# -- the book -----------------------------------------------------------------------------------------------------------------


@dataclass
class Source:
    """Where the pages come from. The files themselves are copied into the book's ``source`` folder under these names."""

    kind: Literal["pdf", "images", "image", "docx"] = "pdf"
    files: list[str] = field(default_factory=list)


@dataclass
class LibraryProgress:
    """Derived from the current page order and the pages a proofreader has touched."""

    total: int = 0
    done: int = 0
    first: int = 0
    states: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_pages(cls, pages: list[str], states: dict[str, str]) -> "LibraryProgress":
        active = {p: states[p] for p in pages if states.get(p) in ("open", "done")}
        first = next((i for i, p in enumerate(pages) if active.get(p) != "done"), 0)
        return cls(len(pages), sum(state == "done" for state in active.values()), first, active)


@dataclass
class Book:
    """``book.json``."""

    id: str
    title: str  # shown everywhere; the file's name until the proofreader writes one
    source: Source = field(default_factory=Source)
    pages: list[str] = field(default_factory=list)  # the ids of the pages, in reading order
    public_domain: Literal["yes", "no", "unknown"] = "unknown"  # only "yes" may ever be donated
    donation_title: str = ""  # the title as the proofreader wrote it, never a file's name; ``Session.set_book`` keeps it
    scan_from: str = ""  # where the scan comes from, in the proofreader's words
    instructions: str = ""  # for this book; sent along to the services
    print: Print = "unknown"
    families: list[str] = field(default_factory=lambda: ["heocr"])  # switched on for this book; "heocr" always is
    api_despite_paste: bool = False  # also ask the Gemini API on pages that have pasted text
    cap_usd: float = 5.0  # the services stop before the book's running cost passes this
    created: str = ""  # ISO 8601, UTC
    schema: int = SCHEMA
    # Sparse library index. Missing in older books until they are opened.
    progress: LibraryProgress | None = None


@dataclass
class Page:
    """``pages/<id>/page.json``. ``crop`` and ``rotation`` say how ``scan.jpg`` is made from the source."""

    id: str
    source_index: int = 0  # the PDF page, the file or the picture, from 0
    side: Literal["whole", "right", "left"] = "whole"  # of a spread; the right page comes first
    crop: Box = (0.0, 0.0, 1.0, 1.0)  # of the source page, after the rotation
    rotation: Literal[0, 90, 180, 270] = 0  # clockwise
    width: int = 0  # of scan.jpg in pixels; 0 until it is made
    height: int = 0
    state: Literal["new", "reading", "ready", "open", "done"] = "new"
    """new: nothing read yet. reading: readers at work. ready: a draft is there. open: the proofreader changed something.
    done: "page done" was pressed (it can be opened again)."""
    print: Print | None = None  # when this page differs from the book
    one_page: bool = False  # the proofreader said that this wide scan is one page
    schema: int = SCHEMA


# -- readings: what a reader saw ----------------------------------------------------------------------------------------------


@dataclass
class Word:
    text: str  # exactly as read, with its punctuation and niqqud
    box: Box | None = None  # None: the reader gives no places (services, pasted text)
    exact: bool = False  # the place was measured on the scan, not estimated from the line's
    sure: float | None = None  # 0 to 1, the weakest letter if the reader supplies a word score
    letter_sure: tuple[float, ...] = ()  # individual letter scores, when available
    letter_margins: tuple[float, ...] = ()  # confidence lead over the next class, on the reader's 0–100 scale
    alternative: str | None = None  # a review suggestion, without a reader vote


@dataclass
class Line:
    words: list[Word] = field(default_factory=list)
    kind: LineKind = "text"
    box: Box | None = None
    paragraph: int = 0  # lines with the same number belong together; verse: a stanza
    note: str | None = None  # a footnote's mark ("1", "*"), on its first line
    sure: float | None = None  # 0 to 1, the weakest letter if only a line score is available

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)


@dataclass
class Reading:
    """``pages/<id>/readings/<reader>.json``: one reader, one page. Written once, replaced only by reading again."""

    reader: str  # "heocr", "heocr-n2", "gemini", "gemini-pasted", "claude": also the file's name
    family: Family
    status: Literal["ok", "empty", "refused", "failed", "over_cap"] = "ok"
    reason: str = ""  # a code for the window (docs/ARCHITECTURE.md), never a sentence; "model_fallback" can accompany a successful reading
    lines: list[Line] = field(default_factory=list)
    version: str = ""  # of the model or package
    seconds: float = 0.0
    cost_usd: float = 0.0
    created: str = ""
    raw: str = ""  # the service's answer or the pasted text, unchanged
    page: str = ""  # the page it was made for; the workflow sets it
    schema: int = SCHEMA

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)


# -- the page's text: the draft, and then the proofreader's -------------------------------------------------------------------


@dataclass
class Choice:
    """One way to read a place, and who read it so."""

    text: str  # "" is a choice too: these readers have nothing here
    readers: list[str] = field(default_factory=list)
    newer: dict[str, Any] = field(default_factory=dict)  # what a newer version saved here under names this one doesn't know, as it was


@dataclass
class Token:
    """One place in the text: usually one word."""

    id: str  # stable for the life of the page, also when the draft is made again
    text: str  # what stands there now; "" when the word was left out
    choices: list[Choice] = field(default_factory=list)  # the first is what the draft chose
    mark: Literal["", "soft", "strong"] = ""  # "soft": look if you like. "strong": please decide.
    why: str = ""  # a code: "letters", "points", "missing", "extra", "split", "paste_disagrees", "one_family"
    box: Box | None = None
    exact: bool = False
    by: Literal["draft", "user"] = "draft"  # "user": the proofreader chose, typed or confirmed it; the draft never touches it again
    review_cause: str = ""
    review_source: str | None = None  # page that supplied a repeated choice in the current view
    settled_by: Literal["", "page", "word", "deleted"] = ""  # "deleted": the proofreader deleted it; nothing shows there
    looked: bool = False
    flagged: bool = False
    sup: list[list[int]] = field(default_factory=list)
    """Superscript letters in ``text``, as sorted, non-touching [start, end) character ranges (a footnote mark, a raised abbreviation
    letter). The proofreader marks them; they go with the text and are cleared when the word's letters change."""
    """The draft marked this place before the proofreader settled it. On a word the proofreader wrote in place of other
    words: those words are counted instead (``editing.page_stats``)."""
    newer: dict[str, Any] = field(default_factory=dict)  # what a newer version saved here under names this one doesn't know, as it was

    def __post_init__(self) -> None:
        if self.by == "user" and not self.settled_by:
            self.settled_by = "word"


@dataclass
class TextLine:
    id: str
    tokens: list[Token] = field(default_factory=list)
    kind: LineKind = "text"
    box: Box | None = None
    paragraph: int = 0
    note: str | None = None
    by: Literal["draft", "user"] = "draft"
    """Who said what kind of line this is. When the draft is made again, only a kind with "user" is kept; the others come from the readings."""
    starts: bool | None = None
    """The proofreader's word on paragraphs: True, a new one (a stanza) starts here; False, it goes on from the line before. None: as the
    readings have it. On a page's opening body line it is about the page before. ``renumber`` turns it into ``paragraph``."""
    frame: str = ""  # adjacent lines with the same nonempty id share one editable border in the library Word export
    frame_align: Literal["start", "center", "both", "end"] = "start"  # an older version shows "end" as "start"
    newer: dict[str, Any] = field(default_factory=dict)  # what a newer version saved here under names this one doesn't know, as it was

    @property
    def text(self) -> str:
        return " ".join(t.text for t in self.tokens if t.text)


@dataclass
class Note:
    """A proofreader's remark. It is never part of the text."""

    id: str
    text: str
    token: str | None = None  # None: about the whole page
    created: str = ""
    newer: dict[str, Any] = field(default_factory=dict)  # what a newer version saved here under names this one doesn't know, as it was


@dataclass
class Picture:
    """What the proofreader said about a place on the scan: a picture is here, or none is, whatever the export finds."""

    id: str
    box: Box
    kind: Literal["picture", "none"] = "picture"
    newer: dict[str, Any] = field(default_factory=dict)  # what a newer version saved here under names this one doesn't know, as it was


@dataclass
class PageText:
    """``pages/<id>/text.json``."""

    page: str
    lines: list[TextLine] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    readings: list[str] = field(default_factory=list)  # the readers the draft was made from
    revision: int = 0  # up by one with every save
    schema: int = SCHEMA
    shaped: bool = False  # the proofreader inserted, split, joined or filled lines: from then on later readings keep to these lines
    reader_families: list[Family] | None = None  # None: saved by a version that only recorded reader IDs
    repeat_answers: dict[str, str] = field(default_factory=dict)
    pictures: list[Picture] = field(default_factory=list)  # marked by hand; the rows inside one do not count (``pictures.shown``)
    newer: dict[str, Any] = field(default_factory=dict)  # what a newer version saved here under names this one doesn't know, as it was

    @property
    def reader_family_count(self) -> int:
        """Count usable independent readings, including for drafts saved by older versions."""
        if self.reader_families is not None:
            return len(self.reader_families)
        aliases = {"heocr-n2": "heocr", "gemini-pasted": "gemini"}
        return len({aliases.get(reader, reader) for reader in self.readings})


    def tokens(self) -> typing.Iterator[Token]:
        for line in self.lines:
            yield from line.tokens

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)


# The fields that the readers and the draft fill. Every other field of these classes is a person's work, and so is anything with
# ``by == "user"`` (the kind of a line and its note's mark too). This is the one place that says so: a field added later counts as a
# person's work until it is named here, so a new kind of change can't be forgotten.
_NOT_WORK: dict[type, frozenset[str]] = {
    PageText: frozenset({"page", "lines", "readings", "revision", "schema", "reader_families"}),
    TextLine: frozenset({"id", "tokens", "kind", "box", "paragraph", "note", "by"}),
    # looked: seen, and nothing said of it (``imported.seen_before`` carries it over).
    Token: frozenset({"id", "text", "choices", "mark", "why", "box", "exact", "by", "review_cause", "looked", "flagged"}),
}
_AS_MADE = {PageText: PageText(""), TextLine: TextLine(""), Token: Token("", "")}


def _worked_on(part: PageText | TextLine | Token) -> bool:
    kind = type(part)
    return getattr(part, "by", "") == "user" or any(getattr(part, field.name) != getattr(_AS_MADE[kind], field.name)
                                                    for field in dataclasses.fields(kind) if field.name not in _NOT_WORK[kind])


def worked_on(text: PageText) -> bool:
    """Whether a person changed, settled or said anything on this page. If so, no draft may be made as if nobody had been there."""
    return _worked_on(text) or any(_worked_on(line) or any(map(_worked_on, line.tokens)) for line in text.lines)


@dataclass
class Weights:
    """``weights.json``: how often each reader was right where readers differed, by kind of print. Starts empty; ``deciding`` has
    its own starting values. Counts only, so books can be added together."""

    letters: dict[str, dict[str, list[int]]] = field(default_factory=dict)  # print -> reader -> [right, asked]
    points: dict[str, dict[str, list[int]]] = field(default_factory=dict)
    schema: int = SCHEMA
    checks: dict[str, list[int]] = field(default_factory=dict)  # finish order: page -> [prior errors, learned errors]
    point_evidence: dict[str, dict[str, list[int]]] = field(default_factory=dict)  # qualified checked point slots
    point_pairs: dict[str, int] = field(default_factory=dict)  # reader:reader -> pages supporting that comparison

    def learned_vote(self) -> Weights:
        """The learned part of a book vote comes from qualified point evidence only."""
        return Weights(point_evidence=self.point_evidence, point_pairs=self.point_pairs)

    def for_vote(self) -> Weights:
        recent = list(self.checks.values())[-3:]
        if sum(learned - prior for prior, learned in recent) > 0:
            return Weights()
        return self.learned_vote()


# -- JSON ---------------------------------------------------------------------------------------------------------------------


def dump(value: Any) -> Any:
    """A model object as JSON data. Boxes are rounded to 1/100,000 of the page."""
    kind = type(value)
    if kind in (str, int, bool, type(None)):
        return value
    if dataclasses.is_dataclass(value):
        data = {name: dump(getattr(value, name)) for name in _field_names(kind)}
        if newer := getattr(value, "newer", None):
            data |= {name: kept for name, kept in newer.items() if name not in data}  # not rounded or changed in any way
        return data
    if isinstance(value, (list, tuple)):
        return [dump(v) for v in value]
    if isinstance(value, dict):
        return {str(k): dump(v) for k, v in value.items()}
    return round(value, 5) if isinstance(value, float) else value


@cache
def _field_names(cls: type) -> tuple[str, ...]:
    """The names in the file. ``newer`` is not one: what it holds is saved beside the others."""
    return tuple(field.name for field in dataclasses.fields(cls) if field.name != "newer")


def _unchanged(data):
    return data


@cache
def _loader(cls: Any):
    if dataclasses.is_dataclass(cls):
        hints = typing.get_type_hints(cls)
        # Resolve nested model loaders when called, so recursive models still work.
        fields = [(name, hints[name]) for name in _field_names(cls)]
        if "newer" not in hints:
            return lambda data: cls(**{name: _loader(kind)(data[name]) for name, kind in fields if name in data})
        known = frozenset(hints) - {"newer"}

        def keeping(data):
            made = cls(**{name: _loader(kind)(data[name]) for name, kind in fields if name in data})
            if not known.issuperset(data):
                made.newer = {name: value for name, value in data.items() if name not in known}
            return made
        return keeping
    origin, args = typing.get_origin(cls), typing.get_args(cls)
    if origin in (typing.Union, types.UnionType):
        member = _loader(next(arg for arg in args if arg is not type(None)))
        return lambda data: member(data) if data is not None else None
    if origin is list:
        item = _loader(args[0])
        return lambda data: [item(value) for value in data] if data is not None else None
    if origin is tuple:
        return lambda data: tuple(data) if data is not None else None
    if origin is dict:
        item = _loader(args[1])
        return lambda data: {key: item(value) for key, value in data.items()} if data is not None else None
    return _unchanged


def load(cls: Any, data: Any) -> Any:
    """``dump`` the other way round. Unknown names are ignored, or kept in ``newer`` where there is one. Missing ones get their default."""
    return _loader(cls)(data)


def keep_newer(text: PageText, before: PageText) -> bool:
    """Carry what ``before`` has in ``newer`` over to the same page made again: to the page, and to each line, place, note and picture
    of the same id, and each choice of the same text. What a line held goes with its words when the line is gone. False when a place
    that held something is no longer there, so that it can't be kept."""
    def give(new: Any, old: Any) -> None:
        if old.newer:
            new.newer = {**old.newer, **new.newer}

    give(text, before)
    whole = True
    for now, was in ((text.notes, before.notes), (text.pictures, before.pictures)):
        known = {one.id: one for one in now}
        for old in was:
            if old.id in known:
                give(known[old.id], old)
    lines = {line.id: line for line in text.lines}
    places = {token.id: (token, line) for line in text.lines for token in line.tokens}
    for line in before.lines:
        if line.newer:
            there = lines.get(line.id) or next((places[token.id][1] for token in line.tokens if token.id in places), None)
            if there is None:
                whole = False
            else:
                give(there, line)
        for old in line.tokens:
            if not old.newer and not any(choice.newer for choice in old.choices):
                continue
            if old.id not in places:
                whole = False
                continue
            token = places[old.id][0]
            give(token, old)
            for choice in old.choices:
                for same in token.choices:
                    if same.text == choice.text:
                        give(same, choice)
    return whole


def another_block(before: Box, box: Box) -> bool:
    """The row stands higher up than the one read before it, but not in another column: one of the two belongs to a caption or a
    box of text between the columns."""
    return before[1] - box[1] > .5 * (box[3] - box[1]) and min(before[2], box[2]) - max(before[0], box[0]) > .02


def renumber(lines: list[TextLine]) -> None:
    """Count the paragraphs again: a new one where the readings had one, unless the proofreader said otherwise (``TextLine.starts``)."""
    before = [line.paragraph for line in lines]
    number = 0
    for i, line in enumerate(lines):
        new = line.starts if line.starts is not None else i > 0 and before[i] != before[i - 1]
        number += bool(i and new)
        line.paragraph = number


def reading_from_text(text: str, reader: str, family: Family, **more: Any) -> Reading:
    """A reading from plain text: services and pasted text. One line a line; an empty line ends a paragraph (or a stanza).

    It does not guess what is a heading or a verse. A reader that knows better sets ``kind`` itself.
    """
    lines, paragraph = [], 0
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        words = raw.split()
        if words:
            lines.append(Line(words=[Word(w) for w in words], paragraph=paragraph))
        elif lines and lines[-1].paragraph == paragraph:
            paragraph += 1
    return Reading(reader=reader, family=family, status="ok" if lines else "empty", lines=lines, raw=text, **more)
