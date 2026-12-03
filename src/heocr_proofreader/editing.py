"""What the proofreader can do to a page's text. One function, ``apply``; the changes are listed in docs/ARCHITECTURE.md.

It works on a copy and returns it, so the workflow can keep the old text for undo. It never changes a word by itself.
"""

from __future__ import annotations

import copy
import secrets

from heocr_proofreader.model import Box, LineKind, Note, PageText, TextLine, Token, renumber
from heocr_proofreader.parts import PartError
from heocr_proofreader.store import now

KINDS = LineKind.__args__
BODY = ("text", "verse", "footnote")  # a lost line is of the same kind as its neighbour only here: below a heading comes text


def new_id(letter: str) -> str:
    return letter + secrets.token_hex(4)


def _token(text: PageText, token: str) -> tuple[TextLine, int]:
    for line in text.lines:
        for i, found in enumerate(line.tokens):
            if found.id == token:
                return line, i
    raise PartError("no_such_place", token)


def _line(text: PageText, line: str) -> int:
    for i, found in enumerate(text.lines):
        if found.id == line:
            return i
    raise PartError("no_such_place", line)


def _settle(token: Token, text: str) -> None:
    token.text, token.by, token.mark = " ".join(text.split()), "user", ""


def _words(text: str, box: Box | None) -> list[Token]:
    """A line typed by hand: its words share the line's place by their length, from right to left."""
    words = text.split()
    if not words:
        raise PartError("bad_change", "no text")
    total, at, tokens = sum(len(w) + 1 for w in words) - 1, 0, []
    for word in words:
        place = None
        if box:
            width = (box[2] - box[0]) / total
            place = (box[2] - (at + len(word)) * width, box[1], box[2] - at * width, box[3])
        tokens.append(Token(id=new_id("t"), text=word, by="user", box=place))
        at += len(word) + 1
    return tokens


def _around(boxes: list[Box | None]) -> Box | None:
    known = [b for b in boxes if b]
    return (min(b[0] for b in known), min(b[1] for b in known), max(b[2] for b in known), max(b[3] for b in known)) if known else None


def _insert_line(text: PageText, anchor: str | None, above: bool, words: str) -> None:
    new = TextLine(id=new_id("l"))
    if anchor is None:
        at, near = 0, 0  # the page's first line
    else:
        near = _line(text, anchor)
        at = near if above else near + 1
        box = text.lines[near].box
        if box:
            height = box[3] - box[1]
            new.box = (box[0], max(0.0, box[1] - height), box[2], box[1]) if above else (box[0], box[3], box[2], min(1.0, box[3] + height))
    if text.lines:
        if text.lines[near].kind not in BODY:  # below a heading: it belongs to what comes next
            near = at if near < at else at - 1
        if 0 <= near < len(text.lines) and text.lines[near].kind in BODY:
            beside = text.lines[near]
            new.kind, new.paragraph = beside.kind, beside.paragraph
            if near == at:  # it takes over the beginning of the paragraph, and of the footnote
                new.starts, beside.starts = beside.starts, None
                new.note, beside.note = beside.note, None
        else:
            new.paragraph = max(line.paragraph for line in text.lines) + 1
    new.tokens = _words(words, new.box)
    text.lines.insert(at, new)


def _split_line(text: PageText, at: int, after: str) -> None:
    line = text.lines[at]
    cut = next((i + 1 for i, t in enumerate(line.tokens) if t.id == after), None)
    if cut is None:
        raise PartError("no_such_place", after)
    if not any(t.text for t in line.tokens[:cut]) or not any(t.text for t in line.tokens[cut:]):
        raise PartError("bad_change", "nothing to split")
    second = TextLine(id=new_id("l"), tokens=line.tokens[cut:], kind=line.kind, paragraph=line.paragraph, by=line.by)
    line.tokens = line.tokens[:cut]
    whole = line.box
    line.box, second.box = (_around([t.box for t in part.tokens]) or whole for part in (line, second))
    text.lines.insert(at + 1, second)


def _join_line(text: PageText, at: int) -> None:
    if at + 1 >= len(text.lines):
        raise PartError("bad_change", "no line after it")
    line, second = text.lines[at], text.lines.pop(at + 1)
    rest = second.paragraph
    for after in text.lines[at + 1:]:
        if after.paragraph != rest:
            break
        after.paragraph = line.paragraph  # the rest of the second line's paragraph comes along
    line.tokens += second.tokens
    line.box = _around([line.box, second.box])


def apply(text: PageText, change: dict) -> PageText:
    """The text after one change. Raises PartError("no_such_place") when the place is gone, PartError("bad_change") otherwise."""
    text = copy.deepcopy(text)
    do = change.get("do")
    if do in ("choose", "type", "confirm", "remove"):
        line, i = _token(text, change["token"])
        token = line.tokens[i]
        if do == "choose":
            if not 0 <= change["choice"] < len(token.choices):
                raise PartError("bad_change", "no such choice")
            _settle(token, token.choices[change["choice"]].text)
        elif do == "type":
            _settle(token, change["text"])
        elif do == "confirm":
            _settle(token, token.text)
        else:
            _settle(token, "")  # it stays as an empty place, so that it can be put back
    elif do == "insert":  # a word no reader saw: after a token, or at the start of a line
        new = Token(id=new_id("t"), text=" ".join(change["text"].split()), by="user")
        if change.get("after"):
            line, i = _token(text, change["after"])
            line.tokens.insert(i + 1, new)
        else:
            text.lines[_line(text, change["line"])].tokens.insert(0, new)
    elif do == "line":  # a line nobody read; one with words is ``deciding.replace_line``
        line = text.lines[_line(text, change["line"])]
        line.tokens, text.shaped = _words(change["text"], line.box), True
    elif do in ("insert_line", "split_line", "join_line"):
        if do == "insert_line":
            if change["where"] not in ("above", "below"):
                raise PartError("bad_change", "where")
            _insert_line(text, change.get("line"), change["where"] == "above", change["text"])
        elif do == "split_line":
            _split_line(text, _line(text, change["line"]), change["after"])
        else:
            _join_line(text, _line(text, change["line"]))
        text.shaped = True
        renumber(text.lines)
    elif do == "kind":
        if change["kind"] not in KINDS:
            raise PartError("bad_change", "no such kind")
        line = text.lines[_line(text, change["line"])]
        line.kind, line.by = change["kind"], "user"
    elif do == "paragraph":  # "start": this line begins a new paragraph (or stanza), or goes on from the line (on top of a page: the page) before it
        text.lines[_line(text, change["line"])].starts = bool(change["start"])
        renumber(text.lines)
    elif do == "note":
        if change.get("token"):
            _token(text, change["token"])
        text.notes.append(Note(id=new_id("n"), text=change["text"].strip(), token=change.get("token"), created=now()))
    elif do == "unnote":
        text.notes = [n for n in text.notes if n.id != change["note"]]
    else:
        raise PartError("bad_change", str(do))
    return text


def next_place(text: PageText, after: str | None = None, marks: tuple[str, ...] = ("strong", "soft")) -> str | None:
    """The next marked token after ``after`` (or from the start), or None when there is none left on this page."""
    seen = after is None
    for token in text.tokens():
        if seen and token.mark in marks:
            return token.id
        seen = seen or token.id == after
    return None
