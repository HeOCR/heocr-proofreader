#!/usr/bin/env python3
"""Put the built Tesseract and its models into ``src/heocr_proofreader/resources`` before Briefcase.

    # macOS: both architectures become one universal binary
    python scripts/assemble_resources.py build/tess/macos-arm64 build/tess/macos-x86_64
    # Windows
    python scripts/assemble_resources.py build/tess/windows-x64

It also fetches the two models (``heb`` from tessdata_best 4.1.0, ``eng`` from tessdata_fast
4.1.0) and checks their sha256 against ``tesseract/pins.json``. The resources folder is generated,
never committed.

``--models`` also bundles HeOCR's four released models (``heocr_models`` in the pins: Hugging Face
files at pinned revisions, each with its NOTICE and LICENSE, every file checked by sha256) into
``resources/models``, which turns on the app's model menu (docs/plan-models.md).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from get_models import PINS, RESOURCES, ROOT, download, install_models, sha256

CACHE = ROOT / "build" / "tessdata-cache"


def model(name: str, pin: dict) -> Path:
    return download(CACHE / name, pin)


def heocr_model_table() -> dict:
    """heocr's released-model table (``heocr.models.MODELS``) from the heocr wheel the app ships.

    That is the pinned PyPI wheel, checked against the sha256 in the pins, or, for a version pinned by
    commit, the one scripts/prebuild_wheels.py built (run it first). It must be the version the desktop app requires.
    heocr's models.py uses only the standard library, so it is loaded on its own, without installing heocr
    into the build job."""
    import importlib.util
    import re
    import zipfile

    pin = PINS["heocr_wheel"]
    project = (ROOT / "pyproject.toml").read_text("utf-8")
    required = set(re.findall(r'"heocr==([^"]+)"', project))
    if required != {pin["version"]}:
        sys.exit(f"pyproject.toml requires heocr {sorted(required)}; pins.json heocr_wheel is {pin['version']}")
    name = f"heocr-{pin['version']}-py3-none-any.whl"
    wheel = ROOT / "build" / "wheels" / name if "commit" in pin else model(name, pin)
    if not wheel.is_file():
        sys.exit(f"{wheel} is missing: run scripts/prebuild_wheels.py first")
    CACHE.mkdir(parents=True, exist_ok=True)
    source = CACHE / f"heocr-models-{sha256(wheel)[:16]}.py"
    with zipfile.ZipFile(wheel) as archive:
        source.write_bytes(archive.read("heocr/models.py"))
    spec = importlib.util.spec_from_file_location("heocr_pinned_models", source)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up while the class is built
    spec.loader.exec_module(module)
    return module.MODELS


def check_heocr_pins() -> dict:
    """The app's model pins must be heocr's own: heocr checks each file's sha256 when it loads it."""
    MODELS = heocr_model_table()
    for key, pin in PINS["heocr_models"]["files"].items():
        released = MODELS.get(pin["heocr_name"])
        if released is None or released.sha256 != pin["sha256"] or released.hf_revision != pin["revision"]:
            sys.exit(f"pins.json heocr_models.{key} differs from heocr's {pin['heocr_name']}")
    return MODELS


def main(dirs: list[str]) -> None:
    with_models = "--models" in dirs
    builds = [Path(d).resolve() for d in dirs if d != "--models"]
    if not builds:
        sys.exit(__doc__)
    resources = RESOURCES
    if resources.exists():
        shutil.rmtree(resources)
    resources.mkdir(parents=True)
    (resources / "tessdata").mkdir()
    windows = (builds[0] / "tesseract.exe").is_file()
    exe = "tesseract.exe" if windows else "tesseract"
    (resources / "tesseract").mkdir()
    target = resources / "tesseract" / exe
    if len(builds) > 1:
        subprocess.run(["lipo", "-create", *[str(b / exe) for b in builds], "-output", str(target)], check=True)
        subprocess.run(["lipo", "-info", str(target)], check=True)
    else:
        shutil.copy2(builds[0] / exe, target)
    target.chmod(0o755)
    # The pinned heocr invokes Tesseract with the TSV output config. The other
    # CLI presets are for tools and output formats the app never invokes.
    configs = resources / "tessdata" / "configs"
    configs.mkdir()
    shutil.copy2(builds[0] / "configs" / "tsv", configs / "tsv")
    for name, pin in PINS["tessdata"]["files"].items():
        shutil.copy2(model(name, pin), resources / "tessdata" / name)
    shutil.copytree(builds[0] / "licenses", resources / "licenses")
    # Licence texts the bundled wheels do not carry themselves (third_party/<name>/).
    for folder in sorted((ROOT / "third_party").iterdir()):
        for text in sorted(folder.glob("*.txt")):
            shutil.copy2(text, resources / "licenses" / f"{folder.name}-{text.name}")
    info = [json.loads((b / "BUILD_INFO.json").read_text("utf-8")) for b in builds]
    (resources / "BUILD_INFO.json").write_text(json.dumps({"tesseract_builds": info, "tessdata": PINS["tessdata"]}, indent=2) + "\n", "utf-8")
    if with_models:
        table = check_heocr_pins()
        bundled = frozenset(name for name, released in table.items() if released.bundled)
        install_models(resources, cache=CACHE, bundled=bundled)
    for name in ("LICENSE", "NOTICE", "NOTICE-scan2word.md", "THIRD_PARTY_LICENSES.md"):
        shutil.copy2(ROOT / name, resources / name)
    print("resources ready:", sorted(str(p.relative_to(resources)) for p in resources.rglob("*") if p.is_file() and "configs" not in p.parts and "licenses" not in p.parts), "executable:", target)


if __name__ == "__main__":
    main(sys.argv[1:])
