"""A page beside its reference text: which words differ, line by line, for comparison only.

The reference is another edition of the book (for example a public-domain text from Project Ben-Yehuda). It never
becomes a reading or a choice: the person decides and types. Words are matched on their letters without ו and י, so
line breaks, niqqud, punctuation and full or defective spelling (כתיב מלא/חסר) never move the alignment; a difference
in those alone is "minor".
"""

from __future__ import annotations

import difflib
import re
import unicodedata

from heocr_proofreader.model import PageText

# Running heads and page numbers are matched (a reference file may keep them) but never listed: most references drop them.
SKIP_KINDS = ("running_head", "page_number")


def _key(word: str) -> str:
    """Letters and digits only: what decides whether two words are the same word."""
    from heocr_proofreader.deciding import _letters

    return ''.join(c for c in _letters(word) if c.isalnum())


def _loose(key: str) -> str:
    """Without ו and י: a pointed edition often spells a word defectively (בֹּקֶר) where print spells it in full (בוקר)."""
    return key.replace('ו', '').replace('י', '') or key


def _same(a: str, b: str) -> bool:
    return unicodedata.normalize('NFC', a) == unicodedata.normalize('NFC', b)


def reference_diff(text: PageText, reference: str) -> dict:
    """{"lines": [{"line", "major", "text": [[word, flag]...], "reference": [[word, flag]...]}], "compared": n}.

    Only lines with a difference are listed. ``flag`` is "" (same), "minor" (niqqud, punctuation, ו/י spelling) or "major"
    (other letters, or a word only one side has). Reference words between two lines belong to the line before them;
    words that match or stand beside a running head or page number are not listed."""
    rows = [(line.id, [t.text for t in line.tokens if t.text], line.kind in SKIP_KINDS) for line in text.lines]
    rows = [row for row in rows if row[1]]
    page = [(row, word) for row, (_, words, _) in enumerate(rows) for word in words]
    ref = re.findall(r'\S+', reference)
    if not any(not skip for _, _, skip in rows):
        return {"lines": [], "compared": 0}
    page_keys, ref_keys = [_loose(_key(w)) for _, w in page], [_loose(_key(w)) for w in ref]
    page_flag = ["major"] * len(page)
    ref_flag = ["major"] * len(ref)
    ref_row = [0] * len(ref)
    matcher = difflib.SequenceMatcher(None, page_keys, ref_keys, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        for j in range(j1, j2):
            if tag == 'equal':
                i = i1 + (j - j1)
                flag = "" if _same(page[i][1], ref[j]) else "minor"
                page_flag[i] = ref_flag[j] = flag
                ref_row[j] = page[i][0]
            elif i2 > i1:  # replace: spread the reference words over the page words they stand for
                ref_row[j] = page[i1 + (j - j1) * (i2 - i1) // (j2 - j1)][0]
            else:  # insert: words only the reference has go with the line before them
                ref_row[j] = page[i1 - 1][0] if i1 else 0
    lines = []
    for row, (ident, _, skip) in enumerate(rows):
        if skip:
            continue
        mine = [[w, page_flag[i]] for i, (r, w) in enumerate(page) if r == row]
        theirs = [[w, ref_flag[j]] for j, w in enumerate(ref) if ref_row[j] == row]
        flags = {f for _, f in mine} | {f for _, f in theirs}
        if flags - {""}:
            lines.append({"line": ident, "major": "major" in flags, "text": mine, "reference": theirs})
    return {"lines": lines, "compared": sum(not skip for _, _, skip in rows)}
