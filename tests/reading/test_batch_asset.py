import hashlib
import importlib.util
from pathlib import Path

import pytest


def test_batch_interface_preserves_graph_bytes_and_checks_both_pins(tmp_path, monkeypatch):
    script = Path(__file__).resolve().parents[2] / 'scripts' / 'get_models.py'
    spec = importlib.util.spec_from_file_location('get_models', script)
    models = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(models)

    def fixture(side):
        return b'graph payload'.join(bytes.fromhex(pair[side]) for pair in models._N2_INTERFACE)

    before, after = fixture(0), fixture(1)
    digest = lambda data: hashlib.sha256(data).hexdigest()
    pin = {'sha256': digest(before), 'batch_sha256': digest(after)}
    assert models._batch_bytes(before, pin) == after
    with pytest.raises(ValueError, match='source checksum'):
        models._batch_bytes(before + b'other bytes', pin)
    with pytest.raises(ValueError, match='batch checksum'):
        models._batch_bytes(before, {**pin, 'batch_sha256': pin['sha256']})

    target = tmp_path / 'n2.onnx'
    target.write_bytes(after)
    monkeypatch.setattr(models, 'download', lambda *args: pytest.fail('verified batch file already exists'))
    models._install_batched_n2(target, pin, None)
    assert target.read_bytes() == after
