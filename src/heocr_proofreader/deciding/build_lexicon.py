"""Rebuild the offline CC0 vocabulary from the pinned htext plain text file."""

import argparse
from collections import Counter
import gzip
import hashlib
from pathlib import Path
import re
import unicodedata

SOURCE_SHA256 = 'e2e84c9fc826acfaaa367aa704dedd6d30a0270dabd1077a6cfd7182139d2caf'
MAX_BYTES = 2_950_000
WORD = re.compile(r'(?<!\w)[א-ת]{2,}(?!\w)')
MARKS = re.compile(r'[\u0591-\u05c7]')


def build(source: Path) -> bytes:
    with source.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != SOURCE_SHA256:
            raise ValueError("The input does not match the pinned htext release.")
    counts = Counter()
    with source.open(encoding='utf-8') as stream:
        for line in stream:
            if MARKS.search(line):
                line = ''.join(c for c in unicodedata.normalize('NFKD', line) if not unicodedata.combining(c))
            counts.update(WORD.findall(line))
    used = 0
    words = []
    for word in sorted(counts, key=lambda w: (-counts[w], w)):
        size = len(word.encode('utf-8')) + 1
        if used + size > MAX_BYTES:
            break
        used += size
        words.append(word)
    return ('\n'.join(sorted(words)) + '\n').encode('utf-8')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('text', type=Path)
    parser.add_argument('output', type=Path, nargs='?', default=Path(__file__).with_name('hebrew_words.txt.gz'))
    args = parser.parse_args()
    data = build(args.text)
    with args.output.open('wb') as stream, gzip.GzipFile(filename='', fileobj=stream, mode='wb', mtime=0) as target:
        target.write(data)
    count = len(data.splitlines())
    print(f'{count:,} words, {len(data):,} bytes before compression')


if __name__ == '__main__':
    main()
