"""Keep short standalone speaker cues apart from the spoken line."""

import re
from unicodedata import category
from statistics import median


_INLINE = re.compile(r'^([^\s:()]+(?: +[^\s:()]+){0,2}:)(?=\s|$)')
_STAGE = re.compile(r'\s*[([]')


def label_end(text):
    return len(text[:match.start()].rstrip()) if (match := _STAGE.search(text)) else len(text.rstrip())


def inline_end(text):
    return len(match[1]) if (match := _INLINE.match(text)) else 0


def standalone(lines):
    widths = [line.box[2] - line.box[0] for line in lines if line.box and line.kind == 'text'
              and len(line.text.split()) >= 5]
    if len(widths) < 2:
        return set()
    width = median(sorted(widths)[len(widths) // 2:])
    cues = set()
    for line, after in zip(lines, lines[1:]):
        if (line.kind != 'text' or line.by == 'user' or not line.box
                or after.kind != 'text' or not after.box or len(after.text.split()) < 3):
            continue
        left, top, right, bottom = line.box
        a, y, b, _ = after.box
        name = line.text[:label_end(line.text)].rstrip(':')
        if (1 <= len(name.split()) <= 4 and all(
                    char.isalpha() or char.isspace() or char in ".׳״'" or category(char).startswith('M')
                    for char in name)
                and right - left < .60 * width and b - a > 1.4 * (right - left)
                and abs(left + right - a - b) < .32
                and a < left and right < b and 0 < y - bottom < 2.2 * (bottom - top)):
            cues.add(line.id)
    return cues if len(cues) >= 2 else set()
