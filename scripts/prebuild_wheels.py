#!/usr/bin/env python3
"""Wheels the app's build needs that PyPI does not have, into build/wheels (pyproject.toml's --find-links).

- proxy_tools (MIT), a pywebview dependency, publishes only an sdist, and Briefcase installs wheels only.
- heocr, only while tesseract/pins.json names it by ``commit`` (a version not on PyPI yet): the wheel is
  built here from that commit, with the model files heocr's own release build puts in it. Its version says so
  (``0.4.1+g5441d1e``), in the pins and in pyproject.toml, so that pip can't take a published wheel in its place. With a PyPI
  pin (``url`` and ``sha256``) nothing is built, and the release builds pass ``--release``, which refuses
  a commit pin unless --beta explicitly permits building the pinned source.
"""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SDIST_ONLY = ["proxy_tools==0.1.0"]
PIN = json.loads((ROOT / "tesseract" / "pins.json").read_text("utf-8"))["heocr_wheel"]


def build_heocr(out: Path) -> None:
    source = ROOT / "build" / "heocr-src"
    if source.exists():
        shutil.rmtree(source, onexc=lambda f, p, _: (Path(p).chmod(0o700), f(p)))
    source.mkdir(parents=True)
    if f"+g{PIN['commit'][:7]}" not in PIN["version"]:
        sys.exit(f"heocr pinned by commit needs a version of its own, such as 0.4.1+g{PIN['commit'][:7]}: "
                 "with a published version's number pip takes the published wheel")
    for command in (
        ["git", "init", "-q"],
        ["git", "fetch", "-q", "--depth", "1", "https://github.com/HeOCR/heocr", PIN["commit"]],
        ["git", "-c", "core.autocrlf=false", "checkout", "-q", "FETCH_HEAD"],
    ):
        subprocess.run(command, cwd=source, check=True)
    # Read in universal-newline mode so the patch works from a Windows checkout.
    patch = (ROOT / "tesseract" / "patches" / "heocr-n2-runtime.patch").read_text("utf-8")
    subprocess.run(["git", "apply", "--unidiff-zero", "-"], cwd=source, input=patch.encode("utf-8"), check=True)
    project = source / "pyproject.toml"
    project.write_text(re.sub(r'(?m)^version = ".*"$', f'version = "{PIN["version"]}"', project.read_text("utf-8"), count=1), "utf-8")
    for command in (
        [sys.executable, "scripts/fetch_models.py"],
        [sys.executable, "-m", "pip", "wheel", "--no-deps", "-w", str(out), "."],
    ):
        subprocess.run(command, cwd=source, check=True)


if __name__ == "__main__":
    out = ROOT / "build" / "wheels"
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("heocr-*.whl"):  # never an earlier build in place of PyPI's wheel
        old.unlink()
    if "commit" in PIN:
        if "--release" in sys.argv and "--beta" not in sys.argv:
            sys.exit(f"heocr {PIN['version']} is pinned by commit: pin the published wheel (url, sha256) in tesseract/pins.json first")
        build_heocr(out)
    subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-w", str(out), *SDIST_ONLY], check=True)
