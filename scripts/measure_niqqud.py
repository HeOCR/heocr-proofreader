"""Compare mark-level niqqud votes on checked pages, with each book held out."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
import json
from unittest.mock import patch

from count_review_marks import aligned_errors, cases
from heocr_proofreader import deciding, editing
from heocr_proofreader.deciding._niqqud import (
    HOLAM, Contest, PointWord, contests, hebrew, mark_weight, weighted_pointing,
)
from heocr_proofreader.model import Weights, reading_from_text


READER_IDS = ('heocr-n2', 'o1', 'gemini', 'heocr')
POLICIES = (
    'baseline', 'majority', 'best reader', 'family weighted', 'weighted readers',
    'supported weighted', 'majority without o1', 'family weighted without o1', 'weighted readers without o1',
)
SHIPPED = ('baseline', 'shipped rule, held-out weights', 'shipped rule, fixed weights')


def letters(text):
    return ''.join(char for char in deciding._form(text) if hebrew(char))


def o1_forms(draft, extra):
    result = {}
    for i, line in enumerate(draft.lines):
        text = extra.get(str(line.id))
        if not text and len(draft.lines) == 1:
            text = extra.get(str(i))
        if not text:
            continue
        words = [word for word in text.split() if letters(word)]
        tokens = [token for token in line.tokens if letters(token.text)]
        for a, b, c, d in deciding._align_keys([letters(t.text) for t in tokens], [letters(w) for w in words]):
            if b - a == 1 and d > c:
                result[tokens[a].id] = ' '.join(words[c:d])
    return result


@dataclass
class Item:
    shown: PointWord
    correct: PointWord | None
    voices: dict
    contested: list


@dataclass
class Case:
    scope: str
    book: str
    page: str
    items: list
    spans: list
    blocked: set


def prepare(scope, book, page, draft, reference, extra):
    tokens = list(draft.tokens())
    spans = list(aligned_errors(reference, tokens, exact=True))
    markers = {i for i, token in enumerate(tokens) if editing.required_review(token)}
    gold = {span.start: PointWord.parse(expected) for span, _, _, _, expected in spans if len(span) == 1}
    suggestions = o1_forms(draft, extra)
    items = []
    for i, token in enumerate(tokens):
        shown = PointWord.parse(token.text)
        correct = gold.get(i)
        if not shown.letters or (correct is not None and correct.letters != shown.letters):
            correct = None
        voices = {name: PointWord.parse(choice.text) for choice in token.choices if letters(choice.text)
                  for name in choice.readers if name in READER_IDS}
        if token.id in suggestions:
            voices['o1'] = PointWord.parse(suggestions[token.id])
        items.append(Item(shown, correct, voices, contests(shown, voices)))
    return Case(scope, book, page, items, spans, markers)


class Rates:
    def __init__(self):
        self.all = defaultdict(Counter)
        self.kind = defaultdict(Counter)
        self.agreement = defaultdict(Counter)

    def observe(self, reader, contest, right):
        for count in (self.all[reader], self.kind[reader, contest.kind], self.agreement[reader, contest.kind, contest.agreement]):
            count['right'] += right
            count['total'] += 1

    def add(self, other):
        for level in ('all', 'kind', 'agreement'):
            for group, counts in getattr(other, level).items():
                getattr(self, level)[group].update(counts)

    def rate(self, reader, contest):
        broad = self.all.get(reader, {})
        overall = (broad.get('right', 0) + 2) / (broad.get('total', 0) + 4)
        kind = self.kind.get((reader, contest.kind), {})
        smoothed = (kind.get('right', 0) + 8 * overall) / (kind.get('total', 0) + 8)
        specific = self.agreement.get((reader, contest.kind, contest.agreement), {})
        return (specific.get('right', 0) + 8 * smoothed) / (specific.get('total', 0) + 8)


def collect(pages):
    rates = Rates()
    counts = defaultdict(Counter)
    pairs = defaultdict(Counter)
    coverage = defaultdict(Counter)
    difficulty = defaultdict(Counter)
    for page in pages:
        for item in page.items:
            if item.correct is None:
                continue
            for name in READER_IDS:
                voice = item.voices.get(name)
                count = coverage[name]
                count['words'] += 1
                if voice is None:
                    count['missing'] += 1
                elif voice.letters != item.shown.letters:
                    count['different_letters'] += 1
                    if (voice.letters.replace('ו', '') == item.shown.letters.replace('ו', '')
                            and any(set(value) & HOLAM for word in (voice, item.correct) for value in word.marks.values())):
                        count['holam_vav_spelling'] += 1
                elif not voice.marks:
                    count['bare'] += 1
                else:
                    count['pointed_and_compatible'] += 1
            for contest in item.contested:
                expected = item.correct.values(contest.sites)
                options = set(contest.votes.values())
                pair = None
                if len(options) == 2:
                    pair = ' / '.join(sorted(' '.join(''.join(marks) or '∅' for marks in value)
                                             for value in options))
                difficulty[contest.kind]['disputes'] += 1
                difficulty[contest.kind]['no_eligible_reader_right'] += expected not in options
                for name, value in contest.votes.items():
                    right = value == expected
                    rates.observe(name, contest, right)
                    for agreement in ('all', contest.agreement):
                        count = counts[contest.kind, agreement, name]
                        count['right'] += right
                        count['total'] += 1
                    if pair is not None:
                        pair_count = pairs[contest.kind, pair, name]
                        pair_count['right'] += right
                        pair_count['total'] += 1
    return rates, counts, coverage, pairs, difficulty


def predicted(item, rates, policy):
    if policy == 'baseline':
        return item.shown.text
    if policy in SHIPPED[1:]:
        voters = {reader: word for reader, word in item.voices.items() if reader != 'o1'}
        weight = rates.rate if policy == SHIPPED[1] else lambda name, contest: mark_weight(name, contest, Weights())
        return weighted_pointing(item.shown, contests(item.shown, voters), weight)
    updates = {}
    for contest in item.contested:
        proposals = defaultdict(dict)
        for name, value in contest.votes.items():
            if policy.endswith('without o1') and name == 'o1':
                continue
            proposals[value][name] = 1 if policy.startswith('majority') else rates.rate(name, contest)
        if len(proposals) < 2:
            continue

        def weight(readers):
            if policy.startswith('family weighted'):
                return readers.get('gemini', 0) + max((score for name, score in readers.items() if name != 'gemini'), default=0)
            if policy == 'best reader':
                return max(readers.values())
            return sum(readers.values())

        base = item.shown.values(contest.sites)
        scores = {value: weight(readers) for value, readers in proposals.items()}
        high = max(scores.values())
        winners = [value for value, score in scores.items() if abs(score - high) < 1e-12]
        if (len(winners) == 1 and winners[0] != base
                and (policy != 'supported weighted' or len(proposals[winners[0]]) >= 2)):
            updates.update(zip(contest.sites, winners[0]))
    return item.shown.write(updates)


def score(page, rates, policy):
    row = Counter()
    texts = [predicted(item, rates, policy) for item in page.items]
    changes = {i for i, (item, output) in enumerate(zip(page.items, texts)) if output != item.shown.text}
    for item, output in zip(page.items, texts):
        if item.correct is None:
            continue
        guess = item.shown.marks if output == item.shown.text else PointWord.parse(output).marks
        truth = item.correct.marks
        errors = sum(guess.get(key, ()) != truth.get(key, ()) for key in guess.keys() | truth.keys())
        row['eligible_words'] += 1
        row['wrong_point_slots'] += errors
        row['words_with_wrong_points'] += bool(errors)
    row['required'] = len(page.blocked)
    for indices, wrong, _, has_word, expected in page.spans:
        if not has_word:
            continue
        if changes.intersection(indices):
            actual = ' '.join(texts[i] for i in indices if texts[i])
            wrong = deciding._form(actual) != deciding._form(expected)
        if wrong:
            row['corrections'] += 1
            row['overlap'] += any(i in page.blocked for i in indices)
    row['actions'] = row['corrections'] + row['required'] - row['overlap']
    return row


def validate(pages):
    books = defaultdict(list)
    for page in pages:
        books[page.book].append(page)
    supplies = {book: collect(known)[0] for book, known in books.items()}
    policies = defaultdict(Counter)
    cohorts = defaultdict(lambda: defaultdict(Counter))
    per_book = {}
    by_trial_page = defaultdict(dict)
    for held_out, tests in books.items():
        rates = Rates()
        fitting = [book for book in books if book != held_out]
        for book in fitting:
            rates.add(supplies[book])
        # Choose a policy without the held-out book, using one inner fold per
        # fitting book. Rates for each inner book exclude both held-out books.
        fit_scores = {policy: Counter() for policy in POLICIES}
        for inner in fitting:
            inner_rates = Rates()
            for book in fitting:
                if book != inner:
                    inner_rates.add(supplies[book])
            for policy in POLICIES:
                for page in books[inner]:
                    fit_scores[policy].update(score(page, inner_rates, policy))
        best = min(POLICIES, key=lambda policy: (fit_scores[policy]['wrong_point_slots'], fit_scores[policy]['actions']))
        measured = {}
        for label, policy in [(x, x) for x in POLICIES] + [('nested choice', best)]:
            row = Counter()
            for page in tests:
                measured_page = score(page, rates, policy)
                row.update(measured_page)
                if page.scope == 'trial':
                    by_trial_page[f'{page.book}/{page.page}'][label] = {**measured_page, 'actions': measured_page['actions'] + 1}
            row['pages'] = len({case.page for case in tests})
            row['actions'] += row['pages']
            measured[label] = dict(row)
            policies[label].update(row)
            cohorts[tests[0].scope][label].update(row)
        per_book[held_out] = {'picked': best, 'measured': measured}
    return {'overall': policies, 'cohorts': cohorts, 'books': per_book, 'trial_pages': by_trial_page}


def transfer_to_trial(data):
    """Choose the rule on the panel alone, then evaluate the separate trial books."""
    panel = [page for page in data if page.scope == 'panel']
    panel_scores = validate(panel)['overall']
    winner = min(POLICIES, key=lambda policy: (panel_scores[policy]['wrong_point_slots'], panel_scores[policy]['actions']))
    rates = collect(panel)[0]
    pages = {}
    for page in data:
        if page.scope != 'trial':
            continue
        pages[f'{page.book}/{page.page}'] = {}
        for label, policy in [('baseline', 'baseline'), ('panel choice', winner)]:
            row = score(page, rates, policy)
            row['actions'] += 1
            pages[f'{page.book}/{page.page}'][label] = row
    return {'picked': winner, 'panel_scores': panel_scores, 'trial_pages': pages}


def _load_data(args, local_only):
    references = json.loads(args.references.read_text(encoding='utf-8'))
    o1 = json.loads(args.o1.read_text(encoding='utf-8')) if args.o1 else {}
    for book, page, mode, readings, weights, reference in cases(args.trial, references, None, {}):
        if mode == 'pointed' and reference is not None:
            if local_only:
                readings = {name: reading for name, reading in readings.items() if reading.family == 'heocr'}
            draft = deciding.decide(page, readings, mode, weights)
            yield prepare('trial', book, page, draft, reference, o1.get('trial', {}).get(book, {}).get(page, {}))
    for line in json.loads(args.panel.read_text(encoding='utf-8')):
        page, book = line['page'], line['book']
        readings = {name: reading_from_text(text, name, 'gemini' if name == 'gemini' else 'heocr')
                    for name, text in line['readings'].items() if not local_only or name in ('heocr', 'heocr-n2')}
        draft = deciding.decide(page, readings, 'pointed', Weights())
        extra = o1.get('panel', {}).get(page, {}).get(str(line['line']))
        yield prepare('panel', book, page, draft, line['reference'], {'0': extra} if extra else {})


def load_data(args, local_only=False):
    # Score the pre-change word-level draft, even when running with the app vote installed.
    with patch.object(deciding, 'vote_niqqud', lambda shown, forms, weights: shown):
        yield from _load_data(args, local_only)


def ship_report(data, local_pages):
    fit = {book: collect([page for page in data if page.book != book])[0]
           for book in {page.book for page in data}}
    report = {}
    for name, pages in [('all readers', data), ('local readers', local_pages)]:
        groups = defaultdict(Counter)
        seen = defaultdict(set)
        for page in pages:
            for policy in SHIPPED:
                scorecard = score(page, fit[page.book], policy)
                sections = [page.scope, 'combined']
                if page.scope == 'trial':
                    sections.append(f'{page.book}/{page.page}')
                for section in sections:
                    groups[section, policy].update(scorecard)
                    seen[section, policy].add((page.book, page.page))
        report[name] = dict()
        for (section, policy), counts in groups.items():
            counts['actions'] += len(seen[section, policy])
            report[name].setdefault(section, {})[policy] = counts
    return report


def fitted_mark_priors(rates):
    readers = ('heocr-n2', 'gemini', 'heocr')
    kinds = sorted({mark for reader, mark in rates.kind})
    return {kind: [[round(rates.rate(reader, Contest((), kind, agreement, {})), 5) for reader in readers]
                   for agreement in ('letters agree', 'letters differ')]
            for kind in ['pooled', *kinds]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trial', type=Path, required=True)
    parser.add_argument('--references', type=Path, required=True)
    parser.add_argument('--panel', type=Path, required=True)
    parser.add_argument('--o1', type=Path)
    args = parser.parse_args()
    data = list(load_data(args))
    details = {}
    for scope in ('all', 'trial', 'panel'):
        _, counts, coverage, pairs, difficulty = collect(data if scope == 'all' else [page for page in data if page.scope == scope])
        details[scope] = {
            'accuracy': {' | '.join(key): value for key, value in sorted(counts.items())},
            'coverage': coverage,
            'pairs': {' | '.join(key): value for key, value in sorted(pairs.items())},
            'difficulty': difficulty,
        }
    result = validate(data)
    result['details'] = details
    result['transfer'] = transfer_to_trial(data)
    result['fitted_mark_priors'] = fitted_mark_priors(collect(data)[0])
    local_pages = list(load_data(argparse.Namespace(trial=args.trial, references=args.references, panel=args.panel,
                                                    o1=None), local_only=True))
    result['shipping'] = ship_report(data, local_pages)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
