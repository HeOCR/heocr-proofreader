"""Rebuild the English word list from web2 and propernames, the lists that come with BSD systems and macOS (/usr/share/dict)."""
import argparse
import gzip
from pathlib import Path


def build(folder: Path) -> bytes:
    words, names = (set((folder / name).read_text(encoding='utf-8').split()) for name in ('web2', 'propernames'))
    kept = sorted(word for word in {word for word in words if word.islower()} | {name for name in names if name.istitle()}
                  if len(word) > 2 and word.isascii() and word.isalpha())
    return ('\n'.join(kept) + '\n').encode('ascii')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, nargs='?', default=Path('/usr/share/dict'))
    parser.add_argument('output', type=Path, nargs='?', default=Path(__file__).with_name('english_words.txt.gz'))
    args = parser.parse_args()
    data = build(args.folder)
    with args.output.open('wb') as stream, gzip.GzipFile(filename='', fileobj=stream, mode='wb', mtime=0) as target:
        target.write(data)
    print(f'{len(data.splitlines()):,} words, {len(data):,} bytes before compression')


if __name__ == '__main__':
    main()
