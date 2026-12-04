"""Let the two local readers share their Tesseract calls, and spread the rows of a page over the processors.

Both readers cut a page into the same rows and have Tesseract read them with the same model. heocr runs each call anew
and on one processor. A call's result depends only on its images, its model and its options. So a call that was just
made for the other reader isn't made again, and a long list of rows goes to several processes: Tesseract reads each
image of a list by itself.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

KEPT = 400  # calls: a few pages. A result holds some rows of text.
ROWS_EACH = 5  # fewer rows than this don't repay the start of another process

_lock = threading.Lock()
_calls: OrderedDict[bytes, 'threading.Event | tuple'] = OrderedDict()


def _processes(limit: int) -> int:
    """Processes for one list of rows. The two readers work at the same time, so each takes half of the processors."""
    return max(1, min(4, limit // 2))


@lru_cache(maxsize=64)
def _file_digest(path: str, size: int, changed: int) -> bytes:
    return hashlib.sha256(Path(path).read_bytes()).digest()


def _key(cmd: list[str], images: list[str]) -> bytes:
    digest = hashlib.sha256()
    folder = Path(cmd[cmd.index('--tessdata-dir') + 1])
    languages = cmd[cmd.index('-l') + 1].split('+')
    for path in [cmd[0], *(folder / f'{name}.traineddata' for name in languages)]:
        info = os.stat(path)
        digest.update(_file_digest(str(path), info.st_size, info.st_mtime_ns))
    for image in images:
        digest.update(hashlib.sha256(Path(image).read_bytes()).digest())
    options = [part for i, part in enumerate(cmd[1:], 1)
               if part not in (str(folder), *cmd[cmd.index('--tessdata-dir') - 2:cmd.index('--tessdata-dir')])]
    digest.update('\0'.join(options).encode('utf-8', 'surrogatepass'))
    return digest.digest()


def _merge(parts: list[str], counts: list[int]) -> str:
    """One TSV of the parts' TSVs, with the images numbered through."""
    rows, before = [], 0
    for index, (text, count) in enumerate(zip(parts, counts)):
        lines = text.splitlines()
        if index == 0:
            rows.append(lines[0])
        for line in lines[1:]:
            level, page, rest = line.split('\t', 2)
            rows.append(f'{level}\t{int(page) + before}\t{rest}')
        before += count
    return '\n'.join(rows) + '\n'


def _in_parts(run, cmd, timeout, source: Path, base: Path, images, processes):
    """Read the images of a list in several processes. None means that the plain call has to do it."""
    size = -(-len(images) // processes)
    jobs = [images[i:i + size] for i in range(0, len(images), size)]

    def read(index):
        listing = source.with_name(f'part{index}.txt')
        listing.write_text('\n'.join(jobs[index]) + '\n', encoding='utf-8', newline='\n')
        part = base.with_name(f'part{index}')
        done = run([str(listing) if word == str(source) else str(part) if word == str(base) else word for word in cmd], timeout)
        suffixes = [suffix for suffix in ('.tsv', '.hocr') if part.with_suffix(suffix).is_file()]
        return done, {suffix: part.with_suffix(suffix).read_text(encoding='utf-8', errors='replace') for suffix in suffixes}

    with ThreadPoolExecutor(len(jobs)) as pool:
        parts = list(pool.map(read, range(len(jobs))))
    kinds = {tuple(files) for _, files in parts}
    if any(done.returncode for done, _ in parts) or len(kinds) != 1 or '.tsv' not in parts[0][1]:
        return None
    try:
        files = {'.tsv': _merge([files['.tsv'] for _, files in parts], [len(job) for job in jobs])}
    except (IndexError, ValueError):
        return None
    if '.hocr' in parts[0][1]:
        files['.hocr'] = ''.join(files['.hocr'] for _, files in parts)
    return subprocess.CompletedProcess(cmd, 0, b'', b''), files


def _shared(run, limit, cmd, timeout):
    if len(cmd) < 8 or cmd[-1] != 'tsv' or '--tessdata-dir' not in cmd or '-l' not in cmd:
        return run(cmd, timeout)
    at = cmd.index('--tessdata-dir')
    source, base = Path(cmd[at - 2]), Path(cmd[at - 1])
    try:
        listed = source.suffix == '.txt'
        images = source.read_text(encoding='utf-8').splitlines() if listed else [str(source)]
        key = _key(cmd, images)
    except (OSError, ValueError):
        return run(cmd, timeout)
    while True:
        with _lock:
            found = _calls.get(key)
            if found is None:
                _calls[key] = mine = threading.Event()
                break
            if isinstance(found, tuple):
                _calls.move_to_end(key)
        if isinstance(found, tuple):
            for suffix, text in found[1].items():
                base.with_suffix(suffix).write_text(text, encoding='utf-8', newline='')
            return found[0]
        found.wait()  # The other reader is making this call. When it fails, this one tries itself.
    result = None
    try:
        processes = min(_processes(limit()), len(images) // ROWS_EACH)
        made = _in_parts(run, cmd, timeout, source, base, images, processes) if listed and processes > 1 else None
        if made:
            for suffix, text in made[1].items():
                base.with_suffix(suffix).write_text(text, encoding='utf-8', newline='')
        else:
            done = run(cmd, timeout)
            made = done, {suffix: base.with_suffix(suffix).read_text(encoding='utf-8', errors='replace')
                          for suffix in ('.tsv', '.hocr') if base.with_suffix(suffix).is_file()}
        if made[0].returncode == 0 and '.tsv' in made[1]:
            result = made
        return made[0]
    finally:
        with _lock:
            if result is None:
                _calls.pop(key, None)
            else:
                _calls[key] = result
                while len(_calls) > KEPT:
                    oldest = next(iter(_calls))
                    if not isinstance(_calls[oldest], tuple):
                        break
                    del _calls[oldest]
        mine.set()


def share_calls(limit) -> None:
    """Put the shared call in the place of heocr's own. ``limit()`` gives the processors the reading may use."""
    from heocr.ocr import tesseract

    if getattr(tesseract._run, 'shared', False):
        return
    original = tesseract._run

    def _run(cmd, timeout):
        return _shared(original, limit, cmd, timeout)

    _run.shared = True
    tesseract._run = _run
