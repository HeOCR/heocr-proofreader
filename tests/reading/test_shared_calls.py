"""Tesseract calls that the two local readers have in common. The calls are made up: no Tesseract runs here."""
import subprocess
import threading
from pathlib import Path

import pytest

from heocr_proofreader.reading import _shared_calls as shared

HEADER = 'level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext'


@pytest.fixture(autouse=True)
def no_old_calls():
    shared._calls.clear()
    yield
    shared._calls.clear()


class Tesseract:
    """Reads each image file's own text, and numbers the images of a list, as Tesseract does."""

    def __init__(self, folder, code=0, wait=None):
        self.folder, self.code, self.wait, self.calls = folder, code, wait, []
        (folder / 'tessdata').mkdir(exist_ok=True)
        (folder / 'tessdata' / 'heb.traineddata').write_bytes(b'model')
        (folder / 'program').write_bytes(b'program')

    def command(self, name, *texts, psm='7'):
        place = self.folder / name
        place.mkdir()
        paths = []
        for i, text in enumerate(texts):
            paths.append(str(place / f'{i:03}.png'))
            Path(paths[-1]).write_text(text, encoding='utf-8')
        source = Path(paths[0])
        if len(paths) > 1:
            source = place / 'images.txt'
            source.write_text('\n'.join(paths) + '\n', encoding='utf-8')
        return [str(self.folder / 'program'), str(source), str(place / 'result'), '--tessdata-dir',
                str(self.folder / 'tessdata'), '-l', 'heb', '--psm', psm, '--dpi', '300', 'tsv']

    def __call__(self, cmd, timeout):
        source, base = Path(cmd[1]), Path(cmd[2])
        images = source.read_text(encoding='utf-8').splitlines() if source.suffix == '.txt' else [str(source)]
        self.calls.append(len(images))
        if self.wait:
            self.wait.wait(5)
        if not self.code:
            rows = [HEADER]
            for page, image in enumerate(images, 1):
                rows += [f'1\t{page}\t0\t0\t0\t0\t0\t0\t90\t40\t-1\t',
                         f'5\t{page}\t1\t1\t1\t1\t5\t5\t60\t30\t91\t{Path(image).read_text(encoding="utf-8")}']
            base.with_suffix('.tsv').write_text('\n'.join(rows) + '\n', encoding='utf-8')
        return subprocess.CompletedProcess(cmd, self.code, b'', b'')


def result(cmd):
    return Path(cmd[2]).with_suffix('.tsv').read_text(encoding='utf-8')


def test_the_second_reader_gets_the_first_ones_result(tmp_path):
    run = Tesseract(tmp_path)
    first, second, other = run.command('a', 'ים'), run.command('b', 'ים'), run.command('c', 'ים', psm='8')
    for cmd in (first, second, other):
        assert shared._shared(run, lambda: 4, cmd, 9).returncode == 0
    assert result(first) == result(second) and 'ים' in result(second)
    assert run.calls == [1, 1]  # Another option is another call.
    (tmp_path / 'tessdata' / 'heb.traineddata').write_bytes(b'another model')
    shared._shared(run, lambda: 4, run.command('d', 'ים'), 9)
    assert len(run.calls) == 3


def test_a_call_under_way_is_waited_for(tmp_path):
    run = Tesseract(tmp_path, wait=threading.Event())
    commands = [run.command(name, 'הר') for name in 'ab']
    threads = [threading.Thread(target=shared._shared, args=(run, lambda: 4, cmd, 9)) for cmd in commands]
    for thread in threads:
        thread.start()
    run.wait.set()
    for thread in threads:
        thread.join(5)
    assert run.calls == [1] and result(commands[0]) == result(commands[1])


def test_many_rows_go_to_several_processes_and_come_back_in_order(tmp_path):
    from heocr.ocr.tesseract import _parse_line_batch

    run, texts = Tesseract(tmp_path), [f'שורה{i}' for i in range(23)]
    cmd = run.command('a', *texts)
    assert shared._shared(run, lambda: 8, cmd, 9).returncode == 0
    assert sorted(run.calls) == [5, 6, 6, 6]
    assert [page.lines[0].text for page in _parse_line_batch(result(cmd), [(90, 40)] * 23)] == texts
    few = run.command('b', *texts[:7])
    shared._shared(run, lambda: 8, few, 9)
    one = run.command('c', *texts[:22])
    shared._shared(run, lambda: 2, one, 9)
    assert run.calls[-2:] == [7, 22]


def test_a_failure_is_not_kept(tmp_path):
    run = Tesseract(tmp_path, code=1)
    assert shared._shared(run, lambda: 8, run.command('a', *map(str, range(20))), 9).returncode == 1
    assert run.calls[-1] == 20 and not shared._calls  # The plain call has the last word.
    run.code = 0
    assert shared._shared(run, lambda: 8, run.command('b', *map(str, range(20))), 9).returncode == 0

    def broken(cmd, timeout):
        raise OSError('no process')
    with pytest.raises(OSError):
        shared._shared(broken, lambda: 8, run.command('c', 'x'), 9)
    assert len(shared._calls) == 1


def test_only_the_newest_calls_are_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(shared, 'KEPT', 3)
    run = Tesseract(tmp_path)
    for i in range(6):
        shared._shared(run, lambda: 4, run.command(str(i), str(i)), 9)
    assert len(shared._calls) == 3


def test_other_commands_pass_through():
    seen = []
    shared._shared(lambda cmd, timeout: seen.append(cmd), lambda: 4, ['tesseract', '--version'], 5)
    assert seen == [['tesseract', '--version']] and not shared._calls


def test_heocr_still_makes_its_calls_where_they_are_shared(tmp_path, monkeypatch):
    """The sharing replaces a private function of heocr. A version that works otherwise must not pass unnoticed (heocr#409)."""
    from heocr.ocr import tesseract
    from PIL import Image

    fake = Tesseract(tmp_path)
    seen = []

    def run(cmd, timeout):
        seen.append(cmd)
        source = Path(cmd[cmd.index('--tessdata-dir') - 2])
        pages = source.read_text(encoding='utf-8').splitlines() if source.suffix == '.txt' else [source]
        rows = [HEADER, *(f'1\t{i}\t0\t0\t0\t0\t0\t0\t90\t40\t-1\t' for i, _ in enumerate(pages, 1))]
        Path(cmd[cmd.index('--tessdata-dir') - 1]).with_suffix('.tsv').write_text('\n'.join(rows) + '\n', encoding='utf-8')
        return subprocess.CompletedProcess(cmd, 0, b'', b'')

    monkeypatch.setattr(tesseract, '_run', run)
    shared.share_calls(lambda: 1)
    assert tesseract._run.shared
    engine = tesseract.Tesseract(cmd=[str(fake.folder / 'program')], tessdata=fake.folder / 'tessdata', lang='heb', psm=3,
                                 version='5', executable_sha256='', models={})
    with Image.new('L', (90, 40), 255) as image:
        for _ in range(2):
            engine.recognize(image)
            engine.recognize_batch([image, image], 300, psm=7)
    assert len(seen) == 2 and all(cmd[-1] == 'tsv' for cmd in seen)
