#!/usr/bin/env python3
"""Install the pinned HeOCR models for offline reading from a checkout."""

from __future__ import annotations

import hashlib
import json
import shutil
import urllib.request
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

ROOT = Path(__file__).resolve().parent.parent
RESOURCES = ROOT / "src" / "heocr_proofreader" / "resources"
PINS = json.loads((ROOT / "tesseract" / "pins.json").read_text(encoding="utf-8"))

# Batch axis in the public n2 input and output ValueInfo records. The graph's
# length grows by ten bytes. Its operators and all 116 initializers are unchanged.
_N2_INTERFACE = (
    ("3a9193961d", "3a9b93961d"),
    ("5a240a05696d616765121b0a19080112150a0208010a0208010a0208300a0712057769647468",
     "5a290a05696d61676512200a1e0801121a0a07120562617463680a0208010a0208300a0712057769647468"),
    ("62230a066c6f6769747312190a17080112130a0208010a0812066672616d65730a0308a201",
     "62280a066c6f67697473121e0a1c080112180a07120562617463680a0812066672616d65730a0308a201"),
)


def sha256(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def download(target: Path, pin: dict) -> Path:
    """Publish only a complete file whose SHA-256 matches the pin."""
    if target.is_file() and sha256(target) == pin["sha256"]:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = None
    try:
        print("fetch", pin["url"], flush=True)
        with NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as output:
            partial = Path(output.name)
            with urllib.request.urlopen(pin["url"], timeout=120) as source:  # pinned HTTPS
                shutil.copyfileobj(source, output)
        if sha256(partial) != pin["sha256"]:
            raise ValueError(f"SHA-256 mismatch for {target.name}")
        partial.replace(target)
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)
    return target


def _batch_bytes(data: bytes, pin: dict) -> bytes:
    if hashlib.sha256(data).hexdigest() != pin['sha256']:
        raise ValueError('n2 source checksum differs from its pin')
    for fixed, dynamic in _N2_INTERFACE:
        before, after = bytes.fromhex(fixed), bytes.fromhex(dynamic)
        if data.count(before) != 1:
            raise ValueError('n2 batch interface differs from the pinned graph')
        data = data.replace(before, after, 1)
    if hashlib.sha256(data).hexdigest() != pin['batch_sha256']:
        raise ValueError('n2 batch checksum differs from its pin')
    return data


def _install_batched_n2(target: Path, pin: dict, cache: Path | None) -> None:
    if target.is_file() and sha256(target) == pin['batch_sha256']:
        return
    with TemporaryDirectory(prefix='heocr-n2-', dir=target.parent) as directory:
        work = Path(directory)
        source = download((cache or work) / 'n2.onnx', pin)
        candidate = work / 'batch.onnx'
        candidate.write_bytes(_batch_bytes(source.read_bytes(), pin))
        candidate.replace(target)


def install_models(resources: Path, *, cache: Path | None = None, bundled: frozenset[str] = frozenset()) -> None:
    """Install the models and their notices for both setup and packaging."""
    pins = PINS["heocr_models"]
    models, licenses = resources / "models", resources / "licenses"
    models.mkdir(parents=True, exist_ok=True)
    licenses.mkdir(parents=True, exist_ok=True)

    def install(target: Path, pin: dict) -> None:
        if cache is None:
            download(target, pin)
        else:
            shutil.copy2(download(cache / target.name, pin), target)

    for key, pin in pins["files"].items():
        name = pin["heocr_name"]
        if name not in bundled:
            install(models / f"{name}.traineddata", pin)
        for part in ("notice", "license"):
            install(licenses / f"heocr-model-{key}-{part.upper()}.txt", pin[part])

    n2 = pins["n2"]
    if n2["url"] and n2["sha256"]:
        if n2.get('batch_wheel') == PINS['heocr_wheel']['version']:
            _install_batched_n2(models / 'n2.onnx', n2, cache)
            pins = {**pins, 'n2': {**n2, 'source_sha256': n2['sha256'], 'sha256': n2['batch_sha256']}}
        else:
            install(models / "n2.onnx", n2)
        for part in ("notice", "license", "credits"):
            install(licenses / f"heocr-model-n2-{part.upper()}.txt", n2[part])
    else:
        print("heocr-n2 is awaiting public release. The four print models can be used offline.")
    (models / "models.json").write_text(json.dumps(pins, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    install_models(RESOURCES)
