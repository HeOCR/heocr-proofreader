"""English words in a Hebrew page: a quotation is no sign that a row was read badly, a letter or two inside a Hebrew row can be."""
import gzip
import re
from functools import cache
from importlib.resources import files

_WORD = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)?")
# The list has rare words of two letters, and those are what a badly read Hebrew word looks like.
_SHORT = frozenset('a i o ad ah am an as at be by do eh ex go he hi if in is it me my no of oh on or ox so to up us we'.split())
_TITLES = frozenset(('Mr', 'Mrs', 'Ms', 'Dr', 'St'))
_ENDINGS = (('s', ''), ('es', ''), ('ies', 'y'), ('ed', ''), ('ed', 'e'), ('ied', 'y'), ('ing', ''), ('ing', 'e'), ('er', 'e'), ('est', ''),
            ('est', 'e'), ('ier', 'y'), ('iest', 'y'), ('ily', 'y'), ("'s", ''), ("s'", 's'), ("n't", ''), ("'ll", ''), ("'d", ''), ("'ve", ''),
            ("'re", ''))


@cache
def _list() -> frozenset[str]:
    with files(__package__).joinpath('english_words.txt.gz').open('rb') as stream, gzip.GzipFile(fileobj=stream) as compressed:
        return frozenset(compressed.read().decode('ascii').splitlines())


@cache
def is_english(word: str) -> bool:
    """A word of the list or a regular form of one: walked, carries, stopped, colour. Not a surname, nor a word with a wrong letter."""
    if not _WORD.fullmatch(word) or not (word.islower() or word.isupper() or word[1:].islower()):
        return False
    words = _list()
    if word in _TITLES or word.removesuffix("'s") in words:  # with its capital letter: a first name
        return True
    word = word.lower().replace('’', "'")
    if len(word) < 3:
        return word in _SHORT
    for form in (word, word.replace('our', 'or')):  # the list is American
        if form in words:
            return True
        for ending, instead in _ENDINGS:
            stem = form[:-len(ending)] + instead
            if form.endswith(ending) and len(stem) > 2 and (
                    stem in words or not instead and ending in ('ed', 'ing') and stem[-1] == stem[-2] and stem[:-1] in words):
                return True
    return False


def english_row(words) -> bool:
    """Whether the row has a run of English in it: three words of the list, one of them longer than three letters."""
    found = [part for word in words for part in _WORD.findall(word) if is_english(part)]
    return len(found) >= 3 and any(len(part) > 3 for part in found)
