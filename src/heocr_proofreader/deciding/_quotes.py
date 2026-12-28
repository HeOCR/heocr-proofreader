"""A slanted quotation mark that a local reader gives as two marks: '"שלום'" where the print has "שלום"."""
import re
from dataclasses import replace

_RUN = re.compile(r"""['"׳״]+""")
_PLAIN = str.maketrans({'׳': "'", '״': '"'})


def _marks(text: str) -> tuple[str, dict[int, str]]:
    """The word's letters, and the quotation marks by the number of letters before them."""
    marks = {sum(map(str.isalnum, text[:m.start()])): m[0].translate(_PLAIN) for m in _RUN.finditer(text)}
    return ''.join(filter(str.isalnum, text)), marks


def single_quotes(readings: dict) -> dict:
    """The local readings with such doubled marks made one. Another reader that has one mark in the same word tells. Three such words
    on the page tell of its type, and then words where the other reader has less than that go with them. Where both readers have two
    marks they stay, and so they do in a row with one quotation inside another."""
    seen = {key: [_marks(word.text) for line in reading.lines for word in line.words if _RUN.search(word.text)]
            for key, reading in readings.items() if reading.status == 'ok'}
    out = dict(readings)
    for key, reading in readings.items():
        if reading.family != 'heocr' or not any(len(run) == 2 for _, marks in seen.get(key, ()) for run in marks.values()):
            continue
        peers = {}
        for other, words in seen.items():
            for letters, marks in words if other != key else ():
                for at, run in marks.items():
                    peers.setdefault((letters, at), set()).add(run)
        told = [peers.get((letters, at), set()) for letters, marks in seen[key] for at, run in marks.items() if len(run) == 2]
        usual = sum(runs == {'"'} for runs in told) >= 3

        def one(word, nested, peers=peers, usual=usual):
            letters, _ = _marks(word.text)
            text, sure, margins = word.text, word.letter_sure, word.letter_margins
            for m in reversed([*_RUN.finditer(word.text)]):
                run, runs = m[0].translate(_PLAIN), peers.get((letters, sum(map(str.isalnum, word.text[:m.start()]))), set())
                if len(run) != 2 or run == '""' or run != "''" and (
                        nested or not (runs == {'"'} or usual and ('"' in runs or runs <= {"'"}))):
                    continue
                double = m.start() if m[0][0] in '"״' else m.start() + 1  # of the two, when there is one
                gone = 2 * m.start() + 1 - double
                sure, margins = (values[:gone] + values[gone + 1:] if len(values) == len(text) else values for values in (sure, margins))
                text = text[:m.start()] + ('"' if run == "''" else word.text[double]) + text[m.end():]
            return word if text == word.text else replace(word, text=text, letter_sure=sure, letter_margins=margins)

        lines = []
        for line in reading.lines:
            nested = any(re.match(r"""[(\[]*['׳](?!['"׳״])""", word.text) for word in line.words)  # one quotation inside another
            lines.append(replace(line, words=[one(word, nested) for word in line.words]))
        out[key] = replace(reading, lines=lines)
    return out
