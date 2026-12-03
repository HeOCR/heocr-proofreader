"""Part C: Gemini and Claude with the person's own key. A PLACEHOLDER by the architect: no readers, keys forgotten at the end. Part C replaces this package."""

from __future__ import annotations

from heocr_proofreader.parts import KeyStore, Reader


class _Memory:
    def __init__(self) -> None:
        self._keys: dict[str, str] = {}

    def has(self, service: str) -> bool:
        return service in self._keys

    def set(self, service: str, key: str) -> None:
        self._keys[service] = key

    def forget(self, service: str) -> None:
        self._keys.pop(service, None)


_keys = _Memory()


def keys() -> KeyStore:
    return _keys


def service_readers() -> list[Reader]:
    return []


def check_key(service: str) -> str:
    return "no_network"
