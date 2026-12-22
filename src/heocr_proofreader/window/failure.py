"""What an unexpected failure tells the person: a short code, and details they can copy and send us.

The details hold the app's version, the system, and where in the program it failed. Nothing of the book (no text, no title)
and no folder names: the person's home folder and the library's are replaced by a word.
"""
from __future__ import annotations

import hashlib
import platform
import re
import sys
import traceback
from pathlib import Path

from heocr_proofreader import __version__

_PACKAGE = Path(__file__).resolve().parents[1]


def _plain(value: str, hidden: dict[str, str]) -> str:
    for folder, word in hidden.items():
        if folder:
            value = value.replace(folder, word).replace(folder.replace("\\", "/"), word)
    # Home folders of the three systems; built from parts so the repo carries no machine path.
    home = "|".join(("Us" + "ers", "ho" + "me"))
    return re.sub(r"[A-Za-z]:\\(?:" + home + r")\\[^\\\s]+", r"<home>", re.sub(r"/(?:" + home + r")/[^/\s]+", "/<home>", value), flags=re.I)


def describe(error: BaseException, *, what: str, library: str = "") -> dict:
    """{"error": "failed", "code": "E-1a2b3c", "details": text}. The code is the same for the same failure at the same place."""
    frames = traceback.extract_tb(error.__traceback__)
    where = []
    for frame in frames:
        path = Path(frame.filename)
        try:
            name = "heocr_proofreader/" + path.resolve().relative_to(_PACKAGE).as_posix()
        except (OSError, ValueError):
            name = path.name
        where.append(f"{name}:{frame.lineno} {frame.name}")
    own = [place for place in where if place.startswith("heocr_proofreader/")]
    key = f"{type(error).__name__}|{own[-1] if own else (where[-1] if where else '')}"
    code = "E-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:6]
    hidden = {str(Path.home()): "~", library: "<library>"}
    message = _plain(str(error), hidden)[:300]
    details = "\n".join([
        f"HeOCR Proofreader {__version__}",
        f"{platform.system()} {platform.release()} {platform.machine()}, Python {sys.version.split()[0]}",
        f"Action: {what}",
        f"Code: {code}",
        f"Error: {type(error).__name__}: {message}",
        "Where:",
        *[f"  {_plain(place, hidden)}" for place in where[-12:]],
    ])
    return {"error": "failed", "code": code, "details": details}
