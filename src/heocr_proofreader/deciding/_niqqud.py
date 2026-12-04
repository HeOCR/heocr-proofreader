"""Compare and combine observed Hebrew pointings on the chosen letters."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
from math import comb
import unicodedata

from heocr_proofreader.model import Weights

BIDI_CONTROLS = str.maketrans('', '', '\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069')
VOWELS = frozenset(chr(point) for point in range(0x05B0, 0x05BC)) | {'\u05c7'}
HOLAM = frozenset(('\u05b9', '\u05ba'))
QAMATS = frozenset(('\u05b8', '\u05c7'))
PATAH, TSERE, SEGOL = '\u05b7', '\u05b5', '\u05b6'
SHEVA = frozenset(chr(point) for point in range(0x05B0, 0x05B4))
GROUPS = {
    'vowel': VOWELS,
    'dagesh': frozenset('\u05bc'),
    'shin dot': frozenset('\u05c1\u05c2'),
    'other points': frozenset('\u05bd\u05bf'),
}
POINTS = frozenset().union(*GROUPS.values())

# Fit on the checked lines of 34 development pages (12 books). Each pair of
# rows is for agreeing and differing letters, in n2, Gemini, plain-model order.
# Disagreements can include the offline o1 measurements. Only the shipped
# readers supply votes in the app. See scripts/measure_niqqud.py for the fit.
MARK_PRIORS = {
    'dagesh': ((.63628, .67589, .39184), (.60841, .67737, .41307)),
    'holam off vav': ((.61210, .62869, .25253), (.62722, .66454, .28662)),
    'holam on vav': ((.61108, .76990, .39173), (.53697, .79644, .46960)),
    'other points': ((.34975, .86524, .66099), (.48090, .81471, .53386)),
    'other vowels': ((.90364, .51864, .40880), (.81933, .59745, .39150)),
    'qamats/patah': ((.75456, .77853, .32389), (.62325, .85684, .28747)),
    'sheva/hataf': ((.67720, .70323, .35878), (.47632, .82880, .25262)),
    'shin dot': ((.49475, .94005, .29575), (.55266, .89343, .27069)),
    'tsere/segol': ((.72766, .91791, .31511), (.54681, .91269, .41263)),
}
READER_INDEX = {'heocr-n2': 0, 'gemini': 1, 'gemini-pasted': 1, 'heocr': 2}
POOLED_PRIORS = (.66124, .74522, .35906)


def hebrew(char: str) -> bool:
    return '\u05d0' <= char <= '\u05ea'


@dataclass
class PointWord:
    text: str
    letters: str
    marks: dict
    spelling: str

    @classmethod
    def parse(cls, text):
        marks = defaultdict(tuple)
        bases = []
        last_hebrew = False
        normalized = unicodedata.normalize('NFD', text.translate(BIDI_CONTROLS))
        for char in normalized:
            if hebrew(char):
                bases.append(char)
                last_hebrew = True
            elif not unicodedata.combining(char):
                last_hebrew = False
            elif last_hebrew and char in POINTS:
                group = next(kind for kind, chars in GROUPS.items() if char in chars)
                marks[len(bases) - 1, group] += (char,)
        return cls(text, ''.join(bases), dict(marks), ''.join(char for char in normalized if char.isalnum()))

    def values(self, positions):
        return tuple(self.marks.get(site, ()) for site in positions)

    def write(self, changes):
        if not changes:
            return self.text
        # Write into the original lettering and punctuation, with canonical mark order.
        output = []
        last = -1
        cluster = None
        for char in unicodedata.normalize('NFD', self.text):
            if cluster is not None and ord(char) in BIDI_CONTROLS:
                cluster.append(char)
            elif not unicodedata.combining(char):
                if cluster is not None:
                    output.extend(cluster)
                cluster = None
                if hebrew(char):
                    last += 1
                    cluster = [char]
                    for group in GROUPS:
                        key = last, group
                        cluster.extend(changes.get(key, self.marks.get(key, ())))
                else:
                    output.append(char)
            elif cluster is None:
                output.append(char)
            elif char not in POINTS:
                cluster.append(char)
        if cluster is not None:
            output.extend(cluster)
        return unicodedata.normalize('NFC', ''.join(output))


def mark_kind(position, value_sets, base):
    _, group = position
    if group != 'vowel':
        return group
    marks = frozenset(char for value in value_sets for char in value)
    if marks & QAMATS and PATAH in marks:
        return 'qamats/patah'
    if {TSERE, SEGOL} <= marks:
        return 'tsere/segol'
    if marks & SHEVA:
        return 'sheva/hataf'
    if marks & HOLAM:
        return 'holam on vav' if base == 'ו' else 'holam off vav'
    if marks & (QAMATS | {PATAH}):
        return 'qamats/patah'
    if marks & {TSERE, SEGOL}:
        return 'tsere/segol'
    return 'other vowels'


@dataclass
class Contest:
    sites: tuple
    kind: str
    agreement: str
    votes: dict


def contests(shown, voices):
    same = {name: voice for name, voice in voices.items() if voice.spelling == shown.spelling and voice.marks}
    if len(same) < 2:
        return []
    agreement = 'letters differ' if any(v.spelling != shown.spelling for v in voices.values()) else 'letters agree'
    positions = set().union(*(voice.marks for voice in same.values()))
    joined = set()
    result = []
    for i, base in enumerate(shown.letters):
        # A moving holam next to a fixed vav has two coupled positions. Vote
        # on its observed pair so neither a double dot nor a lost dot is invented.
        if i == 0 or base != 'ו' or (i - 1, 'vowel') in joined:
            continue
        pair = ((i - 1, 'vowel'), (i, 'vowel'))
        pairs = {name: voice.values(pair) for name, voice in same.items()}
        holam_left = any(set(value[0]) & HOLAM and not set(value[1]) & HOLAM for value in pairs.values())
        holam_right = any(set(value[1]) & HOLAM and not set(value[0]) & HOLAM for value in pairs.values())
        if holam_left and holam_right:
            joined.update(pair)
            result.append(Contest(pair, 'holam placement', agreement, pairs))
    for site in sorted(positions - joined):
        values = {name: voice.values((site,)) for name, voice in same.items()}
        if len(set(values.values())) > 1:
            kind = mark_kind(site, [value[0] for value in values.values()], shown.letters[site[0]])
            result.append(Contest((site,), kind, agreement, values))
    return result


def checked_point_counts(tokens, readers):
    """Count disputed point votes supported by a clear page-wide reader comparison."""
    observations = []
    outcomes = defaultdict(list)
    for token in tokens:
        if token.by != 'user':
            continue
        expected = PointWord.parse(token.text)
        voices = {name: PointWord.parse(choice.text) for choice in token.choices
                  for name in choice.readers if name in readers}
        if 'gemini' in voices:
            voices.pop('gemini-pasted', None)
        by_word = defaultdict(int)
        for contest in contests(expected, voices):
            right = expected.values(contest.sites)
            comparisons = [(a, b) for a, b in combinations(sorted(contest.votes), 2)
                           if contest.votes[a] != contest.votes[b]]
            correct = {name: value == right for name, value in contest.votes.items()}
            for a, b in comparisons:
                by_word[a, b] += correct[a] - correct[b]
            observations.append((comparisons, correct))
        for pair, lead in by_word.items():
            if lead:
                outcomes[pair].append(lead > 0)

    def reliable(winners):
        words = len(winners)
        wins = sum(winners)
        # Exact two-sided sign test, at 5% across the tested pairs. Multiple
        # disputed marks in one word give at most one outcome for this test.
        tail = sum(comb(words, k) for k in range(min(wins, words - wins) + 1))
        return 40 * len(outcomes) * tail <= 2**words

    supported = {pair for pair, winners in outcomes.items() if reliable(winners)}
    counts = {}
    for comparisons, correct in observations:
        for name in {name for pair in comparisons if pair in supported for name in pair}:
            count = counts.setdefault(name, [0, 0])
            count[0] += correct[name]
            count[1] += 1
    return counts, {':'.join(pair) for pair in supported}


def mark_weight(reader: str, contest: Contest, weights: Weights) -> float:
    rates = MARK_PRIORS.get(contest.kind)
    priors = POOLED_PRIORS if rates is None else rates[contest.agreement == 'letters differ']
    index = READER_INDEX.get(reader)
    prior = sum(priors) / len(priors) if index is None else priors[index]
    right, asked = weights.points.get('pointed', {}).get(reader, [0, 0])
    return (20 * prior + right) / (20 + asked)


def weighted_pointing(shown: PointWord, disputed: list[Contest], weight) -> str:
    changes = {}
    for contest in disputed:
        scores = defaultdict(float)
        for reader, value in contest.votes.items():
            scores[value] += weight(reader, contest)
        high = max(scores.values())
        winners = [value for value, score in scores.items() if abs(score - high) < 1e-12]
        if len(winners) == 1 and winners[0] != shown.values(contest.sites):
            changes.update(zip(contest.sites, winners[0]))
    if changes and not any((shown.marks | changes).values()):
        return shown.text
    return shown.write(changes)


def vote_niqqud(shown: str, forms: list[tuple[str, str]], weights: Weights, pairs=None) -> str:
    if len(forms) < 2:
        return shown
    # API and pasted Gemini are one voice. The caller handles disagreement.
    available = {reader: text for text, reader in forms}
    if 'gemini' in available:
        available.pop('gemini-pasted', None)
    word = PointWord.parse(shown)
    voices = {reader: PointWord.parse(text) for reader, text in available.items()}
    disputed = contests(word, voices)
    if pairs is not None:
        # A win over one reader does not establish a lead over another.
        disputed = [contest for contest in disputed
                    if all(contest.votes[a] == contest.votes[b] or f'{a}:{b}' in pairs
                           for a, b in combinations(sorted(contest.votes), 2))]
    return weighted_pointing(word, disputed,
                             lambda reader, contest: mark_weight(reader, contest, weights))
