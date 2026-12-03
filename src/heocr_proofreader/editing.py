"""What the proofreader can do to a page's text. One function, ``apply``; the changes are listed in docs/ARCHITECTURE.md.

It works on a copy and returns it, so the workflow can keep the old text for undo. It never changes a word by itself.
"""

from __future__ import annotations

import copy
import secrets

from heocr_proofreader.model import LineKind, Note, PageText, TextLine, Token
from heocr_proofreader.parts import PartError
from heocr_proofreader.store import now

KINDS = LineKind.__args__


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
    elif do == "kind":
        if change["kind"] not in KINDS:
            raise PartError("bad_change", "no such kind")
        text.lines[_line(text, change["line"])].kind = change["kind"]
    elif do == "paragraph":  # "start": this line begins a new paragraph (or stanza), or goes on with the one before it
        at = _line(text, change["line"])
        if at:
            before, here = text.lines[at - 1].paragraph, text.lines[at].paragraph
            by = before + 1 - here if change["start"] else before - here
            for line in text.lines[at:]:
                line.paragraph += by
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
