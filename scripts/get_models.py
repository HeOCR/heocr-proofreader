#!/usr/bin/env python3
"""Install the pinned HeOCR models for offline reading from a checkout."""

from __future__ import annotations

import hashlib
import json
import shutil
import urllib.request
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parent.parent
RESOURCES = ROOT / "src" / "heocr_proofreader" / "resources"
PINS = json.loads((ROOT / "tesseract" / "pins.json").read_text(encoding="utf-8"))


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

    selected = pins.get("neural_reader", "n2")
    if selected not in ("n2", "o1"):
        raise ValueError(f"Unknown neural reader pin: {selected}")
    pin = pins[selected]
    slot = models / "n2.onnx"
    available = bool(pin["url"] and pin["sha256"])
    if available:
        install(slot, pin)
    else:
        slot.unlink(missing_ok=True)
        print(f"heocr-{selected} is awaiting public release. The four print models can be used offline.")
    other = "o1" if selected == "n2" else "n2"
    for part in ("license", "notice", "credits"):
        (licenses / f"heocr-model-{other}-{part.upper()}.txt").unlink(missing_ok=True)
        target = licenses / f"heocr-model-{selected}-{part.upper()}.txt"
        if available:
            install(target, pin[part])
        else:
            target.unlink(missing_ok=True)
    # Both models use the same application reader and offline resource slot.
    manifest = {**pins, "n2": pin}
    (models / "models.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    install_models(RESOURCES)
