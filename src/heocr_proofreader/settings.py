"""What belongs to the person and not to a book: ``settings.json`` in the system's folder for the app's own files.

API keys are never here: they are in the system's keychain (``services``)."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from heocr_proofreader.model import dump, load


def app_folder() -> Path:
    """The app's own files. ``HEOCR_PROOFREADER_HOME`` puts them elsewhere, for tests."""
    if home := os.environ.get("HEOCR_PROOFREADER_HOME"):
        return Path(home)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "HeOCR Proofreader"
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "HeOCR Proofreader"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "heocr-proofreader"


@dataclass
class Settings:
    consent: Literal["unasked", "yes", "no"] = "unasked"
    """To donate proofread pages of public-domain books. Only the person's own click sets "yes"; nothing is ticked beforehand."""
    library: str = ""  # the folder with the books; "" = Documents/HeOCR Proofreader
    language: Literal["he", "en"] = "he"
    text_size: int = 22  # points, of the text being proofread
    cap_usd: float = 5.0  # the cap a new book starts with
    scan_share: int = 50  # percent of the window's width that the scan takes

    @property
    def library_folder(self) -> Path:
        return Path(self.library) if self.library else Path.home() / "Documents" / "HeOCR Proofreader"

    @classmethod
    def read(cls) -> "Settings":
        try:
            return load(cls, json.loads((app_folder() / "settings.json").read_text("utf-8")))
        except (OSError, ValueError):
            return cls()

    def save(self) -> None:
        folder = app_folder()
        folder.mkdir(parents=True, exist_ok=True)
        new = folder / "settings.json.new"
        new.write_text(json.dumps(dump(self), ensure_ascii=False, indent=1), "utf-8")
        os.replace(new, folder / "settings.json")
