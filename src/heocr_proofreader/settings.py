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
from heocr_proofreader.store import replace_file

CONSENT_VERSION = 4
"""Of the words on the consent screen (window/ui/strings.json). One up whenever they, or what is sent, change: everyone is asked again."""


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
    consent_version: int = 0  # of the words the person said yes to
    consent_reasked: bool = False
    """Whether a "Not now" from an older version was shown the consent screen again, once, after an update."""
    library: str = ""  # the folder with the books; "" = Documents/HeOCR Proofreader
    language: Literal["he", "en"] = "he"
    text_size: int = 18  # points, of the text being proofread
    cap_usd: float = 5.0  # the cap a new book starts with
    text_face: Literal["frank", "noto"] = "frank"
    scan_share: int = 46  # percent of the window's width that the scan takes
    updates: Literal["unasked", "yes", "no"] = "unasked"
    """To ask GitHub once a day whether a newer version is out (``updates``). Only the person's own click sets "yes"."""
    review_file: Literal["typed", "ben-yehuda"] = "typed"
    """Reviewing a typed Word file, the corrected file is that file with the corrections in it, or a new Ben-Yehuda file."""
    by_pictures: Literal["mark", "picture", "none"] = "mark"
    """In a Ben-Yehuda file: a mark where each picture stands; the picture itself, cut from the scan (Word only); or nothing, when
    the pictures may not be published."""
    review_list: Literal["word", "csv", "text"] = "word"  # the list of changes beside it
    review_small: Literal["after", "show", "hide"] = "after"
    """A typed word that differs from the print only in punctuation: marked softly, to look at after the others; marked like
    any difference; or not marked."""
    review_niqqud: Literal["auto", "show", "hide"] = "auto"
    """The same for a word that differs only in niqqud: marked softly on a pointed page only, on every page, or on none."""

    @property
    def library_folder(self) -> Path:
        return Path(self.library) if self.library else Path.home() / "Documents" / "HeOCR Proofreader"

    @classmethod
    def read(cls) -> "Settings":
        try:
            found = load(cls, json.loads((app_folder() / "settings.json").read_text("utf-8")))
            if found.consent == "yes" and found.consent_version != CONSENT_VERSION:
                found.consent = "unasked"  # they agreed to other words
            return found
        except (OSError, ValueError):
            return cls()

    def save(self) -> None:
        folder = app_folder()
        folder.mkdir(parents=True, exist_ok=True)
        new = folder / "settings.json.new"
        new.write_text(json.dumps(dump(self), ensure_ascii=False, indent=1), "utf-8")
        replace_file(new, folder / "settings.json")
