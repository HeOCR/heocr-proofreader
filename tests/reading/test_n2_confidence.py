from pathlib import Path
from threading import Event
from types import SimpleNamespace

from PIL import Image

from heocr_proofreader import reading
from heocr_proofreader.parts import PageJob


def test_confidence_follows_offsets_after_layout(tmp_path, monkeypatch):
    scan = tmp_path / 'scan.png'
    Image.new('RGB', (100, 100), 'white').save(scan)
    raw = SimpleNamespace(text='שלום  שלום עולם', bbox=(10, 10, 90, 30), words=[
        dict(text='שלום', start=6, end=10, confidence=64, letter_confidences=[99, 64, 98, 90],
             letter_margins=[92, 59, 89, 77], alternative='שלם'),
        dict(text='עולם', start=10, end=14, confidence=1),  # stale offsets
    ])
    doc = SimpleNamespace(pages=[SimpleNamespace(index=0, width=100, height=100, flags=[])],
                          blocks=[SimpleNamespace(page=0, lines=[raw])], text=raw.text)
    reader = reading.HeocrN2()
    monkeypatch.setattr(reader, '_read_document', lambda job, cancel: (doc, 'invented', False))
    result = reader.read(PageJob('p', scan, 'old'), Event())
    first, second, third = result.lines[0].words
    assert first.box and second.box and third.box
    assert first.sure is None and third.sure is None
    assert second.sure == .64 and second.letter_sure == (.99, .64, .98, .90)
    assert second.letter_margins == (92, 59, 89, 77) and second.alternative == 'שלם'


def test_n2_requests_scores_only_when_extract_supports_them(monkeypatch):
    import heocr

    monkeypatch.setattr(reading, '_n2_model', lambda: (Path('model.onnx'), 'model digest'))
    monkeypatch.setattr(reading, '_n2_runtime_available', lambda: True)
    job = PageJob('p', Path('scan.png'), 'old')

    def legacy(source, **options):
        assert 'crnn_word_confidence' not in options
        return SimpleNamespace(pages=[], name='legacy')

    def modern(source, *, crnn_word_confidence=False, **options):
        assert crnn_word_confidence
        return SimpleNamespace(pages=[], name='scored')

    for extract, expected in [(legacy, 'legacy'), (modern, 'scored')]:
        monkeypatch.setattr(heocr, 'extract', extract)
        assert reading.HeocrN2()._extract(job, 'invented').name == expected


def test_n2_stays_loaded_with_several_processors_and_other_models_are_left_alone(tmp_path, monkeypatch):
    import onnxruntime
    from heocr.ocr import crnn

    loads, sessions = [], []

    class Original:
        def __init__(self, model, sha256):
            loads.append(sha256)
            self.alphabet, self._session = ('א',), 'one processor'

    class Session:
        def __init__(self, data, *, sess_options, providers):
            assert data == b'invented weights' and providers == ['CPUExecutionProvider']
            sessions.append(sess_options.intra_op_num_threads)

    weights = tmp_path / 'n2.onnx'
    weights.write_bytes(b'invented weights')
    monkeypatch.setattr(crnn, 'CrnnReader', Original)
    monkeypatch.setattr(onnxruntime, 'InferenceSession', Session)
    monkeypatch.setattr(reading, '_n2_sessions', {})
    monkeypatch.setattr(reading, '_n2_threads', lambda: 3)

    reading._share_n2_session('n2')
    reading._share_n2_session('n2')
    first, second, other = crnn.CrnnReader(weights, 'n2'), crnn.CrnnReader(weights, 'n2'), crnn.CrnnReader(weights, 'other')
    assert loads == ['n2', 'other'] and sessions == [3]
    assert first._session is second._session and isinstance(first._session, Session)
    assert first.alphabet == ('א',) and other._session == 'one processor'

    reading._share_n2_session('another n2')
    assert crnn.CrnnReader.original is Original


def test_n2_session_takes_heocrs_reading_options(tmp_path, monkeypatch):
    """heocr 0.4.11 builds its line reader with keyword options (convention=...); the shared session must take them."""
    import onnxruntime
    from heocr.ocr import crnn

    loads = []

    class Original:
        def __init__(self, model, sha256, *, canonical_marks=False, convention=None, pointing_prior=None):
            loads.append((sha256, convention, pointing_prior))
            self.convention, self.pointing_prior, self._session = convention, pointing_prior, 'one processor'

    class Session:
        def __init__(self, data, *, sess_options, providers):
            pass

    weights = tmp_path / 'n2.onnx'
    weights.write_bytes(b'invented weights')
    monkeypatch.setattr(crnn, 'CrnnReader', Original)
    monkeypatch.setattr(onnxruntime, 'InferenceSession', Session)
    monkeypatch.setattr(reading, '_n2_sessions', {})
    monkeypatch.setattr(reading, '_n2_threads', lambda: 2)

    reading._share_n2_session('n2')
    plain, again = crnn.CrnnReader(weights, 'n2', convention=None), crnn.CrnnReader(weights, 'n2', convention=None)
    assert plain._session is again._session and isinstance(plain._session, Session)
    biblical = crnn.CrnnReader(weights, 'n2', convention='biblical')
    assert biblical.convention == 'biblical' and plain.convention is None
    unhashable = crnn.CrnnReader(weights, 'n2', pointing_prior=[])
    assert unhashable.pointing_prior == [] and unhashable._session == 'one processor'
    assert loads == [('n2', None, None), ('n2', 'biblical', None), ('n2', None, [])]


def test_n2_leaves_a_processor_to_the_ordinary_reader(monkeypatch):
    monkeypatch.setattr(reading.os, 'sched_getaffinity', lambda pid: set(range(8)), raising=False)
    for limit, threads in [('', 7), ('4', 3), ('1', 1), ('0', 7), ('many', 7), ('99', 7)]:
        monkeypatch.setenv('HEOCR_PROOFREADER_CPU_THREADS', limit)
        assert reading._n2_threads() == threads


def test_point_review_needs_a_true_flag_and_matching_text_and_span():
    from heocr_proofreader.model import Line, Word, dump, load

    text = 'שָׁם'
    words = [Word(text) for _ in range(5)]
    records = [dict(text=text, start=i * 5, end=i * 5 + 4, check_points=True) for i in range(5)]
    records[0]['start'] += 1
    records[2]['text'] = 'שֵׁם'
    records[3]['check_points'] = 1
    del records[4]['check_points']
    reading._attach_confidence(Line(words), SimpleNamespace(text=' '.join([text] * 5), words=records))
    assert [w.check_points for w in words] == [False, True, False, False, False]
    assert load(Word, dump(words[1])).check_points
    assert 'check_points' not in dump(words[0])
    assert not load(Word, {'text': text}).check_points


def test_pointed_scoring_needs_engine_support_and_a_verified_local_model(monkeypatch):
    import heocr
    from heocr import models
    from heocr.ocr import crnn

    def extract(source, *, crnn_word_confidence=False, **options):
        assert crnn_word_confidence
        return SimpleNamespace(pages=[], weights=(options['crnn_model'], options['crnn_sha256']))

    def read(kind):
        job = PageJob('p', Path('scan.png'), kind)
        return reading.HeocrN2()._extract(job, 'invented').weights

    standard = ('normal.onnx', 'stock')
    pointed = models.POINTED_LINE_READER
    monkeypatch.setattr(heocr, 'extract', extract)
    monkeypatch.setattr(reading, '_n2_model', lambda: (Path(standard[0]), standard[1]))
    monkeypatch.setattr(reading, '_n2_runtime_available', lambda: True)
    monkeypatch.setattr(reading, '_share_n2_session', lambda digest: None)
    monkeypatch.setattr(models, 'locate', lambda model: Path('pointed.onnx'))
    monkeypatch.delattr(crnn, '_REVIEW_READER', raising=False)
    assert read('pointed') == standard
    monkeypatch.setattr(crnn, '_REVIEW_READER', 'other', raising=False)
    assert read('pointed') == standard
    monkeypatch.setattr(crnn, '_REVIEW_READER', pointed.sha256)
    assert read('old') == standard
    assert read('pointed') == ('pointed.onnx', pointed.sha256)

    def missing(model):
        raise models.ModelError('no local weights')

    monkeypatch.setattr(models, 'locate', missing)
    assert read('pointed') == standard
