import hashlib
import importlib.util
import io
import json
from pathlib import Path

import pytest


spec = importlib.util.spec_from_file_location(
    'get_models', Path(__file__).resolve().parents[2] / 'scripts' / 'get_models.py'
)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


def test_bad_download_does_not_replace_the_existing_file(tmp_path, monkeypatch):
    target = tmp_path / 'invented.onnx'
    target.write_bytes(b'previous contents')
    pin = {'url': 'https://example.invalid/weights', 'sha256': hashlib.sha256(b'pinned contents').hexdigest()}
    monkeypatch.setattr(installer.urllib.request, 'urlopen', lambda *args, **kwargs: io.BytesIO(b'wrong contents'))

    with pytest.raises(ValueError, match='SHA-256 mismatch'):
        installer.download(target, pin)

    assert target.read_bytes() == b'previous contents'
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize('n2_public', [False, True])
def test_installer_adds_neural_model_only_with_a_public_pin(tmp_path, monkeypatch, capsys, n2_public):
    weights = b'invented weights'
    pin = {'url': 'https://example.invalid/weights', 'sha256': hashlib.sha256(weights).hexdigest()}
    n2 = dict(pin, notice=pin, license=pin, credits=pin) if n2_public else {'url': '', 'sha256': ''}
    profile = dict(pin, heocr_name='invented_model', notice=pin, license=pin)
    monkeypatch.setitem(installer.PINS, 'heocr_models', {'files': {'modern': profile}, 'n2': n2})
    monkeypatch.setattr(installer.urllib.request, 'urlopen', lambda *args, **kwargs: io.BytesIO(weights))
    installer.install_models(tmp_path)
    models = tmp_path / 'models'

    assert (models / 'invented_model.traineddata').read_bytes() == weights
    assert json.loads((models / 'models.json').read_text(encoding='utf-8'))['n2'] == n2
    assert (models / 'n2.onnx').is_file() == n2_public
    for part in ('NOTICE', 'LICENSE', 'CREDITS'):
        assert (tmp_path / 'licenses' / f'heocr-model-n2-{part}.txt').is_file() == n2_public
    assert ('awaiting public release' in capsys.readouterr().out) == (not n2_public)


def test_neural_selector_uses_one_verified_slot_and_shows_the_selected_credits(tmp_path, monkeypatch):
    def pin(name):
        return {'url': f'https://example.invalid/{name}', 'sha256': hashlib.sha256(name.encode()).hexdigest()}

    parts = ('credits', 'license', 'notice')
    n2 = {**pin('n2'), **{part: pin(f'n2-{part}') for part in parts}}
    o1 = {**pin('o1'), **{part: pin(f'o1-{part}') for part in parts}}
    pins = {'files': {}, 'neural_reader': 'o1', 'n2': n2, 'o1': o1}
    monkeypatch.setitem(installer.PINS, 'heocr_models', pins)
    monkeypatch.setattr(installer.urllib.request, 'urlopen', lambda url, **kw: io.BytesIO(url.rsplit('/', 1)[-1].encode()))
    installer.install_models(tmp_path)
    slot = tmp_path / 'models' / 'n2.onnx'
    manifest = slot.with_name('models.json')
    assert slot.read_bytes() == b'o1'
    assert json.loads(manifest.read_text())['n2'] == o1
    assert {p.name: p.read_text() for p in (tmp_path / 'licenses').iterdir()} == {
        f'heocr-model-o1-{part.upper()}.txt': f'o1-{part}' for part in parts
    }

    pins['neural_reader'] = 'n2'
    installer.install_models(tmp_path)
    assert slot.read_bytes() == b'n2'
    assert json.loads(manifest.read_text())['n2'] == n2
    assert {p.name: p.read_text() for p in (tmp_path / 'licenses').iterdir()} == {
        f'heocr-model-n2-{part.upper()}.txt': f'n2-{part}' for part in parts
    }
