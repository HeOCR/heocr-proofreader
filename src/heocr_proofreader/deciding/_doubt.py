"""Evidence for review when there is only one reader family."""

from functools import cache
from importlib.resources import files
import gzip
import re
import unicodedata

from heocr_proofreader.deciding._english import is_english
from heocr_proofreader.model import Word

_SIGNS = str.maketrans({'׳': "'", '״': '"'})
_HEBREW = re.compile('[א-ת]')
_COMPONENT = re.compile(r"""[א-תA-Za-z\d]+(?:['"][א-תA-Za-z\d]+)*['"]?""")
_LATIN = re.compile('[A-Za-z]')
_FINAL = frozenset('ךםןףץ')
# Conjunction, relativizer, preposition and article; כש and מש can lead a clause.
_PREFIXES = {
    v + opening + prep + article
    for v in ('', 'ו')
    for opening in ('', 'ש', 'כש', 'מש', 'לכש')
    for prep in ('', 'ב', 'ל', 'כ', 'מ')
    for article in ('', 'ה')
} - {''}

_BEFORE_NUMBER = re.compile(r'^([\'"(\[]*)(?:' + '|'.join(sorted(_PREFIXES, key=len, reverse=True)) + r')[-־–](?=[0-9])')

_PAGE = re.compile(r'(?<![A-Za-z])pp?(?=\.)')  # p. 20, pp. 20-25

# Minimum confidence of an emitted letter, on a 0–1 scale.
SOFT_CONFIDENCE = .85
STRONG_CONFIDENCE = .80


def unpointed(text: str) -> str:
    return ''.join(c for c in unicodedata.normalize('NFKD', text).translate(_SIGNS)
                   if not unicodedata.combining(c))


@cache
def lexicon() -> frozenset[str]:
    resource = files(__package__).joinpath('hebrew_words.txt.gz')
    with resource.open('rb') as stream, gzip.GzipFile(fileobj=stream) as compressed:
        return frozenset(compressed.read().decode('utf-8').splitlines())


def _known(word: str) -> bool:
    words = lexicon()
    return word in words or any(
        word[:n] in _PREFIXES and word[n:] in words
        for n in range(1, min(7, len(word)-1))
    )


def word_evidence(text: str, *, label: bool = False, english: bool = False) -> str:
    """Return 'signs', 'unknown', or no evidence. The original text stays intact. ``english``: the word stands in a row of English."""
    unknown = False
    text = _BEFORE_NUMBER.sub(r'\1', unpointed(text))  # the letter of "in 1948" is no malformed word
    if english:
        text = _PAGE.sub('', text)
    for part in _COMPONENT.findall(text):
        hebrew = _HEBREW.findall(part)
        if english and is_english(part.strip('"\'')):
            continue
        if _LATIN.search(part) or (hebrew and any(c.isdecimal() for c in part)):
            return 'signs'
        if not hebrew:
            continue
        # Citations and abbreviations often use a geresh or gershayim.
        if '"' in part or "'" in part:
            continue
        if len(hebrew) == 1:
            if not label:
                return 'signs'
        elif any(c in _FINAL for c in hebrew[:-1]):
            return 'signs'
        elif not _known(part):
            unknown = True
    return 'unknown' if unknown else ''


def prefer_known(winner: str, votes: list[tuple[str, str]], accuracy: dict[str, float]) -> str:
    """Break a near tie when the alternative is a confirmed vocabulary word."""
    leading, alternative = sorted(votes, key=lambda vote: accuracy[vote[1]], reverse=True)
    if accuracy[leading[1]] - accuracy[alternative[1]] > .05:
        return winner
    candidate = unpointed(alternative[0].strip('.,!?…;:()[]{}'))
    if (winner == leading[0] and re.fullmatch('[א-ת]{2,}', candidate)
            and _known(candidate) and word_evidence(winner) == 'unknown'):
        return alternative[0]
    return winner


def weakest(words: list[Word]) -> float | None:
    return min((score for w in words for score in (w.letter_sure or (w.sure,))
                if score is not None and 0 <= score <= 1), default=None)


def doubt(text: str, confidence: float | None, *, label: bool = False, english: bool = False) -> str:
    evidence = word_evidence(text, label=label, english=english)
    if evidence == 'signs' or (confidence is not None and confidence < STRONG_CONFIDENCE):
        return 'strong'
    if evidence or (confidence is not None and confidence < SOFT_CONFIDENCE):
        return 'soft'
    return ''


def n2_margin(word: Word) -> float | None:
    """Lower scores get reviewed first. Scores without a CRNN margin use the older rule."""
    if not word.letter_margins:
        return None
    penalty = 10 if word_evidence(word.text) == 'unknown' else 0
    return min(word.letter_margins) - penalty
