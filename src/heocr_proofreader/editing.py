"""What the proofreader can do to a page's text. One function, ``apply``; the changes are listed in docs/ARCHITECTURE.md.

It works on a copy and returns it, so the workflow can keep the old text for undo. It never changes a word by itself.
"""

from __future__ import annotations

import copy
import json
import re
import secrets
import unicodedata
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import replace

from heocr_proofreader import framed, imported, pictures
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


# Direction marks that word processors add around pasted Hebrew. Points (niqqud) and cantillation stay as they are.
_CONTROLS = dict.fromkeys(map(ord, "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff"))


def clean(text: str) -> str:
    """Typed or pasted text as words: no direction marks, single spaces. Never normalised: the points stay as typed."""
    return " ".join(text.translate(_CONTROLS).split())


def _settle(token: Token, text: str) -> None:
    token.flagged = token.flagged or bool(token.mark)
    if clean(text) != token.text:
        token.sup = []  # the marked letters are gone or moved
    token.text, token.by, token.mark = clean(text), "user", ""
    token.review_source = None
    token.settled_by = "word"


def required_review(token: Token) -> str | None:
    """An empty place that cannot be settled by reading the displayed text."""
    if token.by != "user" and not token.text:
        if token.why == "unread_line":
            return "unread_line"
        if token.mark and token.exact and token.box:
            return "empty_ink"
    return None


def _followers(text: PageText | None) -> set[str]:
    """The words of each run after its first one (``imported.runs``): a run is counted once, where it starts."""
    return {ident for run in imported.runs(pictures.shown(text)) for ident in run[1:]} if text is not None else set()


def page_review(text: PageText | None) -> dict:
    places = []
    if text is not None:
        for line in pictures.shown(text).lines:
            for token in line.tokens:
                required = required_review(token)
                if required or token.mark:
                    places.append({"line": line.id, "token": token.id, "kind": required or token.mark,
                                   "looked": token.looked, "required": bool(required)})
    follow = _followers(text)
    return {"places": places, "unseen": sum(not place["looked"] and place["token"] not in follow for place in places),
            "required": sum(place["required"] for place in places)}


def read_page(text: PageText) -> PageText:
    """Settle the presented draft as one page-level decision."""
    blocker = next((token for token in pictures.shown(text).tokens() if required_review(token)), None)
    if blocker:
        raise PartError("unread_places", blocker.id)
    text = copy.deepcopy(text)
    for token in pictures.shown(text).tokens():
        if token.by != "user":
            token.flagged = token.flagged or bool(token.mark)
            token.by, token.settled_by, token.mark = "user", "page", ""
        elif token.why == "page_cut":  # a row at the cut that the person had settled before the page was cut: seen now
            token.mark = token.why = ""
    return text


_WORD = re.compile(r"[^\W_](?:[\w\u0591-\u05bd\u05bf\u05c1\u05c2\u05c4\u05c5\u05c7]|[׳״’'\"](?=[^\W_]))*", re.UNICODE)


_COMPOUND = re.compile(rf"{_WORD.pattern}(?:[־-]{_WORD.pattern})*")


def word_key(text: str) -> str:
    """Compare letters and internal punctuation while ignoring Hebrew vocalization."""
    normalized = unicodedata.normalize("NFKD", text.translate(_CONTROLS))
    return "".join(c for c in normalized.casefold() if not ("\u0590" <= c <= "\u05ff" and unicodedata.category(c) == "Mn"))


# A conservative set of detachable Hebrew prefixes. Leave short, ambiguous stems alone.
_HEBREW_LETTER = re.compile(r"[א-ת][\u0591-\u05bd\u05bf\u05c1-\u05c2\u05c4-\u05c5\u05c7]*")
_PREFIXES = frozenset("ובכלמהש") | {"ו" + letter for letter in "בכלמהש"}


def _related_forms(text: str) -> Iterator[tuple[str, str, str, str, tuple[int, int]]]:
    matches = list(_WORD.finditer(text))
    if len(matches) != 1:
        return
    match = matches[0]
    word = match.group()
    letters = _HEBREW_LETTER.findall(word)
    if "".join(letters) != word:
        return
    for n in range(min(2, len(letters) - 4) + 1):
        prefix = "".join(letters[:n])
        prefix_key = word_key(prefix)
        if n == 0 or prefix_key in _PREFIXES:
            stem = "".join(letters[n:])
            yield word_key(stem), prefix_key, prefix, stem, match.span()


def related_corrections(text: PageText | None) -> dict[str, set[tuple[str, str]]]:
    """Index stems that a person explicitly corrected in this draft."""
    forms: dict[str, set[tuple[str, str]]] = {}
    for token in text.tokens() if text else ():
        if (token.by != "user" or token.settled_by != "word" or not token.choices
                or _repeat_form(token.text) == _repeat_form(token.choices[0].text)):
            continue
        original = {prefix: (key, stem) for key, prefix, _, stem, _ in _related_forms(token.choices[0].text)}
        for key, prefix, _, stem, _ in _related_forms(token.text):
            if prefix not in original:
                continue
            before_key, before = original[prefix]
            if _repeat_form(stem) != _repeat_form(before):
                correction = prefix, unicodedata.normalize("NFC", stem)
                forms.setdefault(before_key, set()).add(correction)
                forms.setdefault(key, set()).add(correction)
    return forms


def related_suggestion(token: Token, corrections: list[dict[str, set[tuple[str, str]]]]) -> str | None:
    """Offer a unique earlier correction for a related form, retaining the target's prefix and punctuation."""
    if token.by == "user":
        return None
    candidates = set()
    for key, prefix_key, prefix, _, (start, end) in _related_forms(token.text):
        for page in corrections:
            for prior_prefix, stem in page.get(key, ()):
                if prior_prefix != prefix_key:
                    candidates.add(token.text[:start] + prefix + stem + token.text[end:])
    if len(candidates) != 1:
        return None
    suggestion = candidates.pop()
    shown = {_repeat_form(reading) for reading in (token.text, *(choice.text for choice in token.choices))}
    return suggestion if _repeat_form(suggestion) not in shown else None


def word_matches(text: str, query: str) -> list[tuple[int, int]]:
    """Whole words ignore points. Literal signs stay distinct, even inside a token."""
    key = word_key(query.strip())
    if not key:
        return []
    if _WORD.fullmatch(query.strip()):
        return [m.span() for m in _WORD.finditer(text) if word_key(m.group()) == key]
    if not any(c.isalnum() for c in key):
        return [m.span() for m in re.finditer(re.escape(query.strip()), text)]
    # Compare phrases in a separate string. Map each match back to the
    # original offsets so a replacement never leaves detached vowel marks.
    pieces, offsets = [], []
    for i, char in enumerate(text):
        piece = word_key(char)
        pieces.append(piece)
        offsets.extend([i] * len(piece))
    folded = "".join(pieces)
    offsets.append(len(text))
    matches = []
    for match in re.finditer(re.escape(key), folded):
        start, stop = match.span()
        if key[0].isalnum() and start and folded[start - 1].isalnum():
            continue
        if key[-1].isalnum() and stop < len(folded) and folded[stop].isalnum():
            continue
        matches.append((offsets[start], offsets[stop]))
    return matches


def line_matches(words: list[str], query: str) -> Iterator[tuple[int, int, int, int]]:
    """Yield first slot, start, last slot and end. Never cross a printed line."""
    if " " not in query.strip():
        for i, word in enumerate(words):
            for start, stop in word_matches(word, query):
                yield i, start, i, stop
        return
    starts, at = [], 0
    for word in words:
        starts.append(at)
        at += len(word) + 1
    for start, stop in word_matches(" ".join(words), query):
        i = bisect_right(starts, start) - 1
        j = bisect_right(starts, stop - 1) - 1
        yield i, start - starts[i], j, stop - starts[j]


def _replace_line(line: TextLine, change: dict, answers: dict, value: str) -> int:
    tokens, shown = [], []
    for token in line.tokens:
        visible = with_repeated_choice(token, answers).text
        if visible:
            tokens.append(token)
            shown.append(visible)
    matches = list(line_matches(shown, change["query"]))
    if selected := change.get("token"):
        matches = [m for m in matches if tokens[m[0]].id == selected]
        n = change.get("occurrence", 0)
        matches = matches[n:n + 1] if type(n) is int and n >= 0 else []
    for i, start, j, stop in reversed(matches):
        parts = value.split(" ", j - i)
        parts[0] = shown[i][:start] + parts[0]
        # A shorter phrase keeps its suffix on the last occupied slot.
        parts[-1] += shown[j][stop:]
        parts.extend([""] * (j - i + 1 - len(parts)))
        for k, part in enumerate(parts, i):
            shown[k] = part
            _settle(tokens[k], part)
            if not tokens[k].text:
                tokens[k].settled_by = "deleted"
    return len(matches)


def _targets(text: str) -> list[re.Match[str]]:
    if text in ("־", "–", "—", "-"):
        return list(re.finditer(re.escape(text), text))
    return list(_COMPOUND.finditer(text))


def same_words(text: PageText, token: str) -> list[str]:
    """Other slots with the same niqqud-insensitive word, in page order."""
    line, i = _token(text, token)
    here = _targets(line.tokens[i].text)
    return [t.id for t in text.tokens() if t.id != token and word_matches(t.text, here[0].group())] if len(here) == 1 else []


def _replace_matches(token: Token, matches: list[tuple[int, int]], value: str) -> None:
    text = token.text
    for start, end in reversed(matches):
        text = text[:start] + value + text[end:]
    _settle(token, text)


STATS = ("flagged", "fixed", "kept", "left", "unflagged")


def page_stats(text: PageText | None) -> dict[str, int]:
    """What happened to the places the draft marked, and to the rest: in words.

    flagged: places the draft marked. fixed: of those, the proofreader changed. kept: settled as the draft had them.
    left: still marked. unflagged: words the proofreader changed, removed or added where nothing was marked.
    Words in a row that only the typed file has, or only the scan, are one place.
    """
    stats = dict.fromkeys(STATS, 0)
    follow = _followers(text)
    for token in pictures.shown(text).tokens() if text else ():
        if token.id in follow:
            continue
        drafted = bool(token.choices) or bool(token.why) or token.by == "draft"
        was = token.flagged or bool(token.mark) or bool(token.review_source)
        if not drafted:  # a word the proofreader wrote; "flagged" here: in place of others, which are counted themselves
            stats["unflagged"] += bool(token.text) and not token.flagged
            continue
        original = token.choices[0].text if token.choices else ""
        changed = (token.by == "user" or bool(token.review_source)) and token.text != original
        if was:
            stats["flagged"] += 1
            stats["left" if token.mark else "fixed" if changed else "kept"] += 1
        elif changed:
            stats["unflagged"] += 1
    return stats


def _repeat_form(text: str) -> str:
    return unicodedata.normalize("NFD", text)


def repeat_key(token: Token) -> str | None:
    """An exact set of alternatives. Empty readings can depend on the layout, and what a person settled before is theirs at one place.
    A place marked for the cut of its page is marked for where it is, not for its letters."""
    if token.why == "page_cut" or any(imported.SETTLED in choice.readers for choice in token.choices):
        return None
    values = {_repeat_form(choice.text) for choice in token.choices if choice.readers}
    if len(values) >= 2 and all(any(c.isalnum() for c in value) for value in values):
        return json.dumps(sorted(values), ensure_ascii=False)
    return None


def _repeated_choice(token: Token, answers: dict[str, tuple[str, str]]) -> tuple[str, str] | None:
    if token.by == "user" or not token.mark:
        return None
    match = answers.get(repeat_key(token))
    if match:
        form, page = match
        for choice in token.choices:
            if _repeat_form(choice.text) == form:
                return choice.text, page
    return None


def with_repeated_choice(token: Token, answers: dict[str, tuple[str, str]]) -> Token:
    match = _repeated_choice(token, answers) if answers else None
    return replace(token, text=match[0], review_source=match[1], mark="") if match else token


def apply_repeats(text: PageText, answers: dict[str, tuple[str, str]]) -> PageText:
    """Apply saved choices to a freshly loaded draft. The store retains the original marks."""
    if answers:
        for token in text.tokens():
            match = _repeated_choice(token, answers)
            if match:
                token.text, token.review_source = match
                token.mark = ""
    return text


def repeated_places(text: PageText) -> list[list[str]]:
    """Visible marks a shared reading may settle together, in transcript order."""
    groups: dict[str, list[str]] = {}
    for token in pictures.shown(text).tokens():
        if token.mark and token.by != "user" and (key := repeat_key(token)):
            groups.setdefault(key, []).append(token.id)
    return [group for group in groups.values() if len(group) > 1]


def review_groups(text: PageText) -> dict[str, list[list[str]]]:
    """Review actions, with all member token IDs available for inspection."""
    groups: dict[str, dict[tuple, list[str]]] = {"strong": {}, "soft": {}}
    run_of = {ident: run[0] for run in imported.runs(pictures.shown(text)) for ident in run}
    for token in pictures.shown(text).tokens():
        if not token.mark:
            continue
        if token.id in run_of:  # a dash in it may be marked softly
            groups["strong"].setdefault(("run", run_of[token.id]), []).append(token.id)
            continue
        key = repeat_key(token)
        if token.mark == "soft" and (token.review_cause or token.why) == "points":
            group = ("points",)
        elif key:
            group = ("repeat", key, _repeat_form(token.text))
        else:
            group = ("token", token.id)
        groups[token.mark].setdefault(group, []).append(token.id)
    return {mark: list(items.values()) for mark, items in groups.items()}


def review_counts(text: PageText) -> dict[str, int]:
    return {mark: len(groups) for mark, groups in review_groups(text).items()}


def _words(text: str, box: Box | None) -> list[Token]:
    """A line typed by hand: its words share the line's place by their length, from right to left."""
    words = clean(text).split()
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
    if 0 < at < len(text.lines) and text.lines[at - 1].frame == text.lines[at].frame:
        new.frame, new.frame_align = text.lines[at - 1].frame, text.lines[at - 1].frame_align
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
    second.frame, second.frame_align = line.frame, line.frame_align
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
    line.newer = {**second.newer, **line.newer}
    line.box = _around([line.box, second.box])


def apply(text: PageText, change: dict, answers: dict[str, tuple[str, str]] | None = None,
          *, copy_page: bool = True) -> PageText:
    """The text after one change. Raises PartError("no_such_place") when the place is gone, PartError("bad_change") otherwise."""
    if copy_page:
        text = copy.deepcopy(text)
    answers = answers or {}
    do = change.get("do")
    if do == "type_all":  # one correction for every place on the page that reads as this one
        value = clean(change["text"])
        if not value:
            raise PartError("bad_change", "no text")
        line, i = _token(text, change["token"])
        original = line.tokens[i]
        shown = with_repeated_choice(original, answers).text
        words = _targets(shown)
        if len(words) != 1:
            raise PartError("bad_change", "select one word")
        word = words[0]
        # The editor contains the original surrounding punctuation. Carry the
        # typed word to each occurrence, keeping its own punctuation in place.
        head, tail = shown[:word.start()], shown[word.end():]
        replacement = value.removeprefix(head).removesuffix(tail)
        if not replacement:
            raise PartError("bad_change", "empty correction")
        for token in text.tokens():
            if token is original:
                continue
            shown = with_repeated_choice(token, answers).text
            if matches := word_matches(shown, word.group()):
                token.text = shown
                _replace_matches(token, matches, replacement)
        _settle(original, value)
    elif do == "replace_word":
        query, value = change["query"], clean(change["text"])
        if not isinstance(query, str) or not query.strip() or not value:
            raise PartError("bad_change", "enter text to find and replace")
        selected = change.get("token")
        changed = sum(_replace_line(line, change, answers, value) for line in text.lines)
        if not changed:
            raise PartError("stale_choice" if selected else "no_such_place")
    elif do == "delete_line":  # a line that is not in the book (a smudge read as letters): its words go, the line can come back by undo
        for token in text.lines[_line(text, change["line"])].tokens:
            _settle(token, "")
            token.settled_by = "deleted"
    elif do == "delete":  # a word or a stray letter that is not printed: unlike "remove", no empty place is left to fill
        line, i = _token(text, change["token"])
        _settle(line.tokens[i], "")
        line.tokens[i].settled_by = "deleted"
    elif do == "superscript":  # mark or unmark letters of a word as superscript; the same range again takes the mark off
        line, i = _token(text, change["token"])
        token = line.tokens[i]
        start, end = change.get("start"), change.get("end")
        if not all(isinstance(n, int) and not isinstance(n, bool) for n in (start, end)) or not 0 <= start < end <= len(token.text):
            raise PartError("bad_change", "no such letters")
        marked = {k for a, b in token.sup for k in range(a, b)}
        span = set(range(start, end))
        marked = marked - span if span <= marked else marked | span
        token.sup, run = [], None
        for k in sorted(marked):
            if run and k == run[1]:
                run[1] = k + 1
            else:
                run = [k, k + 1]
                token.sup.append(run)
    elif do in ("choose", "type", "confirm", "remove"):
        line, i = _token(text, change["token"])
        token = line.tokens[i]
        if do == "choose":
            if "choice_text" in change:
                chosen = change["choice_text"]
                if not isinstance(chosen, str):
                    raise PartError("bad_change", "choice text must be a string")
                if not any(choice.text == chosen for choice in token.choices):
                    raise PartError("stale_choice")
            else:
                if not 0 <= change["choice"] < len(token.choices):
                    raise PartError("bad_change", "no such choice")
                chosen = token.choices[change["choice"]].text
            _settle(token, chosen)
        elif do == "type":
            _settle(token, change["text"])
        elif do == "confirm":
            match = _repeated_choice(token, answers)
            _settle(token, match[0] if match else token.text)
        else:
            _settle(token, "")  # it stays as an empty place, so that it can be put back
        key = repeat_key(token)
        if key and do in ("choose", "confirm") and change.get("scope") != "word":
            text.repeat_answers[key] = _repeat_form(token.text)
    elif do == "choose_run":  # one answer for words in a row that only the typed file has, or only the scan
        ids, chosen = change.get("tokens"), change.get("texts")
        if not all(isinstance(part, list) and all(isinstance(one, str) for one in part) for part in (ids, chosen)):
            raise PartError("bad_change", "a run is two lists of text")
        if len(ids) != len(chosen) or ids not in imported.runs(pictures.shown(text)):
            raise PartError("stale_choice")
        places = {token.id: token for token in text.tokens()}
        run = [places[ident] for ident in ids]
        if not any(chosen == [token.choices[side].text for token in run] for side in (0, 1)):
            raise PartError("stale_choice")
        for token, one in zip(run, chosen):
            _settle(token, one)
        text.shaped = True
    elif do == "confirm_rest":
        kind = change.get("kind")
        if kind not in (None, "points"):
            raise PartError("bad_change", "unknown review kind")
        for token in text.tokens():
            if token.mark == "soft" and not required_review(token) and (kind is None or (token.review_cause or token.why) == kind):
                match = _repeated_choice(token, answers)
                _settle(token, match[0] if match else token.text)
                token.settled_by = "page"
    elif do == "forget_repeat":
        line, i = _token(text, change["token"])
        text.repeat_answers.pop(repeat_key(line.tokens[i]), None)
    elif do == "insert":  # a word no reader saw: after a token, or at the start of a line
        new = Token(id=new_id("t"), text=clean(change["text"]), by="user")
        if change.get("after"):
            line, i = _token(text, change["after"])
            line.tokens.insert(i + 1, new)
        else:
            text.lines[_line(text, change["line"])].tokens.insert(0, new)
    elif do == "line":  # a line nobody read; one with words is ``deciding.replace_line``
        line = text.lines[_line(text, change["line"])]
        words = _words(change["text"], line.box)
        if line.tokens:  # the empty place takes the first word, so that the page counts this place as fixed
            first = line.tokens[0]
            _settle(first, words[0].text)
            first.box = words[0].box
            for word in words[1:]:
                word.flagged = True  # written into that place: counted with it
            words[0] = first
        line.tokens, text.shaped = words, True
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
    elif do == "frame":
        ids, align = change.get("lines"), change.get("align")
        if (not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids)
                or align not in ("start", "center", "both", "end", "print", "")):
            raise PartError("bad_change")
        wanted = set(ids)
        rows = [i for i, line in enumerate(text.lines) if line.id in wanted]
        if len(rows) != len(ids) or rows[-1] - rows[0] + 1 != len(rows):
            raise PartError("bad_change")
        selected = text.lines[rows[0]:rows[-1] + 1]
        if align and any(line.kind not in ("text", "verse", "heading", "caption") or pictures.inside(line, text) for line in selected):
            raise PartError("bad_change")
        # Changing the alignment of just the title should not split the border.
        frame = selected[0].frame
        if not frame or any(line.frame != frame for line in selected):
            frame = new_id("f")
        whole = [i for i, line in enumerate(text.lines) if line.frame == frame] if selected[0].frame == frame else rows
        printed = framed.sides(text.lines, whole) or {} if align == "print" else {}
        for row, line in zip(rows, selected):
            line.frame, line.frame_align = (frame, printed.get(row, "start") if align == "print" else align) if align else ("", "start")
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
    elif do == "edit_note":
        note = next((n for n in text.notes if n.id == change["note"]), None)
        value = change["text"].strip()
        if not note or not value:
            raise PartError("bad_change", "note missing or blank")
        note.text = value
    elif do == "unnote":
        text.notes = [n for n in text.notes if n.id != change["note"]]
    elif do in ("picture", "no_picture"):  # marked on the scan. "picture": one that has an id is moved. "no_picture": taken away
        ident = change.get("picture")
        own = next((one for one in text.pictures if one.id == ident and one.kind == "picture"), None)
        if ident is not None and own is None:
            raise PartError("no_such_place")
        try:
            box = own.box if own and do == "no_picture" else pictures.proper(change.get("box"))
            instead = pictures.proper(change["instead"]) if change.get("instead") is not None else None
        except ValueError as error:
            raise PartError("bad_change", str(error)) from None
        ident = ident or new_id("p")
        if do == "picture":
            pictures.mark(text, ident, box, instead)
        else:
            pictures.unmark(text, ident, box)
    else:
        raise PartError("bad_change", str(do))
    return text


def next_place(text: PageText, after: str | None = None, marks: tuple[str, ...] = ("strong", "soft")) -> str | None:
    """The next marked token after ``after`` (or from the start), or None when there is none left on this page."""
    groups = review_groups(text)
    leaders = {group[0] for mark in marks for group in groups[mark]}
    seen = after is None
    for token in text.tokens():
        if seen and token.id in leaders:
            return token.id
        seen = seen or token.id == after
    return None
