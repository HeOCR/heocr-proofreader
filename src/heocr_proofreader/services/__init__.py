"""Optional cloud readers and their system keychain."""
from __future__ import annotations

from heocr_proofreader.parts import KeyStore, Reader
from heocr_proofreader.services.keys import system_store
from heocr_proofreader.services.readers import CloudReader, check_service_key

_keys = system_store()


def keys() -> KeyStore:
    return _keys


def service_readers() -> list[Reader]:
    return [CloudReader("gemini", _keys), CloudReader("claude", _keys)]


def check_key(service: str) -> str:
    return check_service_key(service, _keys)
