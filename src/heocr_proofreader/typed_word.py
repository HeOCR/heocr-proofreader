"""A typed Word file kept as it came: its text with the place of every letter, and the same file with some words changed.

Review mode lays a volunteer's typed Word file over the scan, and gives the file back with the reviewer's corrections in it.
Nothing here parses the XML into a tree and writes it back, which would rename namespaces and lose what Word keeps beside
the text. The XML is read and changed as text: everything that is not a changed letter (styles, tables, right-to-left and
bidi runs, footnotes, comments, fields, namespaces) stays byte for byte, and only the changed ``<w:t>`` elements are written.

A place is ``(part, node, letter)``: the part (0 the body, 1 the footnotes), the ``<w:t>`` element counted from 0 in that
part, and the letter in its text. A letter that is not in a ``<w:t>`` (a paragraph break, a tab, a no-break hyphen) has no place.

A page that the typist started (a page break, a section that starts on a new page, "page break before") is a form feed in the text.
Where Word itself happened to turn the page (``w:lastRenderedPageBreak``) says nothing about the scan, and is not read.
"""

from __future__ import annotations

import difflib
import html
import io
import itertools
import re
import zipfile
from dataclasses import dataclass, field

PARTS = ("word/document.xml", "word/footnotes.xml")
Place = tuple[int, int, int]
Edit = tuple[int, int, int, int, str]  # part, node, from letter, to letter, new text

_TAG = re.compile(r"<(/?)(w:p|w:t|w:r|w:tab|w:br|w:cr|w:noBreakHyphen|w:softHyphen|w:footnoteReference|w:footnote|w:highlight"
                  r"|w:pageBreakBefore|w:sectPr|w:type|mc:Fallback)(?=[\s/>])([^>]*?)(/?)>")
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
    and the footnotes, each with where it is referred to."""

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
    """Every ``<w:t>`` in order (those in a ``mc:Fallback`` copy too, which are counted but not read)."""
    nodes: list[_Node] = []
    fallback = 0
    at = 0
    while (m := _TAG.search(xml, at)) is not None:
        closing, name, raw, empty = m.group(1), m.group(2), m.group(3), m.group(4)
        at = m.end()
        if name == "mc:Fallback":
            fallback += 0 if empty else (-1 if closing else 1)
            continue
        if name == "w:t" and not closing:
            if empty:
                node = _Node(m.end(), m.end(), m.start(), m.end(), "")
            else:
                end = xml.index("</w:t>", m.end())
                node = _Node(m.end(), end, m.start(), m.end(), html.unescape(xml[m.end():end]))
                at = end + len("</w:t>")
            nodes.append(node)
            if not fallback:
                on_text(node, (part, len(nodes) - 1))
            continue
        if not fallback:
            on_tag(name, closing, raw, bool(empty))
    return nodes


class _Reader:
    """Builds text and places, paragraph by paragraph, the way ``read_word`` joins them."""

    def __init__(self) -> None:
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

    def end(self) -> None:
        if self.open:
            self.paragraphs.append((self.letters, self.places, bool(self.first), bool(self.last)))
        self.letters, self.places, self.first, self.last, self.yellow, self.open = [], [], None, None, False, False

    def add(self, text: str, place: Place | None) -> None:
        if not self.open:
            self.start()
        for k, letter in enumerate(text):
            self.letters.append(letter)
            self.places.append((place[0], place[1], place[2] + k) if place else None)

    def text(self, node: _Node, where: tuple[int, int]) -> None:
        self.add(node.text, (*where, 0))
        if node.text.strip():
            if self.first is None:
                self.first = self.yellow
            self.last = self.yellow
            if self.blue and not self.in_mark:
                lead = len(node.text) - len(node.text.lstrip())
                self.marks.append((len(self.paragraphs), len(self.letters) - len(node.text) + lead))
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
        elif name == "w:highlight":
            colour = _attrs(raw).get("w:val")
            self.yellow, self.blue = colour == "yellow", colour == "cyan"
        elif name == "w:sectPr":
            if not empty:
                self.in_section += -1 if closing else 1
            if not closing and self.in_section == (0 if empty else 1):  # not the older one kept in a tracked change
                self.sections.append([len(self.paragraphs), "nextPage"])
        elif name == "w:type":
            if self.in_section == 1:
                self.sections[-1][1] = _attrs(raw).get("w:val", "nextPage")
        elif name == "w:pageBreakBefore":
            if self.open and _attrs(raw).get("w:val", "1") not in ("0", "false", "off"):
                self.new_page.add(len(self.paragraphs))
        elif name == "w:br":
            self.add("\f" if _attrs(raw).get("w:type") == "page" else "\n", None)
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
        for k, (text, where, first, _) in enumerate(self.paragraphs):
            if k:
                gap = " " if glue and self.paragraphs[k - 1][3] and first else apart
                gap += "\f" if k in pages else ""
                letters += gap
                places += [None] * len(gap)
            starts.append(len(letters))
            letters += text
            places += where
        return "".join(letters), places, starts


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
    except (zipfile.BadZipFile, UnicodeDecodeError, OSError, KeyError) as error:
        raise ValueError("unreadable") from error
    for part in xml:
        _check(part)
    body = _Reader()
    references: list[tuple[int, int, str]] = []  # paragraph, letter in it, the note's id

    def body_tag(name, closing, raw, empty):
        if name == "w:footnoteReference":
            if not body.open:
                body.start()
            references.append((len(body.paragraphs), len(body.letters), _attrs(raw).get("w:id", "")))
        else:
            body.tag(name, closing, raw, empty)

    _scan(xml[0], 0, body.text, body_tag)
    text, places, starts = body.joined()
    found: dict[str, tuple[str, list[Place | None]]] = {}
    if xml[1]:
        current: list = [None, None]  # the note's id and its reader

        def note_tag(name, closing, raw, empty):
            if name == "w:footnote":
                if current[1] is not None and (closing or empty):
                    found[current[0]] = current[1].joined(glue=False, apart="\n")[:2]
                    current[0] = current[1] = None
                elif not closing and _attrs(raw).get("w:type") not in _NOTE_KINDS:
                    current[0], current[1] = _attrs(raw).get("w:id", ""), _Reader()
            elif current[1] is not None:
                current[1].tag(name, closing, raw, empty)

        def note_text(node, where):
            if current[1] is not None:
                current[1].text(node, where)

        _scan(xml[1], 1, note_text, note_tag)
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
