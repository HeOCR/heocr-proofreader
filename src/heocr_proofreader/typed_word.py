"""A typed Word file kept as it came: its text with the place of every letter, and the same file with some words changed.

Review mode lays a volunteer's typed Word file over the scan, and gives the file back with the reviewer's corrections in it.
Nothing here parses the XML into a tree and writes it back, which would rename namespaces and lose what Word keeps beside
the text. The XML is read and changed as text: everything that is not a changed letter (styles, tables, right-to-left and
bidi runs, footnotes, comments, fields, namespaces) stays byte for byte, and only the changed ``<w:t>`` elements are written.

A place is ``(part, node, letter)``: the part (0 the body, 1 the footnotes, 2 the endnotes), the ``<w:t>`` element counted from 0 in that
part, and the letter in its text. A letter that is not in a ``<w:t>`` (a paragraph break, a tab, a no-break hyphen) has no place.

A page that the typist started (a page break, a section that starts on a new page, "page break before") is a form feed in the text.
Space that the typist left (an empty line, or a paragraph set further from the one before it than the file's paragraphs usually are) is at
least three line ends in a row.
Where Word itself happened to turn the page (``w:lastRenderedPageBreak``) says nothing about the scan, and is not read.

What Word doesn't show is not read: hidden text, and words that a tracked change deleted or moved away. A text box is a
paragraph of its own after the one it hangs on, which it does not cut in two. The number that Word itself puts before a paragraph of a
list (``typed_numbers``) is in the text, with no place: it is compared with the print, and never written into the file.
"""

from __future__ import annotations

import difflib
import html
import io
import itertools
import re
import zipfile
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable

from heocr_proofreader.typed_numbers import Numbering

PARTS = ("word/document.xml", "word/footnotes.xml", "word/endnotes.xml")
Place = tuple[int, int, int]
Edit = tuple[int, int, int, int, str]  # part, node, from letter, to letter, new text

_TAG = re.compile(r"<(/?)(w:p|w:t|w:r|w:tab|w:br|w:cr|w:noBreakHyphen|w:softHyphen|w:footnoteReference|w:footnote"
                  r"|w:endnoteReference|w:endnote|w:highlight|w:vanish|w:rStyle|w:pStyle|w:txbxContent|w:pageBreakBefore"
                  r"|w:sectPr|w:type|w:numId|w:ilvl|w:spacing|mc:Fallback|w:del|w:moveFrom|w:rPrChange|w:pPrChange)(?=[\s/>])([^>]*?)(/?)>")
_NOT_SHOWN = ("mc:Fallback", "w:del", "w:moveFrom", "w:rPrChange", "w:pPrChange")  # a second copy, or what a tracked change took away
_STYLE = re.compile(r"<w:style\b([^>]*)>(.*?)</w:style>", re.S)
_SPACING = re.compile(r"<w:spacing\b([^>]*)>")
_TEXT_STYLE = re.compile(r"<w:rPr>.*?</w:rPr>", re.S)  # there, it is the space between letters
MORE = 100  # five points more than usual between two paragraphs are seen as a space
_ATTR = re.compile(r'([\w:]+)="([^"]*)"')
_NOTE_KINDS = ("separator", "continuationSeparator", "continuationNotice")
_SIMPLE = {"w:tab": "\t", "w:cr": "\n", "w:noBreakHyphen": "\u2011", "w:softHyphen": "\u00ad"}


@dataclass
class Note:
    at: int  # where in the body text it is referred to: just after the word that carries its mark
    text: str
    places: list[Place | None]


@dataclass
class Typed:
    """The body text, paragraphs apart by a blank line as ``window.word.read_word`` gives it, with a place for each letter;
    and the footnotes and endnotes, each with where it is referred to."""

    text: str
    places: list[Place | None]
    notes: list[Note] = field(default_factory=list)
    marks: list[int] = field(default_factory=list)  # where each run of light-blue words starts: a page's first words


@dataclass
class _Node:
    start: int  # of the text in the part's XML
    end: int
    open_start: int  # of the opening tag
    open_end: int
    text: str


def _attrs(raw: str) -> dict[str, str]:
    return dict(_ATTR.findall(raw))


def _check(xml: str) -> None:
    if "<!DOCTYPE" in xml or "<!ENTITY" in xml:
        raise ValueError("a Word file never declares a document type")


def _scan(xml: str, part: int, on_text, on_tag) -> list[_Node]:
    """Every ``<w:t>`` in order (those that Word doesn't show too, which are counted but not read)."""
    nodes: list[_Node] = []
    unseen = 0
    at = 0
    while (m := _TAG.search(xml, at)) is not None:
        closing, name, raw, empty = m.group(1), m.group(2), m.group(3), m.group(4)
        at = m.end()
        if name in _NOT_SHOWN:
            if empty and not unseen and name in ("w:del", "w:moveFrom"):
                on_tag("w:del", closing, raw, True)  # the end of this paragraph was taken away
            unseen += 0 if empty else (-1 if closing else 1)
            continue
        if name == "w:t" and not closing:
            if empty:
                node = _Node(m.end(), m.end(), m.start(), m.end(), "")
            else:
                end = xml.index("</w:t>", m.end())
                node = _Node(m.end(), end, m.start(), m.end(), html.unescape(xml[m.end():end]))
                at = end + len("</w:t>")
            nodes.append(node)
            if not unseen:
                on_text(node, (part, len(nodes) - 1))
            continue
        if not unseen:
            on_tag(name, closing, raw, bool(empty))
    return nodes


def _on(raw: str) -> bool:
    return _attrs(raw).get("w:val", "1") not in ("0", "false", "off")


def _hidden_styles(xml: str) -> set[str]:
    """The styles whose text is hidden, those based on them included."""
    own: dict[str, bool | None] = {}
    parent: dict[str, str] = {}
    for m in _STYLE.finditer(xml):
        ident = _attrs(m.group(1)).get("w:styleId", "")
        found = re.search(r"<w:vanish(?=[\s/>])([^>]*)>", m.group(2))
        own[ident] = _on(found.group(1)) if found else None
        if based := re.search(r"<w:basedOn\b([^>]*)>", m.group(2)):
            parent[ident] = _attrs(based.group(1)).get("w:val", "")
    hidden = set()
    for ident in own:
        at, seen = ident, set()
        while own.get(at) is None and at in parent and at not in seen:
            seen.add(at)
            at = parent[at]
        if own.get(at):
            hidden.add(ident)
    return hidden


def _spaces(styles: str) -> dict[str, tuple[int, int]]:
    """Each paragraph style's space before and after, in twentieths of a point; "" is a paragraph that names no style."""
    def own(xml: str) -> tuple[int | None, int | None]:
        return _space(found[1]) if (found := _SPACING.search(_TEXT_STYLE.sub("", xml))) else (None, None)

    defaults = re.search(r"<w:pPrDefault>(.*?)</w:pPrDefault>", styles, re.S)
    first = tuple(value or 0 for value in own(defaults[1] if defaults else ""))
    based: dict[str, tuple[str, tuple[int | None, int | None]]] = {}
    usual = ""
    for raw, xml in _STYLE.findall(styles):
        attrs = _attrs(raw)
        if attrs.get("w:type", "paragraph") == "paragraph":
            above = re.search(r'<w:basedOn\b[^>]*w:val="([^"]*)"', xml)
            based[attrs.get("w:styleId", "")] = (above[1] if above else "", own(xml))
            if attrs.get("w:default") in ("1", "true", "on"):
                usual = attrs.get("w:styleId", "")

    def whole(name: str) -> tuple[int, int]:
        before = after = None
        seen: set[str] = set()
        while name in based and name not in seen:
            seen.add(name)
            above, (b, a) = based[name]
            before, after, name = b if before is None else before, a if after is None else after, above
        return first[0] if before is None else before, first[1] if after is None else after

    return {name: whole(name) for name in based} | {"": whole(usual)}


def _space(raw: str) -> tuple[int | None, int | None]:
    attrs = _attrs(raw)
    return tuple(int(value) if (value := attrs.get(name, "")).isdigit() else None for name in ("w:before", "w:after"))


class _Reader:
    """Builds text and places, paragraph by paragraph, the way ``read_word`` joins them."""

    def __init__(self, hidden_styles: set[str] = frozenset(), numbering: Numbering | None = None,
                 spaces: dict[str, tuple[int, int]] | None = None) -> None:
        self.hidden_styles = hidden_styles
        self.spaces = spaces or {"": (0, 0)}
        self.space: list[list[int]] = []  # before and after each paragraph
        self.numbering = numbering
        self.numbered: dict | None = None  # what Word goes by for this paragraph's number, until it is given one
        self.lead = 0  # the letters of that number
        self.hidden = self.hidden_paragraph = False  # the run's and its paragraph's
        self.outside: list[tuple] = []  # the paragraphs that the text boxes now being read hang on
        self.here = 0  # the paragraph being read, or the next one
        self.paragraphs: list[tuple[list[str], list[Place | None], bool, bool]] = []
        self.letters: list[str] = []
        self.places: list[Place | None] = []
        self.first = self.last = None  # the yellow mark of the paragraph's first and last run with text
        self.yellow = False
        self.blue = self.in_mark = False
        self.marks: list[tuple[int, int]] = []  # paragraph, letter in it: where light-blue words start
        self.new_page: set[int] = set()  # the paragraphs that start a page
        self.sections: list[list] = []  # [the paragraph a section ends with, how the section starts]
        self.in_section = 0
        self.open = False

    def start(self) -> None:
        self.end()
        self.open = True
        self.hidden_paragraph = False
        self.hidden = False
        self.numbered, self.lead = {"style": "", "ident": None, "level": None}, 0
        self.paragraphs.append(([], [], False, False))
        self.space.append(list(self.spaces[""]))

    def end(self) -> None:
        if self.open:
            if self.numbered is not None and not self.hidden and not self.numbered.get("gone"):
                self.number()  # an empty paragraph of a list has a number too
            self.paragraphs[self.here] = (self.letters, self.places, bool(self.first), bool(self.last))
            self.here = len(self.paragraphs)
        self.letters, self.places, self.first, self.last, self.yellow, self.open = [], [], None, None, False, False
        self.numbered = None

    def number(self) -> None:
        """Put the number that Word shows before this paragraph, once what stands in it is known."""
        asked, self.numbered = self.numbered, None
        if self.numbering is None or asked is None or self.hidden_paragraph:
            return
        text = self.numbering.next(asked["style"], asked["ident"], asked["level"])
        self.letters += text
        self.places += [None] * len(text)
        self.lead = len(self.letters)

    def add(self, text: str, place: Place | None) -> None:
        if not self.open:
            self.start()
        if self.numbered is not None and text and text != "\f":  # a page that the typist started there comes before the number
            self.number()
        for k, letter in enumerate(text):
            self.letters.append(letter)
            self.places.append((place[0], place[1], place[2] + k) if place else None)

    def box(self, closing: str) -> None:
        """A text box begins or ends inside a run: its paragraphs come after the one it hangs on, which goes on behind it."""
        if not closing:
            self.outside.append((self.open, self.here, self.letters, self.places, self.first, self.last, self.yellow, self.blue,
                                 self.in_mark, self.hidden, self.hidden_paragraph, self.numbered, self.lead))
            self.numbered = None
            self.letters, self.places, self.open, self.here = [], [], False, len(self.paragraphs)
            self.first = self.last = None
            self.yellow = self.blue = self.in_mark = self.hidden = self.hidden_paragraph = False
        elif self.outside:
            self.end()
            (self.open, here, self.letters, self.places, self.first, self.last, self.yellow, self.blue,
             self.in_mark, self.hidden, self.hidden_paragraph, self.numbered, self.lead) = self.outside.pop()
            self.here = here if self.open else len(self.paragraphs)

    def text(self, node: _Node, where: tuple[int, int]) -> None:
        if self.hidden:
            return
        self.add(node.text, (*where, 0))
        if node.text.strip():
            if self.first is None:
                self.first = self.yellow
            self.last = self.yellow
            if self.blue and not self.in_mark:
                lead = len(node.text) - len(node.text.lstrip())
                at = len(self.letters) - len(node.text) + lead
                self.marks.append((self.here, 0 if at == self.lead else at))  # the page starts with the number
            self.in_mark = self.blue

    def tag(self, name: str, closing: str, raw: str, empty: bool) -> None:
        if name == "w:p":
            if closing:
                self.end()
            else:
                self.start()
                if empty:
                    self.end()
        elif name == "w:r" and not closing:
            self.yellow = self.blue = False
            self.hidden = self.hidden_paragraph  # direct run formatting may turn hiding off
        elif name == "w:vanish":
            self.hidden = _on(raw)
        elif name == "w:rStyle":
            self.hidden = self.hidden or _attrs(raw).get("w:val") in self.hidden_styles
        elif name == "w:pStyle":
            self.hidden_paragraph = _attrs(raw).get("w:val") in self.hidden_styles
            if self.open:
                self.space[self.here] = list(self.spaces.get(_attrs(raw).get("w:val", ""), self.spaces[""]))
            if self.numbered is not None:
                self.numbered["style"] = _attrs(raw).get("w:val", "")
        elif name == "w:spacing":  # a run's own, between letters, has neither
            if self.open:
                self.space[self.here] = [now if said is None else said for now, said in zip(self.space[self.here], _space(raw))]
        elif name in ("w:numId", "w:ilvl"):
            if self.numbered is not None:
                value = _attrs(raw).get("w:val", "")
                if name == "w:numId":
                    self.numbered["ident"] = value
                elif value.isdigit():
                    self.numbered["level"] = int(value)
        elif name == "w:del":
            if self.numbered is not None:
                self.numbered["gone"] = True
        elif name == "w:txbxContent":
            if not empty:
                self.box(closing)
        elif self.hidden and name in ("w:br", *_SIMPLE):
            pass
        elif name == "w:highlight":
            colour = _attrs(raw).get("w:val")
            self.yellow, self.blue = colour == "yellow", colour == "cyan"
        elif name == "w:sectPr":
            if not empty:
                self.in_section += -1 if closing else 1
            if not closing and self.in_section == (0 if empty else 1):  # not the older one kept in a tracked change
                self.sections.append([self.here, "nextPage"])
        elif name == "w:type":
            if self.in_section == 1:
                self.sections[-1][1] = _attrs(raw).get("w:val", "nextPage")
        elif name == "w:pageBreakBefore":
            if self.open and _on(raw):
                self.new_page.add(self.here)
        elif name == "w:br":
            turned = _attrs(raw).get("w:type") == "page"
            self.add("\f" if turned else "\n\n" if "".join(self.letters[-9:]).rstrip(" \t\u00a0").endswith("\n") else "\n", None)
        elif name in _SIMPLE and not ("w:val" in _attrs(raw) or "w:pos" in _attrs(raw)):  # not a tab stop
            self.add(_SIMPLE[name], None)

    def joined(self, glue: bool = True, apart: str = "\n\n") -> tuple[str, list[Place | None], list[int]]:
        """The text, its places and where each paragraph starts in it. With ``glue``, a paragraph whose last run and the next
        one's first run are highlighted yellow are one paragraph (the typist's mark of a wrong break), as in ``read_word``."""
        self.end()
        pages = self.new_page | {before[0] + 1 for before, (_, how) in zip(self.sections, self.sections[1:])
                                 if how not in ("continuous", "nextColumn")}
        letters: list[str] = []
        places: list[Place | None] = []
        starts: list[int] = []
        between = [above[1] + below[0] for above, below in zip(self.space, self.space[1:])]
        usual = Counter(between).most_common(1)[0][0] if between else 0
        for k, (text, where, first, _) in enumerate(self.paragraphs):
            if k:
                gap = " " if glue and self.paragraphs[k - 1][3] and first else apart
                gap += "\n" if gap == "\n\n" and between[k - 1] >= usual + MORE else ""
                gap += "\f" if k in pages else ""
                letters += gap
                places += [None] * len(gap)
            starts.append(len(letters))
            letters += text
            places += where
        return "".join(letters), places, starts


def _read_notes(xml: str, part: int, hidden: set[str]) -> dict[tuple[int, str], tuple[str, list[Place | None]]]:
    """The footnotes or the endnotes: (part, id) -> a note's text and its places."""
    found = {}
    ident, reader = "", None

    def tag(name, closing, raw, empty):
        nonlocal ident, reader
        if name in ("w:footnote", "w:endnote"):
            if reader is not None and (closing or empty):
                found[part, ident] = reader.joined(glue=False, apart="\n")[:2]
                reader = None
            elif not closing and _attrs(raw).get("w:type") not in _NOTE_KINDS:
                ident, reader = _attrs(raw).get("w:id", ""), _Reader(hidden)
        elif reader is not None:
            reader.tag(name, closing, raw, empty)

    def text(node, where):
        if reader is not None:
            reader.text(node, where)

    _scan(xml, part, text, tag)
    return found


def read(data: bytes) -> Typed:
    """The typed file's text with the place of every letter. Raises ValueError when it is not a readable Word file."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
            if PARTS[0] not in names:
                raise ValueError("not a Word file")
            if archive.getinfo(PARTS[0]).flag_bits & 1:
                raise ValueError("encrypted")
            xml = [archive.read(name).decode("utf-8") if name in names else "" for name in PARTS]
            styles, numbering = (archive.read(name).decode("utf-8") if name in names else ""
                                 for name in ("word/styles.xml", "word/numbering.xml"))
    except (zipfile.BadZipFile, UnicodeDecodeError, OSError, KeyError) as error:
        raise ValueError("unreadable") from error
    for part in xml:
        _check(part)
    hidden = _hidden_styles(styles)
    body = _Reader(hidden, Numbering(numbering, styles) if numbering else None, _spaces(styles))
    references: list[tuple[int, int, tuple[int, str]]] = []  # paragraph, letter in it, the note's part and id

    def body_tag(name, closing, raw, empty):
        if name in ("w:footnoteReference", "w:endnoteReference"):
            if body.hidden or body.hidden_paragraph:
                return
            if not body.open:
                body.start()
            if body.numbered is not None:
                body.number()
            references.append((body.here, len(body.letters), (1 if name == "w:footnoteReference" else 2, _attrs(raw).get("w:id", ""))))
        else:
            body.tag(name, closing, raw, empty)

    _scan(xml[0], 0, body.text, body_tag)
    text, places, starts = body.joined()
    found: dict[tuple[int, str], tuple[str, list[Place | None]]] = {}
    for part in (1, 2):
        if xml[part]:
            found |= _read_notes(xml[part], part, hidden)
    notes = [Note(starts[paragraph] + letter, *found[ident]) for paragraph, letter, ident in references
             if ident in found and paragraph < len(starts)]
    return Typed(text, places, notes, [starts[paragraph] + letter for paragraph, letter in body.marks])


def pack(places: list[Place | None]) -> list[list[int]]:
    """Places as runs ``[part, node, letter, count]``, ``[-1, -1, -1, count]`` for letters with no place: small to keep."""
    runs: list[list[int]] = []
    for place in places:
        last = runs[-1] if runs else None
        if place is None:
            if last and last[0] == -1:
                last[3] += 1
            else:
                runs.append([-1, -1, -1, 1])
        elif last and last[0] == place[0] and last[1] == place[1] and last[0] != -1 and last[2] + last[3] == place[2]:
            last[3] += 1
        else:
            runs.append([place[0], place[1], place[2], 1])
    return runs


def unpack(runs: list[list[int]]) -> list[Place | None]:
    out: list[Place | None] = []
    for part, node, letter, count in runs:
        out += [None] * count if part == -1 else [(part, node, letter + k) for k in range(count)]
    return out


# -- changing words -------------------------------------------------------------------------------------------------------

def word_edits(places: list[Place | None], old: str, new: str, raised: list[list[int]] | None = None) -> list[Edit]:
    """What turns the typed word ``old`` (its letters at ``places``) into ``new``, letter by letter: each new letter goes into
    the run of the letter it replaces or follows, so a word typed across runs (bold, a bidi run, niqqud in a run of its own)
    keeps its runs. Letters with no place are left as they are."""
    edits: list[Edit] = []
    for tag, a1, a2, b1, b2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        # Match the letters before adding formatting. A marker at a run boundary can otherwise
        # land in the preceding run, leaving both halves of the raised span unpaired.
        high = [[max(a, b1) - b1, min(b, b2) - b1] for a, b in raised or () if a < b2 and b > b1 and b1 < b2]
        if tag == "equal":
            if high:
                edits += raise_word(places[a1:a2], high)
            continue
        text = marked(new[b1:b2], high)
        if a2 > a1:
            spans = [p for p in places[a1:a2] if p is not None]
            if not spans:
                anchor = _before(places, a1) or _after(places, a2)
                if anchor and text:
                    edits.append(anchor + (text,))
                continue
            first = True
            for place in spans:
                edits.append((place[0], place[1], place[2], place[2] + 1, text if first else ""))
                first = False
        elif text:
            anchor = _before(places, a1) or _after(places, a1)
            if anchor:
                edits.append(anchor + (text,))
    return edits


def _before(places, at) -> tuple[int, int, int, int] | None:
    """An empty span just after the placed letter before ``at``."""
    for place in reversed(places[:at]):
        if place is not None:
            return place[0], place[1], place[2] + 1, place[2] + 1
    return None


def _after(places, at) -> tuple[int, int, int, int] | None:
    """An empty span just before the placed letter at or after ``at``."""
    for place in places[at:]:
        if place is not None:
            return place[0], place[1], place[2], place[2]
    return None


def delete_word(places: list[Place | None], space: Place | None) -> list[Edit]:
    """A typed word taken out, with the space before it when that space is a letter of a ``<w:t>``."""
    edits = [(p[0], p[1], p[2], p[2] + 1, "") for p in places if p is not None]
    if space is not None and edits:
        edits.append((space[0], space[1], space[2], space[2] + 1, ""))
    return edits


def insert_words(after: list[Place | None] | None, before: list[Place | None] | None, words: list[str]) -> list[Edit]:
    """Words the typist left out, after a typed word (or before the first one)."""
    text = " ".join(words)
    if after and (anchor := _before(after, len(after))):
        return [anchor + (" " + text,)]
    if before and (anchor := _after(before, 0)):
        return [anchor + (text + " ",)]
    return []


RAISE, LOWER = "\U000f1f16", "\U000f1f17"  # in the new text of an edit: the letters between them are raised
_VERT = re.compile(r"<w:vertAlign\b[^>]*/>")
_AFTER_VERT = re.compile(r"<w:(?:rtl|cs|em|lang|eastAsianLayout|specVanish|oMath|rPrChange)(?=[\s/>])|</w:rPr>")
_RUN = re.compile(r"(<w:r(?:\s[^>]*)?>)(<w:rPr>(?:.*?<w:rPrChange.*?</w:rPrChange>)?.*?</w:rPr>)?(.*)</w:r>", re.S)


def marked(text: str, raised: list[list[int]]) -> str:
    """The text with the marks around its raised letters."""
    for start, stop in sorted(raised, reverse=True):
        text = text[:start] + RAISE + text[start:stop] + LOWER + text[stop:]
    return text


def raise_word(places: list[Place | None], raised: list[list[int]]) -> list[Edit]:
    """What raises letters of a typed word and changes nothing else, run by run. A letter with no place is left alone."""
    edits: list[Edit] = []
    for start, stop in raised:
        for (part, node), group in itertools.groupby([p for p in places[start:stop] if p is not None], key=lambda p: p[:2]):
            letters = [p[2] for p in group]
            edits += [(part, node, letters[0], letters[0], RAISE), (part, node, letters[-1] + 1, letters[-1] + 1, LOWER)]
    return edits


def _raise(xml: str) -> str:
    """Runs are cut at the marks. The raised letters keep everything else that their run has."""
    preserved = '<w:t xml:space="preserve">'
    while (at := xml.find(RAISE)) >= 0:
        start, end = max(xml.rfind("<w:r>", 0, at), xml.rfind("<w:r ", 0, at)), xml.index("</w:r>", at) + len("</w:r>")
        opening, props, inside = _RUN.fullmatch(xml[start:end]).groups(default="")
        if inside.count(RAISE) != inside.count(LOWER) or 'w:val="superscript"' in "".join(_VERT.findall(props)):
            xml = xml[:start] + xml[start:end].replace(RAISE, "").replace(LOWER, "") + xml[end:]
            continue
        high = _VERT.sub("", props or "<w:rPr></w:rPr>")
        place = _AFTER_VERT.search(high).start()
        high = high[:place] + '<w:vertAlign w:val="superscript"/>' + high[place:]
        cut = "</w:t></w:r>" + opening
        new = opening + props + inside.replace("<w:t>", preserved).replace(RAISE, cut + high + preserved).replace(LOWER, cut + props + preserved)
        new = re.sub(r"<w:t(?:\s[^>]*)?></w:t>", "", new + "</w:r>")
        for empty in (opening + props + "</w:r>", opening + high + "</w:r>"):
            new = new.replace(empty, "")
        xml = xml[:start] + new + xml[end:]
    return xml.replace(LOWER, "")


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _apply(xml: str, part: int, edits: list[Edit]) -> str:
    nodes = _scan(xml, part, lambda node, where: None, lambda *args: None)
    by_node: dict[int, list[Edit]] = {}
    for edit in edits:
        if edit[0] == part:
            by_node.setdefault(edit[1], []).append(edit)
    pieces, at = [], 0
    for index in sorted(by_node):
        if index >= len(nodes):
            raise ValueError("the typed file changed since it was read")
        node = nodes[index]
        text = node.text
        # From the end back, and of several at one place the later first: a letter added to a word stays before the word added after it.
        for _, _, start, end, new in sorted(reversed(by_node[index]), key=lambda e: (e[2], e[3]), reverse=True):
            if not 0 <= start <= end <= len(text):
                raise ValueError("the typed file changed since it was read")
            text = text[:start] + new + text[end:]
        opening = xml[node.open_start:node.open_end]
        if opening.endswith("/>"):
            opening = opening[:-2] + ">"
            closing = "</w:t>"
        else:
            closing = ""
        if "xml:space=" not in opening and (text != text.strip() or "  " in text):
            opening = opening[:-1] + ' xml:space="preserve">'
        pieces += [xml[at:node.open_start], opening, _escape(text), closing]
        at = node.end
    pieces.append(xml[at:])
    return _raise("".join(pieces))


def patched(data: bytes, edits: list[Edit]) -> bytes:
    """The typed file with ``edits`` made. Every other part of the file, and every other byte of the changed parts, is kept."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w") as target:
        for info in source.infolist():
            content = source.read(info)
            if info.filename in PARTS and any(e[0] == PARTS.index(info.filename) for e in edits):
                xml = content.decode("utf-8")
                _check(xml)
                content = _apply(xml, PARTS.index(info.filename), edits).encode("utf-8")
            target.writestr(info, content)
    return out.getvalue()


# -- pages that were not typed ----------------------------------------------------------------------------------------------

_ANY_TAG = re.compile(r"""<(/?)([\w:]+)((?:[^<>"']|"[^"]*"|'[^']*')*?)(/?)>""")


def _blocks(xml: str) -> list[tuple[int, int]]:
    """Where each paragraph and table that stands right in the body starts and ends."""
    found, depth, begun = [], None, 0
    for tag in _ANY_TAG.finditer(xml):
        closing, name, empty = tag[1], tag[2], tag[4]
        if depth is None:
            depth = 0 if name == "w:body" and not closing and not empty else None
            continue
        if closing:
            if depth == 0:
                break  # </w:body>
            depth -= 1
        elif depth == 0:
            begun = tag.start()
        if depth == 0 and (closing or empty) and name != "w:sectPr":
            found.append((begun, tag.end()))
        if not closing and not empty:
            depth += 1
    return found


def with_blocks(data: bytes, blocks: list[tuple[int | None, int | None, Callable[[bool], str]]]) -> bytes:
    """The typed file with paragraphs added between the typed ones. Each of ``blocks``: the last ``<w:t>`` before the place and the
    first one after it (None when there is none), and what makes the paragraphs. It is told whether both are in one paragraph or
    table: that is not cut, and the new paragraphs come after it. Blocks for one place stay in their order."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        xml = archive.read(PARTS[0]).decode("utf-8")
    _check(xml)
    nodes = _scan(xml, 0, lambda node, where: None, lambda *args: None)
    spans = _blocks(xml)
    if not spans:
        raise ValueError("no text in the file")
    ends = [end for _, end in spans]

    def block(node: int | None) -> int | None:
        return None if node is None else min(bisect_right(ends, nodes[node].open_start), len(spans) - 1)

    added: dict[int, str] = {}
    for after, before, make in blocks:
        last, following = block(after), block(before)
        place = spans[last][1] if last is not None else spans[following][0] if following is not None else ends[-1]
        added[place] = added.get(place, "") + make(last is not None and following is not None and following <= last)
    for place in sorted(added, reverse=True):
        xml = xml[:place] + added[place] + xml[place:]
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w") as target:
        for info in source.infolist():
            target.writestr(info, xml.encode("utf-8") if info.filename == PARTS[0] else source.read(info))
    return out.getvalue()
