"""The numbers that Word itself puts before the paragraphs of a list: they are printed in the book, but no letter of them is in the file.

``Numbering`` is told of each numbered paragraph in turn and says what Word shows before it ("3.", "ב)", "2.1"), as numbering.xml and
the styles have it: the level's format, where it starts, when it begins again, and lists that go on from one another. A bullet, or a
way of counting that is not known here, gives no text.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

_ATTR = re.compile(r'([\w:]+)="([^"]*)"')
_STYLE = re.compile(r"<w:style\b([^>]*)>(.*?)</w:style>", re.S)
_LEVEL = re.compile(r"<w:lvl\b([^>]*?)(?:/>|>(.*?)</w:lvl>)", re.S)
LEVELS = 9
_ONES = ("", "א", "ב", "ג", "ד", "ה", "ו", "ז", "ח", "ט")
_TENS = ("", "י", "כ", "ל", "מ", "נ", "ס", "ע", "פ", "צ")
_HUNDREDS = ("", "ק", "ר", "ש", "ת", "תק", "תר", "תש", "תת", "תתק")
_ALPHABET = "אבגדהוזחטיכלמנסעפצקרשת"
_ROMAN = ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"),
          (5, "v"), (4, "iv"), (1, "i"))


def _hebrew(n: int) -> str | None:
    if not 0 < n < 1000:
        return None
    rest = n % 100
    return _HUNDREDS[n // 100] + ("טו" if rest == 15 else "טז" if rest == 16 else _TENS[rest // 10] + _ONES[rest % 10])


def _roman(n: int) -> str | None:
    if not 0 < n < 4000:
        return None
    out = ""
    for value, letters in _ROMAN:
        out += letters * (n // value)
        n %= value
    return out


def _letter(n: int) -> str | None:  # a, b … z, aa, bb
    return chr(ord("a") + (n - 1) % 26) * ((n - 1) // 26 + 1) if n > 0 else None


def shown(n: int, form: str) -> str | None:
    """A number as Word writes it in this format; None for one that is not known here."""
    if form == "decimal":
        return str(n)
    if form == "decimalZero":
        return f"{n:02d}"
    if form == "hebrew1":
        return _hebrew(n)
    if form == "hebrew2":
        return _ALPHABET[n - 1] if 0 < n <= len(_ALPHABET) else None
    if form in ("lowerRoman", "upperRoman"):
        found = _roman(n)
    elif form in ("lowerLetter", "upperLetter"):
        found = _letter(n)
    else:
        return None
    return found.upper() if found and form.startswith("upper") else found


def _value(xml: str, name: str) -> str | None:
    """The ``w:val`` of the first ``name`` in it."""
    found = re.search(rf"<{name}(?=[\s/>])([^>]*)>", xml)
    return dict(_ATTR.findall(found.group(1))).get("w:val", "1") if found else None


def _number(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _blocks(xml: str, name: str):
    for found in re.finditer(rf"<{name}(?=[\s>])([^>]*)(?<!/)>(.*?)</{name}>", xml, re.S):
        yield dict(_ATTR.findall(found.group(1))), found.group(2)


@dataclass
class _Level:
    start: int = 1
    form: str = "decimal"
    text: str = ""
    restart: int | None = None  # only after this level (from 1) or one above it; 0 never; None: after any above it
    glued: bool = False  # nothing between the number and the text
    legal: bool = False  # the numbers of the levels above are shown as 1, 2, 3 whatever their format
    hidden: bool = False
    style: str = ""


def _level(xml: str) -> _Level:
    start = _number(_value(xml, "w:start"))
    found = re.search(r"<w:lvlText(?=[\s/>])([^>]*)>", xml)
    legal, hidden = _value(xml, "w:isLgl"), _value(xml, "w:vanish")
    return _Level(start=0 if start is None else start, form=_value(xml, "w:numFmt") or "decimal",
                  text=html.unescape(dict(_ATTR.findall(found.group(1))).get("w:val", "")) if found else "",
                  restart=_number(_value(xml, "w:lvlRestart")), glued=_value(xml, "w:suff") == "nothing",
                  legal=legal not in (None, "0", "false", "off"), hidden=hidden not in (None, "0", "false", "off"),
                  style=_value(xml, "w:pStyle") or "")


def _levels(xml: str) -> dict[int, _Level]:
    out = {}
    for found in _LEVEL.finditer(xml):
        at = _number(dict(_ATTR.findall(found.group(1))).get("w:ilvl"))
        if at is not None and 0 <= at < LEVELS:
            out[at] = _level(found.group(2) or "")
    return out


@dataclass
class _List:
    abstract: str
    levels: dict[int, _Level] = field(default_factory=dict)  # those that this list has of its own
    starts: dict[int, int] = field(default_factory=dict)  # where it begins again, the first time it is used


class Numbering:
    def __init__(self, numbering: str = "", styles: str = "") -> None:
        self.abstracts: dict[str, dict[int, _Level]] = {}
        self.lists: dict[str, _List] = {}
        linked: dict[str, str] = {}  # a list that is only the name of a list style
        for attrs, xml in _blocks(numbering, "w:abstractNum"):
            ident = attrs.get("w:abstractNumId", "")
            self.abstracts[ident] = _levels(xml)
            if style := _value(xml, "w:numStyleLink"):
                linked[ident] = style
        for attrs, xml in _blocks(numbering, "w:num"):
            one = _List(_value(xml, "w:abstractNumId") or "")
            for own, inside in _blocks(xml, "w:lvlOverride"):
                at = _number(own.get("w:ilvl"))
                if at is None:
                    continue
                one.levels |= {k: level for k, level in _levels(inside).items() if k == at}
                if (start := _number(_value(inside, "w:startOverride"))) is not None:
                    one.starts[at] = start
            self.lists[attrs.get("w:numId", "")] = one
        self.styles: dict[str, tuple[str | None, int | None, str]] = {}  # its list, its level, the style it is based on
        self.default = ""
        for found in _STYLE.finditer(styles):
            attrs = dict(_ATTR.findall(found.group(1)))
            ident = attrs.get("w:styleId", "")
            inside = re.search(r"<w:numPr>(.*?)</w:numPr>", found.group(2), re.S)
            own = inside.group(1) if inside else ""
            self.styles[ident] = (_value(own, "w:numId"), _number(_value(own, "w:ilvl")), _value(found.group(2), "w:basedOn") or "")
            if attrs.get("w:type") == "paragraph" and attrs.get("w:default") in ("1", "true", "on"):
                self.default = ident
        for ident, style in linked.items():
            other = self.lists.get(self._of_style(style)[0] or "")
            if other is not None and other.abstract != ident:
                self.abstracts[ident] = self.abstracts.get(other.abstract, {})
        self.counts: dict[str, list[int | None]] = {}  # of the lists that go on from one another
        self.begun: set[str] = set()

    def _of_style(self, style: str) -> tuple[str | None, int | None]:
        """The list that a style puts its paragraphs in, and the level."""
        level, seen = None, set()
        while style in self.styles and style not in seen:
            seen.add(style)
            ident, own, based = self.styles[style]
            level = own if level is None else level
            if ident is not None:
                return ident, level
            style = based
        return None, None

    def _style_level(self, levels: dict[int, _Level], style: str) -> int | None:
        seen = set()
        while style and style not in seen:
            seen.add(style)
            for at, level in levels.items():
                if level.style == style:
                    return at
            style = self.styles.get(style, (None, None, ""))[2]
        return None

    def next(self, style: str = "", ident: str | None = None, level: int | None = None) -> str:
        """What Word shows before the next paragraph, a space after it included; "" when there is nothing or it is not known.
        ``ident`` and ``level`` are the paragraph's own, which go before its style's."""
        style = style or self.default
        from_style = ident is None
        if ident is None:
            ident, styled = self._of_style(style)
            level = styled if level is None else level
        one = self.lists.get(ident or "")
        if one is None:  # no list, or "0": taken out of its style's list
            return ""
        levels = self.abstracts.get(one.abstract, {}) | one.levels
        if from_style and (at := self._style_level(levels, style)) is not None:
            level = at
        level = level or 0
        if level not in levels:
            return ""
        counts = self.counts.setdefault(one.abstract, [None] * LEVELS)
        if ident not in self.begun:
            self.begun.add(ident)
            for at in one.starts:
                counts[at] = None
        for at in range(level):  # a level that was passed over counts as begun
            if counts[at] is None and at in levels:
                counts[at] = self._start(one, levels, at)
        counts[level] = self._start(one, levels, level) if counts[level] is None else counts[level] + 1
        for at in range(level + 1, LEVELS):
            restart = levels[at].restart if at in levels else None
            if restart is None or level < restart:
                counts[at] = None
        return self._text(levels, level, counts)

    @staticmethod
    def _start(one: _List, levels: dict[int, _Level], at: int) -> int:
        return one.starts.get(at, levels[at].start)

    @staticmethod
    def _text(levels: dict[int, _Level], level: int, counts: list[int | None]) -> str:
        mine = levels[level]
        if mine.hidden or mine.form in ("bullet", "none") and "%" not in mine.text or not mine.text.strip():
            return ""
        out = []
        for piece in re.split(r"(%[1-9])", mine.text):
            if not re.fullmatch(r"%[1-9]", piece):
                out.append(piece)
                continue
            at = int(piece[1]) - 1
            if at not in levels or counts[at] is None or levels[at].form == "none":
                continue
            number = shown(counts[at], "decimal" if mine.legal and at < level else levels[at].form)
            if number is None:
                return ""
            out.append(number)
        text = "".join(out).strip()
        return text + ("" if mine.glued else " ") if text else ""
