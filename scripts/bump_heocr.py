"""Move the Proofreader to a newly published heocr release, as the next beta.

    python scripts/bump_heocr.py 0.4.9 [--wheel heocr-0.4.9-py3-none-any.whl]

It reads the wheel's URL and SHA-256 from PyPI and checks the wheel against them, then pins it and moves the app to
the next beta: 0.1.0-beta.N becomes beta.N+1 (Python 0.1.0bN+1) and the operating-system bundle version 0.1.M becomes
0.1.M+1, so Windows installs it over the previous beta. Use --keep-app-version when the beta and bundle versions
have already been set in a release preparation commit. It stops before writing anything when heocr's released
model table no longer matches the models pinned in tesseract/pins.json (heocr_models), which needs a person.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PINS = ROOT / "tesseract" / "pins.json"
UA = {"User-Agent": "research-crawler/1.0"}


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as response:
        return response.read()


def published_wheel(version: str, local: Path | None) -> tuple[str, str, bytes]:
    release = json.loads(fetch(f"https://pypi.org/pypi/heocr/{version}/json"))
    wheels = [f for f in release["urls"] if f["packagetype"] == "bdist_wheel"]
    if len(wheels) != 1:
        sys.exit(f"Expected one heocr {version} wheel on PyPI, found {len(wheels)}")
    url, digest = wheels[0]["url"], wheels[0]["digests"]["sha256"]
    data = local.read_bytes() if local else fetch(url)
    if hashlib.sha256(data).hexdigest() != digest:
        sys.exit(f"The heocr {version} wheel does not match PyPI's SHA-256 {digest}")
    return url, digest, data


def model_table(wheel: bytes) -> dict:
    """heocr's MODELS from the wheel's models.py, which uses only the standard library."""
    import importlib.util
    import io
    import tempfile
    import zipfile

    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "heocr_bump_models.py"
        source.write_bytes(zipfile.ZipFile(io.BytesIO(wheel)).read("heocr/models.py"))
        spec = importlib.util.spec_from_file_location("heocr_bump_models", source)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module.MODELS


def edited(path: Path, edits: list[tuple[str, str]]) -> tuple[Path, str]:
    text = path.read_text(encoding="utf-8")
    for old, new in edits:
        if old not in text:
            sys.exit(f"{path.relative_to(ROOT)}: did not find {old!r}; nothing was changed")
        text = text.replace(old, new)
    return path, text


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("version")
    parser.add_argument("--wheel", type=Path, help="the wheel, already downloaded (still checked against PyPI)")
    parser.add_argument("--keep-app-version", action="store_true",
                        help="keep the beta and bundle versions already set in the checkout")
    args = parser.parse_args()
    new = args.version
    pins = json.loads(PINS.read_text(encoding="utf-8"))
    old = pins["heocr_wheel"]["version"]
    if old == new:
        sys.exit(f"Already on heocr {new}")
    url, digest, wheel = published_wheel(new, args.wheel)

    table = model_table(wheel)
    for key, pin in pins["heocr_models"]["files"].items():
        released = table.get(pin["heocr_name"])
        if released is None or released.sha256 != pin["sha256"] or released.hf_revision != pin["revision"]:
            sys.exit(f"heocr {new} changes the model {pin['heocr_name']} ({key}) that tesseract/pins.json pins: update it by hand")

    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    beta = int(re.search(r'^version = "0\.1\.0b(\d+)"', project, re.M).group(1))
    bundle = re.search(r'^version = "(0\.1\.(\d+))"', project, re.M)
    next_beta = beta if args.keep_app_version else beta + 1
    next_bundle = bundle.group(1) if args.keep_app_version else f"0.1.{int(bundle.group(2)) + 1}"
    was = pins["heocr_wheel"].get("commit")  # pinned by commit until this version was published
    page = f"https://github.com/HeOCR/heocr/tree/{was}" if was else f"https://pypi.org/project/heocr/{old}/"
    pins["heocr_wheel"] = {"version": new, "url": url, "sha256": digest}

    files = [(PINS, json.dumps(pins, indent=2, ensure_ascii=False) + "\n")]
    files.append(edited(ROOT / "pyproject.toml", [
        (f'version = "0.1.0b{beta}"', f'version = "0.1.0b{next_beta}"'),
        (f'version = "{bundle.group(1)}"', f'version = "{next_bundle}"'),
        (f"heocr=={old}", f"heocr=={new}"),
    ]))
    files.append(edited(ROOT / "src" / "heocr_proofreader" / "__init__.py",
                        [(f'__version__ = "0.1.0-beta.{beta}"', f'__version__ = "0.1.0-beta.{next_beta}"')]))
    files.append(edited(ROOT / "THIRD_PARTY_LICENSES.md",
                        [(f"[`{old}`]({page})", f"[`{new}`](https://pypi.org/project/heocr/{new}/)")]))
    files.append(edited(ROOT / "docs" / "release.md", [
        (f"The current beta is `0.1.0-beta.{beta}`.", f"The current beta is `0.1.0-beta.{next_beta}`."),
        (f"the equivalent `0.1.0b{beta}`.", f"the equivalent `0.1.0b{next_beta}`."),
        (f"bundle version is `{bundle.group(1)}`", f"bundle version is `{next_bundle}`"),
    ]))
    changed = []
    for path, text in files:
        if path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
            changed.append(str(path.relative_to(ROOT)))
    print(f"heocr {old} -> {new}: wheel {digest}")
    print(f"Proofreader 0.1.0-beta.{next_beta} (0.1.0b{next_beta}), bundle version {next_bundle}")
    print("Changed: " + ", ".join(sorted(changed)))


if __name__ == "__main__":
    main()
