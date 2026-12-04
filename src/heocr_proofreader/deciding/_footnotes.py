"""Keep an inline reference when its corresponding footnote was read."""

import re
import unicodedata


_SUPERSCRIPT = '⁰¹²³⁴⁵⁶⁷⁸⁹'
_NOTE_MARK = re.compile(rf'\(?(\d{{1,3}}|[{_SUPERSCRIPT}]{{1,3}})\)[:.]?')
_REFERENCE = re.compile(rf"(.+?)([{_SUPERSCRIPT}]{{1,3}})\)([.,:;!?…]*)")
_QUOTE = re.compile(r"'(?=[.,:;!?…]*$)")


def _number(mark):
    return unicodedata.normalize('NFKC', mark)


def keep_note_references(lines, form):
    marks = set()
    for line in lines:
        if line.kind != 'footnote':
            continue
        if line.note and line.note.isdecimal():
            marks.add(_number(line.note))
        for token in line.tokens:
            match = _NOTE_MARK.fullmatch(form(token.text))
            if match:
                marks.add(_number(match[1]))
    if not marks:
        return

    for line in lines:
        if line.kind not in ('text', 'verse'):
            continue
        for token in line.tokens:
            if not token.mark or token.by == 'user' or token.why == 'paste_disagrees':
                continue
            current = form(token.text)
            # Some readers leave only an apostrophe where another saw the
            # raised numeral. Match the full stem, including its pointing.
            stem = _QUOTE.sub('', current)
            options = {}
            for choice in token.choices:
                ref = _REFERENCE.fullmatch(form(choice.text)) if choice.readers else None
                if (ref and _number(ref[2]) in marks and ref[1] + ref[3] == stem
                        and sum('א' <= ch <= 'ת' for ch in ref[1]) >= 3):
                    options.setdefault(form(choice.text), choice)
            if len(options) == 1:
                chosen, = options.values()
                token.text = chosen.text
                token.choices.remove(chosen)
                token.choices.insert(0, chosen)
