"""Measure an opt-in crop judge on local copies of public-domain scans."""

import argparse
import base64
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from io import BytesIO
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import threading
import time

from PIL import Image, ImageDraw
import numpy as np

from heocr_proofreader import deciding
from heocr_proofreader.deciding.crop_review import Answer, UNKNOWN, consensus, form, frames, judge
from heocr_proofreader.model import Line, PageText, Reading, Weights, Word, load, reading_from_text
from heocr_proofreader.services.readers import MODELS, request

GEMINI_HOST = 'generativelanguage.googleapis.com'
POLICIES = ('base', 'direct', 'agreements', 'keep_changes_strong', 'other_family', 'other_family_letters')
PILOT_PROMPT = (
    'Transcribe only the print inside each magenta frame in these Hebrew scans. '
    'Use nearby print only to locate the frame. Preserve spelling, errors and punctuation. '
    'A frame may contain two parts of a printed word or two printed words. '
    'Reply with one JSON object per label: id (integer), status ("word", "blank", or "unknown"), '
    'and text (exact printed text for "word", otherwise an empty string). '
    'Use blank only when the frame is empty, and unknown when you cannot read it. '
)
PROMPT = (
    'Read these Hebrew scan crops as printed, in Hebrew reading order. Each label belongs to the next image. '
    'The magenta frame marks the exact target. Ignore all print to either side, including letters that sit mostly outside. '
    'If the frame clips a letter of the target, overlaps another line, or you cannot distinguish a glyph, answer unknown. '
    'Copy every legible sign inside the frame, including a dash by itself, quotation marks and raised note numbers. '
    'Keep their order; do not complete words using context, modernize spelling, repair errors, or move punctuation. '
    'Report blank only for empty paper inside the frame. '
    'Return one JSON item per label with the integer id, status word, blank or unknown, '
    'and text (the exact transcription only for word). '
)


def encoded(image):
    data = BytesIO()
    image.save(data, 'PNG')
    return base64.b64encode(data.getvalue()).decode('ascii')


def make_crop(scan, frame):
    image = scan.crop(frame.bounds).convert('RGB')
    x, y = frame.bounds[:2]
    a, b, c, d = frame.target
    ImageDraw.Draw(image).rectangle((a - x - 1, b - y - 1, c - x + 1, d - y + 1),
                                   outline='#c80090', width=2)
    if image.height < 96:
        image = image.resize((round(image.width * 96 / image.height), 96), Image.Resampling.LANCZOS)
    return image


def ink_columns(scan, box):
    x, _, right, _ = box
    gray = np.asarray(scan.crop(box).convert('L'))
    if not gray.size:
        return []
    background = int(np.percentile(gray, 75))
    ink = np.flatnonzero((gray < max(45, background - 52)).sum(axis=0) >= 2)
    if not len(ink):
        return []
    space = max(3, round(gray.shape[0] * .13))
    bands = np.split(ink, np.flatnonzero(np.diff(ink) > space) + 1)
    return [(max(x, x + int(band[0]) - 1), min(right, x + int(band[-1]) + 2))
            for band in bands if len(band) > 1]


def read_key(path):
    for line in path.read_text(encoding='utf-8').splitlines():
        match = re.fullmatch(r'\s*(?:export\s+)?GEMINI(?:_API_KEY)?\s*=\s*(.+)', line)
        if match:
            fields = shlex.split(match[1], comments=True)
            if len(fields) == 1 and fields[0]:
                return fields[0]
    raise SystemExit('Gemini key entry unavailable')


class Gemini:
    def __init__(self, key, cap):
        self.key, self.cap = key, min(3, cap)
        self.charged = 0.0

    def read(self, images, pointed, *, prompt=PROMPT):
        model, input_price, output_price, _, _, image_tokens = MODELS['gemini']
        output_limit = 2048
        maximum = ((len(images) * image_tokens + 2048) * input_price + output_limit * output_price) / 1e6
        if self.charged + maximum > self.cap:
            return {}, {'cost': 0, 'seconds': 0, 'status': 'cap'}
        instruction = ('Copy only visible niqqud, including each shin or sin dot, dagesh, and meteg. '
                       'Do not infer a point from Hebrew grammar or spelling.' if pointed
                       else 'Return the letters and punctuation without niqqud.')
        parts = [{'text': prompt + instruction}]
        for number, (image, gap) in enumerate(images, 1):
            parts += [{'text': f'{number}' + (' (check whether there is a printed word)' if gap else '')},
                      {'inlineData': {'mimeType': 'image/png', 'data': encoded(image)}}]
        payload = {'contents': [{'parts': parts}],
                   'generationConfig': {'temperature': 0, 'maxOutputTokens': output_limit,
                                        'thinkingConfig': {'thinkingLevel': 'LOW'},
                                        'responseMimeType': 'application/json',
                                        'responseSchema': {'type': 'ARRAY', 'items': {'type': 'OBJECT',
                                            'required': ['id', 'status', 'text'], 'properties': {
                                                'id': {'type': 'INTEGER'},
                                                'status': {'type': 'STRING', 'enum': ['word', 'blank', 'unknown']},
                                                'text': {'type': 'STRING'}}}}}}
        start = time.monotonic()
        response = request(GEMINI_HOST, f'/v1beta/models/{model}:generateContent', 'POST',
                           {'Content-Type': 'application/json', 'x-goog-api-key': self.key},
                           json.dumps(payload, ensure_ascii=False).encode(), threading.Event(), wait_for_answer=True)
        result = {'cost': maximum, 'seconds': time.monotonic() - start, 'status': 'unanswered'}
        answers = {}
        if not isinstance(response, str):
            status, raw = response
            result['status'] = str(status)
            if status == 200:
                try:
                    body = json.loads(raw)
                    usage = body['usageMetadata']
                    result['cost'] = (usage['promptTokenCount'] * input_price
                                      + (usage.get('candidatesTokenCount', 0)
                                         + usage.get('thoughtsTokenCount', 0)) * output_price) / 1e6
                    candidate, = body['candidates']
                    if candidate['finishReason'] == 'STOP':
                        items = json.loads(candidate['content']['parts'][-1]['text'])
                        seen = set()
                        for item in items:
                            label = item['id']
                            state, value = item['status'], item['text'].strip()
                            if type(label) is int and 1 <= label <= len(images):
                                answers[label] = (UNKNOWN if label in seen else
                                                  Answer(state, value) if state == 'word' and value
                                                  else Answer('blank') if state == 'blank' and not value else UNKNOWN)
                                seen.add(label)
                    else:
                        result['status'] = 'incomplete'
                except (ValueError, KeyError, TypeError, AttributeError):
                    result['status'] = 'bad_answer'
                    answers.clear()
            elif status in (400, 401, 403, 404):
                result['cost'] = 0
        self.charged += result['cost']
        return answers, result


def trial_draft(path, page):
    metadata = json.loads((path / 'book.json').read_text(encoding='utf-8'))
    readings = {file.stem: load(Reading, json.loads(file.read_text(encoding='utf-8')))
                for file in sorted((path / 'pages' / page / 'readings').glob('*.json'))}
    mode = metadata['print']
    return deciding.decide(page, readings, mode, Weights()), mode


def pilot(args):
    cases = (('verse', 'p0002'), ('prose', 'p0001'))
    client = Gemini(read_key(args.key_file), args.cap)
    for book, page in cases:
        draft, mode = trial_draft(args.trial / f'{book}.heocrbook', page)
        scan = Image.open(args.scans / f'{book}-{page}.jpg')
        targets = frames(draft, scan.size, mode='gemini', ink=lambda box: ink_columns(scan, box))
        if len(targets) < 20:
            raise SystemExit(f'{book}: only {len(targets)} crop targets')
        # Sample across the page, including available gaps.
        chosen = [targets[(i * len(targets)) // 20] for i in range(20)]
        crops = [(make_crop(scan, frame), frame.gap) for frame in chosen]
        answers, cost = client.read(crops, mode == 'pointed', prompt=PILOT_PROMPT)
        for label, (image, _) in enumerate(crops, 1):
            image.save(args.output / f'{book}-{label:02}.png')
        data = {'cost': cost, 'answers': {label: asdict(answer) for label, answer in answers.items()},
                'targets': [asdict(frame) for frame in chosen]}
        (args.output / f'{book}-pilot.json').write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        print(book, len(answers), cost, flush=True)


def panel_draft(row, box, scan):
    """Use segmented ink only when it fits the existing local reading in order."""
    width, height = scan.size
    normalized = None
    bands = []
    y = y2 = 0
    if box:
        x, y, x2, y2 = box
        normalized = (x / width, y / height, x2 / width, y2 / height)
        bands = ink_columns(scan, box)
    readings = {}
    for name, text in row['readings'].items():
        if name not in ('heocr', 'heocr-n2'):
            readings[name] = reading_from_text(text, name, 'gemini')
            continue
        words = text.split()
        positions = ([(a / width, y / height, b / width, y2 / height) for a, b in reversed(bands)]
                     if len(words) == len(bands) else [None] * len(words))
        readings[name] = Reading(name, 'heocr', lines=[
            Line([Word(word, place, exact=place is not None) for word, place in zip(words, positions)],
                 box=normalized)
        ])
    draft = deciding.decide(row['page'], readings, 'pointed', Weights())
    for token in draft.tokens():
        token.id = f"{row['line']}-{token.id}"
    return draft


def load_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def pages(args):
    for book, book_pages in load_json(args.references).items():
        for page, lines in book_pages.items():
            if args.page and args.page != page:
                continue
            scan = Image.open(args.scans / f'{book}-{page}.jpg')
            draft, mode = trial_draft(args.trial / f'{book}.heocrbook', page)
            yield book, page, mode, scan, [(draft, ' '.join(lines).split())]
    metadata = {row['id']: row for row in load_json(args.panel_boxes)}
    by_page = defaultdict(list)
    for row in load_json(args.panel_cases):
        by_page[row['book'], row['page']].append(row)
    for (book, page), rows in by_page.items():
        if args.page and args.page != page:
            continue
        scan = Image.open(args.panel_scans / f'{page}.jpg')
        guide = metadata[page]['gold']
        drafts = [(panel_draft(row, guide[row['line']].get('box'), scan), row['reference']) for row in rows]
        yield book, page, 'pointed', scan, drafts


def batches(items, size):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def target_crop(scan, frame, margin, scale):
    a, b, c, d = frame.target
    inset = max(2, round((d - b) * margin))
    clip = (max(0, a - inset), max(0, b - inset), min(scan.width, c + inset), min(scan.height, d + inset))
    tile = scan.crop(clip).convert('L')
    # Give recognizers extra paper without accidentally including a neighboring word.
    pen = ImageDraw.Draw(tile)
    if a > clip[0]:
        pen.rectangle((0, 0, a - clip[0] - 1, tile.height), fill=255)
    if c < clip[2]:
        pen.rectangle((c - clip[0], 0, tile.width, tile.height), fill=255)
    return tile.resize((round(tile.width * scale), round(tile.height * scale)), Image.Resampling.LANCZOS)


class Local:
    def __init__(self, n2, o1, tesseract):
        from heocr.models import resolve
        from heocr.ocr.crnn import CrnnReader

        def pinned(path):
            with path.open('rb') as source:
                sha = hashlib.file_digest(source, 'sha256').hexdigest()
            return CrnnReader(path, sha)

        self.n2, self.o1 = pinned(n2), pinned(o1)
        self.models = {kind: resolve(name)[0] for kind, name in
                       [('pointed', 'heocr_pointed'), ('old', 'heocr_phist_measured')]}
        self.tesseract = tesseract

    def _plain(self, image, model):
        buf = BytesIO()
        image.save(buf, 'PNG')
        output = subprocess.run(
            [self.tesseract, 'stdin', 'stdout', '--tessdata-dir', str(model.parent),
             '-l', model.stem, '--psm', '7'], input=buf.getvalue(), capture_output=True, timeout=12)
        if output.returncode:
            return None
        return output.stdout.decode('utf-8')

    def read(self, scan, targets, mode):
        start = time.monotonic()
        model = self.models[mode]
        changes = [(.12, 1.4), (.24, 2.0)]
        variants = [[target_crop(scan, frame, margin, scale) for frame in targets] for margin, scale in changes]
        outputs = [[self.n2.recognize_many(tiles) for tiles in variants],
                   [[self._plain(tile, model) for tile in tiles] for tiles in variants]]
        if mode == 'old':
            outputs.append([self.o1.recognize_many(tiles) for tiles in variants])
        answers = {}
        for index, frame in enumerate(targets):
            tile = variants[0][index]
            gray = np.asarray(tile)
            blank = frame.gap and np.count_nonzero(gray < np.percentile(gray, 75) - 45) < gray.size * .002

            def proposal(text):
                value = ' '.join((text or '').split())
                return Answer('word', value) if value else Answer('blank') if text is not None and blank else UNKNOWN

            engines = []
            for first, second in outputs:
                proposals = [proposal(first[index]), proposal(second[index])]
                engines.append(consensus(proposals, pointed=mode == 'pointed'))
            answers[frame.token] = consensus(engines, pointed=mode == 'pointed')
        return answers, {'cost': 0, 'seconds': time.monotonic() - start, 'status': 'local'}


def measure(args):
    client = Gemini(read_key(args.key_file), args.cap) if args.run == 'gemini' else None
    local = Local(args.n2, args.o1, args.tesseract) if args.run == 'local' else None
    if client:
        # Include the pilot and any previous completed batches in the budget.
        billed = [*args.output.glob('*-pilot.json'), *args.output.glob('gemini--*.json')]
        client.charged = sum(load_json(file)['cost']['cost'] for file in billed)
    for book, page, mode, scan, drafts in pages(args):
        targets = [frame for draft, _ in drafts for frame in frames(
            draft, scan.size, mode='local', ink=lambda box: ink_columns(scan, box))]
        if args.run == 'inventory':
            print(book, page, mode, sum(t.mark != '' for draft, _ in drafts for t in draft.tokens()),
                  len(targets), flush=True)
            continue
        if local:
            path = args.output / f'local--{page}-{book}.json'
            if not path.exists():
                answers, cost = local.read(scan, targets, mode) if targets else ({}, {'cost': 0, 'seconds': 0})
                path.write_text(json.dumps({'answers': {key: asdict(a) for key, a in answers.items()},
                                            'cost': cost}, ensure_ascii=False), encoding='utf-8')
                print('local', book, page, len(targets), cost, flush=True)
            continue
        for batch, group in enumerate(batches(targets, 22)):
            path = args.output / f'gemini--{page}-{book}-{batch}.json'
            if path.exists():
                continue
            crops = [(make_crop(scan, frame), frame.gap) for frame in group]
            answers, cost = client.read(crops, mode == 'pointed')
            if cost['status'] == 'cap':
                print('budget stop', round(client.charged, 6), flush=True)
                return
            result = {'answers': {frame.token: asdict(answers.get(i, UNKNOWN)) for i, frame in enumerate(group, 1)},
                      'cost': cost}
            path.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
            print('gemini', book, page, len(answers), cost, flush=True)


def page_score(drafts):
    from count_review_marks import Sample, aligned_errors, letters, score
    from heocr_proofreader import editing

    spans, repeat_answers, tokens = [], {}, []
    words = 0
    for draft, reference in drafts:
        words += sum(bool(letters(word)) for word in reference)
        start = len(tokens)
        current = list(draft.tokens())
        tokens.extend(current)
        for indices, wrong_form, wrong_letters, has_word, expected in aligned_errors(reference, current, True):
            span = range(start + indices.start, start + indices.stop)
            spans.append((span, wrong_form, wrong_letters, has_word, expected))
            if len(span) == 1 and hasattr(editing, 'repeat_key'):
                token = tokens[span.start]
                key = editing.repeat_key(token)
                correct = editing._repeat_form(expected)
                if key and any(editing._repeat_form(choice.text) == correct for choice in token.choices):
                    repeat_answers[span.start] = key, correct
    marks = [token.mark for token in tokens]
    item = Sample('', '', '', words, marks, spans, repeat_answers)
    row = score(item, marks, repeats=True)
    for phase, available in [('strong', ('strong',)), ('all', ('strong', 'soft'))]:
        acted = {i for i, mark in enumerate(marks) if mark in available}
        shared = {repeat_answers[i] for i in acted if i in repeat_answers}
        acted.update(i for i, answer in repeat_answers.items() if marks[i] and answer in shared)
        row[f'{phase}_point_errors'] = sum(
            wrong and word and not acted.intersection(indices)
            and deciding._letters(expected) == deciding._letters(' '.join(tokens[i].text for i in indices if tokens[i].text))
            for indices, wrong, _, word, expected in spans)
    return row


def judged_drafts(drafts, answers, mode, policy, reader):
    result = []
    pointed = mode == 'pointed'
    for draft, reference in drafts:
        tried = judge(draft, answers, pointed=pointed, mode=reader)
        if policy != 'direct':
            for line, original_line in zip(tried.lines, draft.lines):
                for i, (token, original) in enumerate(zip(line.tokens, original_line.tokens)):
                    if token.id not in answers:
                        continue
                    if policy == 'agreements' and (token.text != original.text or token.mark == 'strong'):
                        line.tokens[i] = original
                    if policy == 'keep_changes_strong' and token.text != original.text:
                        line.tokens[i] = replace(token, mark='strong')
                    if policy in ('other_family', 'other_family_letters'):
                        corroborated = any(
                            form(choice.text, pointed) == form(token.text, pointed)
                            and any((name.startswith('gemini') if reader == 'local'
                                     else name.startswith('heocr')) for name in choice.readers)
                            for choice in token.choices
                        )
                        if (token.mark != 'soft' or not corroborated or not token.text
                                or policy == 'other_family_letters' and original.why != 'letters'):
                            line.tokens[i] = original
        result.append((tried, reference))
    return result


def choose_policy(scores, excluded):
    costs = {policy: 0 for policy in POLICIES}
    allowed = set(POLICIES)
    for book, rows in scores.items():
        if book == excluded:
            continue
        for policy in POLICIES:
            total = rows[policy]
            costs[policy] += total['strong_actions']
            if any(total[key] > rows['base'][key] for key in
                   ('strong_errors', 'strong_letter_errors', 'strong_point_errors')):
                allowed.discard(policy)
    return min((costs[policy], i, policy) for i, policy in enumerate(POLICIES) if policy in allowed)[-1]


def report(args):
    scores = {reader: defaultdict(lambda: defaultdict(Counter)) for reader in ('local', 'gemini')}
    for book, page, mode, _, drafts in pages(args):
        before = page_score(drafts)
        for reader, grouped in scores.items():
            rows = grouped[book]
            rows['base'].update(before)
            answers = {}
            for file in sorted(args.output.glob(f'{reader}--{page}-{book}*.json')):
                data = load_json(file)
                answers.update({token: Answer(**answer) for token, answer in data['answers'].items()})
                rows['expense'].update({key: data['cost'][key] for key in ('cost', 'seconds')})
            rows['expense']['crops'] += len(answers)
            rows['expense']['answered'] += sum(answer.status != 'unknown' for answer in answers.values())
            for policy in POLICIES[1:]:
                rows[policy].update(page_score(judged_drafts(drafts, answers, mode, policy, reader)))
    result = {}
    for reader, grouped in scores.items():
        result[reader] = {}
        for book, rows in grouped.items():
            policy = choose_policy(grouped, book)
            result[reader][book] = {**rows, 'held_out_policy': policy, 'held_out': rows[policy]}
    print(json.dumps(result, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trial', type=Path, required=True)
    parser.add_argument('--scans', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--run', choices=('pilot', 'inventory', 'local', 'gemini', 'report'), default='pilot')
    parser.add_argument('--key-file', type=Path)
    parser.add_argument('--public-domain', action='store_true', help='attest that all scans sent are public-domain')
    parser.add_argument('--page', help='limit the benchmark to this page ID')
    parser.add_argument('--references', type=Path)
    parser.add_argument('--panel-boxes', type=Path)
    parser.add_argument('--panel-cases', type=Path)
    parser.add_argument('--panel-scans', type=Path)
    parser.add_argument('--n2', type=Path)
    parser.add_argument('--o1', type=Path)
    parser.add_argument('--tesseract', default='tesseract')
    parser.add_argument('--cap', type=float, default=0.3)
    args = parser.parse_args()
    if args.run in ('pilot', 'gemini') and not (args.key_file and args.public_domain):
        parser.error('the paid run requires --public-domain and --key-file')
    args.output.mkdir(exist_ok=True)
    if args.run == 'pilot':
        pilot(args)
    elif args.run == 'report':
        report(args)
    else:
        measure(args)


if __name__ == '__main__':
    main()
