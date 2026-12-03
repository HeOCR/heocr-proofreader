"""Optional cloud readers and their system keychain."""
from __future__ import annotations

from heocr_proofreader.parts import KeyStore, Reader
from heocr_proofreader.services.keys import system_store

_keys = system_store()


def keys() -> KeyStore:
    return _keys


def service_readers() -> list[Reader]:
    return []


def check_key(service: str) -> str:
    return "no_network"
