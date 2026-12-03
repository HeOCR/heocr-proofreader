"""Part B: one text from several readings. A FIRST VERSION by the architect: the first family in ORDER leads, every difference is marked.
Part B replaces this package."""

from __future__ import annotations

import copy
import difflib

from heocr_proofreader.model import Choice, PageText, Print, Reading, TextLine, Token, Weights
from heocr_proofreader.parts import Pasted

ORDER = ("gemini", "claude", "heocr")


def _lead(readings: dict[str, Reading]) -> list[Reading]:
    return sorted(readings.values(), key=lambda r: (ORDER.index(r.family), r.reader))


def decide(page: str, readings: dict[str, Reading], print: Print, weights: Weights, current: PageText | None = None) -> PageText:
    ordered = _lead({k: r for k, r in readings.items() if r.status == "ok"})
    first, others = ordered[0], ordered[1:]
    text, places = PageText(page=page), []
    for n, line in enumerate(first.lines):
        tokens = [Token(id=f"t{len(places) + i}", text=w.text, choices=[Choice(w.text, [first.reader])], box=w.box, exact=w.exact) for i, w in enumerate(line.words)]
        places += tokens
        text.lines.append(TextLine(f"l{n}", tokens, line.kind, line.box, line.paragraph, line.note))
    words = [t.text for t in places]
    for other in others:
        theirs = [w for line in other.lines for w in line.words]
        for op, a, b, c, d in difflib.SequenceMatcher(None, words, [w.text for w in theirs], autojunk=False).get_opcodes():
            for i in range(a, b):
                word = theirs[c + i - a] if op != "delete" and c + i - a < d else None
                said, token = word.text if word else "", places[i]
                known = next((x for x in token.choices if x.text == said), None)
                if known:
                    known.readers.append(other.reader)
                else:
                    token.choices.append(Choice(said, [other.reader]))
                    token.mark, token.why = "strong", "letters" if said else "extra"
                if word and token.box is None:
                    token.box, token.exact = word.box, word.exact
    if current is not None:
        kept = {t.id: t for t in current.tokens() if t.by == "user"}
        for line in text.lines:
            line.tokens = [copy.deepcopy(kept.get(t.id, t)) for t in line.tokens]
        text.notes, text.revision = current.notes, current.revision
    return text


def line_choices(text: PageText, line: str, readings: dict[str, Reading]) -> list[Choice]:
    here = next(x for x in text.lines if x.id == line)
    out: list[Choice] = []
    for r in _lead(readings):
        best = difflib.get_close_matches(here.text, [x.text for x in r.lines], 1, 0.3)
        known = next((c for c in out if best and c.text == best[0]), None)
        if known:
            known.readers.append(r.reader)
        elif best:
            out.append(Choice(best[0], [r.reader]))
    return out


def replace_line(text: PageText, line: str, new: str) -> PageText:
    text = copy.deepcopy(text)
    here = next(x for x in text.lines if x.id == line)
    old, words, tokens = here.tokens, new.split(), []
    for op, a, b, c, d in difflib.SequenceMatcher(None, [t.text for t in old], words, autojunk=False).get_opcodes():
        for i in range(c, d):
            same = old[a + i - c] if a + i - c < b else None
            token = same or Token(id=f"{line}-{text.revision}-{i}", text="", box=old[min(a, len(old) - 1)].box if old else None)
            token.text, token.by, token.mark = words[i], "user", ""
            tokens.append(token)
    here.tokens = tokens
    return text


def split_pasted(text: str, pages: list[tuple[str, Reading]]) -> Pasted:
    parts = text.split("\f")
    return Pasted(pages={page: part for (page, _), part in zip(pages, parts)}, left=parts[len(pages):])


def learn(weights: Weights, print: Print, readings: dict[str, Reading], final: PageText) -> Weights:
    weights = copy.deepcopy(weights)
    for token in final.tokens():
        if len(token.choices) > 1:
            for choice in token.choices:
                for reader in choice.readers:
                    count = weights.letters.setdefault(print, {}).setdefault(reader, [0, 0])
                    count[0] += choice.text == token.text
                    count[1] += 1
    return weights
