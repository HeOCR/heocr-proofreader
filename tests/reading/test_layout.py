import json
import threading
import time
from pathlib import Path

from PIL import Image

from heocr_proofreader import intake, reading
from heocr_proofreader.model import Line, Word
from heocr_proofreader.parts import PageJob

MADEUP = Path(__file__).parents[1] / 'madeup'


def test_truth_layout(tmp_path):
    truth = json.loads((MADEUP / 'truth.json').read_text('utf-8'))
    store = intake.create_book([MADEUP / 'scans'], tmp_path)
    for page in store.book().pages:
        lines = [Line([Word(w['text']) for w in item['words']], box=tuple(item['box'])) for item in truth[page]]
        with Image.open(intake.prepare_scan(store, page)) as image:
            reading.layout(lines, image)
        assert [line.kind for line in lines] == [item['kind'] for item in truth[page]]
        assert [line.paragraph for line in lines] == [item['paragraph'] for item in truth[page]]
        assert [line.note for line in lines] == [item['note'] for item in truth[page]]
        for line, expected in zip(lines, truth[page]):
            assert [w.text for w in line.words] == [w['text'] for w in expected['words']]
            for word, expected_word in zip(line.words, expected['words']):
                a, b = word.box, expected_word['box']
                overlap = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
                assert overlap >= .5 * (b[2] - b[0]) * (b[3] - b[1])


def test_cancel_during_read(tmp_path, monkeypatch):
    def slow(*args):
        time.sleep(2)
    monkeypatch.setattr(reading.Heocr, '_extract', slow)
    cancel = threading.Event()
    threading.Timer(.1, cancel.set).start()
    start = time.monotonic()
    result = reading.Heocr().read(PageJob('p', tmp_path / 'scan.jpg'), cancel)
    assert result.status == 'failed'
    assert time.monotonic() - start < 1
