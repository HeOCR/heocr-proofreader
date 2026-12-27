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


def test_n2_requires_verified_model(tmp_path, monkeypatch):
    import hashlib
    monkeypatch.delenv('HEOCR_PROOFREADER_DEV_N2', raising=False)
    monkeypatch.setattr(reading, 'RESOURCES', tmp_path)
    model_dir = tmp_path / 'models'
    model_dir.mkdir()
    model = model_dir / 'n2.onnx'
    model.write_bytes(b'invented model')
    reader = reading.HeocrN2()
    assert reader.ready() == 'no_model'
    digest = hashlib.sha256(model.read_bytes()).hexdigest()
    (model_dir / 'models.json').write_text(json.dumps({'files': {'n2': {'sha256': digest}}}), encoding='utf-8')
    monkeypatch.setattr(reading, 'tesseract', lambda: 'tesseract')
    monkeypatch.setattr(reading, '_n2_runtime_available', lambda: True)
    assert reader.ready() == ''
    with monkeypatch.context() as patch:
        def unexpected_hash():
            raise AssertionError('unchanged model was hashed again')
        patch.setattr(reading.hashlib, 'sha256', unexpected_hash)
        assert reader.ready() == ''
        assert reading.HeocrN2().ready() == ''
    model.write_bytes(b'changed model')
    assert reader.ready() == 'no_model'
    updated = hashlib.sha256(model.read_bytes()).hexdigest()
    (model_dir / 'models.json').write_text(json.dumps({'files': {'n2': {'sha256': updated}}}), encoding='utf-8')
    assert reader.ready() == ''
    monkeypatch.setenv('HEOCR_PROOFREADER_DEV_N2', str(model))
    assert reader.ready() == ''


def test_n2_requires_the_new_heocr_crnn_runtime(monkeypatch):
    from heocr.ocr import crnn

    monkeypatch.setattr(reading, '_n2_model', lambda: (Path('n2.onnx'), 'invented digest'))
    monkeypatch.setattr(reading, 'tesseract', lambda: 'tesseract')
    monkeypatch.setattr(reading.importlib.util, 'find_spec', lambda name: True)
    try:
        monkeypatch.delattr(crnn, 'logical_with_order', raising=False)
        reading._n2_runtime_available.cache_clear()
        assert reading.HeocrN2().ready() == 'no_model'
        monkeypatch.setattr(crnn, 'logical_with_order', lambda text: (text, list(range(len(text)))), raising=False)
        reading._n2_runtime_available.cache_clear()
        assert reading.HeocrN2().ready() == ''
    finally:
        reading._n2_runtime_available.cache_clear()


def test_model_selection_and_faithful_text(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import heocr

    calls = []

    def extract(*args, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(flags=[], pages=[])

    monkeypatch.setattr(heocr, 'extract', extract)
    for kind in ('modern', 'old', 'pointed', 'unknown'):
        reading.Heocr()._read_document(PageJob('p', tmp_path / 'scan.jpg', kind), threading.Event())
    assert [call['ocr_model'] for call in calls] == ['modern-documents', 'old-print', 'pointed', 'modern-literature']
    assert all(call['repairs'] is False for call in calls)


def test_missing_requested_model_still_produces_a_noticed_reading(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import heocr

    called = []

    def extract(*args, ocr_model, **kwargs):
        called.append(ocr_model)
        if ocr_model == 'modern-literature':
            return SimpleNamespace(flags=[], pages=[SimpleNamespace(flags=['route_unavailable'])])
        line = SimpleNamespace(text='הסירה שבה', bbox=(10, 10, 90, 20))
        page = SimpleNamespace(flags=[], width=100, height=140, index=0)
        return SimpleNamespace(flags=[], pages=[page], blocks=[SimpleNamespace(page=0, lines=[line])],
                               text=line.text)

    monkeypatch.setattr(heocr, 'extract', extract)
    scan = tmp_path / 'scan.jpg'
    with Image.new('L', (100, 140), 'white') as image:
        image.save(scan)
    result = reading.Heocr().read(PageJob('p', scan), threading.Event())

    assert called == ['modern-literature', 'modern-documents']
    assert (result.status, result.reason, result.text) == ('ok', 'model_fallback', 'הסירה שבה')
    assert 'modern-documents' in result.version


def test_real_heocr_word_places(tmp_path, monkeypatch):
    import shutil
    import pytest
    pytest.importorskip('heocr')
    tesseract = shutil.which('tesseract')
    if not tesseract:
        pytest.skip('Tesseract is not installed')
    monkeypatch.setenv('HEOCR_PROOFREADER_DEV_TESSERACT', tesseract)
    truth = json.loads((MADEUP / 'truth.json').read_text('utf-8'))
    store = intake.create_book([MADEUP / 'scans'], tmp_path)
    correct = measured = 0
    for page in store.book().pages:
        result = reading.Heocr().read(PageJob(page, intake.prepare_scan(store, page), 'modern'), threading.Event())
        assert result.status == 'ok'
        assert result.text
        for line, expected in zip(result.lines, truth[page]):
            for word, true_word in zip(line.words, expected['words']):
                if word.text != true_word['text'] or word.box is None:
                    continue
                a, b = word.box, true_word['box']
                overlap = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
                correct += overlap >= .5 * (b[2] - b[0]) * (b[3] - b[1])
                measured += 1
    assert measured >= 30
    assert correct / measured >= .95


def test_unreadable_page_is_not_a_bug(tmp_path, monkeypatch):
    def missing(*args):
        raise OSError('unreadable page')
    monkeypatch.setattr(reading.Heocr, '_extract', missing)
    result = reading.Heocr().read(PageJob('p', tmp_path / 'missing.jpg'), threading.Event())
    assert (result.status, result.reason) == ('failed', 'unreadable')


def test_the_ordinary_reading_decides_about_columns(monkeypatch, tmp_path):
    """Where heocr used its photo reader, the ordinary reading replaces it when only one of the two sees lines side by side."""
    from types import SimpleNamespace as N
    import heocr

    def document(columns, photo):
        boxes = [(x, 100 + 30 * y, x + 350, 120 + 30 * y) for x in ((50, 550) if columns else (50,)) for y in range(8)]
        return N(pages=[N(index=0, width=1000, height=500, flags=['ocr_photo_pieces'] if photo else [])],
                 blocks=[N(page=0, lines=[N(bbox=box) for box in boxes])])

    scan = tmp_path / 'scan.png'  # White: nothing on it speaks against columns.
    Image.new('L', (1000, 500), 236).save(scan)
    for photo_columns, ordinary_columns in ((False, True), (True, False), (True, True), (False, False)):
        photo, ordinary = document(photo_columns, True), document(ordinary_columns, False)
        monkeypatch.setattr(heocr, 'extract', lambda *a, ocr_photo_pieces=True, **k: photo if ocr_photo_pieces else ordinary)
        found = reading.Heocr()._extract(PageJob('p', scan), 'old-print')
        assert found is (ordinary if photo_columns != ordinary_columns else photo)

    plain, asked = document(True, False), []
    monkeypatch.setattr(heocr, 'extract', lambda *a, **k: asked.append(k) or plain)
    assert reading.Heocr()._extract(PageJob('p', scan), 'old-print') is plain and len(asked) == 1


def test_rows_that_the_photo_reader_joined_are_read_apart(monkeypatch, tmp_path):
    """The words of a drawing were joined to the rows beside it, in both readers. A word parted from its row by a space is not that."""
    from types import SimpleNamespace as N
    import heocr

    def document(rows, photo):
        return N(pages=[N(index=0, width=1000, height=900, flags=['ocr_photo_pieces'] if photo else [])],
                 blocks=[N(page=0, lines=[N(bbox=box) for box in rows])])

    scan, model = tmp_path / 'scan.png', tmp_path / 'model.onnx'
    Image.new('L', (1000, 900), 236).save(scan)
    monkeypatch.setattr(reading, '_n2_model', lambda: (model, '0' * 64))
    monkeypatch.setattr(reading, '_n2_runtime_available', lambda: True)
    monkeypatch.setattr(reading, '_share_n2_session', lambda digest: None)
    left, right = ([(x, 100 + 30 * y, x + 250, 120 + 30 * y) for y in range(20)] for x in (50, 700))
    for at, white, apart in ((330, 30, True), (308, 8, False)):
        labels = [(at, 100 + 30 * y, at + 80, 120 + 30 * y) for y in (4, 9, 14)]
        joined = [(50, y0, x1, y1) for _, y0, x1, y1 in labels]
        photo = document([*(row for row in left if row[1] not in [y0 for _, y0, *_ in labels]), *joined, *right], True)
        ordinary = document([*left, *labels, *right], False)
        monkeypatch.setattr(heocr, 'extract', lambda *a, ocr_photo_pieces=True, **k: photo if ocr_photo_pieces else ordinary)
        for reader in (reading.Heocr(), reading.HeocrN2()):
            assert reader._extract(PageJob('p', scan), 'modern-documents') is (ordinary if apart else photo)


def test_a_page_of_plain_prose_is_read_once(monkeypatch, tmp_path):
    """The second reading only tells about columns. Two columns that the photo reader ran together still get it."""
    from random import Random
    from types import SimpleNamespace as N
    from PIL import ImageDraw
    import heocr

    for gutter, readings in ((False, 1), (True, 2)):
        rng = Random(5)
        with Image.new('L', (1000, 600), 236) as image:
            draw = ImageDraw.Draw(image)
            for y in range(14):
                x = 60
                while x < 930:
                    end = x + rng.randint(40, 120)
                    if gutter and x < 520 < end + 15:
                        x = 530
                        continue
                    draw.rectangle((x, 40 + 36 * y, min(end, 940), 60 + 36 * y), fill=20)
                    x = end + 15
            image.save(tmp_path / 'scan.png')
        boxes = [(55, 36 + 36 * y, 945, 64 + 36 * y) for y in range(14)]
        document = N(pages=[N(index=0, width=1000, height=600, flags=['ocr_photo_pieces'])],
                     blocks=[N(page=0, lines=[N(bbox=box) for box in boxes])])
        asked = []
        monkeypatch.setattr(heocr, 'extract', lambda *a, **k: asked.append(k) or document)
        assert reading.Heocr()._extract(PageJob('p', tmp_path / 'scan.png'), 'old-print') is document
        assert len(asked) == readings


def test_the_ordinary_reader_never_uses_the_line_reader(monkeypatch, tmp_path):
    """n2 reads whole rows already, and two such readers hide each other's mistakes. Issue #107: nor may it read an old or pointed book."""
    from types import SimpleNamespace as N
    import heocr

    scan = tmp_path / 'scan.png'
    Image.new('L', (400, 200), 236).save(scan)
    page = N(pages=[N(index=0, width=400, height=200, flags=[])], blocks=[])
    asked = []

    def extract(path, *, ocr_line_reader=True, **k):
        asked.append(ocr_line_reader)
        return page

    monkeypatch.setattr(heocr, 'extract', extract)
    for kind in ('modern', 'old', 'pointed', 'unknown'):
        asked.clear()
        reading.Heocr()._extract(PageJob('p', scan, print=kind), reading.PRINT_MODELS[kind])
        assert asked and not any(asked), kind

    asked.clear()
    monkeypatch.setattr(heocr, 'extract', lambda path, **k: asked.append(k) or page)  # An older heocr: no such option.
    reading.Heocr()._extract(PageJob('p', scan, print='old'), 'old-print')
    assert asked and 'ocr_line_reader' not in asked[0]
