#!/usr/bin/env python3
"""Run the packaged app in smoke mode on the fixtures and fail unless every one passes.

    python scripts/smoke_app.py macos              # build/…/HeOCR Proofreader.app
    python scripts/smoke_app.py macos-x86_64       # the same app's Intel slice, under Rosetta
    python scripts/smoke_app.py windows            # build/…/HeOCR Proofreader.exe
    python scripts/smoke_app.py windows-installed  # the MSI-installed HeOCR Proofreader.exe
    python scripts/smoke_app.py path/to/executable

The app reads ``tests/fixtures`` (invented text only) with its bundled Tesseract, exactly as
the window does, and writes ``smoke-report.json``. Then the window is loaded, but never shown.
Both runs get settings of their own and an empty library in a temporary folder: on a computer where
somebody works, their books and settings are never opened.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build" / "heocr_proofreader"


def executable(where: str) -> Path:
    if where in ("macos", "macos-x86_64"):
        return BUILD / "macos" / "app" / "HeOCR Proofreader.app" / "Contents" / "MacOS" / "HeOCR Proofreader"
    if where == "windows":
        return BUILD / "windows" / "app" / "src" / "HeOCR Proofreader.exe"
    if where == "windows-installed":
        roots = [os.environ.get("ProgramFiles", r"C:\Program Files"), os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")]
        for root in roots:
            for found in Path(root).glob("**/HeOCR Proofreader/HeOCR Proofreader.exe"):
                return found
        sys.exit(f"installed HeOCR Proofreader.exe not found under {roots}")
    return Path(where)


def main(where: str) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252; the report is Hebrew
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    exe = executable(where)
    if not exe.is_file():
        sys.exit(f"no app at {exe}")
    print("running", exe, flush=True)
    argv = ["arch", "-x86_64", str(exe)] if where == "macos-x86_64" else [str(exe)]
    with tempfile.TemporaryDirectory(prefix="heocr-smoke-", ignore_cleanup_errors=True) as work:
        return check(argv, where, Path(work))


def private(work: Path) -> dict[str, str]:
    """The environment of an app with its own settings and an empty library. The settings alone are not enough:
    without a library in them, the app opens the person's own, Documents/HeOCR Proofreader."""
    home, library = work / "home", work / "library"
    home.mkdir(exist_ok=True)
    library.mkdir(exist_ok=True)
    (home / "settings.json").write_text(json.dumps({"library": str(library)}), "utf-8")
    return dict(os.environ, HEOCR_PROOFREADER_HOME=str(home))


def check(argv: list[str], where: str, work: Path) -> int:
    shutil.copytree(ROOT / "tests" / "madeup", work / "fixtures")
    env = dict(private(work), HEOCR_PROOFREADER_SMOKE=str(work / "fixtures"))
    proc = subprocess.run(argv, env=env, timeout=900, capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(proc.stdout[-4000:], proc.stderr[-4000:], sep="\n")
    report_path = work / "fixtures" / "smoke-report.json"
    if not report_path.is_file():
        print(f"no smoke report; exit code {proc.returncode}")
        return 1
    report = json.loads(report_path.read_text("utf-8"))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    out = ROOT / "build" / f"smoke-report-{where if os.sep not in where else 'custom'}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    return 0 if report.get("ok") and proc.returncode == 0 and window_works(argv, work) else 1


def window_works(argv: list[str], work: Path) -> bool:
    """The window loads in the packaged app. It stays hidden and never comes to the front: somebody may be working here."""
    result = work / "window.json"
    env = dict(private(work), HEOCR_PROOFREADER_WINDOW_CHECK=str(result))
    proc = subprocess.run(argv, env=env, timeout=180, capture_output=True, text=True, encoding="utf-8", errors="replace")
    found = json.loads(result.read_text("utf-8")) if result.is_file() else {"ok": False, "problem": f"no result, exit code {proc.returncode}: {proc.stderr[-600:]}"}
    if (books := found.get("page", {}).get("books")) and books > 0:  # and their titles are not printed
        found = {"ok": False, "problem": f"the window lists {books} books, but this test's library is empty"}
    print("window:", json.dumps(found, ensure_ascii=False))
    return bool(found["ok"]) and proc.returncode == 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "macos"))
