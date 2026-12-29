"""Report a problem directly, or prepare a short letter for the user to send.

It starts with the app's version, the system and three questions. Nothing of a book goes in: no text, no title, no file name
and no path. The separate form sends only what the user types and the displayed technical details.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import platform
import re
import secrets
import ssl
from urllib.parse import quote, urlencode

import truststore

from heocr_proofreader import __version__, net

HOST = "donate.heocr.org"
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


def _draft(language: str) -> tuple[str, str]:
    subject, lines = _LETTER["en" if language == "en" else "he"]
    body = "\r\n".join((*lines, "", f"HeOCR Proofreader {__version__}", system()))
    return subject, body


def letter(language: str) -> str:
    """Keep the encoded email template under the Windows URL limit."""
    subject, body = _draft(language)
    return f"mailto:{EMAIL}?subject={quote(subject, safe='')}&body={quote(body, safe='')}"


def details() -> dict[str, str]:
    mac = platform.mac_ver()[0]
    return {
        "product": "proofreader", "version": __version__,
        "system": f"macOS {mac}" if mac else f"{platform.system()} {platform.release()}",
        "processor": platform.machine() or "unknown",
    }


def gmail(language: str) -> str:
    subject, body = _draft(language)
    return "https://mail.google.com/mail/?" + urlencode(
        {"view": "cm", "fs": "1", "to": EMAIL, "su": subject, "body": body}, quote_via=quote)


class Sender:
    """Keep only a fingerprint and random ID for the current unconfirmed draft, in memory."""

    def __init__(self):
        self._pending = None

    def send(self, message: str, email: str) -> str | None:
        if not isinstance(message, str) or not isinstance(email, str):
            return None
        message, email = message.strip(), email.strip()
        if not message or len(message) > 4000 or len(email) > 254:
            return None
        payload = dict(details(), message=message)
        if email:
            payload["email"] = email
        fingerprint = hashlib.sha256(json.dumps(payload).encode()).digest()
        if not self._pending or self._pending[0] != fingerprint:
            self._pending = (fingerprint, secrets.token_hex(16))
        payload["id"] = self._pending[1]
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if len(body) > 16384:
            return None
        number = _post(body)
        if number == payload["id"][:12].upper():
            self._pending = None
            return number
        return None


def _post(body: bytes) -> str | None:
    """One bounded HTTPS POST. Never redirect or automatically retry."""
    connection = None
    try:
        with net.allowed(HOST):
            context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            connection = http.client.HTTPSConnection(HOST, 443, timeout=10, context=context)
            connection.request("POST", "/v1/report", body=body, headers={
                "Content-Type": "application/json", "User-Agent": "HeOCR-Proofreader"})
            response = connection.getresponse()
            if response.status != 201:
                return None
            raw = response.read(257)
            if len(raw) > 256:
                return None
            receipt = json.loads(raw)
            number = receipt.get("number") if isinstance(receipt, dict) else None
            return number if isinstance(number, str) and re.fullmatch("[0-9A-F]{12}", number) else None
    except (OSError, http.client.HTTPException, ValueError):
        return None
    finally:
        if connection:
            connection.close()
