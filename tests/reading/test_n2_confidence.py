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
        return 'legacy'

    def modern(source, *, crnn_word_confidence=False, **options):
        assert crnn_word_confidence
        return 'scored'

    for extract, expected in [(legacy, 'legacy'), (modern, 'scored')]:
        monkeypatch.setattr(heocr, 'extract', extract)
        assert reading.HeocrN2()._extract(job, 'invented') == expected


def test_n2_uses_the_cpu_budget_and_batches_only_equal_widths(monkeypatch):
    import heocr

    monkeypatch.setattr(reading.os, 'sched_getaffinity', lambda pid: set(range(16)), raising=False)
    monkeypatch.delenv('HEOCR_PROOFREADER_CPU_THREADS', raising=False)
    assert reading._n2_threads() == 15
    monkeypatch.setenv('HEOCR_PROOFREADER_CPU_THREADS', '4')

    def extract(source, *, crnn_threads, crnn_exact_widths, **options):
        assert crnn_threads == 3
        assert crnn_exact_widths
        return 'read'

    monkeypatch.setattr(heocr, 'extract', extract)
    monkeypatch.setattr(reading, '_n2_model', lambda: (Path('model.onnx'), 'model digest'))
    monkeypatch.setattr(reading, '_n2_runtime_available', lambda: True)
    assert reading.HeocrN2()._extract(PageJob('p', Path('scan.png'), 'old'), 'invented') == 'read'
