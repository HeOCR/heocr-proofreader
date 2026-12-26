"""Report a problem: a letter that opens in the person's own mail program. They read it, fill it in and send it themselves.

It starts with the app's version, the system and three questions. Nothing of a book goes in: no text, no title, no file name
and no path. That is why this module takes only a language.
"""
from __future__ import annotations

import platform
from urllib.parse import quote

from heocr_proofreader import __version__

EMAIL = "heocrproject@gmail.com"
PAGE = {"he": "https://heocr.org/report", "en": "https://heocr.org/en/report"}  # for a computer with no mail program

_LETTER = {
    "he": ("בעיה ב־HeOCR Proofreader", (
        "מה עשיתם?", "", "מה קרה?", "", "מה ציפיתם שיקרה?", "",
        "נא לא לצרף מסמכים פרטיים.")),
    "en": ("A problem in HeOCR Proofreader", (
        "What did you do?", "", "What happened?", "", "What did you expect to happen?", "",
        "Please don't attach private documents.")),
}


def system() -> str:
    mac = platform.mac_ver()[0]
    return f"macOS {mac} {platform.machine()}" if mac else f"{platform.system()} {platform.release()} {platform.machine()}"


def letter(language: str) -> str:
    """The mailto: address of the letter. Windows takes about 2,000 characters, and a Hebrew letter costs six."""
    subject, lines = _LETTER["en" if language == "en" else "he"]
    body = "\r\n".join((*lines, "", f"HeOCR Proofreader {__version__}", system()))
    return f"mailto:{EMAIL}?subject={quote(subject, safe='')}&body={quote(body, safe='')}"
