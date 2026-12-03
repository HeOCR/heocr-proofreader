"""Count draft review places and compare them with supplied reference pages."""

import argparse
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import re

from heocr_proofreader import deciding, editing
from heocr_proofreader.deciding._doubt import SOFT_CONFIDENCE, weakest, word_evidence
from heocr_proofreader.deciding._review import ornamental
from heocr_proofreader.model import Line, Reading, Weights, load, reading_from_text
from heocr_proofreader.store import Store


def letters(text):
    return ''.join(c for c in deciding._letters(text) if c.isalnum())


def mark_cause(token, line, readings):
    if getattr(token, 'review_cause', ''):
        return token.review_cause
    values = [c.text for c in token.choices if c.readers]
    forms = {value for value in [*values, token.text] if value}
    if forms and all(ornamental(form, line) for form in forms):
        return 'ornament'
    if token.why == 'one_family':
        evidence = word_evidence(token.text)
        words = [w for r in readings.values() for line in r.lines for w in line.words if w.text == token.text]
        confidence = weakest(words)
        if evidence == 'signs':
            return 'signs'
        if confidence is not None and confidence < SOFT_CONFIDENCE or any(w.letter_margins for w in words):
            return 'confidence'
        return 'vocabulary'
    if token.why in ('missing', 'extra', 'unread_line') or any(not v for v in values):
        return 'omission'
    if values and len({letters(v) for v in values}) == 1:
        forms = {deciding._letters(v) for v in values}
        if len(forms) == 1:
            return 'points'
        if len({re.sub(r'[-\s]', '', v) for v in forms}) == 1:
            return 'spacing'
        return 'punctuation'
    return 'letters'


def aligned_errors(reference, tokens, exact):
    """Align by letters, then assess both letters and the complete printed form."""
    observed = [(i, token.text or next((c.text for c in token.choices if c.text), ''))
                for i, token in enumerate(tokens)]
    spans = deciding._align_keys([letters(w) for w in reference], [letters(w) for _, w in observed])
    for a, b, c, d in spans:
        expected = ' '.join(reference[a:b])
        actual = ' '.join(tokens[i].text for i, _ in observed[c:d] if tokens[i].text)
        lexical = letters(expected) != letters(actual)
        checked = deciding._form(expected) != deciding._form(actual) if exact else lexical
        yield range(c, d), checked, lexical, bool(letters(expected) or letters(actual)), expected


def comparison(reference, tokens, exact=True):
    matched = {}
    errors = Counter()
    for indices, checked, lexical, has_word, _ in aligned_errors(reference, tokens, exact):
        if checked and not any(tokens[i].mark for i in indices):
            errors['unmarked_exact' if has_word else 'unmarked_nonword'] += 1
            errors['unmarked_letters'] += lexical
        if checked and not indices:
            errors['unrepresented'] += 1
        for i in indices:
            matched[i] = checked, lexical
    return matched, errors


def report(cases):
    totals, groups, pages = {}, {}, {}
    for group, page, kind, readings, weights, reference in cases:
        draft = deciding.decide(page, readings, kind, weights)
        tokens = list(draft.tokens())
        exact = not isinstance(reference, dict)
        if not exact:
            top, bottom = reference['band']
            draft.lines = sorted(
                (line for line in draft.lines if line.box and top <= (line.box[1] + line.box[3]) / 2 <= bottom
                 and line.kind not in ('page_number', 'running_head')), key=lambda line: -line.box[2])
            tokens = list(draft.tokens())
            if reference.get('skip_ordinal') and tokens and re.fullmatch(r'[א-ת]{1,3}\.', tokens[0].text):
                draft.lines[0].tokens = draft.lines[0].tokens[1:]
                tokens = list(draft.tokens())
            reference = reference['words']
        lines = {}
        for line in draft.lines:
            observed = ' '.join(token.text or next((c.text for c in token.choices if c.text), '')
                                for token in line.tokens)
            lines.update((token.id, observed) for token in line.tokens)
        row = groups.setdefault(group, Counter())
        details = pages.setdefault(group, {}).setdefault(page, {})
        row['pages'] += 1
        row['words'] += sum(bool(letters(t.text)) for t in tokens)
        counts = getattr(editing, 'review_counts', None)
        actionable = counts(draft) if counts else Counter(t.mark for t in tokens)
        details.update(words=sum(bool(letters(t.text)) for t in tokens),
                       strong=actionable.get('strong', 0), soft=actionable.get('soft', 0),
                       verified=reference is not None, causes={})
        for mark in ('strong', 'soft'):
            row[mark] += actionable.get(mark, 0)
            row[f'{mark}_max'] = max(row[f'{mark}_max'], actionable.get(mark, 0))
        matched = {}
        if reference is not None:
            row['verified_pages'] += 1
            matched, errors = comparison(reference, tokens, exact=exact)
            row.update(errors)
            details.update(errors)
        for index, token in enumerate(tokens):
            if not token.mark:
                continue
            row[f'{token.mark}_places'] += 1
            cause = mark_cause(token, lines[token.id], readings)
            for category in (totals.setdefault(group, {}), details['causes']):
                total = category.setdefault(cause, Counter())
                total['marks'] += 1
                total[token.mark] += 1
                if index in matched:
                    checked, lexical = matched[index]
                    total['checked'] += 1
                    total['wrong_form'] += checked
                    total['wrong_letters'] += lexical
    return {'pages': groups, 'causes': totals, 'per_page': pages}


def cases(trial, refs, madeup, probes):
    if trial:
        for folder in sorted(trial.glob('*.heocrbook')):
            store = Store(folder)
            book = store.book()
            for page in book.pages:
                readings = {r.reader: r for r in store.readings(page).values() if r.status == 'ok'}
                if not readings:
                    continue
                lines = refs.get(folder.stem, {}).get(page)
                reference = ' '.join(lines).split() if lines is not None else None
                yield folder.stem, page, book.print, readings, store.weights(), reference
                probe = probes.get(folder.stem, {}).get(page)
                if probe is not None and {'heocr', 'heocr-n2', 'gemini'} <= readings.keys():
                    yield f'{folder.stem} probes', page, book.print, readings, store.weights(), probe
    if madeup:
        truth = json.loads((madeup / 'truth.json').read_text(encoding='utf-8'))
        for page, lines in truth.items():
            readings = {path.parent.name: load(Reading, json.loads(path.read_text(encoding='utf-8')))
                        for path in (madeup / 'readings').glob(f'*/{page}.json')}
            reference = [word.text for line in load(list[Line], lines) for word in line.words]
            yield 'made-up', page, 'unknown', readings, Weights(), reference


@dataclass
class Sample:
    book: str
    page: str
    source: str
    words: int
    marks: list[str]
    spans: list
    answers: dict[int, tuple[str, str]]


def sample(book, source, page, mode, readings, weights, reference):
    draft = deciding.decide(page, readings, mode, weights)
    if source == 'probe':
        top, bottom = reference['band']
        draft.lines = sorted(
            (line for line in draft.lines if line.box and top <= (line.box[1] + line.box[3]) / 2 <= bottom
             and line.kind not in ('page_number', 'running_head')), key=lambda line: -line.box[2])
        if reference.get('skip_ordinal') and draft.lines and draft.lines[0].tokens:
            if re.fullmatch(r'[א-ת]{1,3}\.', draft.lines[0].tokens[0].text):
                draft.lines[0].tokens.pop(0)
        reference = reference['words']
    tokens = list(draft.tokens())
    spans = list(aligned_errors(reference, tokens, exact=source != 'probe'))
    answers = {}
    if source != 'probe' and hasattr(editing, 'repeat_key'):
        for indices, _, _, _, expected in spans:
            if len(indices) != 1:
                continue
            token = tokens[indices.start]
            key = editing.repeat_key(token)
            correct = editing._repeat_form(expected)
            if key and any(editing._repeat_form(choice.text) == correct for choice in token.choices):
                answers[indices.start] = key, correct
    return Sample(book, page, source, sum(bool(letters(word)) for word in reference),
                  [t.mark for t in tokens], spans, answers)


def checked_samples(inputs, development):
    for book, page, mode, readings, weights, reference in inputs:
        if reference is None:
            continue
        if isinstance(reference, dict):
            yield sample(book.removesuffix(' probes'), 'probe', page, mode, readings, weights, reference)
            continue
        yield sample(book, 'full', page, mode, readings, weights, reference)
        if book != 'made-up' and 'heocr-n2' in readings:
            yield sample(book, 'n2 alone', page, mode, {'heocr-n2': readings['heocr-n2']}, weights, reference)
    for row in development:
        readings = {reader: reading_from_text(text, reader, 'gemini' if reader == 'gemini' else 'heocr')
                    for reader, text in row['readings'].items()}
        yield sample(row['book'], 'development', row['page'], 'pointed', readings, Weights(), row['reference'])


def score(item, marks, *, repeats=False, confirmation=True):
    result = Counter(pages=1, words=item.words)
    answers = item.answers if repeats else {}
    strong = {i for i, mark in enumerate(marks) if mark == 'strong'}
    all_marks = {i for i, mark in enumerate(marks) if mark}
    for phase, selected in [('strong', strong), ('all', all_marks)]:
        # Sharing an answer only earns a saved action if the checked text is
        # the same available choice at both places. Points still need review.
        shared = {answers[i] for i in selected if i in answers}
        acted = selected | {i for i, answer in answers.items() if i in all_marks and answer in shared}
        result[f'{phase}_actions'] = len(shared) + sum(i not in answers for i in selected)
        if phase == 'strong' and all_marks - acted:
            result['strong_actions'] += int(confirmation)
            if not confirmation:
                result['needs_confirmation'] = 1
        for indices, wrong_form, wrong_letters, has_word, _ in item.spans:
            if has_word and not acted.intersection(indices):
                result[f'{phase}_errors'] += wrong_form
                result[f'{phase}_letter_errors'] += wrong_letters
    return result


def action_report(items, *, repeats):
    result = {}
    pages = set()
    confirmations = set()
    for item in items:
        group = result.setdefault(item.source, {}).setdefault(item.book, Counter())
        key = item.source, item.book, item.page
        row = score(item, item.marks, repeats=repeats, confirmation=False)
        row['pages'] = int(key not in pages)
        pages.add(key)
        if row.pop('needs_confirmation', 0) and key not in confirmations:
            row['strong_actions'] += 1
            confirmations.add(key)
        group.update(row)
    return result


def read_page_report(inputs):
    """Estimate corrections and individually required places, with one finish per page."""
    result = {}
    for book, page, kind, readings, weights, reference in inputs:
        if reference is None or isinstance(reference, dict):
            continue
        draft = deciding.decide(page, readings, kind, weights)
        tokens = list(draft.tokens())
        blocked = {i: reason for i, token in enumerate(tokens) if (reason := editing.required_review(token))}
        row = Counter(blocked.values())
        for indices, wrong, _, has_word, _ in aligned_errors(reference, tokens, exact=True):
            if wrong and has_word:
                row['corrections'] += 1
                row['overlap'] += any(i in blocked for i in indices)
        row['finish'] = 1
        row['actions'] = row['corrections'] + len(blocked) - row['overlap'] + row['finish']
        result.setdefault(book, {})[page] = row
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trial', type=Path, help='folder of saved .heocrbook readings')
    parser.add_argument('--references', type=Path, help='JSON mapping book and page IDs to verified reference lines')
    parser.add_argument('--probes', type=Path, help='JSON mapping book and page IDs to independently transcribed line probes')
    parser.add_argument('--madeup', type=Path, default=Path('tests/madeup'))
    parser.add_argument('--development', type=Path, help='JSON list of checked lines from additional books')
    parser.add_argument('--validate', action='store_true', help='report actions and remaining errors on checked pages')
    parser.add_argument('--read-page', action='store_true', help='count corrections, required places and one page finish')
    parser.add_argument('--no-repeat-credit', action='store_true', help='count repeated choices separately for the main baseline')
    args = parser.parse_args()
    refs = json.loads(args.references.read_text(encoding='utf-8')) if args.references else {}
    probes = json.loads(args.probes.read_text(encoding='utf-8')) if args.probes else {}
    inputs = cases(args.trial, refs, args.madeup, probes)
    if args.read_page:
        print(json.dumps(read_page_report(inputs), indent=2, sort_keys=True))
    elif args.validate:
        development = json.loads(args.development.read_text(encoding='utf-8')) if args.development else []
        samples = checked_samples(inputs, development)
        print(json.dumps(action_report(samples, repeats=not args.no_repeat_credit), indent=2, sort_keys=True))
    else:
        print(json.dumps(report(inputs), indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
